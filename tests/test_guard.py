import os
import tempfile
import unittest

from mandate_chain import (
    ActionSpec,
    IntentMismatch,
    IrreversibleHold,
    Ledger,
    MandateError,
    Registry,
    Reversibility,
    SqliteRunJournal,
    issue,
)
from mandate_chain.guard import Guard, guarded_tool

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def root_chain(**overrides):
    base = dict(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve ticket",
        actions=["read", "refund", "send"],
        resources=["ticket:1", "customer:1"],
        scopes=["support"],
        max_amount=100.0,
        ttl=3600,
        max_depth=1,
    )
    base.update(overrides)
    return [issue(**base)]


def make_refund_spec():
    return ActionSpec(
        "refund",
        Reversibility.COMPENSABLE,
        lambda c: (
            c["customer:1"].__setitem__("balance", c["customer:1"]["balance"] + 25.0)
            or 25.0
        ),
        lambda c, amt: c["customer:1"].__setitem__(
            "balance", c["customer:1"]["balance"] - amt
        ),
    )


def make_send_spec():
    return ActionSpec(
        "send",
        Reversibility.IRREVERSIBLE,
        lambda c: c.__setitem__("sent", True) or True,
    )


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        self.reg.register(make_refund_spec())
        self.reg.register(make_send_spec())
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}

    def test_allowed_call_executes(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        result = guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="g1")
        self.assertEqual(result, 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ledger.receipts[-1].result, "executed")
        self.assertTrue(self.ledger.verify())

    def test_unlisted_action_denied(self):
        narrow = root_chain(actions=["read"], resources=["ticket:1"])
        guard = Guard(self.reg, self.ledger, KEYS, chain=narrow)
        with self.assertRaises(IntentMismatch):
            guard.call("refund", "customer:1", self.ctx, run_id="g2")
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    def test_unlisted_resource_and_unregistered_action_denied(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        with self.assertRaises(IntentMismatch):
            guard.call("refund", "customer:999", self.ctx, run_id="g3")
        with self.assertRaises(MandateError):
            guard.call("nonexistent", "customer:1", self.ctx, run_id="g4")

    def test_irreversible_held_without_confirm(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        with self.assertRaises(IrreversibleHold):
            guard.call("send", "ticket:1", self.ctx, run_id="g5")
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")
        # Same call with explicit confirmation executes.
        guard.call("send", "ticket:1", self.ctx, run_id="g6", confirm=True)
        self.assertTrue(self.ctx["sent"])

    def test_rollback_through_guard_restores_state(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="g7")
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(guard.rollback("g7", self.ctx), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    def test_guarded_tool_allowed(self):
        result = guarded_tool(
            make_refund_spec(),
            chain=self.chain,
            keys=KEYS,
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.assertEqual(result, 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)

    def test_guarded_tool_unlisted_denied(self):
        narrow = root_chain(actions=["read"], resources=["ticket:1"])
        with self.assertRaises(IntentMismatch):
            guarded_tool(
                make_refund_spec(),
                chain=narrow,
                keys=KEYS,
                resource="customer:1",
                ctx=self.ctx,
            )

    def test_guarded_tool_irreversible_held_without_confirm(self):
        with self.assertRaises(IrreversibleHold):
            guarded_tool(
                make_send_spec(),
                chain=self.chain,
                keys=KEYS,
                resource="ticket:1",
                ctx=self.ctx,
            )
        self.assertNotIn("sent", self.ctx)

    def test_guard_amount_over_leaf_denied(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        with self.assertRaises(IntentMismatch):
            guard.call("refund", "customer:1", self.ctx, amount=101.0, run_id="g8")

    def test_guard_call_without_run_id_records_last_run_id(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        self.assertIsNone(guard.last_run_id)
        guard.call("refund", "customer:1", self.ctx, amount=25.0)
        self.assertTrue(guard.last_run_id)
        self.assertEqual(guard.rollback(guard.last_run_id, self.ctx), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    def test_guard_per_call_chain_override(self):
        # Built before issuing: chain supplied per call instead.
        guard = Guard(self.reg, self.ledger, KEYS)
        guard.call(
            "refund", "customer:1", self.ctx, amount=25.0, run_id="g9", chain=self.chain
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)


class GuardRunJournalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.journal_path = os.path.join(self._tmp.name, "journal.db")
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}

    def _open_journal(self):
        journal = SqliteRunJournal(self.journal_path)
        self.addCleanup(journal.close)
        return journal

    def _registry(self):
        reg = Registry()
        reg.register(make_refund_spec())
        reg.register(make_send_spec())
        return reg

    def test_guard_run_journal_keyword_executes_and_persists_step(self):
        journal = self._open_journal()
        guard = Guard(
            self._registry(), Ledger(), KEYS, chain=self.chain, run_journal=journal
        )
        self.assertIs(guard.executor.run_journal, journal)
        result = guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="gj1")
        self.assertEqual(result, 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(guard.executor._runs, {})
        (step,) = journal.steps("gj1")
        self.assertEqual(
            (step.seq, step.action, step.resource), (0, "refund", "customer:1")
        )
        self.assertEqual(step.before_value, {"balance": 0.0})
        self.assertEqual(step.after_value, {"balance": 25.0})
        self.assertEqual(step.result, 25.0)

    def test_guard_run_journal_positional_trailing(self):
        journal = self._open_journal()
        guard = Guard(self._registry(), Ledger(), KEYS, self.chain, journal)
        self.assertIs(guard.executor.run_journal, journal)
        result = guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="gj2")
        self.assertEqual(result, 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual([s.action for s in journal.steps("gj2")], ["refund"])

    def test_guard_run_journal_rollback_after_restart_with_new_guard(self):
        journal = self._open_journal()
        guard = Guard(
            self._registry(), Ledger(), KEYS, chain=self.chain, run_journal=journal
        )
        guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="gj-restart")
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        journal.close()

        # Restart: fresh Registry (specs re-registered), fresh Ledger,
        # reopened journal, new Guard over the same journal file.
        reopened = self._open_journal()
        new_guard = Guard(
            self._registry(), Ledger(), KEYS, chain=self.chain, run_journal=reopened
        )
        self.assertEqual(new_guard.rollback("gj-restart", self.ctx), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(reopened.steps("gj-restart"), [])
        self.assertTrue(new_guard.ledger.verify())

    def test_guard_without_run_journal_defaults_to_none(self):
        guard = Guard(self._registry(), Ledger(), KEYS, chain=self.chain)
        self.assertIsNone(guard.executor.run_journal)
        guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="gj3")
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(guard.rollback("gj3", self.ctx), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)


if __name__ == "__main__":
    unittest.main()
