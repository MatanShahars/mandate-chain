"""Signed, attenuating delegation chains (mandates).

Model
-----
A *root* mandate is issued by a human principal to an agent. That agent may
delegate to a sub-agent, but only by issuing a *narrower* mandate: fewer
actions, fewer resources, fewer scopes, no larger amount, no later expiry,
and one more level of depth. Authority therefore narrows monotonically
along the chain. A verifier can check the whole chain offline, given the
issuers' keys, without trusting the transport that carried it.

Signatures in v0.1 are HMAC-SHA256 (symmetric demo keys). The signing
surface is a single function (`_sign`); swap it for an asymmetric scheme
(Ed25519 / Biscuit caveats) without changing the mandate model.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
from dataclasses import asdict, dataclass, field
from typing import FrozenSet, Iterable, Optional


class MandateError(Exception):
    """Base class for all mandate failures."""


class BrokenChain(MandateError):
    """Parent links, issuers, or depths do not line up."""


class BadSignature(MandateError):
    """A mandate's signature does not verify."""


class ExpiredMandate(MandateError):
    """A mandate in the chain is past its expiry."""


class RevokedMandate(MandateError):
    """A mandate id in the chain has been revoked."""


class WidenedAuthority(MandateError):
    """A child mandate grants more than its parent."""


class DepthExceeded(MandateError):
    """Delegation went deeper than the root allowed."""


class RedelegationForbidden(MandateError):
    """The parent mandate forbids further delegation."""


class IntentMismatch(MandateError):
    """The requested action is outside the leaf mandate's intent."""


def _canonical(m: "Mandate") -> bytes:
    d = asdict(m)
    d.pop("signature", None)
    for k in ("actions", "resources", "scopes"):
        d[k] = sorted(d.get(k) or [])
    return json.dumps(d, sort_keys=True, separators=(",", ":"), default=str).encode()


def _sign(m: "Mandate", key: bytes) -> str:
    return hmac.new(key, _canonical(m), hashlib.sha256).hexdigest()


def _as_frozen(values: Optional[Iterable[str]]) -> FrozenSet[str]:
    return frozenset(values or ())


@dataclass(frozen=True)
class Mandate:
    id: str
    issuer: str
    subject: str
    intent: str
    actions: FrozenSet[str]
    resources: FrozenSet[str]
    scopes: FrozenSet[str] = frozenset()
    max_amount: Optional[float] = None
    expires_at: float = 0.0
    depth: int = 0
    max_depth: int = 1
    allow_redelegation: bool = False
    parent_id: Optional[str] = None
    signature: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("actions", "resources", "scopes"):
            d[k] = sorted(d[k])
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Mandate":
        d = dict(d)
        for k in ("actions", "resources", "scopes"):
            d[k] = frozenset(d.get(k) or [])
        return cls(**d)


def issue(*, key: bytes, issuer: str, subject: str, intent: str,
          actions: Iterable[str], resources: Iterable[str],
          scopes: Iterable[str] = (), max_amount: Optional[float] = None,
          expires_at: Optional[float] = None, ttl: float = 3600.0,
          max_depth: int = 1, allow_redelegation: bool = False) -> Mandate:
    """Issue a root (depth 0) mandate."""
    if not intent or not intent.strip():
        raise MandateError("intent must be non-empty")
    if not actions or not resources:
        raise MandateError("actions and resources must be non-empty")
    if max_depth < 1:
        raise MandateError("max_depth must be >= 1")
    m = Mandate(
        id=secrets.token_hex(8), issuer=issuer, subject=subject,
        intent=intent, actions=_as_frozen(actions),
        resources=_as_frozen(resources), scopes=_as_frozen(scopes),
        max_amount=max_amount,
        expires_at=expires_at if expires_at is not None else time.time() + ttl,
        depth=0, max_depth=max_depth,
        allow_redelegation=allow_redelegation, parent_id=None,
    )
    return _finalize(m, key)


def _finalize(m: Mandate, key: bytes) -> Mandate:
    return Mandate(**{**asdict(m), "signature": _sign(m, key)})


