"""Thin adapter so existing agents can use mandate-chain without rewiring.

Two entry points, both delegating all authorization and compensation
semantics to :class:`mandate_chain.executor.Executor` — this module adds
no gate logic of its own:

- :func:`guarded_tool` — one-shot wrapper around a single registered
  ``ActionSpec``.
- :class:`Guard` — stateful holder of a registry, ledger, keys, and
  chain, for agents that call several actions under one mandate
  (``call``/``rollback`` and their async counterparts
  ``call_async``/``rollback_async``).

Irreversible actions are still held unless ``confirm=True``; denied
actions raise the same ``IntentMismatch``/``MandateError`` as the
executor. A ``Guard`` is fail-closed: missing keys or chain surface as
``BadSignature``/``BrokenChain`` at call time.
"""

from __future__ import annotations

import secrets
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, cast

from .executor import ActionSpec, Executor, Registry
from .ledger import Ledger

if TYPE_CHECKING:
    from .mandate import Keys, Mandate
    from .revocation import RevocationSet, SqliteRevocationStore
    from .run_journal import SqliteRunJournal


def guarded_tool(
    spec: ActionSpec,
    *,
    chain: Iterable[Mandate],
    keys: Keys,
    resource: str,
    ctx: dict[str, Any],
    amount: float | None = None,
    confirm: bool = False,
    now: float | None = None,
    revoked: Iterable[str] = (),
    executor: Executor | None = None,
    run_id: str | None = None,
) -> object:
    """Execute one registered ``ActionSpec`` through ``Executor.execute``.

    Without an ``executor``, an ephemeral registry and ledger are built
    for this single call (the ledger is discarded afterwards; use
    :class:`Guard` or pass ``executor=`` when rollback is needed).
    Returns whatever ``spec.execute`` returns.
    """
    if executor is None:
        registry = Registry()
        registry.register(spec)
        executor = Executor(registry, Ledger())
    else:
        executor.registry.register(spec)
    return executor.execute(
        run_id=run_id if run_id is not None else secrets.token_hex(8),
        chain=chain,
        keys=keys,
        action=spec.name,
        resource=resource,
        ctx=ctx,
        amount=amount,
        confirm=confirm,
        now=now,
        revoked=revoked,
    )


class Guard:
    """Hold a registry, ledger, keys, and chain; guard tool calls.

    ``chain``/``keys`` may be supplied here or overridden per call.
    ``call`` returns the plain action result; when ``run_id`` is omitted
    it is generated and recorded on ``self.last_run_id`` for a later
    ``rollback``.

    ``revocation_store`` (a ``SqliteRevocationStore`` or
    ``RevocationSet``) is consulted fresh on every ``call`` /
    ``call_async`` and merged as a union with the per-call ``revoked``
    argument: store revocations are permanent, so passing
    ``revoked=()`` cannot un-revoke them. The store is caller-owned —
    ``Guard`` never closes it.
    """

    def __init__(
        self,
        registry: Registry | None = None,
        ledger: Ledger | None = None,
        keys: Keys | None = None,
        chain: Iterable[Mandate] | None = None,
        run_journal: SqliteRunJournal | None = None,
        revocation_store: SqliteRevocationStore | RevocationSet | None = None,
    ) -> None:
        self.registry = registry if registry is not None else Registry()
        self.ledger = ledger if ledger is not None else Ledger()
        self.keys = dict(keys) if keys is not None else {}
        self.chain = chain
        self.revocation_store = revocation_store
        self.executor = Executor(self.registry, self.ledger, run_journal=run_journal)
        self.last_run_id: str | None = None

    def _effective_revoked(self, revoked: Iterable[str] | None) -> set[str]:
        """Per-call ``revoked`` unioned with the store's revocations.

        Additive only: the store is read fresh on each call, and a
        per-call ``revoked=()``/``None`` never removes store entries.
        """
        effective = set() if revoked is None else set(revoked)
        if self.revocation_store is not None:
            effective |= set(self.revocation_store.all())
        return effective

    def register(self, spec: ActionSpec) -> ActionSpec:
        return self.registry.register(spec)

    def call(
        self,
        action: str,
        resource: str,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        run_id: str | None = None,
        chain: Iterable[Mandate] | None = None,
        now: float | None = None,
        revoked: Iterable[str] | None = None,
    ) -> object:
        if chain is None:
            chain = self.chain
        if run_id is None:
            run_id = secrets.token_hex(8)
        self.last_run_id = run_id
        return self.executor.execute(
            run_id=run_id,
            # A still-None chain reaches Executor exactly as before
            # (verify_chain raises TypeError on list(None)).
            chain=cast("Iterable[Mandate]", chain),
            keys=self.keys,
            action=action,
            resource=resource,
            ctx=ctx,
            amount=amount,
            confirm=confirm,
            now=now,
            revoked=self._effective_revoked(revoked),
        )

    async def call_async(
        self,
        action: str,
        resource: str,
        ctx: dict[str, Any],
        amount: float | None = None,
        confirm: bool = False,
        run_id: str | None = None,
        chain: Iterable[Mandate] | None = None,
        now: float | None = None,
        revoked: Iterable[str] | None = None,
    ) -> object:
        """Async counterpart of :meth:`call`, via ``Executor.execute_async``.

        Awaits async specs and calls sync specs directly (no thread hop);
        gating, receipts, and journal recording match ``call``. Roll
        back with :meth:`rollback_async`.
        """
        if chain is None:
            chain = self.chain
        if run_id is None:
            run_id = secrets.token_hex(8)
        self.last_run_id = run_id
        return await self.executor.execute_async(
            run_id=run_id,
            chain=cast("Iterable[Mandate]", chain),
            keys=self.keys,
            action=action,
            resource=resource,
            ctx=ctx,
            amount=amount,
            confirm=confirm,
            now=now,
            revoked=self._effective_revoked(revoked),
        )

    def rollback(
        self, run_id: str, ctx: dict[str, Any], keys: Keys | None = None
    ) -> list[str]:
        """Compensate a run's completed steps, via the held executor."""
        return self.executor.rollback(
            run_id, ctx=ctx, keys=self.keys if keys is None else keys
        )

    async def rollback_async(
        self, run_id: str, ctx: dict[str, Any], keys: Keys | None = None
    ) -> list[str]:
        """Async counterpart of :meth:`rollback`, via ``Executor.rollback_async``."""
        return await self.executor.rollback_async(
            run_id, ctx=ctx, keys=self.keys if keys is None else keys
        )


__all__ = ["guarded_tool", "Guard"]
