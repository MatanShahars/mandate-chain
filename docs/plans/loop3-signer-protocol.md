# Loop 3 — Pluggable signer protocol

Approved plan (plan mode, then built on the same session). Source brief:
`docs/plans/brief-loop3-signer-protocol.md`. Branch: `feat/signer-protocol`
from `main`. Commit, no push, no merge.

## Decisions (all approved)

- `public_id` optional + derived: Ed25519 fingerprint of the raw public
  key; HMAC metadata only. The *mapping key* (issuer) is authoritative
  in `verify_chain`.
- `issue`/`delegate` take `signer=` as a single `Signer` object;
  `verify_chain` takes `verifiers=` as an issuer -> verifier mapping.
- `keys=` and `verifiers=` are mutually exclusive; `key=` and `signer=`
  are mutually exclusive. Both or neither -> `MandateError`.
- Missing `cryptography` extra raises `CryptographyUnavailable`
  (a `MandateError` subclass) at construction.
- Password-less PEM only.
- `Ed25519Signer` implements `verify()` via the derived public key.
- No `Executor`/`Gate`/`Guard` signature changes — verifier objects
  inside `keys=` cover it.
- Ed25519 signatures hex-encoded (same `signature: str` format as HMAC).
- Lazy import of `cryptography` via a `_load_cryptography()` helper in
  `mandate_chain/signing.py`; importing `mandate_chain` never imports
  `cryptography`. Default install stays stdlib-only.

## Files

- Create `mandate_chain/signing.py`: `Signer`/`Verifier` protocols,
  `HmacSigner`, `Ed25519Signer`, `Ed25519Verifier`,
  `CryptographyUnavailable`, one `_normalize_verifier` helper.
- Edit `mandate_chain/mandate.py`: route `issue`/`delegate`/`verify_chain`
  through the protocol; keep `_canonical` and `_sign` (thin wrapper over
  `HmacSigner`) behaviour-identical.
- Edit `mandate_chain/__init__.py`: export new names.
- Edit `pyproject.toml`: `[project.optional-dependencies]
  ed25519 = ["cryptography>=42"]`.
- Create `tests/test_signing.py` (existing tests untouched).
- Edit `README.md` (Signing section) and `CHANGELOG.md` (Unreleased).

## Gates

- `python3 -m unittest discover -s tests -v` — all 62 pre-existing tests
  pass untouched, plus new Loop 3 tests. Ed25519 tests are
  `skipUnless(cryptography importable)`; in this environment
  `cryptography 43.0.0` is installed, so they run.
- `python3 -m mandate_chain` demo passes.
