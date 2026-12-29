import hashlib
import hmac
import importlib.util
import unittest
from unittest import mock

from mandate_chain import (
    BadSignature,
    CryptographyUnavailable,
    Ed25519Signer,
    Ed25519Verifier,
    HmacSigner,
    MandateError,
    delegate,
    issue,
    verify_chain,
)
from mandate_chain.mandate import _canonical, _sign

ALICE, ORCH = b"alice-key", b"orch-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}

CRYPTO_AVAILABLE = importlib.util.find_spec("cryptography") is not None


def _root(**kw):
    base = dict(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve ticket",
        actions=["read", "refund"],
        resources=["customer:1"],
        scopes=["support"],
        max_amount=100.0,
        ttl=3600,
        max_depth=2,
        allow_redelegation=True,
    )
    base.update(kw)
    return issue(**base)


def _child(parent, **kw):
    base = dict(
        key=ORCH,
        subject="support-agent",
        intent="refund customer 1",
        actions=["refund"],
        resources=["customer:1"],
        scopes=["support"],
        max_amount=50.0,
    )
    base.update(kw)
    return delegate(parent, **base)


class HmacSignerTests(unittest.TestCase):
    def test_round_trip_and_tampering(self):
        signer = HmacSigner(ALICE)
        sig = signer.sign(b"canonical bytes")
        self.assertTrue(signer.verify(b"canonical bytes", sig))
        self.assertFalse(signer.verify(b"other bytes", sig))
        self.assertFalse(HmacSigner(ORCH).verify(b"canonical bytes", sig))
        self.assertFalse(signer.verify(b"canonical bytes", "0" * len(sig)))

    def test_sign_matches_legacy_hmac(self):
        # Golden equivalence with the original _sign implementation.
        m = _root()
        self.assertEqual(HmacSigner(ALICE).sign(_canonical(m)), _sign(m, ALICE))
        self.assertEqual(
            HmacSigner(ALICE).sign(b"x"),
            hmac.new(ALICE, b"x", hashlib.sha256).hexdigest(),
        )

    def test_verify_rejects_non_string_signature(self):
        self.assertFalse(HmacSigner(ALICE).verify(b"x", b"deadbeef"))

    def test_non_bytes_key_rejected(self):
        with self.assertRaises(TypeError):
            HmacSigner("not-bytes")  # type: ignore[arg-type]

    def test_public_id_default_and_explicit(self):
        self.assertEqual(HmacSigner(ALICE).public_id, "")
        self.assertEqual(HmacSigner(ALICE, public_id="alice").public_id, "alice")


class SignerIntegrationTests(unittest.TestCase):
    def test_issue_and_delegate_with_signer(self):
        r = _root(key=None, signer=HmacSigner(ALICE))
        c = _child(r, key=None, signer=HmacSigner(ORCH))
        self.assertIs(verify_chain([r, c], keys=KEYS), c)

    def test_verify_chain_with_verifiers_mapping(self):
        r = _root()
        c = _child(r)
        leaf = verify_chain(
            [r, c],
            verifiers={"alice": HmacSigner(ALICE), "orchestrator": HmacSigner(ORCH)},
        )
        self.assertIs(leaf, c)

    def test_verify_chain_with_signer_objects_inside_keys(self):
        r = _root()
        c = _child(r)
        leaf = verify_chain(
            [r, c],
            keys={"alice": HmacSigner(ALICE), "orchestrator": HmacSigner(ORCH)},
        )
        self.assertIs(leaf, c)

    def test_verify_chain_mixed_bytes_and_signer_objects(self):
        r = _root()
        c = _child(r)
        leaf = verify_chain(
            [r, c],
            keys={"alice": ALICE, "orchestrator": HmacSigner(ORCH)},
        )
        self.assertIs(leaf, c)

    def test_tampered_signature_fails_with_signer_objects(self):
        r = _root()
        c = _child(r)
        bad = type(c)(**{**c.__dict__, "max_amount": 1.0})
        with self.assertRaises(BadSignature):
            verify_chain(
                [r, bad],
                verifiers={
                    "alice": HmacSigner(ALICE),
                    "orchestrator": HmacSigner(ORCH),
                },
            )
        flipped = type(c)(
            **{
                **c.__dict__,
                "signature": ("0" if c.signature[0] != "0" else "1") + c.signature[1:],
            }
        )
        with self.assertRaises(BadSignature):
            verify_chain(
                [r, flipped], keys={"alice": ALICE, "orchestrator": HmacSigner(ORCH)}
            )

    def test_missing_issuer_with_signer_objects(self):
        with self.assertRaises(BadSignature):
            verify_chain([_root()], verifiers={"orchestrator": HmacSigner(ORCH)})

    def test_issue_requires_exactly_one_of_key_or_signer(self):
        with self.assertRaises(MandateError):
            _root(key=ALICE, signer=HmacSigner(ALICE))
        with self.assertRaises(MandateError):
            _root(key=None)

    def test_delegate_requires_exactly_one_of_key_or_signer(self):
        r = _root()
        with self.assertRaises(MandateError):
            _child(r, key=ORCH, signer=HmacSigner(ORCH))
        with self.assertRaises(MandateError):
            _child(r, key=None)

    def test_verify_chain_requires_exactly_one_of_keys_or_verifiers(self):
        r = _root()
        with self.assertRaises(MandateError):
            verify_chain([r], keys=KEYS, verifiers={"alice": HmacSigner(ALICE)})
        with self.assertRaises(MandateError):
            verify_chain([r])

    def test_bad_mapping_value_rejected(self):
        with self.assertRaises(MandateError):
            verify_chain([_root()], keys={"alice": 12345})


