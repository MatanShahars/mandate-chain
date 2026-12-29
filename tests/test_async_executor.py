import asyncio
import functools
import os
import tempfile
import unittest

from mandate_chain import (
    ActionSpec,
    CompensationError,
    Executor,
    Guard,
    IntentMismatch,
    IrreversibleHold,
    Ledger,
    Registry,
    Reversibility,
    SqliteRunJournal,
    issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def root_chain(
    actions=("read", "refund", "send"), resources=("ticket:1", "customer:1")
):
    return [
        issue(
            key=ALICE,
            issuer="alice",
            subject="orchestrator",
            intent="resolve ticket",
            actions=list(actions),
            resources=list(resources),
            scopes=["support"],
            max_amount=100.0,
            ttl=3600,
            max_depth=1,
        )
    ]


async def async_do_refund(c):
    await asyncio.sleep(0)
    c["customer:1"]["balance"] = round(c["customer:1"]["balance"] + 25.0, 2)
    return 25.0


async def async_undo_refund(c, amt):
    await asyncio.sleep(0)
    c["customer:1"]["balance"] = round(c["customer:1"]["balance"] - amt, 2)


def sync_do_read(c):
    c["ticket:1"]["viewed"] = True
    return c["ticket:1"]


def sync_undo_read(c, result):
    c["ticket:1"].pop("viewed", None)


async def async_undo_read(c, result):
    await asyncio.sleep(0)
    c["ticket:1"].pop("viewed", None)


async def async_do_send(c):
    await asyncio.sleep(0)
    c["sent"] = True
    return True


def async_refund_spec():
    return ActionSpec(
        "refund", Reversibility.COMPENSABLE, async_do_refund, async_undo_refund
    )


def sync_read_spec():
    return ActionSpec("read", Reversibility.REVERSIBLE, sync_do_read, sync_undo_read)


def async_send_spec():
    return ActionSpec("send", Reversibility.IRREVERSIBLE, async_do_send)


class ExecutorAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        self.reg.register(async_refund_spec())
        self.reg.register(sync_read_spec())
        self.reg.register(async_send_spec())
        self.ex = Executor(self.reg, self.ledger)
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}
        self.chain = root_chain()

    async def test_async_execute_and_rollback_async(self):
        result = await self.ex.execute_async(
            run_id="a1",
            chain=self.chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.assertEqual(result, 25.0)
        self.assertFalse(asyncio.iscoroutine(result))
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ledger.receipts[-1].result, "executed")

        compensated = await self.ex.rollback_async("a1", ctx=self.ctx, keys=KEYS)
        self.assertEqual(compensated, ["refund"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(self.ledger.receipts[-1].result, "compensated")
        self.assertTrue(self.ledger.verify())

    async def test_async_execute_returns_awaited_result(self):
        calls = []

        async def do_tracked(c):
            await asyncio.sleep(0)
            calls.append("ran")
            c["customer:1"]["balance"] = 25.0
            return 25.0

        async def undo_tracked(c, result):
            calls.append("undone")

        self.reg.register(
            ActionSpec("tracked", Reversibility.COMPENSABLE, do_tracked, undo_tracked)
        )
        result = await self.ex.execute_async(
            run_id="a2",
            chain=root_chain(actions=("tracked",)),
            keys=KEYS,
            action="tracked",
            resource="customer:1",
            ctx=self.ctx,
        )
        # The coroutine actually ran (not merely created) before returning.
        self.assertEqual(calls, ["ran"])
        self.assertEqual(result, 25.0)
        await self.ex.rollback_async("a2", ctx=self.ctx, keys=KEYS)
        self.assertEqual(calls, ["ran", "undone"])

    async def test_mixed_sync_and_async_steps_one_run(self):
        order = []

        async def do_async(c):
            await asyncio.sleep(0)
            order.append("async-exec")
            c["customer:1"]["balance"] = 25.0
            return 25.0

        async def undo_async(c, result):
            await asyncio.sleep(0)
            order.append("async-comp")
            c["customer:1"]["balance"] = 0.0

        def do_sync(c):
            order.append("sync-exec")
            c["ticket:1"]["viewed"] = True
            return c["ticket:1"]

        def undo_sync(c, result):
            order.append("sync-comp")
            c["ticket:1"].pop("viewed", None)

        self.reg.register(
            ActionSpec("a_step", Reversibility.COMPENSABLE, do_async, undo_async)
        )
        self.reg.register(
            ActionSpec("s_step", Reversibility.REVERSIBLE, do_sync, undo_sync)
        )
        chain = root_chain(actions=("a_step", "s_step"))
        await self.ex.execute_async(
            run_id="a3",
            chain=chain,
            keys=KEYS,
            action="a_step",
            resource="customer:1",
            ctx=self.ctx,
        )
        await self.ex.execute_async(
            run_id="a3",
            chain=chain,
            keys=KEYS,
            action="s_step",
            resource="ticket:1",
            ctx=self.ctx,
        )
        compensated = await self.ex.rollback_async("a3", ctx=self.ctx, keys=KEYS)
        self.assertEqual(compensated, ["s_step", "a_step"])
        self.assertEqual(order, ["async-exec", "sync-exec", "sync-comp", "async-comp"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertNotIn("viewed", self.ctx["ticket:1"])
        self.assertTrue(self.ledger.verify())

    async def test_mixed_kinds_within_specs(self):
        # Async execute + sync compensate, and sync execute + async compensate.
        self.reg.register(
            ActionSpec(
                "async_exec_sync_comp",
                Reversibility.COMPENSABLE,
                async_do_refund,
                lambda c, amt: c["customer:1"].__setitem__(
                    "balance", round(c["customer:1"]["balance"] - amt, 2)
                ),
            )
        )
        self.reg.register(
            ActionSpec(
                "sync_exec_async_comp",
                Reversibility.REVERSIBLE,
                sync_do_read,
                async_undo_read,
            )
        )
        chain = root_chain(actions=("async_exec_sync_comp", "sync_exec_async_comp"))
        await self.ex.execute_async(
            run_id="a4",
            chain=chain,
            keys=KEYS,
            action="async_exec_sync_comp",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        await self.ex.execute_async(
            run_id="a4",
            chain=chain,
            keys=KEYS,
            action="sync_exec_async_comp",
            resource="ticket:1",
            ctx=self.ctx,
        )
        self.assertEqual(
            await self.ex.rollback_async("a4", ctx=self.ctx, keys=KEYS),
            ["sync_exec_async_comp", "async_exec_sync_comp"],
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertNotIn("viewed", self.ctx["ticket:1"])

    async def test_irreversible_hold_async(self):
        with self.assertRaises(IrreversibleHold):
            await self.ex.execute_async(
                run_id="a5",
                chain=self.chain,
                keys=KEYS,
                action="send",
                resource="ticket:1",
                ctx=self.ctx,
            )
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")
        self.assertEqual(self.ex._runs, {})

        await self.ex.execute_async(
            run_id="a5",
            chain=self.chain,
            keys=KEYS,
            action="send",
            resource="ticket:1",
            ctx=self.ctx,
            confirm=True,
        )
        self.assertTrue(self.ctx["sent"])
        self.assertEqual(self.ledger.receipts[-1].result, "executed")
        self.assertTrue(self.ledger.verify())

    async def test_failed_async_step_unwinds_prior_steps(self):
        async def boom(c):
            await asyncio.sleep(0)
            raise RuntimeError("provider down")

        self.reg.register(
            ActionSpec("explode", Reversibility.COMPENSABLE, boom, lambda c, r: None)
        )
        chain = root_chain(actions=("refund", "explode"))
        await self.ex.execute_async(
            run_id="a6",
            chain=chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        with self.assertRaises(RuntimeError):
            await self.ex.execute_async(
                run_id="a6",
                chain=chain,
                keys=KEYS,
                action="explode",
                resource="customer:1",
                ctx=self.ctx,
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(
            [r.result for r in self.ledger.for_run("a6")],
            ["executed", "failed", "compensated"],
        )
        self.assertTrue(self.ledger.verify())

    async def test_sync_failing_step_unwinds_async_prior_step(self):
        def boom(c):
            raise RuntimeError("sync provider down")

        self.reg.register(
            ActionSpec("explode", Reversibility.COMPENSABLE, boom, lambda c, r: None)
        )
        chain = root_chain(actions=("refund", "explode"))
        await self.ex.execute_async(
            run_id="a7",
            chain=chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        with self.assertRaises(RuntimeError):
            await self.ex.execute_async(
                run_id="a7",
                chain=chain,
                keys=KEYS,
                action="explode",
                resource="customer:1",
                ctx=self.ctx,
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    async def test_async_compensation_failure_raises_and_continues(self):
        async def bad_comp(c, amt):
            await asyncio.sleep(0)
            raise ValueError("refund reversal failed")

        self.reg.register(
            ActionSpec(
                "bad_refund", Reversibility.COMPENSABLE, async_do_refund, bad_comp
            )
        )
        chain = root_chain(actions=("bad_refund", "read"))
        await self.ex.execute_async(
            run_id="a8",
            chain=chain,
            keys=KEYS,
            action="bad_refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        await self.ex.execute_async(
            run_id="a8",
            chain=chain,
            keys=KEYS,
            action="read",
            resource="ticket:1",
            ctx=self.ctx,
        )
        with self.assertRaises(CompensationError):
            await self.ex.rollback_async("a8", ctx=self.ctx, keys=KEYS)
        # Reverse order: read compensated first, then bad_refund fails;
        # the failure is recorded and CompensationError raised at the end.
        self.assertNotIn("viewed", self.ctx["ticket:1"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(
            [r.result for r in self.ledger.for_run("a8")],
            ["executed", "executed", "compensated", "compensation-failed"],
        )

    async def test_external_change_skips_compensation_async(self):
        await self.ex.execute_async(
            run_id="a9",
            chain=self.chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.ctx["customer:1"]["balance"] = 999.0  # someone else wrote it
        self.assertEqual(
            await self.ex.rollback_async("a9", ctx=self.ctx, keys=KEYS), []
        )
        self.assertEqual(self.ledger.receipts[-1].result, "compensation-skipped")
        self.assertEqual(self.ctx["customer:1"]["balance"], 999.0)

    async def test_gate_denial_before_execution_async(self):
        calls = []

        async def do_tracked(c):
            calls.append("ran")
            return True

        self.reg.register(
            ActionSpec(
                "tracked", Reversibility.COMPENSABLE, do_tracked, lambda c, r: None
            )
        )
        with self.assertRaises(IntentMismatch):
            await self.ex.execute_async(
                run_id="a10",
                chain=self.chain,
                keys=KEYS,
                action="tracked",
                resource="customer:1",
                ctx=self.ctx,
            )
        with self.assertRaises(IntentMismatch):
            await self.ex.execute_async(
                run_id="a10",
                chain=root_chain(actions=("tracked",)),
                keys=KEYS,
                action="tracked",
                resource="customer:1",
                ctx=self.ctx,
                amount=101.0,
            )
        self.assertEqual(calls, [])
        self.assertEqual(self.ex._runs, {})

    async def test_partial_async_spec_awaited(self):
        async def do_partial(c, delta):
            await asyncio.sleep(0)
            c["customer:1"]["balance"] = round(c["customer:1"]["balance"] + delta, 2)
            return delta

        self.reg.register(
            ActionSpec(
                "partial_refund",
                Reversibility.COMPENSABLE,
                functools.partial(do_partial, delta=25.0),
                async_undo_refund,
            )
        )
        result = await self.ex.execute_async(
            run_id="a11",
            chain=root_chain(actions=("partial_refund",)),
            keys=KEYS,
            action="partial_refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.assertEqual(result, 25.0)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(
            await self.ex.rollback_async("a11", ctx=self.ctx, keys=KEYS),
            ["partial_refund"],
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)


class ExecutorAsyncJournalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.journal_path = os.path.join(self._tmp.name, "journal.db")
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}

    def _registry(self):
        reg = Registry()
        reg.register(async_refund_spec())
        reg.register(sync_read_spec())
        return reg

    def _open_journal(self):
        journal = SqliteRunJournal(self.journal_path)
        self.addCleanup(journal.close)
        return journal

    async def test_journal_backed_async_run(self):
        journal = self._open_journal()
        ex = Executor(self._registry(), Ledger(), run_journal=journal)
        await ex.execute_async(
            run_id="j1",
            chain=self.chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        await ex.execute_async(
            run_id="j1",
            chain=self.chain,
            keys=KEYS,
            action="read",
            resource="ticket:1",
            ctx=self.ctx,
        )
        self.assertEqual(ex._runs, {})
        self.assertEqual([s.action for s in journal.steps("j1")], ["refund", "read"])
        self.assertEqual(
            await ex.rollback_async("j1", ctx=self.ctx, keys=KEYS), ["read", "refund"]
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertNotIn("viewed", self.ctx["ticket:1"])
        self.assertEqual(journal.steps("j1"), [])

    async def test_journal_async_rollback_after_restart(self):
        journal = self._open_journal()
        ex = Executor(self._registry(), Ledger(), run_journal=journal)
        await ex.execute_async(
            run_id="j-restart",
            chain=self.chain,
            keys=KEYS,
            action="refund",
            resource="customer:1",
            ctx=self.ctx,
            amount=25.0,
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        journal.close()

        # Restart: fresh registry (async specs re-registered), fresh
        # ledger, reopened journal over the same file.
        reopened = self._open_journal()
        new_ex = Executor(self._registry(), Ledger(), run_journal=reopened)
        self.assertEqual(
            await new_ex.rollback_async("j-restart", ctx=self.ctx, keys=KEYS),
            ["refund"],
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(reopened.steps("j-restart"), [])
        self.assertTrue(new_ex.ledger.verify())


class GuardAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        self.reg.register(async_refund_spec())
        self.reg.register(sync_read_spec())
        self.reg.register(async_send_spec())
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}

    async def test_guard_call_async_and_rollback_async(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        result = await guard.call_async("refund", "customer:1", self.ctx, amount=25.0)
        self.assertEqual(result, 25.0)
        self.assertTrue(guard.last_run_id)
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ledger.receipts[-1].result, "executed")

        self.assertEqual(
            await guard.rollback_async(guard.last_run_id, self.ctx), ["refund"]
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    async def test_guard_call_async_denials_and_hold(self):
        guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        with self.assertRaises(IntentMismatch):
            await guard.call_async(
                "refund", "customer:1", self.ctx, amount=101.0, run_id="g-a1"
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

        with self.assertRaises(IrreversibleHold):
            await guard.call_async("send", "ticket:1", self.ctx, run_id="g-a2")
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")

        await guard.call_async(
            "send", "ticket:1", self.ctx, run_id="g-a3", confirm=True
        )
        self.assertTrue(self.ctx["sent"])


if __name__ == "__main__":
    unittest.main()
