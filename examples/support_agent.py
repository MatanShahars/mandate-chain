"""Support agent that delegates a narrowed refund, then rolls it back."""
from mandate_chain import (
    ActionSpec, Executor, Ledger, Registry, Reversibility, delegate, issue,
)

ALICE, ORCH = b"alice-key", b"orch-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}


def main():
    root = issue(key=ALICE, issuer="alice", subject="orchestrator",
                 intent="resolve ticket #42", actions=["read", "refund", "send"],
                 resources=["ticket:42", "customer:7"], scopes=["support"],
                 max_amount=100.0, ttl=600, max_depth=2, allow_redelegation=True)
    # The sub-agent gets only what this task needs. No 'send', no other customers.
    child = delegate(root, key=ORCH, subject="support-agent",
                     intent="refund customer 7", actions=["refund"],
                     resources=["customer:7"], scopes=["support"], max_amount=50.0)

    ctx = {"customer:7": {"balance": 0.0}}
    reg = Registry()
    reg.register(ActionSpec(
        "refund", Reversibility.COMPENSABLE,
        lambda c: c["customer:7"].__setitem__("balance", c["customer:7"]["balance"] + 25.0) or 25.0,
        lambda c, amt: c["customer:7"].__setitem__("balance", c["customer:7"]["balance"] - amt),
    ))
    ex = Executor(reg, Ledger())
    ex.execute(run_id="t42", chain=[root, child], keys=KEYS, action="refund",
               resource="customer:7", ctx=ctx, amount=25.0)
    print("balance after refund:", ctx["customer:7"]["balance"])
    print("rollback:", ex.rollback("t42", ctx=ctx, keys=KEYS))
    print("balance after rollback:", ctx["customer:7"]["balance"])
    print("ledger valid:", ex.ledger.verify())


if __name__ == "__main__":
    main()
