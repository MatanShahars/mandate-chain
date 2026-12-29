"""Command-line demo and chain verification."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any, cast

from .executor import ActionSpec, Executor, Registry, Reversibility
from .ledger import Ledger, Receipt
from .mandate import Mandate, MandateError, delegate, issue, verify_chain

ALICE = b"alice-root-key"
ORCH = b"orchestrator-key"
SUPPORT = b"support-key"


def demo() -> int:
    root = issue(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve support ticket #42",
        actions=["read_ticket", "refund", "send_email"],
        resources=["ticket:42", "customer:7", "inbox"],
        scopes=["support"],
        max_amount=100.0,
        ttl=600,
        max_depth=2,
        allow_redelegation=True,
    )
    child = delegate(
        root,
        key=ORCH,
        subject="support-agent",
        intent="refund customer 7 for ticket 42",
        actions=["read_ticket", "refund"],
        resources=["ticket:42", "customer:7"],
        scopes=["support"],
        max_amount=50.0,
        allow_redelegation=False,
    )
    leaf = verify_chain(
        [root, child],
        keys={"alice": ALICE, "orchestrator": ORCH, "support-agent": SUPPORT},
    )
    print(
        f"chain OK: root {root.id[:8]} -> leaf {leaf.id[:8]} "
        f"(actions={sorted(leaf.actions)}, max_amount={leaf.max_amount})"
    )

    ctx: dict[str, Any] = {
        "ticket:42": {"status": "open"},
        "customer:7": {"balance": 0.0},
    }

    def do_refund(c: dict[str, Any]) -> float:
        c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
        return 25.0

    def undo_refund(c: dict[str, Any], amount: object) -> None:
        c["customer:7"]["balance"] = round(
            c["customer:7"]["balance"] - cast(float, amount), 2
        )

    def do_send(c: dict[str, Any]) -> bool:
        c["inbox"] = {"sent": True}
        return True

    reg = Registry()
    reg.register(
        ActionSpec("refund", Reversibility.COMPENSABLE, do_refund, undo_refund)
    )
    reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, do_send))
    ex = Executor(reg, Ledger())

    ex.execute(
        run_id="r1",
        chain=[root, child],
        keys={"alice": ALICE, "orchestrator": ORCH},
        action="refund",
        resource="customer:7",
        ctx=ctx,
        amount=25.0,
    )
    print(f"refund executed: balance={ctx['customer:7']['balance']}")
    print(
        f"rollback: {ex.rollback('r1', ctx=ctx, keys={'alice': ALICE, 'orchestrator': ORCH})}"
        f" balance={ctx['customer:7']['balance']}"
    )

    try:
        # send_email is in the root mandate only (child was narrowed to
        # read_ticket/refund), so the irreversible hold is exercised on
        # the root chain.
        ex.execute(
            run_id="r2",
            chain=[root],
            keys={"alice": ALICE},
            action="send_email",
            resource="inbox",
            ctx=ctx,
        )
    except Exception as exc:  # IrreversibleHold expected
        print(f"send_email held (irreversible, needs confirm): {type(exc).__name__}")
    print(f"ledger valid: {ex.ledger.verify()} receipts={len(ex.ledger.receipts)}")
    return 0


def _load_receipts(path: str) -> list[Receipt]:
    """Load a JSONL ledger mirror written by ``Ledger(path=...)``."""
    receipts: list[Receipt] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            if not line.strip():
                continue
            data = json.loads(line)
            if not isinstance(data, dict):
                raise ValueError(f"line {lineno}: receipt must be a JSON object")
            try:
                receipts.append(Receipt(**data))
            except TypeError as exc:
                raise ValueError(f"line {lineno}: invalid receipt: {exc}") from exc
    return receipts


def _first_bad_receipt_index(receipts: list[Receipt]) -> int | None:
    """First index failing ``Ledger.verify()``'s checks, or None.

    ``Ledger.verify()`` returns only a bool, so re-walk the chain here
    (same seq / prev_hash / hash recomputation) to name the failing
    receipt for operators.
    """
    prev = "0" * 64
    for i, r in enumerate(receipts):
        if r.seq != i or r.prev_hash != prev:
            return i
        payload = json.dumps(
            {k: v for k, v in asdict(r).items() if k != "hash"},
            sort_keys=True,
            default=str,
        ).encode()
        if hashlib.sha256(payload).hexdigest() != r.hash:
            return i
        prev = r.hash
    return None


def _verify_ledger(path: str) -> int:
    try:
        receipts = _load_receipts(path)
    except OSError as exc:
        print(f"verify-ledger: {path}: {exc}", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
        print(f"verify-ledger: {path}: {exc}", file=sys.stderr)
        return 1
    bad = _first_bad_receipt_index(receipts)
    if bad is not None:
        print(f"verify-ledger: invalid receipt at index {bad}", file=sys.stderr)
        return 1
    # Belt and braces: confirm against Ledger.verify() itself.
    ledger = Ledger()
    ledger.receipts = list(receipts)
    ledger._last_hash = receipts[-1].hash if receipts else "0" * 64
    if not ledger.verify():
        print("verify-ledger: ledger verification failed", file=sys.stderr)
        return 1
    print(f"ledger OK: {len(receipts)} receipts")
    return 0


def _load_keys(path: str) -> dict[str, bytes]:
    """Load an issuer -> key mapping from a JSON file.

    Values are raw key strings, encoded as UTF-8 (the HMAC demo-key
    convention). No base64 decoding or auto-detection.
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("keys file must be a JSON object mapping issuer -> key")
    keys: dict[str, bytes] = {}
    for issuer, value in data.items():
        if not isinstance(value, str):
            raise ValueError(
                f"key for issuer {issuer!r} must be a string, "
                f"got {type(value).__name__}"
            )
        keys[issuer] = value.encode("utf-8")
    return keys


