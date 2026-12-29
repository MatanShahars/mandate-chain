# BRIEF — Loop 2: SQLite durable ledger

Repo: /home/agent/mandate-chain. Prerequisite: Loop 1 merged/pushed by
orchestrator. Orchestrator: Hermes. Worker: opencode via Paseo, plan
FIRST, then build on the same session.

## Real need

The v0.1 ledger is in-memory or JSONL-append. A restart loses run state
and evidence. Production agents run for days. A durable, hash-chained
ledger must survive restarts and be verifiable from disk alone.

## Deliverable

1. `mandate_chain/sqlite_ledger.py` — `SqliteLedger` with the SAME
   public surface as `Ledger` (`append(...)`, `verify()`, `for_run(run_id)`,
   `.receipts`, `.path`), backed by a SQLite file (stdlib `sqlite3`).
   - Schema: one table `receipts` storing every Receipt field; `hash`
     and `prev_hash` computed identically to `ledger.py` (same canonical
     JSON, same sha256) so a receipt migrated between backends verifies.
   - `append` inserts in a single transaction; on reopen, `_last_hash`
     and seq are recovered from the last row.
   - `verify()` recomputes the chain from rows ordered by `seq`.
   - `receipts` property returns receipts in seq order (read from DB).
   - Concurrency: single-writer connection, `BEGIN IMMEDIATE` for append.
   - Tests: append+reopen preserves chain and verify; tampered row
     detected by verify; for_run filters; interleaved two runs keep one
     global chain; seq continuity after reopen.
2. `Executor` must work unchanged with `SqliteLedger` — prove it with
   one integration test (execute + rollback through SqliteLedger).
3. `examples/sqlite_demo.py` — append receipts, close, reopen, verify.
4. README: one short "Durable ledger" section. CHANGELOG Unreleased.

## Hard constraints

- Python stdlib only (sqlite3 is stdlib).
- Do not change `ledger.py`, `mandate.py`, `executor.py` behavior.
- Branch `feat/sqlite-ledger` from main (after Loop 1). Commit, no push,
  no merge. All gates green before final message.
- Plan first: plan mode, final message = plan only, no files.
