import os
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal

from mandate_chain import (
    ActionSpec,
    CompensationError,
    Executor,
    IrreversibleHold,
    Registry,
    Reversibility,
    RunStep,
    SqliteLedger,
    SqliteRunJournal,
    issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def root_chain():
    return [
        issue(
            key=ALICE,
            issuer="alice",
            subject="orchestrator",
            intent="resolve ticket",
            actions=["read_ticket", "refund", "send", "explode"],
            resources=["ticket:1", "customer:1"],
            scopes=["support"],
            max_amount=100.0,
            ttl=3600,
        )
    ]


def register_specs(reg):
    reg.register(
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
    reg.register(
        ActionSpec(
            "read_ticket",
            Reversibility.REVERSIBLE,
            lambda c: c["ticket:1"].__setitem__("viewed", True) or c["ticket:1"],
            lambda c, result: c["ticket:1"].pop("viewed", None),
        )
    )
    reg.register(
        ActionSpec(
            "send",
            Reversibility.IRREVERSIBLE,
            lambda c: c.__setitem__("sent", True) or True,
        )
    )
    return reg


class SqliteRunJournalTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "journal.db")

    def _open(self):
        return SqliteRunJournal(self.path)

    def test_record_and_steps_order_and_seq(self):
        journal = self._open()
        self.addCleanup(journal.close)
        journal.record(
            "a", "refund", "customer:1", {"balance": 0.0}, {"balance": 25.0}, 25.0
        )
        journal.record(
            "b", "refund", "customer:1", {"balance": 0.0}, {"balance": 25.0}, 25.0
        )
        journal.record(
            "a",
            "read_ticket",
            "ticket:1",
            {"status": "open"},
            {"status": "open", "viewed": True},
            {"status": "open", "viewed": True},
        )
        steps_a = journal.steps("a")
        self.assertEqual([s.seq for s in steps_a], [0, 1])
        self.assertEqual([s.action for s in steps_a], ["refund", "read_ticket"])
        self.assertEqual(steps_a[0].run_id, "a")
        self.assertEqual(steps_a[0].resource, "customer:1")
        self.assertEqual(steps_a[0].before_value, {"balance": 0.0})
        self.assertEqual(steps_a[0].after_value, {"balance": 25.0})
        self.assertEqual(steps_a[0].result, 25.0)
        self.assertEqual([s.seq for s in journal.steps("b")], [0])

    def test_record_returns_run_step(self):
        journal = self._open()
        self.addCleanup(journal.close)
        step = journal.record(
            "r1", "refund", "customer:1", {"balance": 0.0}, {"balance": 25.0}, 25.0
        )
        self.assertEqual(
            step,
            RunStep(
                run_id="r1",
                seq=0,
                action="refund",
                resource="customer:1",
                before_value={"balance": 0.0},
                after_value={"balance": 25.0},
                result=25.0,
            ),
        )
        self.assertEqual(step, journal.steps("r1")[0])

    def test_reopen_preserves_steps_and_seq_continues(self):
        journal = self._open()
        journal.record("a", "refund", "customer:1", 0.0, 25.0, 25.0)
        journal.record("a", "refund", "customer:1", 25.0, 50.0, 25.0)
        snapshot = journal.steps("a")
        journal.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.steps("a"), snapshot)
        step = reopened.record("a", "refund", "customer:1", 50.0, 75.0, 25.0)
        self.assertEqual(step.seq, 2)
        self.assertEqual([s.seq for s in reopened.steps("a")], [0, 1, 2])

    def test_drop_removes_only_target_and_is_idempotent(self):
        journal = self._open()
        self.addCleanup(journal.close)
        journal.record("a", "refund", "customer:1", 0.0, 25.0, 25.0)
        journal.record("b", "refund", "customer:1", 0.0, 25.0, 25.0)
        journal.drop("a")
        self.assertEqual(journal.steps("a"), [])
        self.assertEqual(len(journal.steps("b")), 1)
        journal.drop("a")  # idempotent
        journal.drop("no-such-run")  # idempotent
        # Re-recording a dropped run restarts seq at 0.
        self.assertEqual(
            journal.record("a", "refund", "customer:1", 0.0, 25.0, 25.0).seq, 0
        )

    def test_steps_unknown_run_is_empty(self):
        journal = self._open()
        self.addCleanup(journal.close)
        self.assertEqual(journal.steps("nope"), [])

    def test_non_json_native_round_trips_via_str(self):
        journal = self._open()
        self.addCleanup(journal.close)
        when = datetime(2026, 1, 2, 3, 4, 5)
        journal.record("r1", "refund", "customer:1", (0, 0), Decimal("25.00"), when)
        (step,) = journal.steps("r1")
        self.assertEqual(step.before_value, [0, 0])  # tuple -> list
        self.assertEqual(step.after_value, "25.00")  # Decimal via str()
        self.assertEqual(step.result, str(when))  # datetime via str()

    def test_close_idempotent_and_ops_after_close_raise(self):
        journal = self._open()
        journal.record("r1", "refund", "customer:1", 0.0, 25.0, 25.0)
        journal.close()
        journal.close()  # idempotent
        with self.assertRaises(ValueError):
            journal.record("r1", "refund", "customer:1", 0.0, 25.0, 25.0)
        with self.assertRaises(ValueError):
            journal.steps("r1")
        with self.assertRaises(ValueError):
            journal.drop("r1")

    def test_context_manager(self):
        with self._open() as journal:
            journal.record("r1", "refund", "customer:1", 0.0, 25.0, 25.0)
            self.assertEqual(len(journal.steps("r1")), 1)
        with self.assertRaises(ValueError):
            journal.steps("r1")

    def test_memory_path_works(self):
        journal = SqliteRunJournal(":memory:")
        self.addCleanup(journal.close)
        journal.record("r1", "refund", "customer:1", 0.0, 25.0, 25.0)
        self.assertEqual(len(journal.steps("r1")), 1)
        journal.drop("r1")
        self.assertEqual(journal.steps("r1"), [])


class RunJournalExecutorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ledger_path = os.path.join(self._tmp.name, "ledger.db")
        self.journal_path = os.path.join(self._tmp.name, "journal.db")
        self.ledger = SqliteLedger(self.ledger_path)
        self.addCleanup(self.ledger.close)
        self.journal = SqliteRunJournal(self.journal_path)
        self.addCleanup(self.journal.close)
        self.reg = register_specs(Registry())
        self.ex = Executor(self.reg, self.ledger, run_journal=self.journal)
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}

    def _restart(self):
        """Close the current ledger/journal; return fresh instances and a
        new Executor (new Registry, specs re-registered) over the same files."""
        self.journal.close()
        self.ledger.close()
        ledger = SqliteLedger(self.ledger_path)
        self.addCleanup(ledger.close)
        journal = SqliteRunJournal(self.journal_path)
        self.addCleanup(journal.close)
        ex = Executor(register_specs(Registry()), ledger, run_journal=journal)
        return ex, ledger, journal

    def _refund(self, ex, run_id):
        return ex.execute(
            run_id=run_id,
            chain=root_chain(),
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )

    def test_execute_with_journal_persists_and_runs_stays_empty(self):
        self.assertEqual(self._refund(self.ex, "r1"), 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ex._runs, {})
        (step,) = self.journal.steps("r1")
        self.assertEqual(
            (step.seq, step.action, step.resource), (0, "refund", "customer:1")
        )
        self.assertEqual(step.before_value, {"balance": 0.0})
        self.assertEqual(step.after_value, {"balance": 25.0})
        self.assertEqual(step.result, 25.0)
        self.assertTrue(self.ledger.verify())

    def test_new_executor_rolls_back_after_close(self):
        self._refund(self.ex, "r1")
        ex, ledger, journal = self._restart()
        self.assertEqual(ex.rollback("r1", ctx=self.ctx, keys=KEYS), ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(journal.steps("r1"), [])
        self.assertTrue(ledger.verify())

    def test_multi_step_reverse_order_across_restart(self):
        self.ex.execute(
            run_id="r1",
            chain=root_chain(),
            keys=KEYS,
            action="read_ticket",
            resource="ticket:1",
            ctx=self.ctx,
        )
        self._refund(self.ex, "r1")
        ex, ledger, journal = self._restart()
        self.assertEqual(
            ex.rollback("r1", ctx=self.ctx, keys=KEYS), ["refund", "read_ticket"]
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertNotIn("viewed", self.ctx["ticket:1"])
        self.assertEqual(journal.steps("r1"), [])
        self.assertTrue(ledger.verify())

    def test_failed_execute_unwinds_through_journal(self):
        def boom(c):
            raise RuntimeError("provider down")

        self.reg.register(
            ActionSpec("explode", Reversibility.COMPENSABLE, boom, lambda c, r: None)
        )
        self._refund(self.ex, "r5")
        with self.assertRaises(RuntimeError):
            self.ex.execute(
                run_id="r5",
                chain=root_chain(),
                keys=KEYS,
                action="explode",
                resource="customer:1",
                ctx=self.ctx,
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(self.journal.steps("r5"), [])
        self.assertTrue(self.ledger.verify())

    def test_journal_rollback_external_change_skips(self):
        self._refund(self.ex, "r6")
        self.ctx["customer:1"]["balance"] = 999.0  # someone else wrote it
        self.assertEqual(self.ex.rollback("r6", ctx=self.ctx, keys=KEYS), [])
        self.assertEqual(self.ledger.receipts[-1].result, "compensation-skipped")
        self.assertEqual(self.ctx["customer:1"]["balance"], 999.0)
        self.assertEqual(self.journal.steps("r6"), [])

    def test_journal_rollback_unknown_run_returns_empty(self):
        self.assertEqual(self.ex.rollback("nope", ctx=self.ctx, keys=KEYS), [])

    def test_journal_rollback_compensation_failure_raises_and_drops(self):
        def bad_comp(c, amt):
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
        self._refund(self.ex, "r8")
        with self.assertRaises(CompensationError):
            self.ex.rollback("r8", ctx=self.ctx, keys=KEYS)
        self.assertEqual(self.journal.steps("r8"), [])
        self.assertTrue(self.ledger.verify())

    def test_irreversible_confirmed_rollback_skips_via_journal(self):
        self.ex.execute(
            run_id="r3",
            chain=root_chain(),
            keys=KEYS,
            action="send",
            resource="ticket:1",
            ctx=self.ctx,
            confirm=True,
        )
        self.assertTrue(self.ctx["sent"])
        ex, ledger, journal = self._restart()
        self.assertEqual(ex.rollback("r3", ctx=self.ctx, keys=KEYS), [])
        self.assertEqual(ledger.receipts[-1].result, "compensation-skipped")
        self.assertEqual(journal.steps("r3"), [])

    def test_held_irreversible_not_journaled(self):
        with self.assertRaises(IrreversibleHold):
            self.ex.execute(
                run_id="r2",
                chain=root_chain(),
                keys=KEYS,
                action="send",
                resource="ticket:1",
                ctx=self.ctx,
            )
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.journal.steps("r2"), [])


if __name__ == "__main__":
    unittest.main()
