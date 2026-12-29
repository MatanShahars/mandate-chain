# Changelog

## Unreleased

- Runnable examples for async execution, durable revocation, and the MCP adapter: `examples/async_demo.py`, `examples/revocation_demo.py`, `examples/mcp_demo.py` (smoke-run only; no tests added)
- Packaging: single source of version truth (`__version__` = 0.2.6, dynamic in `pyproject.toml`), SPDX MIT license expression, expanded classifiers, and GitHub project URLs
- CLI verification subcommands: `verify-ledger <path>` re-checks a JSONL `Ledger` mirror's hash chain from disk (exit 0 with receipt count, or non-zero naming the failing receipt index); `verify-chain <path> --keys <keys.json>` verifies a JSON array of mandate dicts against issuer-keyed UTF-8 HMAC keys (exit 0 with the leaf subject, or non-zero with the error type); no-args/`demo` behavior unchanged, legacy `verify` stub removed
- Durable revocation store (`SqliteRevocationStore`): `revoke` / `is_revoked` / `all()` persisted in SQLite (WAL/FULL, `BEGIN IMMEDIATE`, idempotent, permanent — no un-revoke); `Guard(..., revocation_store=...)` consults it fresh on every `call` / `call_async` as a union with per-call `revoked=`, so a mid-run revocation takes effect without threading `revoked=` through call sites; in-memory `RevocationSet` for tests/single-process use
- MCP adapter (`mcp_tools_to_discovery`, `McpGuard` / `McpGuard.call_async`, `mcp_draft_mandate`): stdlib-only translation of MCP `tools/list` into discovery and gated `tools/call` through `Guard` via a caller-supplied `resource_of`, with MCP-style `{"content": [...]}` results; no MCP SDK dependency
- Async execution: `Executor.execute_async` / `Executor.rollback_async` and `Guard.call_async` / `Guard.rollback_async` with identical gating, receipts, journal, and rollback semantics; `ActionSpec` accepts coroutine `execute`/`compensate` (detected via `inspect.iscoroutinefunction`, with an awaitable fallback), sync specs keep working unchanged in the sync path
- `Guard(..., run_journal=SqliteRunJournal(path))` passes the journal through to its Executor, so Guard users get restart-safe rollback; omitted (default) behavior unchanged
- Durable run journal (`SqliteRunJournal`): `Executor(..., run_journal=...)` persists completed steps in SQLite so rollback survives a process restart; in-memory default unchanged, compensation callables still come from the live `Registry`
- README restructured as product documentation, feature-first (one section per feature with a runnable snippet, end-to-end scenarios, compact API reference); development plans removed from the public tree
- README rewritten as the official project README: how it works, install, runnable Guard quickstart and Executor example, signing (HMAC and Ed25519), durable ledger, API reference, guarantees and limitations, and an examples index
- Tool discovery (`discover_tools`, `ToolInfo`) normalizing dicts, callables, and name/description objects
- Unsigned mandate drafting (`draft_mandate`, `draft_to_issue_kwargs`) for human review before `issue()`
- Guard adapter (`Guard`, `guarded_tool`) over `Registry`/`Ledger`/`Executor` for existing agents
- `examples/guard_demo.py` showing discovery, draft review, guarded execution, and rollback
- Durable SQLite receipt ledger (`SqliteLedger`) with the same surface as `Ledger`, hash-chained, restart-safe, and verifiable from disk alone
- `examples/sqlite_demo.py` showing append, close, reopen, and verify through `SqliteLedger`
- Pluggable signer protocol (`Signer`/`Verifier`, `HmacSigner`, Ed25519 via the optional `cryptography` extra): `issue`/`delegate` accept `signer=`, `verify_chain` accepts `verifiers=` or signer objects inside `keys=`; legacy `key=`/`keys=` unchanged

## 0.1.0 — 2026-12-29

Initial release.

- Signed, monotonically attenuating delegation chains (`issue`, `delegate`, `verify_chain`)
- Intent/action/resource/amount/expiry/depth/redelegation narrowing
- Hash-chained receipt ledger with tamper detection
- Action gating, reversibility classes, irreversible hold
- Reverse-order, externally-guarded compensation (undo)
- CLI demo, example, 23 stdlib unit tests
