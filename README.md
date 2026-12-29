# mandate-chain

**Intent-bound, attenuating delegation chains for AI agents.**

A human issues a signed mandate. An agent may delegate it — but only
narrower. Every external action is gated on a verified chain, recorded in
a hash-chained receipt ledger, and compensated in reverse order when a
run fails. Irreversible actions are held until a human confirms.

Pure Python, standard library only by default. No dependencies
(Ed25519 signing is an optional extra, below).

## The problem

Agents inherit their parent's full authority, and sub-agents inherit the
parent's. Claude Code's own docs state subagents inherit the parent
session's permission rules; when the parent is in `bypassPermissions`,
that mode cannot be overridden for subagents
(github.com/anthropics/claude-code#20264). In the community, the same
story repeats: *"once a message is sent, there's no way to take it back"*
(r/AI_Agents), *"approval fatigue"* after the 15th prompt (r/LocalLLaMA),
and sub-agents that "have all the same access the parent did, including
Slack, GitHub, and everything else" (Builder.io).

Meanwhile, every framework treats these as separate features:

| Concern | Existing answer | What's missing |
|---|---|---|
| Authorization | OAuth scopes, policy engines (Cerbos, Auth0) | No monotonic narrowing across *delegation hops*, no intent binding |
| Undo | File snapshots (`agent-undo`, `agent-rollback`), sagas | No mandate gate, no reversibility classes, no external-change guard |
| Receipts | Observability traces (LangSmith, AgentOps) | Not hash-chained evidence tied to an authorization chain |
| Payments | `x402`, ERC-7710 mandates, Alter (YC), Vernot | Commerce only — not general external actions |

`mandate-chain` is the missing layer that combines all three: **the
mandate chain decides *whether* an action may run; the receipt ledger
proves *what* ran; the compensation registry undoes it.**

## Quickstart

```bash
pip install mandate-chain   # or: pip install -e .
mandate-chain demo
```

```python
from mandate_chain import issue, delegate, verify_chain, Executor, Registry, ActionSpec, Reversibility, Ledger

ALICE, ORCH = b"alice-key", b"orchestrator-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}

root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["read", "refund", "send"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600, max_depth=2, allow_redelegation=True)

# Narrowing only: no 'send', one customer, half the budget, no redelegation.
child = delegate(root, key=ORCH, subject="support-agent",
                 intent="refund customer 7", actions=["refund"],
                 resources=["customer:7"], scopes=["support"], max_amount=50.0)

leaf = verify_chain([root, child], keys=KEYS)  # offline, no trust in transport

reg = Registry()
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        execute=lambda ctx: ..., compensate=lambda ctx, r: ...))
ex = Executor(reg, Ledger())
ex.execute(run_id="t42", chain=[root, child], keys=KEYS, action="refund",
           resource="customer:7", ctx={"customer:7": {"balance": 0.0}}, amount=25.0)
ex.rollback("t42", ctx=ctx, keys=KEYS)  # compensates in reverse order
```

## Signing

The default is HMAC-SHA256 with shared `key=` / `keys=` bytes, as above.
For asymmetric signatures — an issuer signs, anyone with the public key
verifies — pass a signer object instead. The mandate model does not
change: `issue()` / `delegate()` accept exactly one of `key=` or
`signer=`, and `verify_chain()` accepts exactly one of `keys=` or
`verifiers=`, whose values may be `bytes` (HMAC) or
`Signer`/`Verifier` objects:

```python
from mandate_chain import HmacSigner, issue, verify_chain

root = issue(signer=HmacSigner(ALICE, public_id="alice"), issuer="alice", …)
leaf = verify_chain([root], verifiers={"alice": HmacSigner(ALICE)})
# …or, equivalently: verify_chain([root], keys={"alice": HmacSigner(ALICE)})
```

Ed25519 is available with the optional extra (`pip install
'mandate-chain[ed25519]'`); the default install stays stdlib-only:

```python
from mandate_chain import Ed25519Signer, Ed25519Verifier, issue, verify_chain

root = issue(signer=Ed25519Signer(private_pem), issuer="alice", …)
leaf = verify_chain([root], verifiers={"alice": Ed25519Verifier(public_pem)})
```

An `Ed25519Signer` can also verify its own signatures (it derives the
public key from the private key). `Executor`, `Gate`, and `Guard`
work unchanged with Ed25519 chains: pass verifier objects inside
their existing `keys=` argument.

## Integrating with an existing agent

An existing agent can adopt mandate-chain without rewriting its tools.
First, discover what the agent can do and draft a mandate for human
review — a draft grants nothing and is never signed:

```python
from mandate_chain import (
    discover_tools, draft_mandate, draft_to_issue_kwargs, issue,
    Guard, Registry, Ledger, ActionSpec, Reversibility,
)

tools = discover_tools([read_ticket, refund, send_email])  # dicts, callables, or objects
draft = draft_mandate(tools, issuer="alice", subject="orchestrator",
                      intent="resolve support ticket #42")
# Human reviews and edits the draft (actions, resources, amount, TTL),
# then issues the real mandate:
root = issue(key=ALICE, **draft_to_issue_kwargs(draft))

reg = Registry()
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        execute=..., compensate=...))
guard = Guard(reg, Ledger(), KEYS, chain=[root])
guard.call("refund", "customer:7", ctx, amount=25.0, run_id="t42")
guard.rollback("t42", ctx)  # compensates in reverse order
```

`guarded_tool(spec, ...)` is the one-shot equivalent for a single
registered action. See `examples/guard_demo.py` for a complete run.

## Durable ledger

`SqliteLedger` is a drop-in replacement for `Ledger` backed by a SQLite
file (stdlib `sqlite3` only). It has the same surface — `append(...)`,
`verify()`, `for_run(run_id)`, `.receipts`, `.path` — and computes
receipt hashes identically, so receipts migrate between backends. The
chain survives restarts and verifies from disk alone:

```python
from mandate_chain import SqliteLedger

led = SqliteLedger("ledger.db")
led.append(run_id="t42", mandate_id="...", action="refund",
           resource="customer:7", amount=25.0,
           before_hash="...", after_hash="...", result="executed")
led.close()

reopened = SqliteLedger("ledger.db")  # seq and chain tip recovered
assert reopened.verify()
```

`Executor` works unchanged with `SqliteLedger`. Note: durability covers
receipt evidence, not live state — `Executor._runs` is in-memory, so a
restart preserves what happened and whether it verifies, but rollback
requires a live Executor. See `examples/sqlite_demo.py`.

## Guarantees

- **Monotonic narrowing** — actions, resources, scopes, amount, expiry,
  and depth can only shrink at each delegation hop (`WidenedAuthority`).
- **Offline verification** — a third party with the issuers' keys can
  verify the whole chain without trusting who carried it.
- **Revocation & expiry** — per-mandate, checked on every action.
- **Irreversible hold** — `IRREVERSIBLE` actions refuse to run without
  explicit `confirm=True`; the hold itself is receipted.
- **Guarded compensation** — if the resource changed externally since
  the action, compensation is skipped and escalated, never overwrites
  someone else's write.
- **Tamper-evident ledger** — hash-chained receipts; `Ledger.verify()`
  detects any edit.

## What this is not

- Not a model guardrail. A mandate bounds *authority*, not *judgment*.
- Not a full IAM system. No user management, no IdP.
- HMAC is the stdlib-only default and uses symmetric demo keys — do not
  use HMAC keys you cannot distribute safely. For asymmetric signing,
  use Ed25519 via the optional `cryptography` extra (see Signing).
- Not a production multi-tenant store. The default `Ledger` is
  in-memory / JSONL; `SqliteLedger` adds durable, single-writer SQLite
  persistence, but neither is a multi-tenant store.

## Development

```bash
python3 -m unittest discover -s tests -v   # 84 tests, stdlib only (Ed25519 tests skip without the extra)
python3 -m mandate_chain                   # demo
PYTHONPATH=. python3 examples/support_agent.py
PYTHONPATH=. python3 examples/sqlite_demo.py
```

## Research

`RESEARCH.md` documents the pre-build sweep: ~1,000 GitHub search hits
screened across 8 candidate wedges, the closest existing projects, and
community evidence — including the honest verdict that fragments exist
but no unified, framework-agnostic library does.

## License

MIT
