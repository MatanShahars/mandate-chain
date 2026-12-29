"""Guard demo: discover tools, draft a mandate, guard a run, roll back.

A fake agent with three tools (one irreversible) is discovered, an
unsigned draft is printed, a human edits the draft, the real mandate is
issued, and a Guard runs a refund under it. An unlisted action is
denied, the irreversible action is held without confirmation, and the
run is rolled back.

Run:  PYTHONPATH=. python3 examples/guard_demo.py
Prints PASS/FAIL per check; exits non-zero if any check fails.
"""
import json
import sys

from mandate_chain import (
    ActionSpec, Guard, IrreversibleHold, Ledger, MandateError,
    Registry, Reversibility, discover_tools, draft_mandate,
    draft_to_issue_kwargs, issue, verify_chain,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}

FAILURES = []


def check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILURES.append(label)


def read_ticket(ctx):
    """Read support ticket #42."""
    return ctx["ticket:42"]


def refund(ctx):
    """Refund customer 7 by 25.0."""
    ctx["customer:7"]["balance"] = round(ctx["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def send_email(ctx):
    """Email customer 7 (irreversible)."""
    ctx["inbox"] = {"sent": True}
    return True


def main():
    # 1. Discovery: what can the agent do?
    tools = discover_tools([read_ticket, refund, send_email])
    print("discovered tools:", [(t.name, t.source) for t in tools])

    # 2. Unsigned draft for human review — no signing, no persistence.
    draft = draft_mandate(
        tools, issuer="alice", subject="orchestrator",
        intent="resolve support ticket #42", scopes=["support"],
    )
    print("draft:", json.dumps(draft, indent=2))
    check("draft is marked as a draft", draft["status"] == "draft")
    check("draft is unsigned (no signature/id/expires_at)",
          not any(k in draft for k in ("signature", "id", "expires_at")))
    check("draft actions are only the discovered tools",
          draft["actions"] == ["read_ticket", "refund", "send_email"])
    check("draft resources are tool:<name> candidates",
          draft["resources"] == ["tool:read_ticket", "tool:refund", "tool:send_email"])

    # 3. Human review: map tool: candidates to real resources, cap amount.
    draft["resources"] = ["ticket:42", "customer:7", "inbox"]
    draft["max_amount"] = 100.0
    root = issue(key=ALICE, **draft_to_issue_kwargs(draft))
    check("issued mandate is signed", bool(root.signature))
    check("issued mandate verifies", verify_chain([root], keys=KEYS) is root)

    # 4. Guarded run.
    def do_read(c):
        c["ticket:42"]["viewed"] = True
        return c["ticket:42"]

    def undo_read(c, result):
        c["ticket:42"].pop("viewed", None)

    def undo_refund(c, amount):
        c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)

    reg = Registry()
    reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE, do_read, undo_read))
    reg.register(ActionSpec("refund", Reversibility.COMPENSABLE, refund, undo_refund))
    reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, send_email))
    # Registered locally but never discovered/approved -> must be denied.
    reg.register(ActionSpec("delete_ticket", Reversibility.COMPENSABLE,
                            lambda c: c.__setitem__("deleted", True),
                            lambda c, r: c.pop("deleted", None)))
    guard = Guard(reg, Ledger(), KEYS, chain=[root])
    ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}

    guard.call("read_ticket", "ticket:42", ctx, run_id="demo-1")
    check("allowed read executes", ctx["ticket:42"].get("viewed") is True)

    guard.call("refund", "customer:7", ctx, amount=25.0, run_id="demo-1")
    check("allowed refund executes", ctx["customer:7"]["balance"] == 25.0)

    try:
        guard.call("delete_ticket", "ticket:42", ctx, run_id="demo-2")
        check("unlisted action denied", False)
    except MandateError:
        check("unlisted action denied", not ctx.get("deleted"))

    try:
        guard.call("send_email", "inbox", ctx, run_id="demo-3")
        check("irreversible held without confirm", False)
    except IrreversibleHold:
        check("irreversible held without confirm", "inbox" not in ctx)
    check("irreversible hold receipted",
          guard.ledger.receipts[-1].result == "held")

    # 5. Rollback through the guard restores state.
    compensated = guard.rollback("demo-1", ctx)
    check("rollback through guard restores state",
          compensated == ["refund", "read_ticket"]
          and ctx["customer:7"]["balance"] == 0.0
          and "viewed" not in ctx["ticket:42"])
    check("ledger verifies", guard.ledger.verify())

    print("RESULT:", "FAIL" if FAILURES else "PASS")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
