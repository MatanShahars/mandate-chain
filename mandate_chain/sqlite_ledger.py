"""Durable, SQLite-backed hash-chained receipt ledger.

A drop-in replacement for :class:`~mandate_chain.ledger.Ledger` with the
same public surface (``append(...)``, ``verify()``, ``for_run(run_id)``,
``.receipts``, ``.path``) backed by a SQLite file, so run evidence
survives restarts and can be verified from disk alone.

Receipts are stored one row per receipt in a single ``receipts`` table,
and hashes are computed identically to ``ledger.py`` (same canonical
JSON, same sha256), so a receipt migrated between backends verifies.
Single-writer: one connection per instance, ``BEGIN IMMEDIATE`` for
appends. Not thread-safe — use one instance per thread/process.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from dataclasses import asdict
from types import TracebackType

from .ledger import Receipt

_COLUMNS = (
    "seq",
    "run_id",
    "mandate_id",
    "action",
    "resource",
    "amount",
    "before_hash",
    "after_hash",
    "result",
    "prev_hash",
    "ts",
    "hash",
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS receipts (
    seq INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL,
    mandate_id TEXT NOT NULL,
    action TEXT NOT NULL,
    resource TEXT NOT NULL,
    amount REAL,
    before_hash TEXT NOT NULL,
    after_hash TEXT NOT NULL,
    result TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    ts REAL NOT NULL,
    hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_receipts_run_id ON receipts (run_id);
"""


def _receipt_hash(r: Receipt) -> str:
    """Hash a receipt exactly as ``Ledger.append``/``verify`` do."""
    payload = json.dumps(
        {k: v for k, v in asdict(r).items() if k != "hash"}, sort_keys=True, default=str
    ).encode()
    return hashlib.sha256(payload).hexdigest()


def _row_to_receipt(row: sqlite3.Row) -> Receipt:
    return Receipt(
        seq=row["seq"],
        run_id=row["run_id"],
        mandate_id=row["mandate_id"],
        action=row["action"],
        resource=row["resource"],
        amount=row["amount"],
        before_hash=row["before_hash"],
        after_hash=row["after_hash"],
        result=row["result"],
        prev_hash=row["prev_hash"],
        ts=row["ts"],
        hash=row["hash"],
    )


class SqliteLedger:
    """Hash-chained, append-only receipt ledger backed by a SQLite file."""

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
        # Recover chain state from the last row, if any.
        row = self._conn.execute(
            "SELECT seq, hash FROM receipts ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if row is None:
            self._last_hash = "0" * 64
            self._next_seq = 0
        else:
            self._last_hash = row["hash"]
            self._next_seq = row["seq"] + 1

    def _require_open(self) -> sqlite3.Connection:
        if self._conn is None:
            raise ValueError("SqliteLedger is closed")
        return self._conn

    def append(
        self,
        *,
        run_id: str,
        mandate_id: str,
        action: str,
        resource: str,
        amount: float | None,
        before_hash: str,
        after_hash: str,
        result: str,
    ) -> Receipt:
        conn = self._require_open()
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Re-read chain tip under the write lock so concurrent
            # instances on the same file keep one global chain.
            row = conn.execute(
                "SELECT seq, hash FROM receipts ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            seq = row["seq"] + 1 if row is not None else 0
            prev_hash = row["hash"] if row is not None else "0" * 64
            r = Receipt(
                seq=seq,
                run_id=run_id,
                mandate_id=mandate_id,
                action=action,
                resource=resource,
                amount=amount,
                before_hash=before_hash,
                after_hash=after_hash,
                result=result,
                prev_hash=prev_hash,
                ts=time.time(),
            )
            r = Receipt(**{**asdict(r), "hash": _receipt_hash(r)})
            conn.execute(
                f"INSERT INTO receipts ({', '.join(_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(_COLUMNS))})",
                [getattr(r, col) for col in _COLUMNS],
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        self._last_hash = r.hash
        self._next_seq = r.seq + 1
        return r

    @property
    def receipts(self) -> list[Receipt]:
        conn = self._require_open()
        rows = conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM receipts ORDER BY seq ASC"
        ).fetchall()
        return [_row_to_receipt(row) for row in rows]

    def verify(self) -> bool:
        conn = self._require_open()
        rows = conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM receipts ORDER BY seq ASC"
        ).fetchall()
        prev = "0" * 64
        for i, row in enumerate(rows):
            r = _row_to_receipt(row)
            if r.seq != i or r.prev_hash != prev:
                return False
            if _receipt_hash(r) != r.hash:
                return False
            prev = r.hash
        return True

    def for_run(self, run_id: str) -> list[Receipt]:
        conn = self._require_open()
        rows = conn.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM receipts "
            "WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
        return [_row_to_receipt(row) for row in rows]

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> SqliteLedger:
        self._require_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()