def _check_narrowing(parent: Mandate, *, actions, resources, scopes,
                     max_amount, expires_at) -> None:
    if not set(actions) <= set(parent.actions):
        raise WidenedAuthority("actions exceed parent")
    if not set(resources) <= set(parent.resources):
        raise WidenedAuthority("resources exceed parent")
    if not set(scopes) <= set(parent.scopes):
        raise WidenedAuthority("scopes exceed parent")
    if parent.max_amount is not None and (
            max_amount is None or max_amount > parent.max_amount):
        raise WidenedAuthority("max_amount exceeds parent")
    if expires_at > parent.expires_at:
        raise WidenedAuthority("expiry extends beyond parent")


def delegate(parent: Mandate, *, key: bytes, subject: str, intent: str,
             actions: Iterable[str], resources: Iterable[str],
             scopes: Iterable[str] = (), max_amount: Optional[float] = None,
             expires_at: Optional[float] = None, ttl: float = 3600.0,
             allow_redelegation: Optional[bool] = None) -> Mandate:
    """Delegate `parent`'s authority to `subject`, narrowed only."""
    if not intent or not intent.strip():
        raise MandateError("intent must be non-empty")
    if not actions or not resources:
        raise MandateError("actions and resources must be non-empty")
    if parent.depth >= parent.max_depth:
        raise DepthExceeded(
            f"depth {parent.depth} already at max_depth {parent.max_depth}")
    if parent.depth >= 1 and not parent.allow_redelegation:
        raise RedelegationForbidden("parent forbids redelegation")
    exp = expires_at if expires_at is not None else min(
        time.time() + ttl, parent.expires_at)
    _check_narrowing(parent, actions=actions, resources=resources,
                     scopes=scopes, max_amount=max_amount, expires_at=exp)
    child = Mandate(
        id=secrets.token_hex(8), issuer=parent.subject, subject=subject,
        intent=intent, actions=_as_frozen(actions),
        resources=_as_frozen(resources), scopes=_as_frozen(scopes),
        max_amount=max_amount, expires_at=exp,
        depth=parent.depth + 1, max_depth=parent.max_depth,
        allow_redelegation=bool(allow_redelegation) if allow_redelegation is not None
        else parent.allow_redelegation,
        parent_id=parent.id,
    )
    return _finalize(child, key)


def verify_chain(chain: Iterable[Mandate], *, keys: dict[str, bytes],
                 now: Optional[float] = None,
                 revoked: Iterable[str] = ()) -> Mandate:
    """Verify a full chain offline. Returns the leaf mandate.

    `keys` maps issuer name -> signing key. Raises a specific
    `MandateError` subclass on the first problem found.
    """
    chain = list(chain)
    if not chain:
        raise BrokenChain("empty chain")
    now = time.time() if now is None else now
    revoked_set = set(revoked)
    prev: Optional[Mandate] = None
    for m in chain:
        if m.id in revoked_set:
            raise RevokedMandate(f"mandate {m.id} revoked")
        if m.expires_at <= now:
            raise ExpiredMandate(f"mandate {m.id} expired")
        if m.depth > m.max_depth:
            raise DepthExceeded(f"mandate {m.id} depth {m.depth} > max_depth")
        key = keys.get(m.issuer)
        if key is None:
            raise BadSignature(f"no key for issuer {m.issuer!r}")
        if not hmac.compare_digest(m.signature, _sign(m, key)):
            raise BadSignature(f"bad signature on mandate {m.id}")
        if prev is None:
            if m.depth != 0 or m.parent_id is not None:
                raise BrokenChain("root must have depth 0 and no parent")
        else:
            if m.parent_id != prev.id:
                raise BrokenChain("parent_id does not match previous mandate")
            if m.issuer != prev.subject:
                raise BrokenChain("issuer is not previous subject")
            if m.depth != prev.depth + 1:
                raise BrokenChain("depth does not increment by one")
            if m.max_depth != prev.max_depth:
                raise BrokenChain("max_depth changed mid-chain")
            _check_narrowing(prev, actions=m.actions, resources=m.resources,
                             scopes=m.scopes, max_amount=m.max_amount,
                             expires_at=m.expires_at)
        prev = m
    return chain[-1]
