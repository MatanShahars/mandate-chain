# Loop 4 — README Rewrite: Plan (approved)

**Status:** Approved by orchestrator. Decisions: omit CI badge, no bare
PyPI install, Guard quickstart + Executor second example, inline Ed25519
key generation.

## Grounding findings

1. Current quickstart (`README.md:45-69`) is broken: `...` ellipses;
   `ctx` used at `ex.rollback(...)` but never defined. Correct version:
   `examples/support_agent.py`.
2. Current signing snippets (`README.md:83-98`) are fragments: `…`
   placeholders, undefined `private_pem`/`public_pem`. Key generation is
   only shown in `tests/test_signing.py:157-175`.
3. Current Guard snippet (`README.md:111-130`) issues from the draft
   without the human edit that `examples/guard_demo.py:69-72` performs.
   `draft_mandate` emits resources as `tool:<name>`; calling
   `guard.call("refund", "customer:7", ...)` against an unedited draft
   raises `IntentMismatch`. The edit (`draft["resources"]`,
   `draft["max_amount"]`) is mandatory.
4. Current `SqliteLedger` snippet uses `"..."` placeholders and omits the
   `state_hash` import. `state_hash` is **not** a top-level export —
   `examples/sqlite_demo.py:17` imports it from `mandate_chain.ledger`.
5. `pip install mandate-chain` is ungrounded — no evidence of a PyPI
   release. `pyproject.toml` defines only the local package + the
   `mandate-chain` console script. Use `pip install -e .`.
6. CI badge: omit. `.github/workflows/ci.yml` exists on disk but is
   **untracked** (`git ls-files .github` is empty). License (MIT) and
   Python 3.10+ badges are safe as static shields.
7. Brief's quickstart is the Guard flow, not the current Executor flow:
   *discovery → draft → human review → issue → Guard → rollback*. The
   Executor flow becomes a second, shorter example.
8. 84 tests confirmed by count (`grep -c "def test" tests/` = 84 across
   6 files). Re-run the suite in build mode.
9. Nuances the README must not get wrong:
   - `Gate.authorize`, `Executor.execute`, and `Guard.call` accept
     **only `keys=`** (no `verifiers=`). Ed25519 there means verifier
     objects *inside* `keys=`, per `executor.py:72-75` /
     `signing.py:173-186`.
   - `Executor.rollback(run_id, *, ctx, keys)` — `keys` is accepted but
     **not used**; rollback relies on the in-memory `self._runs`. Don't
     claim it re-verifies the chain.
   - `delegate`: the root (depth 0) may always delegate once;
     `allow_redelegation` gates hops from depth ≥ 1 (`mandate.py:184-185`).
     A child inherits the parent's flag when omitted. Bounded parent →
     child `max_amount` must be present and ≤; unbounded parent may be
     bounded by child.
   - `Ledger(path=...)` is an append-only JSONL **mirror only** — it does
     not reload on init. Only `SqliteLedger` recovers state on reopen.
   - `guarded_tool` without `executor=` builds an ephemeral ledger that
     is discarded — no rollback possible (`guard.py:30-38`).
   - `ActionSpec`: reversible/compensable **require** `compensate`;
     irreversible **forbids** it (`executor.py:47-51`). `Gate` checks
     `amount` only when the leaf has a `max_amount`.
   - `SqliteLedger` is single-writer, one connection per instance, not
     thread-safe (`sqlite_ledger.py:11-12`).

## Build scope

- Branch `docs/official-readme` from `main`. **Docs only:** `README.md`
  (full rewrite) + one `## Unreleased` bullet in `CHANGELOG.md`, plus
  this plan file. `RESEARCH.md`, `CONTRIBUTING.md`, and all production
  code untouched. The untracked `.github/` directory is left alone.
- No mention of research process, chat history, or external
  anecdotes/citations.

## Proposed README outline

