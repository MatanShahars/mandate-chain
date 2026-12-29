"""Command-line demo and chain verification."""
from __future__ import annotations

import json
import sys

from . import __version__
from .executor import Executor, Registry, ActionSpec, Reversibility
from .ledger import Ledger
from .mandate import delegate, issue, verify_chain

ALICE = b"alice-root-key"
ORCH = b"orchestrator-key"
SUPPORT = b"support-key"


def demo() -> int:
    root = issue(key=ALICE, issuer="alice", subject="orchestrator",
                 intent="resolve support ticket #42",
                 actions=["read_ticket", "refund", "send_email"],
                 resources=["ticket:42", "customer:7", "inbox"],
                 scopes=["support"], max_amount=100.0, ttl=600,
                 max_depth=2, allow_redelegation=True)
    child = delegate(root, key=ORCH, subject="support-agent",
                     intent="refund customer 7 for ticket 42",
                     actions=["read_ticket", "refund"],
                     resources=["ticket:42", "customer:7"], scopes=["support"],
                     max_amount=50.0, allow_redelegation=False)
    leaf = verify_chain([root, child], keys={
        "alice": ALICE, "orchestrator": ORCH, "support-agent": SUPPORT})
    print(f"chain OK: root {root.id[:8]} -> leaf {leaf.id[:8]} "
          f"(actions={sorted(leaf.actions)}, max_amount={leaf.max_amount})")

    ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}

    def do_refund(c):
        c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
        return 25.0

    def undo_refund(c, amount):
        c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)

    def do_send(c):
        c["inbox"] = {"sent": True}
        return True

    reg = Registry()
    reg.register(ActionSpec("refund", Reversibility.COMPENSABLE, do_refund, undo_refund))
    reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, do_send))
    ex = Executor(reg, Ledger())

    ex.execute(run_id="r1", chain=[root, child], keys={
        "alice": ALICE, "orchestrator": ORCH}, action="refund",
        resource="customer:7", ctx=ctx, amount=25.0)
    print(f"refund executed: balance={ctx['customer:7']['balance']}")
    print(f"rollback: {ex.rollback('r1', ctx=ctx, keys={'alice': ALICE, 'orchestrator': ORCH})}"
          f" balance={ctx['customer:7']['balance']}")

    try:
        # send_email is in the root mandate only (child was narrowed to
        # read_ticket/refund), so the irreversible hold is exercised on
        # the root chain.
        ex.execute(run_id="r2", chain=[root], keys={
            "alice": ALICE}, action="send_email",
            resource="inbox", ctx=ctx)
    except Exception as exc:  # IrreversibleHold expected
        print(f"send_email held (irreversible, needs confirm): {type(exc).__name__}")
    print(f"ledger valid: {ex.ledger.verify()} receipts={len(ex.ledger.receipts)}")
    return 0


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] == "demo":
        return demo()
    if argv[0] == "verify" and len(argv) == 2:
        chain = [__import__("mandate_chain.mandate", fromlist=["Mandate"]).Mandate.from_dict(d)
                 for d in json.load(open(argv[1], encoding="utf-8"))]
        print("chain loaded:", len(chain), "mandates; "
              "pass keys programmatically via verify_chain()")
        return 0
    print(__doc__)
    print(f"mandate-chain {__version__} — usage: mandate-chain [demo|verify FILE]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
