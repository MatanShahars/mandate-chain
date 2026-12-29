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
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Optional

from .ledger import Ledger, state_hash
from .mandate import IntentMismatch, MandateError, verify_chain

if TYPE_CHECKING:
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
    execute: Callable[[dict], object]           # (ctx) -> result
    compensate: Optional[Callable[[dict, object], None]] = None  # (ctx, result)

    def __post_init__(self):
        if self.reversibility is not Reversibility.IRREVERSIBLE and not self.compensate:
            raise ValueError(f"{self.name}: reversible/compensable actions need a compensate callable")
        if self.reversibility is Reversibility.IRREVERSIBLE and self.compensate:
            raise ValueError(f"{self.name}: irreversible actions must not define compensate")


class Registry:
    def __init__(self):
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
    def authorize(chain, *, keys, action, resource, amount=None, now=None,
                  revoked=()):
        leaf = verify_chain(chain, keys=keys, now=now, revoked=revoked)
        if action not in leaf.actions:
            raise IntentMismatch(f"action {action!r} not in leaf mandate")
        if resource not in leaf.resources:
            raise IntentMismatch(f"resource {resource!r} not in leaf mandate")
        if amount is not None and leaf.max_amount is not None and amount > leaf.max_amount:
            raise IntentMismatch(
                f"amount {amount} exceeds leaf max_amount {leaf.max_amount}")
        return leaf


class Executor:
    def __init__(self, registry: Registry, ledger: Ledger,
                 run_journal: Optional["SqliteRunJournal"] = None):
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
        self._runs: dict[str, list] = {}

    def execute(self, *, run_id: str, chain, keys, action: str, resource: str,
                ctx: dict, amount: Optional[float] = None,
                confirm: bool = False, now=None, revoked=()):
        spec = self.registry.get(action)
        leaf = Gate.authorize(chain, keys=keys, action=action,
                              resource=resource, amount=amount,
                              now=now, revoked=revoked)
        before = copy.deepcopy(ctx.get(resource))
        if spec.reversibility is Reversibility.IRREVERSIBLE and not confirm:
            self.ledger.append(run_id=run_id, mandate_id=leaf.id, action=action,
                               resource=resource, amount=amount,
                               before_hash=state_hash(before),
                               after_hash=state_hash(before), result="held")
            raise IrreversibleHold(
                f"{action!r} on {resource!r} is irreversible; re-run with confirm=True")
        try:
            result = spec.execute(ctx)
        except Exception:
            self.ledger.append(run_id=run_id, mandate_id=leaf.id, action=action,
                               resource=resource, amount=amount,
                               before_hash=state_hash(before),
                               after_hash=state_hash(ctx.get(resource)),
                               result="failed")
            # Unwind what this run already completed, in reverse.
            self.rollback(run_id, ctx=ctx, keys=keys)
            raise
        after = copy.deepcopy(ctx.get(resource))
        self.ledger.append(run_id=run_id, mandate_id=leaf.id, action=action,
                           resource=resource, amount=amount,
                           before_hash=state_hash(before),
                           after_hash=state_hash(after), result="executed")
        if self.run_journal is not None:
            self.run_journal.record(run_id, action, resource, before, after, result)
        else:
            self._runs.setdefault(run_id, []).append((spec, resource, before, after, result))
        return result

    def rollback(self, run_id: str, *, ctx: dict, keys) -> list[str]:
        """Compensate a run's completed steps in reverse order.

        Returns the list of action names that were compensated.
        Steps whose resource changed externally are skipped and recorded
        as ``compensation-skipped`` (escalate, do not overwrite).
        """
        if self.run_journal is not None:
            # Resolve every spec before dropping the journal, so an
            # unregistered action raises with the run still retryable
            # and no compensation run yet; then drop, then compensate
            # (mirroring the pop-first semantics of the in-memory path).
            done = []
            for step in self.run_journal.steps(run_id):
                spec = self.registry.get(step.action)
                done.append((spec, step.resource, step.before_value,
                             step.after_value, step.result))
            self.run_journal.drop(run_id)
        else:
            done = self._runs.pop(run_id, [])
        compensated: list[str] = []
        failures: list[str] = []
        for spec, resource, before, after, result in reversed(done):
            if spec.compensate is None:
                self.ledger.append(run_id=run_id, mandate_id="", action=spec.name,
                                   resource=resource, amount=None,
                                   before_hash=state_hash(after),
                                   after_hash=state_hash(ctx.get(resource)),
                                   result="compensation-skipped")
                continue
            if state_hash(ctx.get(resource)) != state_hash(after):
                self.ledger.append(run_id=run_id, mandate_id="", action=spec.name,
                                   resource=resource, amount=None,
                                   before_hash=state_hash(after),
                                   after_hash=state_hash(ctx.get(resource)),
                                   result="compensation-skipped")
                continue
            try:
                spec.compensate(ctx, result)
            except Exception as exc:  # noqa: BLE001 - record, keep unwinding
                failures.append(f"{spec.name}: {exc}")
                self.ledger.append(run_id=run_id, mandate_id="", action=spec.name,
                                   resource=resource, amount=None,
                                   before_hash=state_hash(after),
                                   after_hash=state_hash(ctx.get(resource)),
                                   result="compensation-failed")
                continue
            self.ledger.append(run_id=run_id, mandate_id="", action=spec.name,
                               resource=resource, amount=None,
                               before_hash=state_hash(after),
                               after_hash=state_hash(ctx.get(resource)),
                               result="compensated")
            compensated.append(spec.name)
        if failures:
            raise CompensationError("; ".join(failures))
        return compensated
