"""Durable, SQLite-backed journal of completed run steps.

The receipt ledger (``ledger.py`` / ``sqlite_ledger.py``) proves *what*
ran, but ``Executor`` historically kept the steps needed for rollback —
the before/after state and the action result — only in process memory
(``Executor._runs``), so a restart made rollback impossible even though
the evidence survived. ``SqliteRunJournal`` persists those completed
steps in SQLite, so a new ``Executor`` over the same journal file can
roll back a run executed by a previous instance.

One row per completed step in a single ``run_steps`` table. ``seq`` is
per-run (``0, 1, 2, …`` within one ``run_id``), not a global chain like
the ledger's. Single-writer: one connection per instance,
``BEGIN IMMEDIATE`` for writes. Not thread-safe — use one instance per
thread/process, as with ``SqliteLedger``.

Values (``before_value``, ``after_value``, ``result``) are stored as
JSON text serialized with ``json.dumps(..., sort_keys=True,
default=str)`` — the same convention as ``ledger.state_hash``.
JSON-native values round-trip exactly; non-JSON-native values
round-trip via ``str()`` (for example a ``datetime`` comes back as its
string form, a tuple comes back as a list). ``steps()`` therefore
returns the deserialized values, not the original objects.

Compensation callables are *not* stored here: specs are code, not
data. Rollback resolves each journaled action name against the live
``Registry`` of the (possibly new) ``Executor``; a run can only be
rolled back after its specs have been re-registered.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass
from types import TracebackType

_SCHEMA = """
CREATE TABLE IF NOT EXISTS run_steps (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    action TEXT NOT NULL,
    resource TEXT NOT NULL,
    before_value TEXT NOT NULL,
    after_value TEXT NOT NULL,
    result TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


def _dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _row_to_step(row: sqlite3.Row) -> RunStep:
    return RunStep(
        run_id=row["run_id"],
        seq=row["seq"],
        action=row["action"],
        resource=row["resource"],
        before_value=json.loads(row["before_value"]),
        after_value=json.loads(row["after_value"]),
        result=json.loads(row["result"]),
    )


@dataclass(frozen=True)
class RunStep:
    """One completed step of a run, as persisted by ``SqliteRunJournal``.

    ``before_value`` / ``after_value`` / ``result`` are the JSON
    round-trip of what ``Executor.execute`` captured (see module
    docstring: non-JSON-native values come back via ``str()``).
    """

    run_id: str
    seq: int
    action: str
    resource: str
    before_value: object
    after_value: object
    result: object


class SqliteRunJournal:
    """Completed-step journal backed by a SQLite file, restart-safe."""

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            os.makedirs(parent, exist_ok=True)
        # Autocommit mode: transactions are explicit (BEGIN IMMEDIATE).
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            path, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._conn.executescript(_SCHEMA)

    def _require_open(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ValueError("SqliteRunJournal is closed")
        return self._conn

    def record(
        self,
        run_id: str,
        action: str,
        resource: str,
        before: object,
        after: object,
        result: object,
    ) -> RunStep:
        """Persist one completed step; returns the stored ``RunStep``."""
        conn = self._require_open()
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute(
                "SELECT COALESCE(MAX(seq), -1) + 1 FROM run_steps WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if row is None:  # pragma: no cover - aggregate always returns a row
                raise RuntimeError("run_steps seq lookup returned no row")
            seq = row[0]
            conn.execute(
                "INSERT INTO run_steps "
                "(run_id, seq, action, resource, before_value, "
                "after_value, result) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    seq,
                    action,
                    resource,
                    _dumps(before),
                    _dumps(after),
                    _dumps(result),
                ),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        return RunStep(
            run_id=run_id,
            seq=seq,
            action=action,
            resource=resource,
            before_value=json.loads(_dumps(before)),
            after_value=json.loads(_dumps(after)),
            result=json.loads(_dumps(result)),
        )

    def steps(self, run_id: str) -> list[RunStep]:
        """Completed steps for ``run_id`` in execution order; ``[]`` if none."""
        conn = self._require_open()
        rows = conn.execute(
            "SELECT run_id, seq, action, resource, before_value, "
            "after_value, result FROM run_steps "
            "WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
        return [_row_to_step(row) for row in rows]

    def drop(self, run_id: str) -> None:
        """Remove all steps for ``run_id`` (after rollback). Idempotent."""
        conn = self._require_open()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute("DELETE FROM run_steps WHERE run_id = ?", (run_id,))
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> SqliteRunJournal:
        self._require_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
