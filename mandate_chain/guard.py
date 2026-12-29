"""Thin adapter so existing agents can use mandate-chain without rewiring.

Two entry points, both delegating all authorization and compensation
semantics to :class:`mandate_chain.executor.Executor` — this module adds
no gate logic of its own:

- :func:`guarded_tool` — one-shot wrapper around a single registered
  ``ActionSpec``.
- :class:`Guard` — stateful holder of a registry, ledger, keys, and
  chain, for agents that call several actions under one mandate.

Irreversible actions are still held unless ``confirm=True``; denied
actions raise the same ``IntentMismatch``/``MandateError`` as the
executor. A ``Guard`` is fail-closed: missing keys or chain surface as
``BadSignature``/``BrokenChain`` at call time.
"""
from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

from .executor import ActionSpec, Executor, Registry
from .ledger import Ledger

if TYPE_CHECKING:
    from .run_journal import SqliteRunJournal


def guarded_tool(spec: ActionSpec, *, chain, keys, resource: str, ctx: dict,
                 amount=None, confirm: bool = False, now=None, revoked=(),
                 executor: Executor | None = None, run_id: str | None = None):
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
        chain=chain, keys=keys, action=spec.name, resource=resource,
        ctx=ctx, amount=amount, confirm=confirm, now=now, revoked=revoked,
    )


class Guard:
    """Hold a registry, ledger, keys, and chain; guard tool calls.

    ``chain``/``keys`` may be supplied here or overridden per call.
    ``call`` returns the plain action result; when ``run_id`` is omitted
    it is generated and recorded on ``self.last_run_id`` for a later
    ``rollback``.
    """

    def __init__(self, registry: Registry | None = None,
                 ledger: Ledger | None = None, keys: dict | None = None,
                 chain=None, run_journal: SqliteRunJournal | None = None):
        self.registry = registry if registry is not None else Registry()
        self.ledger = ledger if ledger is not None else Ledger()
        self.keys = dict(keys) if keys is not None else {}
        self.chain = chain
        self.executor = Executor(self.registry, self.ledger,
                                 run_journal=run_journal)
        self.last_run_id: str | None = None

    def register(self, spec: ActionSpec) -> ActionSpec:
        return self.registry.register(spec)

    def call(self, action: str, resource: str, ctx: dict, amount=None,
             confirm: bool = False, run_id: str | None = None,
             chain=None, now=None, revoked=None):
        if chain is None:
            chain = self.chain
        if run_id is None:
            run_id = secrets.token_hex(8)
        self.last_run_id = run_id
        return self.executor.execute(
            run_id=run_id, chain=chain, keys=self.keys, action=action,
            resource=resource, ctx=ctx, amount=amount, confirm=confirm,
            now=now, revoked=() if revoked is None else revoked,
        )

    def rollback(self, run_id: str, ctx: dict, keys: dict | None = None) -> list[str]:
        """Compensate a run's completed steps, via the held executor."""
        return self.executor.rollback(
            run_id, ctx=ctx, keys=self.keys if keys is None else keys)


__all__ = ["guarded_tool", "Guard"]