@unittest.skipUnless(CRYPTO_AVAILABLE, "cryptography package not installed")
class Ed25519Tests(unittest.TestCase):
    def _keypair_pems(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
        )
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
            PublicFormat,
        )

        private = Ed25519PrivateKey.generate()
        priv_pem = private.private_bytes(
            Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
        )
        pub_pem = private.public_key().public_bytes(
            Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
        )
        return priv_pem, pub_pem

    def test_signer_verifier_round_trip(self):
        priv_pem, pub_pem = self._keypair_pems()
        signer, verifier = Ed25519Signer(priv_pem), Ed25519Verifier(pub_pem)
        sig = signer.sign(b"canonical bytes")
        self.assertTrue(verifier.verify(b"canonical bytes", sig))
        self.assertTrue(signer.verify(b"canonical bytes", sig))
        self.assertFalse(verifier.verify(b"other bytes", sig))

    def test_malformed_signatures_fail_not_raise(self):
        _, pub_pem = self._keypair_pems()
        verifier = Ed25519Verifier(pub_pem)
        self.assertFalse(verifier.verify(b"x", "not-hex!"))
        self.assertFalse(verifier.verify(b"x", "00" * 32))  # wrong length
        self.assertFalse(verifier.verify(b"x", "00" * 64))  # right length, bad sig
        self.assertFalse(verifier.verify(b"x", b"deadbeef"))

    def test_full_chain_with_ed25519(self):
        alice_priv, alice_pub = self._keypair_pems()
        orch_priv, orch_pub = self._keypair_pems()
        r = _root(key=None, signer=Ed25519Signer(alice_priv))
        c = _child(r, key=None, signer=Ed25519Signer(orch_priv))
        leaf = verify_chain(
            [r, c],
            verifiers={
                "alice": Ed25519Verifier(alice_pub),
                "orchestrator": Ed25519Verifier(orch_pub),
            },
        )
        self.assertIs(leaf, c)
        # Verifier objects inside keys= work too.
        self.assertIs(
            verify_chain(
                [r, c],
                keys={
                    "alice": Ed25519Verifier(alice_pub),
                    "orchestrator": Ed25519Verifier(orch_pub),
                },
            ),
            c,
        )

    def test_public_id_derived_from_public_key(self):
        priv_pem, pub_pem = self._keypair_pems()
        self.assertEqual(
            Ed25519Signer(priv_pem).public_id, Ed25519Verifier(pub_pem).public_id
        )
        self.assertEqual(Ed25519Signer(priv_pem, public_id="alice").public_id, "alice")

    def test_bad_pem_rejected(self):
        with self.assertRaises(MandateError):
            Ed25519Signer(
                b"-----BEGIN PRIVATE KEY-----\nbogus\n-----END PRIVATE KEY-----\n"
            )
        with self.assertRaises(MandateError):
            Ed25519Verifier(
                b"-----BEGIN PUBLIC KEY-----\nbogus\n-----END PUBLIC KEY-----\n"
            )

    def test_non_ed25519_key_rejected(self):
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives.serialization import (
            Encoding,
            NoEncryption,
            PrivateFormat,
            PublicFormat,
        )

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        priv_pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
        pub_pem = key.public_key().public_bytes(
            Encoding.PEM, PublicFormat.SubjectPublicKeyInfo
        )
        with self.assertRaises(MandateError):
            Ed25519Signer(priv_pem)
        with self.assertRaises(MandateError):
            Ed25519Verifier(pub_pem)


class UnavailableTests(unittest.TestCase):
    def test_construction_raises_when_cryptography_missing(self):
        with mock.patch(
            "mandate_chain.signing._import_cryptography",
            side_effect=ImportError("No module named 'cryptography'"),
        ):
            with self.assertRaises(CryptographyUnavailable):
                Ed25519Signer(
                    b"-----BEGIN PRIVATE KEY-----\n-----END PRIVATE KEY-----\n"
                )
            with self.assertRaises(CryptographyUnavailable):
                Ed25519Verifier(
                    b"-----BEGIN PUBLIC KEY-----\n-----END PUBLIC KEY-----\n"
                )


if __name__ == "__main__":
    unittest.main()
