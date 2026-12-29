"""Durable, SQLite-backed revocation store for mandate ids.

Revocation used to be a per-call ``revoked=()`` argument the caller had
to remember to thread through every Guard/Executor call, so a mandate
revoked mid-run kept working until the caller passed the list.
``SqliteRevocationStore`` persists revocations in a SQLite file, and
``Guard`` consults it automatically on every call — revoking a mandate
takes effect on the next call, with no per-call argument.

Revocations are **permanent**: there is no ``unrevoke``. A revoked
mandate id stays revoked for the life of the store; to restore
authority, issue a fresh mandate (a new id). ``Guard`` merges the
store's revocations with any per-call ``revoked`` argument as a union,
so a caller passing ``revoked=()`` cannot un-revoke anything.

One row per revoked mandate in a single ``revocations`` table,
``mandate_id`` as primary key, so revoking twice is idempotent and the
first ``reason``/``revoked_at`` wins. Single-writer: one connection
per instance, ``BEGIN IMMEDIATE`` for writes. Not thread-safe — use
one instance per thread/process, as with ``SqliteLedger``. The store
is caller-owned: ``Guard`` never closes it.

``RevocationSet`` is the same duck-typed surface (``revoke``,
``is_revoked``, ``all``, ``close``, context manager) held in process
memory, for tests and single-process use. ``Guard`` only calls
``all()``, so either store — or any object with a compatible ``all()``
— can be passed as ``revocation_store=``.
"""

from __future__ import annotations

import os
import sqlite3
import time
from types import TracebackType

_SCHEMA = """
CREATE TABLE IF NOT EXISTS revocations (
    mandate_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL,
    revoked_at REAL NOT NULL
);
"""


class SqliteRevocationStore:
    """Set of revoked mandate ids backed by a SQLite file, restart-safe."""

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
            raise ValueError("SqliteRevocationStore is closed")
        return self._conn

    def revoke(self, mandate_id: str, reason: str = "") -> None:
        """Persist ``mandate_id`` as revoked. Idempotent; first wins.

        Revoking an already-revoked id is a no-op: the original
        ``reason`` and ``revoked_at`` are kept. Revocations are
        permanent — there is no un-revoke.
        """
        conn = self._require_open()
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "INSERT OR IGNORE INTO revocations "
                "(mandate_id, reason, revoked_at) VALUES (?, ?, ?)",
                (mandate_id, reason, time.time()),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

    def is_revoked(self, mandate_id: str) -> bool:
        """True if ``mandate_id`` has been revoked."""
        conn = self._require_open()
        row = conn.execute(
            "SELECT 1 FROM revocations WHERE mandate_id = ? LIMIT 1",
            (mandate_id,),
        ).fetchone()
        return row is not None

    def all(self) -> set[str]:
        """All revoked mandate ids."""
        conn = self._require_open()
        rows = conn.execute("SELECT mandate_id FROM revocations").fetchall()
        return {row["mandate_id"] for row in rows}

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> SqliteRevocationStore:
        self._require_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


class RevocationSet:
    """In-memory revocation set with the ``SqliteRevocationStore`` surface.

    For tests and single-process use. Revocations are permanent here
    too: there is no un-revoke.
    """

    def __init__(self) -> None:
        self._revoked: dict[str, str] = {}
        self._closed = False

    def _require_open(self) -> None:
        if self._closed:
            raise ValueError("RevocationSet is closed")

    def revoke(self, mandate_id: str, reason: str = "") -> None:
        """Record ``mandate_id`` as revoked. Idempotent; first wins."""
        self._require_open()
        self._revoked.setdefault(mandate_id, reason)

    def is_revoked(self, mandate_id: str) -> bool:
        """True if ``mandate_id`` has been revoked."""
        self._require_open()
        return mandate_id in self._revoked

    def all(self) -> set[str]:
        """All revoked mandate ids."""
        self._require_open()
        return set(self._revoked)

    def close(self) -> None:
        self._closed = True

    def __enter__(self) -> RevocationSet:
        self._require_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


__all__ = ["RevocationSet", "SqliteRevocationStore"]
