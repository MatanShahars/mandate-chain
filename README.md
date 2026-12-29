# mandate-chain

**Intent-bound, attenuating delegation chains for AI agents.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

A human issues a signed mandate. An agent may delegate it — but only
narrower. Every external action is gated on a verified chain, recorded
in a hash-chained receipt ledger, and compensated in reverse order
when a run fails. Irreversible actions are held until a human confirms.

Pure Python, standard library only by default. No runtime dependencies
(Ed25519 signing is an optional extra, see [Signing](#signing)).

## What it is

`mandate-chain` is the authorization, evidence, and undo layer for
agent delegation:

- **The mandate chain decides *whether* an action may run.** A signed
  mandate grants actions, resources, scopes, a maximum amount, an
  expiry, and a maximum delegation depth. Delegation can only narrow
  each of these; widening raises `WidenedAuthority`.
- **The receipt ledger proves *what* ran.** Every executed, held,
  failed, or compensated step appends a hash-chained receipt that
  links to the previous receipt's hash, so editing history breaks
  verification.
- **The compensation registry undoes it.** Reversible and compensable
  actions declare a corrective action up front. Rollback runs
  compensations in reverse order of execution, and skips — rather
  than overwriting — a resource that changed externally since the
  action ran.

## Who it is for

- **Human principals** who want to grant an agent authority for one
  task, with a cap on amount, actions, and how far the grant may be
  delegated.
- **Orchestrators and sub-agents** that delegate work and need a
  guarantee that a sub-agent can never receive more authority than
  its parent had.
- **Existing agents** that already have tools. The `Guard` adapter
  and tool discovery let you discover what an agent can do, draft a
  mandate for human review, and guard tool calls — without rewriting
  the tools.

## The problem

Agents routinely inherit their parent's full authority, and sub-agents
inherit the parent's. A permission granted for one task silently
becomes permission for everything the agent can reach, including
irreversible actions such as sending messages or moving money. Once
an external action runs, there is no reliable answer to "was this
allowed?", "what exactly happened?", or "how do we undo it?".

Approval prompts do not solve this: asking a human to confirm every
step creates approval fatigue, while blanket permission removes the
check entirely. What is missing is a grant that is *bound to an
intent*, *attenuates at every delegation hop*, and is *checked
offline* against signed evidence before any external action runs.
That is what a mandate chain provides.

## How it works

```
  Human principal
       │  issue()                signed root mandate (depth 0)
       ▼
  Orchestrator ──delegate()──▶ Sub-agent      narrowing only, every hop
       │                        (depth +1, max_depth unchanged)
       ▼
  verify_chain()               offline check: signatures, parent links,
                               depth, expiry, revocation, narrowing
       ▼
  Gate.authorize()             leaf mandate only: action, resource,
                               amount, expiry, revocation
       ▼
  Executor / Registry          ActionSpec declares reversibility;
                               irreversible actions held until confirm=True
       ▼
  Ledger / SqliteLedger        hash-chained receipts (executed, held,
                               failed, compensated, ...)
       ▼
  rollback()                   compensations in reverse order; a step
                               whose resource changed externally is
                               skipped and escalated, never overwritten
```

### Mandate lifecycle

1. A human issues a **root mandate** with `issue()`: issuer, subject,
   intent, allowed actions and resources, scopes, `max_amount`,
   expiry (`ttl` or an explicit `expires_at`), `max_depth`, and
   whether redelegation is allowed. The root is signed.
2. The subject may `delegate()` to a sub-agent. The child is signed
   by the parent's subject and linked by `parent_id`. The child may
   only narrow (see the table below); it is never broader than the
   parent.
3. Before any action runs, `verify_chain()` checks the whole chain
   offline: every signature, parent links, issuer/subject continuity,
   depth increments, `max_depth` consistency, expiry, revocation, and
   narrowing at every hop. It returns the leaf mandate.
4. `Gate.authorize()` checks one action against the **leaf** mandate
   only: the action and resource must be listed, and the amount must
   not exceed the leaf's `max_amount`. Anything else raises
   `IntentMismatch`.
5. `Executor.execute()` runs the registered `ActionSpec`, snapshots
   the resource before and after, and appends a receipt. If the step
   raises, the receipt records `failed` and the run's earlier steps
   are unwound in reverse order before the error propagates.
6. `rollback()` compensates a run's completed steps in reverse order.
   A step is skipped (receipted as `compensation-skipped`) if the
   resource no longer matches the recorded after-state — someone else
   changed it, and compensation must not overwrite their write. A
   compensation that raises is receipted as `compensation-failed`,
   unwinding continues, and `CompensationError` is raised at the end.

### Narrowing rules

Every delegation hop must satisfy all of these, checked both by
`delegate()` and again by `verify_chain()`:

| Field | Rule |
|---|---|
| `actions` | Child set ⊆ parent set |
| `resources` | Child set ⊆ parent set |
| `scopes` | Child set ⊆ parent set |
| `max_amount` | Child ≤ parent; if the parent is bounded, the child must also be bounded |
| `expires_at` | Child expiry ≤ parent expiry |
| `depth` | Child depth = parent depth + 1; never beyond `max_depth` |
| `max_depth` | Unchanged along the whole chain |
| `allow_redelegation` | The root may delegate once. Hops from depth ≥ 1 require the parent to allow redelegation; a child inherits the parent's flag when omitted |

`intent`, `actions`, and `resources` must be non-empty at issue and
delegate time. An unbounded root (`max_amount=None`) may be bounded
by a child.

### Reversibility classes

Each `ActionSpec` declares one, up front:

- `Reversibility.REVERSIBLE` — a true inverse exists; compensation
  restores the prior state. Requires a `compensate` callable.
- `Reversibility.COMPENSABLE` — no inverse, but a corrective action
  exists (refund, retraction, correction notice). Requires a
  `compensate` callable.
- `Reversibility.IRREVERSIBLE` — no compensation exists (email sent,
  payment settled). Must not define `compensate`. Without
  `confirm=True`, `Executor.execute()` does not run it: it appends a
  `held` receipt and raises `IrreversibleHold`. Re-run with
  `confirm=True` to proceed.

### Ledger

`Ledger` is in-memory and optionally mirrors each receipt to a JSONL
file (`Ledger(path=...)`); the mirror is write-only and is not
reloaded on open. `SqliteLedger` is the durable alternative — see
[Durable ledger](#durable-ledger). Both hash receipts identically:
the canonical JSON of the receipt (excluding its own hash) is
SHA-256 hashed, and each receipt's `prev_hash` is the previous
receipt's hash. `verify()` re-checks sequence, linkage, and hashes.

## Install

```bash
pip install -e .          # stdlib only, no runtime dependencies
python3 -m mandate_chain  # demo
mandate-chain demo        # same demo via the console script
```

For Ed25519 signing, install the optional extra instead:

```bash
pip install -e '.[ed25519]'
```

## Quickstart

Discover what the agent can do, draft a mandate for human review,
issue the real mandate, then run guarded actions and roll back:

```python
from mandate_chain import (
    ActionSpec, Guard, IrreversibleHold, Ledger, Registry,
    Reversibility, discover_tools, draft_mandate,
    draft_to_issue_kwargs, issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def read_ticket(ctx):
    """Read support ticket #42."""
    return ctx["ticket:42"]


def refund(ctx):
    """Refund customer 7 by 25.0."""
    ctx["customer:7"]["balance"] = round(ctx["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def send_email(ctx):
    """Email customer 7 (irreversible)."""
    ctx["inbox"] = {"sent": True}
    return True


# 1. Discovery: what can the agent do? (dicts, callables, or objects)
tools = discover_tools([read_ticket, refund, send_email])

# 2. Unsigned draft for human review — grants nothing, signs nothing.
draft = draft_mandate(
    tools, issuer="alice", subject="orchestrator",
    intent="resolve support ticket #42", scopes=["support"],
)
assert draft["status"] == "draft"
assert "signature" not in draft and "id" not in draft
assert "expires_at" not in draft

# 3. Human review: the draft proposes tool:<name> resources. Replace
#    them with the real resources this task may touch, and cap the
#    amount. Only then issue the real, signed mandate.
draft["resources"] = ["ticket:42", "customer:7", "inbox"]
draft["max_amount"] = 100.0
root = issue(key=ALICE, **draft_to_issue_kwargs(draft))
assert root.signature


def do_read(c):
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


reg = Registry()
reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE, do_read, undo_read))
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE, refund, undo_refund))
reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, send_email))

guard = Guard(reg, Ledger(), KEYS, chain=[root])
ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}

guard.call("read_ticket", "ticket:42", ctx, run_id="demo-1")
guard.call("refund", "customer:7", ctx, amount=25.0, run_id="demo-1")
assert ctx["customer:7"]["balance"] == 25.0

# Irreversible actions are held until a human confirms.
try:
    guard.call("send_email", "inbox", ctx, run_id="demo-2")
    raise AssertionError("send_email should have been held")
except IrreversibleHold:
    pass
assert "inbox" not in ctx

# Rollback compensates in reverse order of execution.
compensated = guard.rollback("demo-1", ctx)
assert compensated == ["refund", "read_ticket"]
assert ctx["customer:7"]["balance"] == 0.0
assert "viewed" not in ctx["ticket:42"]
assert guard.ledger.verify()
print("quickstart ok:", compensated)
```

`Guard` holds the registry, ledger, keys, and chain, and delegates
all authorization and compensation semantics to `Executor`. For a
single one-shot call, use `guarded_tool(spec, ...)`; without an
explicit `executor=` it builds an ephemeral ledger that is discarded,
so rollback is only possible through a `Guard` or a passed-in
executor. A `Guard` is fail-closed: missing keys or a missing chain
surface as `BadSignature` / `BrokenChain` at call time. See
`examples/guard_demo.py` for the complete version, including a denied
unlisted action.

## Direct execution with Executor

`Executor` is the lower-level API under `Guard`. Issue a root,
delegate a narrower child, verify the chain, execute, and roll back:

```python
from mandate_chain import (
    ActionSpec, Executor, Ledger, Registry, Reversibility,
    delegate, issue, verify_chain,
)

ALICE, ORCH = b"alice-key", b"orchestrator-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}

root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["read", "refund", "send"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600, max_depth=2,
             allow_redelegation=True)

# Narrowing only: no 'send', one customer, half the budget.
child = delegate(root, key=ORCH, subject="support-agent",
                 intent="refund customer 7", actions=["refund"],
                 resources=["customer:7"], scopes=["support"],
                 max_amount=50.0)

leaf = verify_chain([root, child], keys=KEYS)  # offline, no trust in transport
assert leaf is child


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


ctx = {"customer:7": {"balance": 0.0}}
reg = Registry()
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
ex = Executor(reg, Ledger())

ex.execute(run_id="t42", chain=[root, child], keys=KEYS, action="refund",
           resource="customer:7", ctx=ctx, amount=25.0)
assert ctx["customer:7"]["balance"] == 25.0

assert ex.rollback("t42", ctx=ctx, keys=KEYS) == ["refund"]
assert ctx["customer:7"]["balance"] == 0.0
assert ex.ledger.verify()
print("executor ok")
```

`verify_chain()` returns the leaf mandate and raises a specific
`MandateError` subclass (`BadSignature`, `BrokenChain`,
`ExpiredMandate`, `RevokedMandate`, `WidenedAuthority`,
`DepthExceeded`, `RedelegationForbidden`, `IntentMismatch`) on the
first problem found. `Executor.rollback()` consumes the run's
recorded state, so it must be called on the same live `Executor`
that ran the steps; the `keys` argument is accepted for symmetry but
rollback does not re-verify the chain.

## Signing

The default is HMAC-SHA256 with shared `key=` / `keys=` bytes, as in
the examples above. Signatures are pluggable: the mandate model does
not change — a mandate still carries an opaque `signature` string
over canonical JSON. `issue()` / `delegate()` accept exactly one of
`key=` or `signer=`; `verify_chain()` accepts exactly one of
`keys=` or `verifiers=`, whose values may be `bytes` (HMAC) or
`Signer` / `Verifier` objects. The mapping key is authoritative;
`public_id` on a signer is convenience metadata.

With `HmacSigner`:

```python
from mandate_chain import HmacSigner, delegate, issue, verify_chain

ALICE, ORCH = b"alice-key", b"orchestrator-key"
alice = HmacSigner(ALICE, public_id="alice")
orch = HmacSigner(ORCH, public_id="orchestrator")

root = issue(signer=alice, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["read", "refund"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600, max_depth=2,
             allow_redelegation=True)
child = delegate(root, signer=orch, subject="support-agent",
                 intent="refund customer 7", actions=["refund"],
                 resources=["customer:7"], scopes=["support"],
                 max_amount=50.0)

leaf = verify_chain([root, child],
                    verifiers={"alice": alice, "orchestrator": orch})
assert leaf is child

# Equivalent: signer objects inside the legacy keys= mapping.
# Bytes and signer objects may be mixed in one mapping.
assert verify_chain([root, child],
                    keys={"alice": ALICE, "orchestrator": orch}) is child
print("hmac signer ok")
```

For asymmetric signatures — an issuer signs, anyone holding the
public key verifies — use Ed25519 via the optional `cryptography`
extra. `Ed25519Signer` takes a private key in PEM form and
`Ed25519Verifier` a public key in PEM form; a signer can also verify
its own signatures, because it derives the public key from the
private key:

```python
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding, NoEncryption, PrivateFormat, PublicFormat,
)
from mandate_chain import (
    Ed25519Signer, Ed25519Verifier, delegate, issue, verify_chain,
)


def keypair_pems():
    private = Ed25519PrivateKey.generate()
    priv_pem = private.private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, NoEncryption())
    pub_pem = private.public_key().public_bytes(
        Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    return priv_pem, pub_pem


alice_priv, alice_pub = keypair_pems()
orch_priv, orch_pub = keypair_pems()

root = issue(signer=Ed25519Signer(alice_priv), issuer="alice",
             subject="orchestrator", intent="resolve ticket #42",
             actions=["read", "refund"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600, max_depth=2,
             allow_redelegation=True)
child = delegate(root, signer=Ed25519Signer(orch_priv),
                 subject="support-agent", intent="refund customer 7",
                 actions=["refund"], resources=["customer:7"],
                 scopes=["support"], max_amount=50.0)

leaf = verify_chain([root, child],
                    verifiers={"alice": Ed25519Verifier(alice_pub),
                               "orchestrator": Ed25519Verifier(orch_pub)})
assert leaf is child
assert Ed25519Signer(alice_priv).public_id == Ed25519Verifier(alice_pub).public_id
print("ed25519 ok")
```

Without the extra, constructing an Ed25519 signer or verifier raises
`CryptographyUnavailable`. `Executor`, `Gate`, and `Guard` work
unchanged with Ed25519 chains — they accept only `keys=`, so pass
verifier (or signer) objects inside that mapping.

## Durable ledger

`SqliteLedger` is a drop-in replacement for `Ledger`, backed by a
SQLite file using only the standard library `sqlite3`. It has the
same surface — `append(...)`, `verify()`, `for_run(run_id)`,
`.receipts`, `.path` — plus `close()` and context-manager support,
and computes receipt hashes identically, so receipts verify across
backends. The chain survives restarts and verifies from disk alone:

```python
import os
import tempfile

from mandate_chain import SqliteLedger
from mandate_chain.ledger import state_hash

with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "ledger.db")

    led = SqliteLedger(path)
    led.append(run_id="demo-1", mandate_id="m1", action="refund",
               resource="customer:7", amount=25.0,
               before_hash=state_hash({"balance": 0.0}),
               after_hash=state_hash({"balance": 25.0}),
               result="executed")
    led.append(run_id="demo-1", mandate_id="m1", action="send_email",
               resource="inbox", amount=None,
               before_hash=state_hash({}), after_hash=state_hash({}),
               result="held")
    assert led.verify()
    assert [r.seq for r in led.receipts] == [0, 1]
    led.close()

    reopened = SqliteLedger(path)
    assert reopened.verify()  # chain recovered from disk alone
    assert [r.seq for r in reopened.receipts] == [0, 1]
    assert [r.result for r in reopened.for_run("demo-1")] == ["executed", "held"]

    r = reopened.append(run_id="demo-2", mandate_id="m1", action="read",
                        resource="ticket:42", amount=None,
                        before_hash=state_hash({"status": "open"}),
                        after_hash=state_hash({"status": "open"}),
                        result="executed")
    assert r.seq == 2  # sequence continues after reopen
    assert reopened.verify()
    reopened.close()
print("sqlite ledger ok")
```

`Executor` works unchanged with `SqliteLedger` (it uses the same
`append` surface). Note: durability covers receipt *evidence*, not
live state — `Executor._runs` is in-memory, so a restart preserves
what happened and whether it verifies, but rollback requires the
live `Executor` that ran the steps. `SqliteLedger` is single-writer
(one instance per thread/process); it is not a multi-tenant store.
See `examples/sqlite_demo.py`.

## API reference

All names below are exported from `mandate_chain`. Signatures are
shown exactly as defined.

### Mandates

| Name | Signature | Purpose |
|---|---|---|
| `issue` | `issue(*, key=None, signer=None, issuer, subject, intent, actions, resources, scopes=(), max_amount=None, expires_at=None, ttl=3600.0, max_depth=1, allow_redelegation=False)` | Issue a signed root mandate (depth 0). Exactly one of `key=` or `signer=`. |
| `delegate` | `delegate(parent, *, key=None, signer=None, subject, intent, actions, resources, scopes=(), max_amount=None, expires_at=None, ttl=3600.0, allow_redelegation=None)` | Delegate `parent`'s authority, narrowed only. Exactly one of `key=` or `signer=`. |
| `verify_chain` | `verify_chain(chain, *, keys=None, verifiers=None, now=None, revoked=())` | Verify a chain offline; returns the leaf `Mandate`. Exactly one of `keys=` or `verifiers=`; values are `bytes` or signer/verifier objects. |
| `Mandate` | frozen dataclass: `id, issuer, subject, intent, actions, resources, scopes, max_amount, expires_at, depth, max_depth, allow_redelegation, parent_id, signature` | A signed mandate. `to_dict()` / `from_dict()` for serialization. |
| Exceptions | `MandateError`, `BadSignature`, `BrokenChain`, `DepthExceeded`, `ExpiredMandate`, `IntentMismatch`, `RedelegationForbidden`, `RevokedMandate`, `WidenedAuthority` | Raised by issue/delegate/verify/gate on the first problem found. |

### Execution and gating

| Name | Signature | Purpose |
|---|---|---|
| `Gate.authorize` | `Gate.authorize(chain, *, keys, action, resource, amount=None, now=None, revoked=())` | Static. Authorize one action against the verified leaf; returns the leaf. |
| `Executor` | `Executor(registry, ledger)` | Runs gated actions and rolls runs back. |
| `Executor.execute` | `execute(*, run_id, chain, keys, action, resource, ctx, amount=None, confirm=False, now=None, revoked=())` | Gate, snapshot, run, receipt. Irreversible without `confirm=True` raises `IrreversibleHold` (receipted as `held`). |
| `Executor.rollback` | `rollback(run_id, *, ctx, keys)` | Compensate a run's completed steps in reverse order; returns compensated action names. Raises `CompensationError` if any compensation fails. |
| `Registry` | `register(spec)` / `get(name)` | Named collection of `ActionSpec`s. |
| `ActionSpec` | `ActionSpec(name, reversibility, execute, compensate=None)` | `execute(ctx) -> result`; `compensate(ctx, result)` required unless irreversible, forbidden if irreversible. |
| `Reversibility` | `REVERSIBLE` / `COMPENSABLE` / `IRREVERSIBLE` | Reversibility class declared per action. |
| `IrreversibleHold`, `CompensationError` | — | Raised by `Executor` on an unconfirmed irreversible action / failed compensation. |

### Guard adapter and discovery

| Name | Signature | Purpose |
|---|---|---|
| `Guard` | `Guard(registry=None, ledger=None, keys=None, chain=None)` | Stateful holder of registry, ledger, keys, and chain. |
| `Guard.call` | `call(action, resource, ctx, amount=None, confirm=False, run_id=None, chain=None, now=None, revoked=None)` | Guarded tool call; returns the plain action result. Omitting `run_id` records it on `last_run_id`. |
| `Guard.rollback` | `rollback(run_id, ctx, keys=None)` | Roll back through the held executor. |
| `guarded_tool` | `guarded_tool(spec, *, chain, keys, resource, ctx, amount=None, confirm=False, now=None, revoked=(), executor=None, run_id=None)` | One-shot guarded call for a single `ActionSpec`. |
| `discover_tools` | `discover_tools(tools)` | Normalize dicts, callables, or name/description objects into `ToolInfo`s, in input order. |
| `draft_mandate` | `draft_mandate(tools, *, issuer, subject, intent, max_depth=1, allow_redelegation=False, ttl=3600, max_amount=None, scopes=())` | Build an unsigned draft (no signature, id, or expiry) from discovered tools, for human review. |
| `draft_to_issue_kwargs` | `draft_to_issue_kwargs(draft)` | Convert an edited draft to `issue()` arguments (minus `key`). |
| `ToolInfo` | frozen dataclass: `name, description="", parameters={}, source="function"` | One normalized tool description. |

### Ledgers

| Name | Signature | Purpose |
|---|---|---|
| `Ledger` | `Ledger(path=None)` | In-memory hash-chained receipt ledger; `path` optionally mirrors receipts to a JSONL file. |
| `Ledger.append` | `append(*, run_id, mandate_id, action, resource, amount, before_hash, after_hash, result)` | Append a receipt; returns the `Receipt`. |
| `Ledger.verify` / `for_run` | `verify()` / `for_run(run_id)` | Verify the hash chain; list receipts for one run. `.receipts` and `.path` are attributes. |
| `SqliteLedger` | `SqliteLedger(path)` | Same surface as `Ledger`, backed by a SQLite file; plus `close()` and context-manager support. Durable across restarts. |
| `Receipt` | frozen dataclass: `seq, run_id, mandate_id, action, resource, amount, before_hash, after_hash, result, prev_hash, ts, hash` | One receipt; `result` is `executed`, `held`, `failed`, `compensated`, `compensation-skipped`, or `compensation-failed`. |

### Signing

| Name | Signature | Purpose |
|---|---|---|
| `HmacSigner` | `HmacSigner(key: bytes, *, public_id=None)` | HMAC-SHA256 signer/verifier. The stdlib-only default; identical to the legacy `key=` behavior. |
| `Ed25519Signer` | `Ed25519Signer(private_pem, *, public_id=None)` | Asymmetric signer (and verifier for its own keys). Requires the `cryptography` extra. |
| `Ed25519Verifier` | `Ed25519Verifier(public_pem, *, public_id=None)` | Asymmetric verifier. Requires the `cryptography` extra. |
| `Signer` / `Verifier` | Protocols with `sign(canonical) -> str` / `verify(canonical, signature) -> bool` | Structural interfaces: any object with these methods can sign or verify mandates. |
| `CryptographyUnavailable` | — | Raised when an Ed25519 signer/verifier is constructed without the `cryptography` extra installed. |

## Guarantees

- **Monotonic narrowing** — actions, resources, scopes, amount,
  expiry, and depth can only shrink at each delegation hop, checked
  at delegation and again at verification (`WidenedAuthority`).
- **Offline verification** — a third party with the issuers' keys
  can verify the whole chain without trusting who carried it.
- **Expiry and revocation** — checked on every verification, for
  every mandate in the chain.
- **Irreversible hold** — `IRREVERSIBLE` actions refuse to run
  without explicit `confirm=True`; the hold itself is receipted.
- **Guarded compensation** — if the resource changed externally
  since the action, compensation is skipped and escalated, never
  overwrites someone else's write.
- **Tamper-evident ledger** — hash-chained receipts; `verify()`
  detects any edit to a receipt or its linkage.

## Limitations

- **HMAC is the stdlib-only default and uses symmetric keys** — any
  holder of a shared key can both sign and verify as that issuer.
  Do not use HMAC keys you cannot distribute safely. For asymmetric
  signing, use Ed25519 via the optional `cryptography` extra.
- **Not a model guardrail.** A mandate bounds *authority*, not
  *judgment*. It does not judge whether an allowed action is wise.
- **Not a full IAM system.** No user management, no identity
  provider, no account lifecycle.
- **Run state is in-memory.** `Executor._runs` lives only in the
  process. A restart preserves ledger evidence (`SqliteLedger`
  verifies from disk alone) but rollback requires the live
  `Executor` that ran the steps.
- **Not a production multi-tenant store.** `Ledger` is in-memory
  with an optional JSONL mirror; `SqliteLedger` adds durable,
  single-writer SQLite persistence. Neither is a multi-tenant
  store.
- **Discovery and drafts grant nothing.** `discover_tools` and
  `draft_mandate` never sign or persist; a human must review and
  edit the draft before `issue()` creates a mandate.

## Examples

| Example | What it shows | Run |
|---|---|---|
| `examples/support_agent.py` | Root issue, narrowed delegation, guarded refund, rollback | `PYTHONPATH=. python3 examples/support_agent.py` |
| `examples/guard_demo.py` | Discovery, unsigned draft, human edit, `Guard` run, denied action, irreversible hold, rollback | `PYTHONPATH=. python3 examples/guard_demo.py` |
| `examples/sqlite_demo.py` | `SqliteLedger` append, close, reopen, verify from disk | `PYTHONPATH=. python3 examples/sqlite_demo.py` |

`guard_demo.py` and `sqlite_demo.py` print `PASS`/`FAIL` per check
and exit non-zero on failure. The CLI demo (`python3 -m mandate_chain`
or `mandate-chain demo`) shows a full chain, refund, rollback, and
irreversible hold in one run.

## Development

```bash
python3 -m unittest discover -s tests -v   # 84 tests, stdlib only
python3 -m mandate_chain                   # demo
PYTHONPATH=. python3 examples/support_agent.py
PYTHONPATH=. python3 examples/guard_demo.py
PYTHONPATH=. python3 examples/sqlite_demo.py
```

Ed25519 tests skip automatically when the `cryptography` extra is
not installed. Contributions follow a plan-then-build workflow:
agree the change and its tests first, then implement. See
`CONTRIBUTING.md` — keep the library dependency-free (Python
standard library only), add tests first, and make guarantee changes
(narrowing, verification, compensation) ship with a test that fails
without the change. Requires Python ≥ 3.10.

## License

MIT — see `LICENSE`.
