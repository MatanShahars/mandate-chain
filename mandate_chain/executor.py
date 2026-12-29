"""Action gating, execution, and compensation (undo).

Reversibility is declared per tool, up front:

- ``REVERSIBLE``   — has a true inverse; compensation restores prior state.
- ``COMPENSABLE``  — no inverse, but a corrective action exists
                     (refund, retraction, correction notice).
- ``IRREVERSIBLE`` — no compensation exists (email sent, payment settled).
                     These are *held* until a human explicitly confirms.

Compensations run in reverse order of execution. If the resource has
changed since the action ran (someone else wrote it), compensation is
skipped and escalated instead of blindly overwriting their change.
"""

from __future__ import annotations

import copy
import enum
import inspect
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from .ledger import Ledger, state_hash
from .mandate import IntentMismatch, MandateError, verify_chain

if TYPE_CHECKING:
    from .mandate import Keys, Mandate
    from .run_journal import SqliteRunJournal


class Reversibility(enum.Enum):
    REVERSIBLE = "reversible"
    COMPENSABLE = "compensable"
    IRREVERSIBLE = "irreversible"


class IrreversibleHold(MandateError):
    """An irreversible action was attempted without explicit confirmation."""


class CompensationError(MandateError):
    """One or more compensations failed during rollback."""


@dataclass
class ActionSpec:
    name: str
    reversibility: Reversibility
    # (ctx) -> result; may be a plain callable or an async def returning
    # an awaitable. Async specs must be run via Executor.execute_async /
    # rollback_async (the sync path calls them directly, un-awaited).
    execute: Callable[[dict[str, Any]], object | Awaitable[object]]
    # (ctx, result) -> None; may likewise be sync or async. The two
    # callables may independently be sync or async, and steps in one
    # run may mix sync and async specs.
    compensate: Callable[[dict[str, Any], object], None | Awaitable[None]] | None = None

    def __post_init__(self) -> None:
        if self.reversibility is not Reversibility.IRREVERSIBLE and not self.compensate:
            raise ValueError(
                f"{self.name}: reversible/compensable actions need a compensate callable"
            )
        if self.reversibility is Reversibility.IRREVERSIBLE and self.compensate:
            raise ValueError(
                f"{self.name}: irreversible actions must not define compensate"
            )


class Registry:
    def __init__(self) -> None:
        self._specs: dict[str, ActionSpec] = {}

    def register(self, spec: ActionSpec) -> ActionSpec:
        self._specs[spec.name] = spec
        return spec

    def get(self, name: str) -> ActionSpec:
        try:
            return self._specs[name]
        except KeyError:
            raise MandateError(f"unregistered action: {name}") from None


class Gate:
    """Authorize one action against a verified mandate chain."""

    @staticmethod
    def authorize(
        chain: Iterable[Mandate],
        *,
        keys: Keys,
        action: str,
        resource: str,
        amount: float | None = None,
        now: float | None = None,
        revoked: Iterable[str] = (),
    ) -> Mandate:
        leaf = verify_chain(chain, keys=keys, now=now, revoked=revoked)
        if action not in leaf.actions:
            raise IntentMismatch(f"action {action!r} not in leaf mandate")
        if resource not in leaf.resources:
            raise IntentMismatch(f"resource {resource!r} not in leaf mandate")
        if (
            amount is not None
            and leaf.max_amount is not None
            and amount > leaf.max_amount
        ):
            raise IntentMismatch(
                f"amount {amount} exceeds leaf max_amount {leaf.max_amount}"
            )
        return leaf


def _is_coroutine_function(fn: Callable[..., Any]) -> bool:
    """True if ``fn`` is declared ``async def`` (per inspect)."""
    return inspect.iscoroutinefunction(fn)


async def _invoke_execute(spec: ActionSpec, ctx: dict[str, Any]) -> object:
    """Run ``spec.execute``, awaiting it if it produces an awaitable.

    Coroutine functions are detected via :func:`inspect.iscoroutinefunction`;
    a callable that merely returns an awaitable (e.g. a
    ``functools.partial`` of an async function, or a callable object with
    an ``async __call__``) is caught by the :func:`inspect.isawaitable`
    fallback. Plain sync callables are called directly — no thread hop —
    so a blocking sync callable blocks the event loop; that remains the
    caller's responsibility.
    """
    if _is_coroutine_function(spec.execute):
        return await cast("Awaitable[object]", spec.execute(ctx))
    result = spec.execute(ctx)
    if inspect.isawaitable(result):
        return await result
    return result


