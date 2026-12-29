import os
import sqlite3
import tempfile
import unittest

from mandate_chain import (
    ActionSpec,
    Executor,
    Ledger,
    Registry,
    Reversibility,
    SqliteLedger,
    delegate,
    issue,
)
from mandate_chain.ledger import state_hash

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


def _append(
    led,
    run_id,
    result="executed",
    amount=25.0,
    action="refund",
    resource="customer:1",
    mandate_id="m1",
):
    return led.append(
        run_id=run_id,
        mandate_id=mandate_id,
        action=action,
        resource=resource,
        amount=amount,
        before_hash=state_hash(0.0),
        after_hash=state_hash(25.0),
        result=result,
    )


class SqliteLedgerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "ledger.db")

    def _open(self):
        return SqliteLedger(self.path)

    def test_append_and_reopen_preserves_chain(self):
        led = self._open()
        _append(led, "run-a")
        _append(led, "run-b", result="held", amount=None)
        _append(led, "run-a", result="compensated")
        snapshot = led.receipts
        self.assertTrue(led.verify())
        led.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.verify())
        self.assertEqual(reopened.receipts, snapshot)
        self.assertEqual([r.seq for r in reopened.receipts], [0, 1, 2])

    def test_tampered_row_detected(self):
        for column, value in (
            ("result", "compensated"),
            ("prev_hash", "f" * 64),
            ("hash", "f" * 64),
        ):
            with self.subTest(column=column):
                led = self._open()
                _append(led, "run-a")
                _append(led, "run-a")
                led.close()
                raw = sqlite3.connect(self.path)
                raw.execute(f"UPDATE receipts SET {column} = ? WHERE seq = 0", (value,))
                raw.commit()
                raw.close()
                reopened = self._open()
                self.assertFalse(reopened.verify())
                reopened.close()
                # Reset the file for the next sub-case.
                os.remove(self.path)
                for suffix in ("-wal", "-shm"):
                    if os.path.exists(self.path + suffix):
                        os.remove(self.path + suffix)

    def test_for_run_filters(self):
        led = self._open()
        self.addCleanup(led.close)
        _append(led, "run-a")
        _append(led, "run-b")
        _append(led, "run-a")
        _append(led, "run-b")
        self.assertEqual([r.seq for r in led.for_run("run-a")], [0, 2])
        self.assertEqual([r.seq for r in led.for_run("run-b")], [1, 3])
        self.assertEqual(led.for_run("no-such-run"), [])

    def test_interleaved_runs_one_global_chain(self):
        led = self._open()
        self.addCleanup(led.close)
        receipts = [_append(led, run) for run in ("a", "b", "a", "b", "a")]
        self.assertEqual([r.seq for r in receipts], [0, 1, 2, 3, 4])
        prev = "0" * 64
        for r in receipts:
            self.assertEqual(r.prev_hash, prev)
            prev = r.hash
        self.assertTrue(led.verify())

    def test_seq_continuity_after_reopen(self):
        led = self._open()
        _append(led, "run-a")
        _append(led, "run-a")
        last_hash = led.receipts[-1].hash
        led.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        r = _append(reopened, "run-a")
        self.assertEqual(r.seq, 2)
        self.assertEqual(r.prev_hash, last_hash)
        self.assertTrue(reopened.verify())

    def test_empty_ledger(self):
        led = self._open()
        self.assertTrue(led.verify())
        self.assertEqual(led.receipts, [])
        self.assertEqual(led.for_run("anything"), [])
        led.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.verify())
        self.assertEqual(reopened.receipts, [])

    def test_amount_and_ts_round_trip(self):
        led = self._open()
        self.addCleanup(led.close)
        r_none = _append(led, "run-a", amount=None)
        r_float = _append(led, "run-a", amount=25.0)
        self.assertIsNone(led.receipts[0].amount)
        self.assertEqual(led.receipts[1].amount, 25.0)
        self.assertEqual(led.receipts[0].ts, r_none.ts)
        self.assertEqual(led.receipts[1].ts, r_float.ts)
        self.assertIsInstance(led.receipts[0].ts, float)

    def test_second_instance_sees_rows(self):
        first = self._open()
        self.addCleanup(first.close)
        _append(first, "run-a")
        second = self._open()
        self.addCleanup(second.close)
        self.assertEqual(len(second.receipts), 1)
        self.assertEqual(second.receipts[0].run_id, "run-a")

    def test_migrated_ledger_receipt_verifies(self):
        mem = Ledger()
        r = mem.append(
            run_id="run-a",
            mandate_id="m1",
            action="refund",
            resource="customer:1",
            amount=25.0,
            before_hash=state_hash(0.0),
            after_hash=state_hash(25.0),
            result="executed",
        )
        led = self._open()
        led.close()  # create the schema, then insert the foreign receipt raw
        columns = (
            "seq",
            "run_id",
            "mandate_id",
            "action",
            "resource",
            "amount",
            "before_hash",
            "after_hash",
            "result",
            "prev_hash",
            "ts",
            "hash",
        )
        raw = sqlite3.connect(self.path)
        raw.execute(
            f"INSERT INTO receipts ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' * len(columns))})",
            [r.to_dict()[c] for c in columns],
        )
        raw.commit()
        raw.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.verify())
        self.assertEqual(reopened.receipts, [r])

    def test_close_idempotent_and_append_after_close_raises(self):
        led = self._open()
        _append(led, "run-a")
        led.close()
        led.close()  # idempotent
        with self.assertRaises(ValueError):
            _append(led, "run-a")
        with self.assertRaises(ValueError):
            _ = led.receipts

    def test_context_manager(self):
        with self._open() as led:
            _append(led, "run-a")
            self.assertTrue(led.verify())
        with self.assertRaises(ValueError):
            _append(led, "run-a")


class SqliteLedgerExecutorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "ledger.db")
        self.ledger = SqliteLedger(self.path)
        self.addCleanup(self.ledger.close)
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

    def test_executor_execute_and_rollback_through_sqlite(self):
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
        self.assertEqual(
            [r.result for r in self.ledger.receipts], ["executed", "compensated"]
        )
        self.assertTrue(self.ledger.verify())
        self.ledger.close()

        reopened = SqliteLedger(self.path)
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.verify())
        self.assertEqual(
            [r.result for r in reopened.receipts], ["executed", "compensated"]
        )


if __name__ == "__main__":
    unittest.main()