1. **Title + tagline + badges** — `mandate-chain`; tagline from
   `__init__.py:1`. Static License + Python 3.10+ badges only.
2. **What it is / Who it's for / The problem** — Standalone: a human
   issues a signed mandate; agents delegate only *narrower*; every
   external action is gated, receipted, and compensated in reverse.
   For: orchestrators/sub-agents, and existing agents adopting the
   `Guard` adapter without rewiring tools. Problem in first principles:
   authority is inherited wholesale, irreversible actions have no hold,
   undo/evidence are ad-hoc.
3. **How it works** — ASCII 3-layer diagram: (1) mandate chain
   `issue` → `delegate` → `verify_chain`; (2) gating & execution
   `Gate.authorize` → `Executor`/`Registry`/`ActionSpec`; (3) evidence
   & undo hash-chained `Ledger`/`SqliteLedger` + reverse-order
   compensation. Then mandate lifecycle, narrowing-rules table,
   gating, ledger, compensation — sourced from `mandate.py`,
   `executor.py`, `ledger.py`.
4. **Install** — `pip install -e .` (no runtime dependencies, stdlib
   only); optional `pip install -e '.[ed25519]'` for the `cryptography`
   extra. Try it: `python3 -m mandate_chain` / `mandate-chain demo`.
5. **Quickstart** — single complete runnable Guard flow: define 3 tools
   → `discover_tools` → `draft_mandate` → **human edit** of draft
   resources/max_amount → `issue(**draft_to_issue_kwargs(draft))` →
   register `ActionSpec`s → `Guard(...).call("refund", ...)` →
   irreversible hold attempt → `guard.rollback(...)`, with `assert`s on
   balance 0 → 25 → 0, compensated order, and `ledger.verify()`.
6. **Direct execution (Executor)** — compact runnable example adapted
   from `examples/support_agent.py` + `cli.py`.
7. **Signing** — HMAC default (legacy `key=`/`keys=`) vs pluggable
   signers: exactly-one-of `key=`/`signer=` for `issue`/`delegate`,
   exactly-one-of `keys=`/`verifiers=` for `verify_chain`; `HmacSigner`
   snippet; Ed25519 snippet with inline key generation (extra required);
   note `Executor`/`Gate`/`Guard` take verifier objects inside `keys=`.
8. **Durable ledger** — `SqliteLedger` as drop-in for `Ledger` (same
   `append`/`verify`/`for_run`/`.receipts`/`.path`, identical receipt
   hashes); runnable tempfile snippet; durability covers receipt
   evidence, **not** live rollback (`Executor._runs` in-memory).
9. **API reference** — table with signatures copied verbatim from
   source: `issue`, `delegate`, `verify_chain`, `Gate.authorize`,
   `Executor.execute`/`rollback`, `Guard.__init__`/`call`/`rollback`/
   `register`, `guarded_tool`, `discover_tools`, `draft_mandate`,
   `draft_to_issue_kwargs`, `Ledger`, `SqliteLedger` (+`close`, context
   manager), `Registry`, `ActionSpec`, `Reversibility`, `ToolInfo`,
   `HmacSigner`, `Ed25519Signer`, `Ed25519Verifier`, `Signer`/`Verifier`
   protocols. No invented parameters.
10. **Guarantees and limitations** — Monotonic narrowing, offline
    verification, expiry/revocation checked on every verification,
    irreversible hold (receipted as `held`), guarded compensation,
    tamper-evident hash chain. Limitations: HMAC is symmetric demo-key
    default (use Ed25519 for asymmetric); not an IAM system; not a model
    guardrail; in-memory `Executor` run state (restart preserves
    evidence, not rollback); `SqliteLedger` single-writer, not
    multi-tenant; discovery/drafts sign and persist nothing.
11. **Examples** — index: `examples/support_agent.py`,
    `examples/guard_demo.py`, `examples/sqlite_demo.py`, each with
    `PYTHONPATH=. python3 examples/<file>`; plus the CLI demo.
