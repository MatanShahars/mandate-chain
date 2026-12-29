# Plan — Loop 2: SQLite durable ledger

Approved by orchestrator. Decisions locked: required `path`, WAL +
`synchronous=FULL`, `close()`/context manager with `ValueError` on
append-after-close, standalone class (not a `Ledger` subclass), leave
the `Executor(ledger: Ledger)` annotation untouched, direct-append demo,
`run_id` index only (no `UNIQUE(hash)`), re-read `seq`/`prev_hash`
inside `BEGIN IMMEDIATE`, recover state on open.

Grounding: read `docs/plans/brief-loop2-sqlite-ledger.md`,
`mandate_chain/ledger.py`, `mandate_chain/executor.py`; also inspected
`mandate_chain/__init__.py`, `tests/test_executor.py`,
`examples/guard_demo.py`, `README.md`, `CHANGELOG.md`, `pyproject.toml`.
Working tree is clean on `main` (50 tests green per brief).

## Key facts from existing code

- `Receipt` is a frozen dataclass with 12 fields in fixed order:
  `seq, run_id, mandate_id, action, resource, amount, before_hash,
  after_hash, result, prev_hash, ts, hash`.
- `Ledger.append()` (keyword-only args, returns `Receipt`): `seq = len(self.receipts)`,
  `prev_hash = self._last_hash` (genesis `"0"*64`), `ts = time.time()`,
  then hash = `sha256(json.dumps({k: v for k, v in asdict(r).items() if k != "hash"}, sort_keys=True, default=str).encode()).hexdigest()`.
  `verify()` re-checks `seq == index`, `prev_hash` chain, and recomputed
  hash. `for_run()` filters `self.receipts`.
- `Executor` only calls `ledger.append(...)` (6 call sites); `cli.py`/`examples`
  additionally read `.receipts` and call `.verify()`. `Executor.__init__`
  annotates `ledger: Ledger` but is duck-typed at runtime. `Executor._runs`
  is in-memory — rollback after restart is not possible regardless of
  ledger backend; only receipt evidence persists. This must be stated
  in the docs.

## Files to create

1. **`mandate_chain/sqlite_ledger.py`** — new `SqliteLedger` class
   (standalone, *not* a `Ledger` subclass).
2. **`tests/test_sqlite_ledger.py`** — unit tests + one Executor
   integration test (two `unittest.TestCase` classes, matching existing
   test style; no pytest in this repo).
3. **`examples/sqlite_demo.py`** — follows the `guard_demo.py` pattern
   (`check()` helper, `PASS`/`FAIL`, exit non-zero on failure,
   `PYTHONPATH=. python3 examples/sqlite_demo.py`): append receipts
   across two runs, `close()`, reopen same file, `verify()`, `for_run()`,
   append after reopen, verify again. Uses `tempfile.TemporaryDirectory`.

## Files to edit

4. **`mandate_chain/__init__.py`** — export `SqliteLedger` (import +
   `__all__`).
5. **`README.md`** — short "Durable ledger" section (append, `close()`,
   reopen, `verify()`; note `_runs` is still in-memory, so rollback needs
   a live Executor). Also fix "What this is not" line "Ledger is
   in-memory / JSONL" and update the Development test count to the real
   count after adding tests.
6. **`CHANGELOG.md`** — `Unreleased` bullets: `SqliteLedger`, top-level
   export, demo, tests.

**Untouched per brief:** `ledger.py`, `mandate.py`, `executor.py`
(no behavior changes).

## Schema design (single table `receipts`)

- `seq INTEGER PRIMARY KEY` (explicitly assigned, contiguous from 0)
- `run_id TEXT NOT NULL`, `mandate_id TEXT NOT NULL`, `action TEXT NOT NULL`,
  `resource TEXT NOT NULL`
- `amount REAL` (nullable — preserves `None` vs `25.0` exactly)
- `before_hash TEXT NOT NULL`, `after_hash TEXT NOT NULL`,
  `result TEXT NOT NULL`, `prev_hash TEXT NOT NULL`, `hash TEXT NOT NULL`
- `ts REAL NOT NULL`
- `INDEX idx_receipts_run_id ON receipts(run_id)` for `for_run`.
  No `UNIQUE(hash)` — not needed, avoids masking real errors.
  `CREATE TABLE IF NOT EXISTS` on open.

## Implementation design

- **Constructor:** `SqliteLedger(path)` — one `sqlite3` connection held
  for the instance lifetime, `isolation_level=None` (autocommit) so
  transactions are explicit. `PRAGMA journal_mode=WAL`,
  `PRAGMA synchronous=FULL`, `PRAGMA busy_timeout=5000`. Create parent
  directories if missing (except `":memory:"`). Recover state on open:
  `SELECT seq, hash FROM receipts ORDER BY seq DESC LIMIT 1` →
  `self._last_hash` / next seq (genesis `"0"*64` / `0` when empty).
