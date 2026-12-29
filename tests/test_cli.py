import json
import os
import subprocess
import sys
import tempfile
import unittest

from mandate_chain import Ledger, delegate, issue

ALICE, ORCH = b"alice-key", b"orch-key"


def run_cli(*args, cwd=None):
    return subprocess.run(
        [sys.executable, "-m", "mandate_chain", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=60,
    )


def make_chain():
    root = issue(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve ticket",
        actions=["read", "refund", "send"],
        resources=["ticket:1", "customer:1"],
        scopes=["support"],
        max_amount=100.0,
        ttl=3600,
        max_depth=2,
        allow_redelegation=True,
    )
    child = delegate(
        root,
        key=ORCH,
        subject="support-agent",
        intent="refund customer 1",
        actions=["refund"],
        resources=["customer:1"],
        scopes=["support"],
        max_amount=50.0,
    )
    return [root, child]


def write_chain_and_keys(directory):
    chain_path = os.path.join(directory, "chain.json")
    keys_path = os.path.join(directory, "keys.json")
    with open(chain_path, "w", encoding="utf-8") as fh:
        json.dump([m.to_dict() for m in make_chain()], fh)
    with open(keys_path, "w", encoding="utf-8") as fh:
        json.dump({"alice": "alice-key", "orchestrator": "orch-key"}, fh)
    return chain_path, keys_path


def make_ledger(directory, count=3):
    path = os.path.join(directory, "ledger.jsonl")
    ledger = Ledger(path=path)
    for i in range(count):
        ledger.append(
            run_id=f"r{i}",
            mandate_id=f"m{i}",
            action="refund",
            resource="customer:1",
            amount=25.0,
            before_hash="b" * 64,
            after_hash="a" * 64,
            result="executed",
        )
    return path


class VerifyLedgerTests(unittest.TestCase):
    def test_verify_ledger_good_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            path = make_ledger(d, count=3)
            proc = run_cli("verify-ledger", path)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ledger OK: 3 receipts", proc.stdout)

    def test_verify_ledger_empty_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "empty.jsonl")
            open(path, "w", encoding="utf-8").close()
            proc = run_cli("verify-ledger", path)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("ledger OK: 0 receipts", proc.stdout)

    def test_verify_ledger_tampered_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            path = make_ledger(d, count=3)
            with open(path, encoding="utf-8") as fh:
                lines = fh.readlines()
            receipt = json.loads(lines[1])
            receipt["amount"] = 999.0  # hash no longer matches
            lines[1] = json.dumps(receipt, sort_keys=True) + "\n"
            with open(path, "w", encoding="utf-8") as fh:
                fh.writelines(lines)
            proc = run_cli("verify-ledger", path)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("invalid receipt at index 1", proc.stderr)

    def test_verify_ledger_missing_file_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            proc = run_cli("verify-ledger", os.path.join(d, "nope.jsonl"))
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(proc.stderr.strip())

    def test_verify_ledger_malformed_jsonl_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "bad.jsonl")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("{not json\n")
            proc = run_cli("verify-ledger", path)
            self.assertNotEqual(proc.returncode, 0)
            self.assertTrue(proc.stderr.strip())


class VerifyChainTests(unittest.TestCase):
    def test_verify_chain_good_exit_0(self):
        with tempfile.TemporaryDirectory() as d:
            chain_path, keys_path = write_chain_and_keys(d)
            proc = run_cli("verify-chain", chain_path, "--keys", keys_path)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("chain OK: leaf support-agent", proc.stdout)

    def test_verify_chain_tampered_signature_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            chain_path, keys_path = write_chain_and_keys(d)
            with open(chain_path, encoding="utf-8") as fh:
                data = json.load(fh)
            sig = data[1]["signature"]
            data[1]["signature"] = ("0" if sig[0] != "0" else "1") + sig[1:]
            with open(chain_path, "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            proc = run_cli("verify-chain", chain_path, "--keys", keys_path)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("BadSignature", proc.stderr)

    def test_verify_chain_missing_file_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            chain_path, keys_path = write_chain_and_keys(d)
            missing = os.path.join(d, "missing.json")
            for args in (
                ("verify-chain", missing, "--keys", keys_path),
                ("verify-chain", chain_path, "--keys", missing),
            ):
                with self.subTest(args=args):
                    proc = run_cli(*args)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertTrue(proc.stderr.strip())

    def test_verify_chain_bad_keys_exit_nonzero(self):
        with tempfile.TemporaryDirectory() as d:
            chain_path, _ = write_chain_and_keys(d)
            for payload in ("{not json", '{"alice": 42}', '["alice"]'):
                with self.subTest(payload=payload):
                    keys_path = os.path.join(d, "keys.json")
                    with open(keys_path, "w", encoding="utf-8") as fh:
                        fh.write(payload)
                    proc = run_cli("verify-chain", chain_path, "--keys", keys_path)
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertTrue(proc.stderr.strip())


class DispatchTests(unittest.TestCase):
    def test_no_args_still_demo(self):
        proc = run_cli()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("chain OK", proc.stdout)

    def test_demo_subcommand(self):
        proc = run_cli("demo")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("chain OK", proc.stdout)

    def test_unknown_subcommand_exit_2(self):
        proc = run_cli("frobnicate")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
