import unittest

from mandate_chain import (
    ActionSpec,
    CompensationError,
    Executor,
    IntentMismatch,
    IrreversibleHold,
    Ledger,
    Registry,
    Reversibility,
    delegate,
    issue,
)

ALICE, ORCH = b"alice-key", b"orch-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}


def chain():
    r = issue(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve ticket",
        actions=["read", "refund", "send"],
        resources=["ticket:1", "customer:1"],
        scopes=["support"],
        max_amount=100.0,
        ttl=3600,
        max_depth=2,
        allow_redelegation=True,
    )
    c = delegate(
        r,
        key=ORCH,
        subject="support-agent",
        intent="refund customer 1",
        actions=["refund"],
        resources=["customer:1"],
        scopes=["support"],
        max_amount=50.0,
    )
    return [r, c]


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        self.ex = Executor(self.reg, self.ledger)
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}
        self.reg.register(
            ActionSpec(
                "refund",
                Reversibility.COMPENSABLE,
                lambda c: (
                    c["customer:1"].__setitem__(
                        "balance", c["customer:1"]["balance"] + 25.0
                    )
                    or 25.0
                ),
                lambda c, amt: c["customer:1"].__setitem__(
                    "balance", c["customer:1"]["balance"] - amt
                ),
            )
        )
        self.reg.register(
            ActionSpec(
                "send",
                Reversibility.IRREVERSIBLE,
                lambda c: c.__setitem__("sent", True) or True,
            )
        )

    def test_execute_and_rollback(self):
        self.ex.execute(
            run_id="r1",
            chain=chain(),
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ex.rollback("r1", ctx=self.ctx, keys=KEYS), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    def test_irreversible_held_without_confirm(self):
        with self.assertRaises(IrreversibleHold):
            self.ex.execute(
                run_id="r2",
                chain=[chain()[0]],
                keys=KEYS,
                action="send",
                resource="ticket:1",
                ctx=self.ctx,
            )
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")

    def test_irreversible_runs_with_confirm(self):
        # 'send' is not in the child mandate's actions -> use root-only chain
        r = chain()[0]
        self.ex.execute(
            run_id="r3",
            chain=[r],
            keys=KEYS,
            action="send",
            resource="ticket:1",
            ctx=self.ctx,
            confirm=True,
        )
        self.assertTrue(self.ctx["sent"])

    def test_amount_over_leaf_denied(self):
        with self.assertRaises(IntentMismatch):
            self.ex.execute(
                run_id="r4",
                chain=chain(),
                keys=KEYS,
                action="refund",
                resource="customer:1",
                ctx=self.ctx,
                amount=60.0,
            )

    def test_failed_step_unwinds_prior_steps(self):
        def boom(c):
            raise RuntimeError("provider down")

        self.reg.register(
            ActionSpec("explode", Reversibility.COMPENSABLE, boom, lambda c, r: None)
        )
        # widen chain so explode is allowed: use root chain with all actions via new issue
        r = issue(
            key=ALICE,
            issuer="alice",
            subject="orchestrator",
            intent="x",
            actions=["refund", "explode"],
            resources=["customer:1"],
            scopes=["support"],
            max_amount=100.0,
            ttl=3600,
        )
        with self.assertRaises(RuntimeError):
            self.ex.execute(
                run_id="r5",
                chain=[r],
                keys=KEYS,
                action="refund",
                resource="customer:1",
                ctx=self.ctx,
                amount=25.0,
            )
            self.ex.execute(
                run_id="r5",
                chain=[r],
                keys=KEYS,
                action="explode",
                resource="customer:1",
                ctx=self.ctx,
            )
        # refund compensated by the failed execute
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    def test_external_change_skips_compensation(self):
        self.ex.execute(
            run_id="r6",
            chain=chain(),
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.ctx["customer:1"]["balance"] = 999.0  # someone else wrote it
        self.assertEqual(self.ex.rollback("r6", ctx=self.ctx, keys=KEYS), [])
        self.assertEqual(self.ledger.receipts[-1].result, "compensation-skipped")
        self.assertEqual(self.ctx["customer:1"]["balance"], 999.0)

    def test_ledger_tamper_detected(self):
        self.ex.execute(
            run_id="r7",
            chain=chain(),
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.ledger.receipts[0] = type(self.ledger.receipts[0])(
            **{**self.ledger.receipts[0].__dict__, "result": "compensated"}
        )
        self.assertFalse(self.ledger.verify())

    def test_compensation_failure_raises(self):
        def bad_comp(c, r):
            raise ValueError("refund reversal failed")

        self.reg.register(
            ActionSpec(
                "refund",
                Reversibility.COMPENSABLE,
                lambda c: (
                    c["customer:1"].__setitem__(
                        "balance", c["customer:1"]["balance"] + 25.0
                    )
                    or 25.0
                ),
                bad_comp,
            )
        )
        self.ex.execute(
            run_id="r8",
            chain=chain(),
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        with self.assertRaises(CompensationError):
            self.ex.rollback("r8", ctx=self.ctx, keys=KEYS)


if __name__ == "__main__":
    unittest.main()