- **`append(...)`** — same keyword-only signature and return type as
  `Ledger.append`. Inside a single `BEGIN IMMEDIATE` … `COMMIT` (with
  `ROLLBACK` on error): re-read max `seq`/`hash` under the write lock,
  build the `Receipt` exactly as `Ledger` does (`seq`, `prev_hash`,
  `ts=time.time()`, `hash=""`), compute the hash with the identical
  canonical-JSON formula, `INSERT` one row, update cached `_last_hash`.
- **`receipts`** — a property (not a stored list) that runs
  `SELECT … ORDER BY seq ASC` and rebuilds `Receipt` objects from rows
  on every access. Satisfies `len(...)`, indexing, iteration used by
  `cli.py`/`examples`.
- **`verify()`** — `SELECT … ORDER BY seq ASC`, then the same three
  checks as `Ledger.verify()` (seq continuity, `prev_hash` chain,
  recomputed hash). Returns `False` on tampering, never raises for a
  bad row.
- **`for_run(run_id)`** — `WHERE run_id = ? ORDER BY seq ASC`,
  returns `list[Receipt]`.
- **`close()`** — idempotent; plus `__enter__`/`__exit__`. Appending
  after close raises a clear `ValueError`. Reopen = construct a new
  `SqliteLedger` on the same path (no `reopen()` method).
- **Hash identity:** the canonicalization snippet is duplicated verbatim
  from `ledger.py` (there is no shared helper to import without touching
  `ledger.py`). Cross-backend equivalence is proven by a migration test.

## Test list (`tests/test_sqlite_ledger.py`, `unittest`, `tempfile.TemporaryDirectory` per test)

1. `test_append_and_reopen_preserves_chain` — 3 appends across 2 runs,
   close, reopen: `verify()` true, receipts equal to pre-close snapshot,
   seqs `0,1,2`.
2. `test_tampered_row_detected` — raw `sqlite3`
   `UPDATE … SET result='compensated'` (and a `prev_hash` tamper
   sub-case), reopen → `verify()` false.
3. `test_for_run_filters` — interleaved `run_a`/`run_b` appends; each
   `for_run` returns only its run, in seq order.
4. `test_interleaved_runs_one_global_chain` — seqs contiguous `0..n-1`,
   each `prev_hash` equals previous row's `hash`, `verify()` true.
5. `test_seq_continuity_after_reopen` — append 2, close, reopen,
   append 1 → `seq == 2`, `prev_hash` chains correctly, `verify()` true.
6. `test_empty_ledger` — fresh file: `verify()` true, `receipts == []`,
   still empty after reopen.
7. `test_amount_and_ts_round_trip` — `amount=None` and `amount=25.0`
   preserved exactly; `ts` preserved as float.
8. `test_second_instance_sees_rows` — instance B on same path sees
   instance A's receipts (proves DB-backed, not cache).
9. `test_migrated_ledger_receipt_verifies` — append via in-memory
   `Ledger`, raw-`INSERT` that receipt's row into SQLite,
   `SqliteLedger.verify()` true (proves identical hashing / backend
   migration).
10. `test_close_idempotent_and_append_after_close_raises`.
11. `test_executor_execute_and_rollback_through_sqlite` (integration) —
    mirrors `test_execute_and_rollback` with `SqliteLedger`: refund
    executes, rollback restores balance `0.0`, results are `executed` +
    `compensated`, `verify()` true, reopen and `verify()` still true.

Expected total: 50 + 11 = **61 tests** (confirmed by actual
`unittest discover` output at build time).

## Gates (all before final message)

- `python3 -m unittest discover -s tests -v` — all green.
- `PYTHONPATH=. python3 examples/sqlite_demo.py` — PASS.
- Regression: `PYTHONPATH=. python3 examples/guard_demo.py` and
  `python3 -m mandate_chain`.
- `git diff --stat` confirms `ledger.py`, `mandate.py`, `executor.py`
  untouched; branch `feat/sqlite-ledger` from `main`, commit,
  **no push, no merge**.

## Risks

- **Hash drift** if the duplicated canonical-JSON code diverges from
  `ledger.py` — mitigated by test 9 (migration) and test 2.
- **Float round-trip:** `amount`/`ts` stored as IEEE-754 `REAL` —
  exact for the values used; `None` → `NULL` → `None`.
- **Concurrency:** `BEGIN IMMEDIATE` + `busy_timeout` serialize
  writers; single connection per instance. `check_same_thread` left at
  default (single-threaded use documented); two instances in one
  process are handled by the in-transaction re-read.
- **WAL sidecars** (`-wal`/`-shm`) during a live connection — tests
  use isolated temp dirs; demo uses `TemporaryDirectory`.
- **`Executor._runs` remains in-memory:** a restart preserves
  *evidence* and verification, not the ability to roll back. Must be
  called out in README/demo, not silently implied.
- **`.receipts` as property:** code assigning `ledger.receipts = …`
  would fail (no setter); grep shows only reads in this repo. The
  in-memory tamper test technique (`ledger.receipts[0] = …`) does not
  apply — tampering is exercised via SQL instead.
