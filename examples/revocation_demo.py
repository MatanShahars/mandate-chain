"""Durable revocation demo: revoke mid-run, next call denied.

A refund succeeds under a live mandate. The mandate is then revoked in
a SQLite-backed ``SqliteRevocationStore``; the very next ``Guard.call``
— with no per-call ``revoked=`` argument — is denied with
``RevokedMandate``, and passing ``revoked=()`` cannot un-revoke it.
The revocation survives reopening the store file.

Run:  PYTHONPATH=. python3 examples/revocation_demo.py
Prints PASS/FAIL per check; exits non-zero if any check fails.
"""
import os
import sys
import tempfile

from mandate_chain import (
    ActionSpec, Guard, Ledger, Registry, Reversibility, RevokedMandate,
    SqliteRevocationStore, issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}

FAILURES = []


def check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILURES.append(label)


def do_refund(c):
    """Refund customer 7 by 25.0."""
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "revocations.db")

        root = issue(key=ALICE, issuer="alice", subject="orchestrator",
                     intent="resolve ticket #42", actions=["refund"],
                     resources=["customer:7"], scopes=["support"],
                     max_amount=100.0, ttl=600)

        reg = Registry()
        reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                                do_refund, undo_refund))
        store = SqliteRevocationStore(path)
        guard = Guard(reg, Ledger(), KEYS, chain=[root],
                      revocation_store=store)
        ctx = {"customer:7": {"balance": 0.0}}

        # 1. Works while the mandate is live.
        result = guard.call("refund", "customer:7", ctx,
                            amount=25.0, run_id="r1")
        check("call succeeds before revocation",
              result == 25.0 and ctx["customer:7"]["balance"] == 25.0)

        # 2. Revoke mid-run: the next call is denied, with no
        #    per-call revoked= argument at all.
        store.revoke(root.id, reason="compromised")
        check("store records the revocation",
              store.is_revoked(root.id) and store.all() == {root.id})

        try:
            guard.call("refund", "customer:7", ctx, amount=25.0, run_id="r2")
            check("revoked call denied", False)
        except RevokedMandate:
            check("revoked call denied",
                  ctx["customer:7"]["balance"] == 25.0)

        # 3. Passing revoked=() cannot un-revoke a store revocation.
        try:
            guard.call("refund", "customer:7", ctx, amount=25.0,
                       run_id="r3", revoked=())
            check("revoked=() cannot un-revoke", False)
        except RevokedMandate:
            check("revoked=() cannot un-revoke",
                  ctx["customer:7"]["balance"] == 25.0)

        store.close()

        # 4. Revocations survive a restart: reopening the file
        #    enforces them immediately.
        reopened = SqliteRevocationStore(path)
        check("revocation persists across reopen",
              reopened.is_revoked(root.id) and reopened.all() == {root.id})
        reopened.close()

    print("RESULT:", "FAIL" if FAILURES else "PASS")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