async def _invoke_compensate(
    spec: ActionSpec, ctx: dict[str, Any], result: object
) -> None:
    """Compensate one step, awaiting async compensations (see _invoke_execute)."""
    compensate = spec.compensate
    if compensate is None:
        return
    if _is_coroutine_function(compensate):
        await cast("Awaitable[None]", compensate(ctx, result))
        return
    outcome = compensate(ctx, result)
    if inspect.isawaitable(outcome):
        await outcome


class Executor:
    def __init__(
        self,
        registry: Registry,
        ledger: Ledger,
        run_journal: SqliteRunJournal | None = None,
    ) -> None:
        self.registry = registry
        self.ledger = ledger
        # When a run journal is supplied it is the sole source of truth
        # for completed steps (durable across restarts); ``_runs`` is
        # used only in the default in-memory mode. The journal is
        # caller-owned: this Executor never closes it. Journaled steps
        # store only action names, so rollback after a restart requires
        # the specs to be re-registered in ``registry``.
        self.run_journal = run_journal
        # run_id -> list of (spec, resource, before_value, after_value, result)
        self._runs: dict[str, list[tuple[ActionSpec, str, object, object, object]]] = {}

    # -- shared sync helpers (used identically by sync and async paths) --

    def _append(
        self,
        *,
        run_id: str,
        mandate_id: str,
        action: str,
        resource: str,
        amount: float | None,
        before: object,
        after: object,
        result: str,
    ) -> None:
        """Append one ledger receipt, hashing raw before/after values."""
        self.ledger.append(
            run_id=run_id,
            mandate_id=mandate_id,
            action=action,
            resource=resource,
            amount=amount,
            before_hash=state_hash(before),
            after_hash=state_hash(after),
            result=result,
        )

    def _record_completed(
        self,
        run_id: str,
        spec: ActionSpec,
        resource: str,
        before: object,
        after: object,
        result: object,
    ) -> None:
        """Record one successful step for rollback: journal or memory."""
        if self.run_journal is not None:
            self.run_journal.record(run_id, spec.name, resource, before, after, result)
        else:
            self._runs.setdefault(run_id, []).append(
                (spec, resource, before, after, result)
            )

    def _collect_done_steps(
        self, run_id: str
    ) -> list[tuple[ActionSpec, str, object, object, object]]:
        """Resolve a run's completed steps, then drop them from storage.

        Journal mode resolves every spec *before* dropping the journal,
        so an unregistered action raises with the run still retryable
        and no compensation run yet; in-memory mode pops first. Both
        mirror the pop/drop-first semantics of the original rollback.
        Returns ``[(spec, resource, before, after, result), ...]`` in
        execution order.
        """
        if self.run_journal is not None:
            done: list[tuple[ActionSpec, str, object, object, object]] = []
            for step in self.run_journal.steps(run_id):
                spec = self.registry.get(step.action)
                done.append(
                    (
                        spec,
                        step.resource,
                        step.before_value,
                        step.after_value,
                        step.result,
                    )
                )
            self.run_journal.drop(run_id)
            return done
        return self._runs.pop(run_id, [])

    def execute(
        self,
        *,
        run_id: str,
        chain: Iterable[Mandate],
        keys: Keys,
        action: str,
        resource: str,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        now: float | None = None,
        revoked: Iterable[str] = (),
    ) -> object:
        spec = self.registry.get(action)
        leaf = Gate.authorize(
            chain,
            keys=keys,
            action=action,
            resource=resource,
            amount=amount,
            now=now,
            revoked=revoked,
        )
        before = copy.deepcopy(ctx.get(resource))
        if spec.reversibility is Reversibility.IRREVERSIBLE and not confirm:
            self._append(
                run_id=run_id,
                mandate_id=leaf.id,
                action=action,
                resource=resource,
                amount=amount,
                before=before,
                after=before,
                result="held",
            )
            raise IrreversibleHold(
                f"{action!r} on {resource!r} is irreversible; re-run with confirm=True"
            )
        try:
            result = spec.execute(ctx)
        except Exception:
            self._append(
                run_id=run_id,
                mandate_id=leaf.id,
                action=action,
                resource=resource,
                amount=amount,
                before=before,
                after=ctx.get(resource),
                result="failed",
            )
            # Unwind what this run already completed, in reverse.
            self.rollback(run_id, ctx=ctx, keys=keys)
            raise
        after = copy.deepcopy(ctx.get(resource))
        self._append(
            run_id=run_id,
            mandate_id=leaf.id,
            action=action,
            resource=resource,
            amount=amount,
            before=before,
            after=after,
            result="executed",
        )
        self._record_completed(run_id, spec, resource, before, after, result)
        return result

    async def execute_async(
        self,
        *,
        run_id: str,
        chain: Iterable[Mandate],
        keys: Keys,
        action: str,
        resource: str,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        now: float | None = None,
        revoked: Iterable[str] = (),
    ) -> object:
        """Async counterpart of :meth:`execute`, with identical semantics.

        Same gating, receipts, journal recording, and failed-step unwind
        as ``execute``; coroutine ``execute`` callables are awaited and
        sync ones are called directly (no thread hop — a blocking sync
        callable blocks the event loop; that is the caller's
        responsibility). ``asyncio.CancelledError`` is not caught, just
        as ``KeyboardInterrupt`` is not caught by the sync path. Steps
        executed here should be rolled back with :meth:`rollback_async`.
        """
        spec = self.registry.get(action)
        leaf = Gate.authorize(
            chain,
            keys=keys,
            action=action,
            resource=resource,
            amount=amount,
            now=now,
            revoked=revoked,
        )
        before = copy.deepcopy(ctx.get(resource))
        if spec.reversibility is Reversibility.IRREVERSIBLE and not confirm:
            self._append(
                run_id=run_id,
                mandate_id=leaf.id,
                action=action,
                resource=resource,
                amount=amount,
                before=before,
                after=before,
                result="held",
            )
            raise IrreversibleHold(
                f"{action!r} on {resource!r} is irreversible; re-run with confirm=True"
            )
        try:
            result = await _invoke_execute(spec, ctx)
        except Exception:
            self._append(
                run_id=run_id,
                mandate_id=leaf.id,
                action=action,
                resource=resource,
                amount=amount,
                before=before,
                after=ctx.get(resource),
                result="failed",
            )
            # Unwind what this run already completed, in reverse.
            await self.rollback_async(run_id, ctx=ctx, keys=keys)
            raise
        after = copy.deepcopy(ctx.get(resource))
        self._append(
            run_id=run_id,
            mandate_id=leaf.id,
            action=action,
            resource=resource,
            amount=amount,
            before=before,
            after=after,
            result="executed",
        )
        self._record_completed(run_id, spec, resource, before, after, result)
        return result

    def rollback(self, run_id: str, *, ctx: dict[str, Any], keys: Keys) -> list[str]:
        """Compensate a run's completed steps in reverse order.

        Returns the list of action names that were compensated.
        Steps whose resource changed externally are skipped and recorded
        as ``compensation-skipped`` (escalate, do not overwrite).
        """
        done = self._collect_done_steps(run_id)
        compensated: list[str] = []
        failures: list[str] = []
        for spec, resource, _before, after, result in reversed(done):
            if spec.compensate is None:
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-skipped",
                )
                continue
            if state_hash(ctx.get(resource)) != state_hash(after):
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-skipped",
                )
                continue
            try:
                spec.compensate(ctx, result)
            except Exception as exc:  # record, keep unwinding
                failures.append(f"{spec.name}: {exc}")
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-failed",
                )
                continue
            self._append(
                run_id=run_id,
                mandate_id="",
                action=spec.name,
                resource=resource,
                amount=None,
                before=after,
                after=ctx.get(resource),
                result="compensated",
            )
            compensated.append(spec.name)
        if failures:
            raise CompensationError("; ".join(failures))
        return compensated

    async def rollback_async(
        self, run_id: str, *, ctx: dict[str, Any], keys: Keys
    ) -> list[str]:
        """Async counterpart of :meth:`rollback`, with identical semantics.

        Compensates a run's completed steps in reverse order, awaiting
        async ``compensate`` callables and calling sync ones directly
        (no thread hop). External-change skips, failure accumulation,
        and ``CompensationError`` behaviour match :meth:`rollback`.
        Use this for runs executed via :meth:`execute_async` (and for
        mixed runs); the sync :meth:`rollback` does not await async
        compensations.
        """
        done = self._collect_done_steps(run_id)
        compensated: list[str] = []
        failures: list[str] = []
        for spec, resource, _before, after, result in reversed(done):
            if spec.compensate is None:
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-skipped",
                )
                continue
            if state_hash(ctx.get(resource)) != state_hash(after):
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-skipped",
                )
                continue
            try:
                await _invoke_compensate(spec, ctx, result)
            except Exception as exc:  # record, keep unwinding
                failures.append(f"{spec.name}: {exc}")
                self._append(
                    run_id=run_id,
                    mandate_id="",
                    action=spec.name,
                    resource=resource,
                    amount=None,
                    before=after,
                    after=ctx.get(resource),
                    result="compensation-failed",
                )
                continue
            self._append(
                run_id=run_id,
                mandate_id="",
                action=spec.name,
                resource=resource,
                amount=None,
                before=after,
                after=ctx.get(resource),
                result="compensated",
            )
            compensated.append(spec.name)
        if failures:
            raise CompensationError("; ".join(failures))
        return compensated
