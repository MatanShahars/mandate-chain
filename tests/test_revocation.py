import os
import sqlite3
import tempfile
import unittest

from mandate_chain import (
    ActionSpec,
    Ledger,
    Registry,
    Reversibility,
    RevocationSet,
    RevokedMandate,
    SqliteRevocationStore,
    issue,
)
from mandate_chain.guard import Guard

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


def make_registry():
    reg = Registry()
    reg.register(make_refund_spec())
    return reg


def make_ctx():
    return {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}


class SqliteRevocationStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = os.path.join(self._tmp.name, "revocations.db")

    def _open(self):
        return SqliteRevocationStore(self.path)

    def test_empty_store(self):
        store = self._open()
        self.addCleanup(store.close)
        self.assertFalse(store.is_revoked("m1"))
        self.assertEqual(store.all(), set())

    def test_revoke_and_is_revoked(self):
        store = self._open()
        self.addCleanup(store.close)
        store.revoke("m1", reason="compromised")
        self.assertTrue(store.is_revoked("m1"))
        self.assertFalse(store.is_revoked("m2"))
        self.assertEqual(store.all(), {"m1"})

    def test_revoke_default_reason(self):
        store = self._open()
        store.revoke("m1")
        store.close()
        raw = sqlite3.connect(self.path)
        try:
            row = raw.execute(
                "SELECT reason, revoked_at FROM revocations WHERE mandate_id = ?",
                ("m1",),
            ).fetchone()
        finally:
            raw.close()
        self.assertEqual(row[0], "")
        self.assertIsInstance(row[1], float)

    def test_reopen_preserves_revoked(self):
        store = self._open()
        store.revoke("m1", reason="compromised")
        store.revoke("m2")
        store.close()

        reopened = self._open()
        self.addCleanup(reopened.close)
        self.assertTrue(reopened.is_revoked("m1"))
        self.assertTrue(reopened.is_revoked("m2"))
        self.assertEqual(reopened.all(), {"m1", "m2"})

    def test_double_revoke_idempotent_first_write_wins(self):
        store = self._open()
        store.revoke("m1", reason="first")
        store.revoke("m1", reason="second")
        self.assertEqual(store.all(), {"m1"})
        self.assertTrue(store.is_revoked("m1"))
        store.close()
        raw = sqlite3.connect(self.path)
        try:
            row = raw.execute(
                "SELECT reason FROM revocations WHERE mandate_id = ?", ("m1",)
            ).fetchone()
        finally:
            raw.close()
        self.assertEqual(row[0], "first")

    def test_context_manager(self):
        with self._open() as store:
            store.revoke("m1")
            self.assertTrue(store.is_revoked("m1"))
        with self.assertRaises(ValueError):
            store.is_revoked("m1")
        with self.assertRaises(ValueError):
            store.revoke("m2")

    def test_close_idempotent_and_use_after_close_raises(self):
        store = self._open()
        store.revoke("m1")
        store.close()
        store.close()  # idempotent
        with self.assertRaises(ValueError):
            store.revoke("m2")
        with self.assertRaises(ValueError):
            store.is_revoked("m1")
        with self.assertRaises(ValueError):
            store.all()
        with self.assertRaises(ValueError), store:
            pass

    def test_memory_store(self):
        store = SqliteRevocationStore(":memory:")
        self.addCleanup(store.close)
        store.revoke("m1")
        self.assertTrue(store.is_revoked("m1"))
        self.assertEqual(store.all(), {"m1"})

    def test_nested_path_created(self):
        nested = os.path.join(self._tmp.name, "a", "b", "revocations.db")
        store = SqliteRevocationStore(nested)
        self.addCleanup(store.close)
        store.revoke("m1")
        self.assertTrue(store.is_revoked("m1"))

    def test_second_instance_sees_rows(self):
        first = self._open()
        self.addCleanup(first.close)
        first.revoke("m1")
        second = self._open()
        self.addCleanup(second.close)
        self.assertTrue(second.is_revoked("m1"))
        self.assertEqual(second.all(), {"m1"})


class RevocationSetTests(unittest.TestCase):
    def test_empty_and_revoke(self):
        store = RevocationSet()
        self.assertFalse(store.is_revoked("m1"))
        self.assertEqual(store.all(), set())
        store.revoke("m1", reason="compromised")
        self.assertTrue(store.is_revoked("m1"))
        self.assertFalse(store.is_revoked("m2"))
        self.assertEqual(store.all(), {"m1"})

    def test_double_revoke_idempotent(self):
        store = RevocationSet()
        store.revoke("m1")
        store.revoke("m1")
        self.assertEqual(store.all(), {"m1"})

    def test_close_and_context_manager(self):
        with RevocationSet() as store:
            store.revoke("m1")
            self.assertTrue(store.is_revoked("m1"))
        with self.assertRaises(ValueError):
            store.is_revoked("m1")
        with self.assertRaises(ValueError):
            store.all()
        store.close()  # idempotent
        with self.assertRaises(ValueError):
            store.revoke("m2")


class GuardRevocationStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store_path = os.path.join(self._tmp.name, "revocations.db")
        self.chain = root_chain()
        self.ctx = make_ctx()

    def _open_store(self):
        store = SqliteRevocationStore(self.store_path)
        self.addCleanup(store.close)
        return store

    def _guard(self, store):
        return Guard(
            make_registry(), Ledger(), KEYS, chain=self.chain, revocation_store=store
        )

    def test_store_revoked_denied_without_per_call_revoked(self):
        store = self._open_store()
        guard = self._guard(store)
        # Revoked *after* Guard construction: consulted fresh per call.
        store.revoke(self.chain[0].id, reason="compromised")
        with self.assertRaises(RevokedMandate):
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1")
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    def test_unrevoked_still_allowed(self):
        store = self._open_store()
        store.revoke("some-other-mandate")
        guard = self._guard(store)
        self.assertEqual(
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1"), 25.0
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)

    def test_per_call_empty_does_not_unrevoke_store(self):
        store = self._open_store()
        store.revoke(self.chain[0].id)
        guard = self._guard(store)
        with self.assertRaises(RevokedMandate):
            guard.call(
                "refund", "customer:1", self.ctx, amount=25.0, run_id="r1", revoked=()
            )
        with self.assertRaises(RevokedMandate):
            guard.call(
                "refund", "customer:1", self.ctx, amount=25.0, run_id="r2", revoked=None
            )

    def test_store_and_per_call_union(self):
        store = self._open_store()
        store.revoke("unrelated-id")
        guard = self._guard(store)
        # Per-call revocation alone still denies.
        with self.assertRaises(RevokedMandate):
            guard.call(
                "refund",
                "customer:1",
                self.ctx,
                amount=25.0,
                run_id="r1",
                revoked={self.chain[0].id},
            )
        # Unrelated ids on both sides: allowed.
        self.assertEqual(
            guard.call(
                "refund",
                "customer:1",
                self.ctx,
                amount=25.0,
                run_id="r2",
                revoked={"also-unrelated"},
            ),
            25.0,
        )

    def test_mid_run_revocation_takes_effect(self):
        store = self._open_store()
        guard = self._guard(store)
        self.assertEqual(
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1"), 25.0
        )
        store.revoke(self.chain[0].id)
        with self.assertRaises(RevokedMandate):
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r2")
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)

    def test_default_no_store_per_call_revoked_still_works(self):
        guard = Guard(make_registry(), Ledger(), KEYS, chain=self.chain)
        self.assertIsNone(guard.revocation_store)
        with self.assertRaises(RevokedMandate):
            guard.call(
                "refund",
                "customer:1",
                self.ctx,
                amount=25.0,
                run_id="r1",
                revoked={self.chain[0].id},
            )
        self.assertEqual(
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r2"), 25.0
        )

    def test_guard_does_not_close_store(self):
        store = self._open_store()
        guard = self._guard(store)
        guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1")
        store.revoke("m-later")  # store still open after Guard use
        self.assertTrue(store.is_revoked("m-later"))

    def test_closed_store_fails_closed(self):
        store = self._open_store()
        guard = self._guard(store)
        store.close()
        with self.assertRaises(ValueError):
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1")
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    def test_revocation_set_as_store(self):
        guard = Guard(
            make_registry(),
            Ledger(),
            KEYS,
            chain=self.chain,
            revocation_store=RevocationSet(),
        )
        self.assertEqual(
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r1"), 25.0
        )
        guard.revocation_store.revoke(self.chain[0].id)
        with self.assertRaises(RevokedMandate):
            guard.call("refund", "customer:1", self.ctx, amount=25.0, run_id="r2")


class GuardRevocationStoreAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_call_async_store_revoked_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteRevocationStore(os.path.join(tmp, "revocations.db"))
            chain = root_chain()
            ctx = make_ctx()
            guard = Guard(
                make_registry(), Ledger(), KEYS, chain=chain, revocation_store=store
            )
            store.revoke(chain[0].id)
            with self.assertRaises(RevokedMandate):
                await guard.call_async(
                    "refund", "customer:1", ctx, amount=25.0, run_id="a1"
                )
            self.assertEqual(ctx["customer:1"]["balance"], 0.0)
            store.close()

    async def test_call_async_unrevoked_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SqliteRevocationStore(os.path.join(tmp, "revocations.db"))
            chain = root_chain()
            ctx = make_ctx()
            guard = Guard(
                make_registry(), Ledger(), KEYS, chain=chain, revocation_store=store
            )
            self.assertEqual(
                await guard.call_async(
                    "refund", "customer:1", ctx, amount=25.0, run_id="a1"
                ),
                25.0,
            )
            self.assertEqual(ctx["customer:1"]["balance"], 25.0)
            store.close()

    async def test_call_async_mid_run_revocation(self):
        store = RevocationSet()
        chain = root_chain()
        ctx = make_ctx()
        guard = Guard(
            make_registry(), Ledger(), KEYS, chain=chain, revocation_store=store
        )
        await guard.call_async("refund", "customer:1", ctx, amount=25.0, run_id="a1")
        store.revoke(chain[0].id)
        with self.assertRaises(RevokedMandate):
            await guard.call_async(
                "refund", "customer:1", ctx, amount=25.0, run_id="a2"
            )


if __name__ == "__main__":
    unittest.main()