def _verify_chain(path: str, keys_path: str) -> int:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise ValueError("chain file must be a JSON array of mandate objects")
        chain = [Mandate.from_dict(d) for d in data]
    except OSError as exc:
        print(f"verify-chain: {path}: {exc}", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
        print(f"verify-chain: {path}: {exc}", file=sys.stderr)
        return 1
    try:
        keys = _load_keys(keys_path)
    except OSError as exc:
        print(f"verify-chain: {keys_path}: {exc}", file=sys.stderr)
        return 1
    except (json.JSONDecodeError, ValueError, TypeError, KeyError) as exc:
        print(f"verify-chain: {keys_path}: {exc}", file=sys.stderr)
        return 1
    try:
        leaf = verify_chain(chain, keys=keys)
    except MandateError as exc:
        print(f"verify-chain: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(f"chain OK: leaf {leaf.subject} ({leaf.id[:8]})")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mandate-chain",
        description="Verify mandate chains and receipt ledgers. "
        "Run with no arguments for the demo.",
    )
    sub = parser.add_subparsers(dest="command")

    p_demo = sub.add_parser("demo", help="run the built-in demo")
    p_demo.set_defaults(func=lambda _args: demo())

    p_ledger = sub.add_parser("verify-ledger", help="verify a JSONL ledger file")
    p_ledger.add_argument("path", help="JSONL ledger file (Ledger(path=...) mirror)")
    p_ledger.set_defaults(func=lambda args: _verify_ledger(args.path))

    p_chain = sub.add_parser("verify-chain", help="verify a mandate chain JSON file")
    p_chain.add_argument("path", help="JSON array of mandate objects")
    p_chain.add_argument(
        "--keys", required=True, help="JSON object mapping issuer -> UTF-8 key string"
    )
    p_chain.set_defaults(func=lambda args: _verify_chain(args.path, args.keys))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return demo()
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:
        # argparse exits 0 for --help and 2 for usage errors; keep the
        # main() -> int contract instead of propagating SystemExit.
        return int(exc.code) if isinstance(exc.code, int) else 0
    func = getattr(args, "func", None)
    if not callable(func):
        # Bare invocation was handled above; unreachable, but keep safe.
        return 2
    return func(args)


if __name__ == "__main__":
    raise SystemExit(main())
