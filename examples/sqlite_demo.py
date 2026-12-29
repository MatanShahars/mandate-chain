"""SQLite durable ledger demo: append, close, reopen, verify.

Receipts are appended to a SQLite file, the ledger is closed, and a
fresh instance reopens the same file and verifies the hash chain from
disk alone. Direct ``append()`` calls are used — Executor state
(``_runs``) is in-memory, so durability covers receipt evidence, not
live rollback.

Run:  PYTHONPATH=. python3 examples/sqlite_demo.py
Prints PASS/FAIL per check; exits non-zero if any check fails.
"""
import os
import sys
import tempfile

from mandate_chain import SqliteLedger
from mandate_chain.ledger import state_hash

FAILURES = []


def check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILURES.append(label)


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "ledger.db")

        led = SqliteLedger(path)
        led.append(run_id="demo-1", mandate_id="m1", action="refund",
                   resource="customer:7", amount=25.0,
                   before_hash=state_hash({"balance": 0.0}),
                   after_hash=state_hash({"balance": 25.0}),
                   result="executed")
        led.append(run_id="demo-2", mandate_id="m1", action="send_email",
                   resource="inbox", amount=None,
                   before_hash=state_hash({}),
                   after_hash=state_hash({}),
                   result="held")
        led.append(run_id="demo-1", mandate_id="", action="refund",
                   resource="customer:7", amount=None,
                   before_hash=state_hash({"balance": 25.0}),
                   after_hash=state_hash({"balance": 0.0}),
                   result="compensated")
        check("ledger verifies before close", led.verify())
        check("three receipts recorded", len(led.receipts) == 3)
        led.close()
        check("file exists after close", os.path.exists(path))

        reopened = SqliteLedger(path)
        check("chain verifies from disk alone", reopened.verify())
        check("seq order preserved across reopen",
              [r.seq for r in reopened.receipts] == [0, 1, 2])
        check("for_run filters after reopen",
              [r.result for r in reopened.for_run("demo-1")]
              == ["executed", "compensated"])
        r = reopened.append(run_id="demo-3", mandate_id="m1", action="read",
                            resource="ticket:42", amount=None,
                            before_hash=state_hash({"status": "open"}),
                            after_hash=state_hash({"status": "open"}),
                            result="executed")
        check("seq continues after reopen", r.seq == 3)
        check("ledger verifies after post-reopen append", reopened.verify())
        reopened.close()

    print("RESULT:", "FAIL" if FAILURES else "PASS")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
