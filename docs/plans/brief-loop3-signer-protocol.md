# BRIEF — Loop 3: pluggable signer protocol

Repo: /home/agent/mandate-chain. Prerequisite: Loops 1-2 merged by
orchestrator. Orchestrator: Hermes. Worker: opencode via Paseo, plan
FIRST, then build on the same session.

## Real need

v0.1 signs mandates with HMAC only (symmetric demo keys). Real
deployments need asymmetric signatures: an issuer signs, anyone with a
public key verifies. The mandate model must not change to allow this.

## Deliverable

1. `mandate_chain/signing.py`:
   - `Signer` protocol: `sign(canonical: bytes) -> str`, `verify(canonical: bytes, signature: str) -> bool`, `public_id` (identifier used as key lookup).
   - `HmacSigner(key: bytes)` — behavior IDENTICAL to current `_sign`
     in mandate.py (hmac.new(key, canonical, sha256).hexdigest()).
   - `NullSigner`? No. Keep: HMAC + a test-only `RecordingSigner`? No —
     only production code. Ed25519 via optional `cryptography` import:
     `Ed25519Signer(private_pem)` / `Ed25519Verifier(public_pem)` only
     when the package is installed; import lazily, raise a clear
     `MandateError` subclass at construction if unavailable. Default
     install stays stdlib-only; pyproject gains an optional extra
     `ed25519 = ["cryptography>=42"]`.
   - `verify_chain` / `issue` / `delegate` accept either legacy
     `key: bytes` OR a `signer=` / `verifiers=` mapping. Backwards
     compatible: existing calls with `key=` / `keys=` keep working
     exactly. Internally route through the signer protocol.
   - `keys` mapping in verify_chain: values may be `bytes` (HMAC) or
     `Signer`/`Verifier` objects — normalize in one helper.
2. Tests: HMAC path unchanged (all 50+ existing tests pass untouched);
   signer protocol round-trip for HMAC; verify_chain accepts signer
   objects; tampered signature fails with signer objects; Ed25519 tests
   marked skipUnless(cryptography importable) — if cryptography is not
   installed in this environment, the skip is expected and reported.
3. README: short "Signing" section (HMAC default; Ed25519 via extra).
   CHANGELOG Unreleased.

## Hard constraints

- Stdlib-only default; `cryptography` ONLY as optional extra, lazy import.
- Existing public calls (key=/keys=) must keep passing all existing tests.
- Branch `feat/signer-protocol` from main. Commit, no push, no merge.
  All gates green before final message. Plan first (plan mode, final
  message = plan only).
