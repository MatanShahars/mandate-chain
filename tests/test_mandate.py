import time
import unittest

from mandate_chain import (
    BadSignature,
    BrokenChain,
    DepthExceeded,
    ExpiredMandate,
    IntentMismatch,
    Mandate,
    MandateError,
    RedelegationForbidden,
    RevokedMandate,
    WidenedAuthority,
    delegate,
    issue,
    verify_chain,
)

ALICE, ORCH, SUP = b"alice-key", b"orch-key", b"sup-key"
KEYS = {
    "alice": ALICE,
    "orchestrator": ORCH,
    "support-agent": SUP,
    "reader": b"reader-key",
}


def root(**kw):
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
        max_depth=2,
        allow_redelegation=True,
    )
    base.update(kw)
    return issue(**base)


def child(parent, **kw):
    base = dict(
        key=ORCH,
        subject="support-agent",
        intent="refund customer 1",
        actions=["read", "refund"],
        resources=["customer:1"],
        scopes=["support"],
        max_amount=50.0,
    )
    base.update(kw)
    return delegate(parent, **base)


class MandateTests(unittest.TestCase):
    def test_valid_chain(self):
        r = root()
        leaf = verify_chain([r, child(r)], keys=KEYS)
        self.assertEqual(leaf.depth, 1)

    def test_to_dict_from_dict_round_trip(self):
        import json

        for mandate in (root(), child(root())):
            restored = Mandate.from_dict(json.loads(json.dumps(mandate.to_dict())))
            self.assertEqual(restored, mandate)
            self.assertEqual(restored.signature, mandate.signature)
            self.assertEqual(restored.parent_id, mandate.parent_id)
            self.assertEqual(restored.max_amount, mandate.max_amount)
            self.assertEqual(restored.expires_at, mandate.expires_at)
            self.assertEqual(restored.depth, mandate.depth)
            self.assertEqual(restored.actions, mandate.actions)
            self.assertEqual(restored.resources, mandate.resources)
            self.assertEqual(restored.scopes, mandate.scopes)
        # from_dict must not re-sign or recompute: a tampered signature
        # survives the round-trip verbatim.
        tampered = Mandate.from_dict({**root().to_dict(), "signature": "0" * 64})
        self.assertEqual(tampered.signature, "0" * 64)

    def test_widen_action(self):
        r = root()
        with self.assertRaises(WidenedAuthority):
            child(r, actions=["read", "refund", "send", "delete_db"])

    def test_widen_resource(self):
        r = root()
        with self.assertRaises(WidenedAuthority):
            child(r, resources=["customer:1", "customer:999"])

    def test_widen_amount(self):
        r = root()
        with self.assertRaises(WidenedAuthority):
            child(r, max_amount=101.0)

    def test_widen_amount_from_bounded(self):
        r = root(max_amount=10.0)
        with self.assertRaises(WidenedAuthority):
            child(r, max_amount=None)

    def test_widen_expiry(self):
        r = root(ttl=60)
        with self.assertRaises(WidenedAuthority):
            child(r, expires_at=time.time() + 3600)

    def test_tampered_signature(self):
        r = root()
        c = child(r)
        bad = type(c)(**{**c.__dict__, "max_amount": 1.0})
        with self.assertRaises(BadSignature):
            verify_chain([r, bad], keys=KEYS)

    def test_broken_parent_link(self):
        r1, r2 = root(), root()
        with self.assertRaises(BrokenChain):
            verify_chain([r1, child(r2)], keys=KEYS)

    def test_expired(self):
        r = root(ttl=1)
        with self.assertRaises(ExpiredMandate):
            verify_chain([r], keys=KEYS, now=time.time() + 10)

    def test_revoked(self):
        r = root()
        with self.assertRaises(RevokedMandate):
            verify_chain([r], keys=KEYS, revoked={r.id})

    def test_depth_exceeded(self):
        r = root(max_depth=1)
        c = child(r)
        with self.assertRaises(DepthExceeded):
            delegate(
                c,
                key=SUP,
                subject="reader",
                intent="read",
                actions=["read"],
                resources=["customer:1"],
                scopes=["support"],
            )

    def test_redelegation_forbidden(self):
        r = root(allow_redelegation=True)
        c = child(r, allow_redelegation=False)
        with self.assertRaises(RedelegationForbidden):
            delegate(
                c,
                key=SUP,
                subject="reader",
                intent="read",
                actions=["read"],
                resources=["customer:1"],
                scopes=["support"],
                max_amount=10.0,
            )

    def test_empty_intent_rejected(self):
        with self.assertRaises(MandateError):
            root(intent="  ")

    def test_unlimited_root_can_be_bounded(self):
        r = root(max_amount=None)
        leaf = verify_chain([r, child(r, max_amount=5.0)], keys=KEYS)
        self.assertEqual(leaf.max_amount, 5.0)

    def test_gate_rejects_unlisted_action(self):
        from mandate_chain import Gate

        r = root()
        with self.assertRaises(IntentMismatch):
            Gate.authorize([r, child(r)], keys=KEYS, action="send", resource="ticket:1")


if __name__ == "__main__":
    unittest.main()
