"""Hash-chained, append-only receipt ledger.

Each receipt records what an action was, under which mandate, and the
state hashes before and after it ran. Receipts link to the previous
receipt's hash, so editing history breaks verification. This is the
evidence layer undo/compensation is built on: you cannot compensate
what you cannot prove happened.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import asdict, dataclass
from typing import Any


def state_hash(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, default=str).encode()
    return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class Receipt:
    seq: int
    run_id: str
    mandate_id: str
    action: str
    resource: str
    amount: float | None
    before_hash: str
    after_hash: str
    result: str  # executed | held | failed | compensated | compensation-skipped | compensation-failed
    prev_hash: str
    ts: float
    hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Ledger:
    """In-memory ledger, optionally mirrored to a JSONL file."""

    def __init__(self, path: str | None = None):
        self.path = path
        self.receipts: list[Receipt] = []
        self._last_hash = "0" * 64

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
        r = Receipt(
            seq=len(self.receipts),
            run_id=run_id,
            mandate_id=mandate_id,
            action=action,
            resource=resource,
            amount=amount,
            before_hash=before_hash,
            after_hash=after_hash,
            result=result,
            prev_hash=self._last_hash,
            ts=time.time(),
        )
        payload = json.dumps(
            {k: v for k, v in asdict(r).items() if k != "hash"},
            sort_keys=True,
            default=str,
        ).encode()
        r = Receipt(**{**asdict(r), "hash": hashlib.sha256(payload).hexdigest()})
        self.receipts.append(r)
        self._last_hash = r.hash
        if self.path:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(r.to_dict(), sort_keys=True) + "\n")
        return r

    def verify(self) -> bool:
        prev = "0" * 64
        for i, r in enumerate(self.receipts):
            if r.seq != i or r.prev_hash != prev:
                return False
            payload = json.dumps(
                {k: v for k, v in asdict(r).items() if k != "hash"},
                sort_keys=True,
                default=str,
            ).encode()
            if hashlib.sha256(payload).hexdigest() != r.hash:
                return False
            prev = r.hash
        return True

    def for_run(self, run_id: str) -> list[Receipt]:
        return [r for r in self.receipts if r.run_id == run_id]
