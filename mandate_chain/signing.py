"""Pluggable signers for mandates.

The mandate model does not change: a mandate still carries an opaque
``signature: str`` over the canonical JSON bytes (see ``mandate._canonical``).
What changes is *who* produces and checks that string.

- :class:`HmacSigner` — HMAC-SHA256, byte-for-byte identical to the
  original ``_sign`` in ``mandate.py``. This is the stdlib-only default.
- :class:`Ed25519Signer` / :class:`Ed25519Verifier` — asymmetric Ed25519
  via the optional ``cryptography`` extra (``pip install
  mandate-chain[ed25519]``). ``cryptography`` is imported lazily, only
  inside :func:`_load_cryptography`, so importing this module (or
  ``mandate_chain``) never requires it.

``Signer``/``Verifier`` are structural protocols: any object with
``sign``/``verify`` (and a ``public_id``) can sign or verify mandates.
``verify_chain`` looks signers up by issuer name in a mapping — the
mapping key is authoritative; ``public_id`` is convenience metadata
(e.g. for building ``{signer.public_id: signer}`` dicts).
"""

from __future__ import annotations

import hashlib
import hmac
from typing import Any, Protocol, cast, runtime_checkable

from .mandate import MandateError


class CryptographyUnavailable(MandateError):
    """An Ed25519 signer was requested but the ``cryptography`` extra
    is not installed (``pip install mandate-chain[ed25519]``)."""


def _import_cryptography() -> Any:
    """The raw ``cryptography`` import (seam for tests to simulate a
    missing extra without uninstalling anything).

    Returns ``Any``: ``cryptography`` is an optional extra, lazily
    imported, and intentionally absent from the dev venv.
    """
    import cryptography
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    from cryptography.hazmat.primitives.serialization import (
        load_pem_private_key,
        load_pem_public_key,
    )

    return (
        cryptography,
        Ed25519PrivateKey,
        Ed25519PublicKey,
        (
            load_pem_private_key,
            load_pem_public_key,
        ),
    )


def _load_cryptography() -> Any:
    """Import and return the ``cryptography`` package, or raise
    :class:`CryptographyUnavailable`."""
    try:
        return _import_cryptography()
    except ImportError as exc:
        raise CryptographyUnavailable(
            "Ed25519 signing requires the 'cryptography' package: "
            "pip install 'mandate-chain[ed25519]'"
        ) from exc


@runtime_checkable
class Verifier(Protocol):
    """Checks a signature over canonical mandate bytes."""

    public_id: str

    def verify(self, canonical: bytes, signature: str) -> bool: ...


@runtime_checkable
class Signer(Verifier, Protocol):
    """Produces and checks signatures over canonical mandate bytes."""

    def sign(self, canonical: bytes) -> str: ...


class HmacSigner:
    """HMAC-SHA256 signer. ``sign`` is identical to the legacy ``_sign``:
    ``hmac.new(key, canonical, hashlib.sha256).hexdigest()``.
    """

    def __init__(self, key: bytes | bytearray, *, public_id: str | None = None) -> None:
        if not isinstance(key, (bytes, bytearray)):
            raise TypeError("HmacSigner key must be bytes")
        self._key = bytes(key)
        self.public_id: str = public_id or ""

    def sign(self, canonical: bytes) -> str:
        return hmac.new(self._key, canonical, hashlib.sha256).hexdigest()

    def verify(self, canonical: bytes, signature: str) -> bool:
        if not isinstance(signature, str):
            return False
        return hmac.compare_digest(self.sign(canonical), signature)


def _pem_bytes(pem: bytes | str) -> bytes:
    if isinstance(pem, str):
        return pem.encode()
    return bytes(pem)


def _public_id(public_key: Any, *, explicit: str | None) -> str:
    if explicit:
        return explicit
    # Deterministic fingerprint of the raw Ed25519 public key.
    raw = public_key.public_bytes_raw()
    return "ed25519:" + raw.hex()


class Ed25519Signer:
    """Signs with an Ed25519 private key (PEM). Verifies with the
    public key derived from it, so a signer can also sit in a
    ``verifiers``/``keys`` mapping directly."""

    def __init__(
        self, private_pem: bytes | str, *, public_id: str | None = None
    ) -> None:
        _, Ed25519PrivateKey, _, (load_pem_private_key, _) = _load_cryptography()
        try:
            key = load_pem_private_key(_pem_bytes(private_pem), password=None)
        except (ValueError, TypeError) as exc:
            raise MandateError(f"invalid Ed25519 private key PEM: {exc}") from exc
        if not isinstance(key, Ed25519PrivateKey):
            raise MandateError("private key is not an Ed25519 key")
        self._key: Any = key
        self.public_id = _public_id(key.public_key(), explicit=public_id)

    def sign(self, canonical: bytes) -> str:
        return self._key.sign(canonical).hex()

    def verify(self, canonical: bytes, signature: str) -> bool:
        return Ed25519Verifier._verify_with(
            self._key.public_key(), canonical, signature
        )


class Ed25519Verifier:
    """Verifies Ed25519 signatures with a public key (PEM)."""

    def __init__(
        self, public_pem: bytes | str, *, public_id: str | None = None
    ) -> None:
        _, _, Ed25519PublicKey, (_, load_pem_public_key) = _load_cryptography()
        try:
            key = load_pem_public_key(_pem_bytes(public_pem))
        except (ValueError, TypeError) as exc:
            raise MandateError(f"invalid Ed25519 public key PEM: {exc}") from exc
        if not isinstance(key, Ed25519PublicKey):
            raise MandateError("public key is not an Ed25519 key")
        self._key: Any = key
        self.public_id = _public_id(key, explicit=public_id)

    @staticmethod
    def _verify_with(public_key: Any, canonical: bytes, signature: str) -> bool:
        if not isinstance(signature, str):
            return False
        try:
            raw = bytes.fromhex(signature)
        except ValueError:
            return False
        if len(raw) != 64:
            return False
        try:
            public_key.verify(raw, canonical)
        except Exception:  # InvalidSignature (and any malformed-input error)
            return False
        return True

    def verify(self, canonical: bytes, signature: str) -> bool:
        return self._verify_with(self._key, canonical, signature)


def _normalize_verifier(value: object) -> Verifier:
    """Normalize one ``keys``/``verifiers`` mapping value to a Verifier.

    ``bytes``/``bytearray`` become an :class:`HmacSigner`; an object
    with a ``verify`` method is used as-is. Anything else is an error.
    """
    if isinstance(value, (bytes, bytearray)):
        return HmacSigner(bytes(value))
    if hasattr(value, "verify"):
        return cast(Verifier, value)
    raise MandateError(
        f"keys/verifiers values must be bytes or a Signer/Verifier, "
        f"got {type(value).__name__}"
    )


def _resolve_signer(*, key: bytes | bytearray | None, signer: Signer | None) -> Signer:
    """Resolve the exactly-one-of ``key``/``signer`` pair for issue/delegate."""
    if (key is None) == (signer is None):
        raise MandateError("exactly one of 'key' or 'signer' is required")
    if signer is not None:
        if not hasattr(signer, "sign"):
            raise MandateError("signer must provide sign(canonical) -> str")
        return cast(Signer, signer)
    if key is not None:
        return HmacSigner(key)
    raise MandateError("exactly one of 'key' or 'signer' is required")


__all__ = [
    "CryptographyUnavailable",
    "Ed25519Signer",
    "Ed25519Verifier",
    "HmacSigner",
    "Signer",
    "Verifier",
]
