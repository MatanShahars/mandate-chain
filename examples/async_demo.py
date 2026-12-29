"""Async demo: async refund via Guard.call_async, mixed sync/async steps.

An async ``refund`` and a plain sync ``read_ticket`` run under one
mandate in the same run through ``Guard.call_async``. ``rollback_async``
then compensates both steps in reverse order, restoring the balance.

Run:  PYTHONPATH=. python3 examples/async_demo.py
Prints PASS/FAIL per check; exits non-zero if any check fails.
"""
import asyncio
import sys

from mandate_chain import (
    ActionSpec, Guard, Ledger, Registry, Reversibility, issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}

FAILURES = []


def check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILURES.append(label)


async def do_refund(c):
    """Refund customer 7 by 25.0 (async provider call stand-in)."""
    await asyncio.sleep(0)
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


async def undo_refund(c, amount):
    await asyncio.sleep(0)
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def do_read(c):
    """Read support ticket #42 (sync step in an async run)."""
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


async def run_async():
    root = issue(key=ALICE, issuer="alice", subject="orchestrator",
                 intent="resolve ticket #42",
                 actions=["read_ticket", "refund"],
                 resources=["ticket:42", "customer:7"], scopes=["support"],
                 max_amount=100.0, ttl=600)

    reg = Registry()
    reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE,
                            do_read, undo_read))
    reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                            do_refund, undo_refund))
    guard = Guard(reg, Ledger(), KEYS, chain=[root])
    ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}

    result = await guard.call_async("refund", "customer:7", ctx,
                                    amount=25.0, run_id="async-1")
    check("async refund executes", result == 25.0
          and ctx["customer:7"]["balance"] == 25.0)

    await guard.call_async("read_ticket", "ticket:42", ctx, run_id="async-1")
    check("sync step runs via call_async", ctx["ticket:42"].get("viewed") is True)

    compensated = await guard.rollback_async("async-1", ctx)
    check("rollback_async restores state",
          compensated == ["read_ticket", "refund"]
          and ctx["customer:7"]["balance"] == 0.0
          and "viewed" not in ctx["ticket:42"])
    check("ledger verifies", guard.ledger.verify())


def main():
    asyncio.run(run_async())
    print("RESULT:", "FAIL" if FAILURES else "PASS")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