12. **Development** — `python3 -m unittest discover -s tests -v`
    (84 tests, stdlib only; Ed25519 tests skip without the extra), demo
    command, plan-then-build contribution note pointing at
    `CONTRIBUTING.md`, Python ≥ 3.10.
13. **License** — MIT.

## Snippet inventory and verification

Every ```` ```python ```` block in the new README will be
**self-contained** (no `...`/`…`, no undefined names, no placeholders)
and extracted and executed before commit:

| # | Section | Source pattern | Verification |
|---|---|---|---|
| Q1 | Quickstart (Guard) | `examples/guard_demo.py` condensed | Run standalone; assert draft is unsigned, edited resources, balance 0→25→0, hold raised `IrreversibleHold`, compensated order, `ledger.verify()` |
| E1 | Executor | `examples/support_agent.py` / `cli.py` | Run standalone; assert refund applied, rollback restores balance, `ledger.verify()` |
| S1 | HMAC signing | `tests/test_signing.py:75-97`, `signing.py` | Run standalone; verify via both `verifiers=` and signer-objects-inside-`keys=`; assert leaf identity |
| S2 | Ed25519 | `tests/test_signing.py:157-210` | Run standalone **only if** `cryptography` importable; keypair generated inline (PKCS8 PEM / SubjectPublicKeyInfo PEM), `issue`→`delegate`→`verify_chain` with `Ed25519Verifier`s. If missing, expected to raise `CryptographyUnavailable` — gated, not silently skipped |
| L1 | SqliteLedger | `examples/sqlite_demo.py` | Run standalone in `tempfile.TemporaryDirectory`; assert `verify()` before/after close, seq `0,1,2`, post-reopen append gets seq `3`, `for_run` filtering. Use `from mandate_chain.ledger import state_hash` |
| — | Bash blocks | `pyproject.toml`, examples | `pip install -e .` in a disposable venv under `/tmp/opencode`, then `mandate-chain demo` and `python3 -m mandate_chain`; all 3 examples with `PYTHONPATH=.` (expect `PASS`/`RESULT: PASS`, exit 0) |

Harness details (kept in `/tmp/opencode`, never in the repo): extract
fenced python blocks, write each to a temp file, run with
`PYTHONPATH=.` in its own subprocess with a timeout; any non-zero exit
fails the build. Also run a text gate: grep the new README for `…`,
`...` inside code fences, `TODO`, bare `pip install mandate-chain`,
`RESEARCH`, and chat/research phrasing. API-table signatures
cross-checked against `inspect.signature` output. Finally: full test
suite (expect 84 green), `git diff --check`, `git status` showing
**only** `README.md` + `CHANGELOG.md` (+ this plan file) changed,
`RESEARCH.md` untouched; clean any `*.egg-info` created by the venv
install check.

## Risks

- **CI badge temptation** — workflow untracked; including the badge
  would advertise a workflow not on `main`. Mitigation: omit; flag to
  orchestrator to commit `.github/` separately if desired.
- **PyPI claim** — no evidence of publication; only
  `pip install -e .` will be shown.
- **Draft-resource trap** — the most likely way to ship a still-broken
  quickstart; the human-edit step is explicit and asserted.
- **Ed25519 environment** — snippet needs `cryptography`; extraction
  must be conditional, and the README must say the extra is required.
- **Over-claiming durability / rollback** — `Executor._runs` in-memory,
  `Ledger(path=)` is a write-only mirror, `SqliteLedger` single-writer;
  all stated as limitations.
- **Over-claiming `verifiers=`** — `Gate`/`Executor`/`Guard` only
  expose `keys=`; the README will say verifier objects go inside
  `keys=` there.
- **Scope creep** — docs-only; any urge to fix code (e.g. `rollback`
  ignoring `keys`) is out of scope.
- **Test-count drift** — "84 tests" re-verified by running the suite
  before committing.
