# mandate-chain

**Intent-bound, attenuating delegation chains for AI agents.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

A human issues a signed mandate. An agent may delegate it — but only
narrower. Every external action is gated on a verified chain, recorded
in a hash-chained receipt ledger, and compensated in reverse order
when a run fails. Irreversible actions are held until a human confirms.

Pure Python, standard library only by default. No runtime dependencies
(Ed25519 signing is an optional extra, see
[HMAC and Ed25519 signing](#hmac-and-ed25519-signing)).

## What was built

`mandate-chain` is the authorization, evidence, and undo layer for
agent delegation:

- **The mandate chain decides *whether* an action may run.** A signed
  mandate grants actions, resources, scopes, a maximum amount, an
  expiry, and a maximum delegation depth. Delegation can only narrow
  each of these.
- **The receipt ledger proves *what* ran.** Every executed, held,
  failed, or compensated step appends a hash-chained receipt, so
  editing history breaks verification.
- **The compensation registry undoes it.** Reversible and compensable
  actions declare a corrective action up front, and rollback runs
  compensations in reverse order — skipping, rather than overwriting,
  a resource that changed externally.

The rest of this document is organized by feature. Each feature states
what it is, what it enables, how to use it, and the scenario it solves.

## Features

### Signed mandate chains

**What it is.** A mandate is a signed grant from a principal to an
agent: issuer, subject, intent, allowed actions and resources, scopes,
`max_amount`, expiry, and `max_depth`. `issue()` creates a signed root
mandate; `delegate()` creates a signed child linked by `parent_id`;
`verify_chain()` checks the whole chain and returns the leaf mandate.

**What it enables.** Any third party holding the issuers' keys can
verify a chain offline — signatures, parent links, issuer/subject
continuity, depth, expiry, revocation, and narrowing at every hop —
without trusting who carried the chain. A mandate whose signature
does not verify raises `BadSignature`.

**How to use it.**

```python
from dataclasses import asdict

from mandate_chain import BadSignature, Mandate, issue, verify_chain

ALICE = b"alice-key"
KEYS = {"alice": ALICE}

root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["read", "refund"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600, max_depth=1)

# Offline verification: no trust in whoever carried the mandate.
assert verify_chain([root], keys=KEYS) is root

# A mandate with a forged signature is rejected.
tampered = Mandate(**{**asdict(root), "signature": "0" * 64})
try:
    verify_chain([tampered], keys=KEYS)
    raise AssertionError("tampered mandate should not verify")
except BadSignature:
    pass
print("signed mandate chain ok")
```

**Scenario it solves.** An agent presents a mandate it claims a human
issued. Instead of trusting the transport or the agent's word, the
system verifies the signature chain itself — a mandate that was
altered, forged, expired, or revoked is rejected before anything runs.

### Attenuating delegation

**What it is.** Delegation narrows only. A child mandate's actions,
resources, and scopes must be subsets of its parent's, its
`max_amount` must not exceed the parent's (and must be bounded if the
parent is), its expiry must not extend the parent's, its depth is
exactly one more than the parent's, and `max_depth` never changes.
Widening raises `WidenedAuthority`. The root may delegate once; hops
from depth ≥ 1 require the parent to allow redelegation, and a child
inherits the parent's flag when omitted.

**What it enables.** A sub-agent can never receive more authority
than its parent had — least privilege is enforced by the chain, not
by convention. The same narrowing rules are checked both when a
child is created and again when the chain is verified.

**How to use it.**

```python
from mandate_chain import WidenedAuthority, delegate, issue, verify_chain

ALICE, ORCH = b"alice-key", b"orchestrator-key"
KEYS = {"alice": ALICE, "orchestrator": ORCH}

root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve support ticket #42",
             actions=["read", "refund", "send"],
             resources=["ticket:42", "customer:7", "inbox"],
             scopes=["support"], max_amount=100.0, ttl=600,
             max_depth=2, allow_redelegation=True)

# Narrowing only: no 'send', one customer, half the budget.
child = delegate(root, key=ORCH, subject="support-agent",
                 intent="refund customer 7", actions=["refund"],
                 resources=["customer:7"], scopes=["support"],
                 max_amount=50.0)
assert child.actions == frozenset({"refund"})
assert child.resources == frozenset({"customer:7"})
assert child.max_amount == 50.0
assert child.depth == 1 and child.max_depth == 2
assert child.expires_at <= root.expires_at
assert verify_chain([root, child], keys=KEYS) is child

# Widening is refused at delegation time.
try:
    delegate(root, key=ORCH, subject="support-agent",
             intent="delete a ticket", actions=["delete"],
             resources=["customer:7"], scopes=["support"], max_amount=10.0)
    raise AssertionError("widened delegation should fail")
except WidenedAuthority:
    pass
print("attenuating delegation ok")
```

**Scenario it solves.** An orchestrator handles many tickets, but the
sub-agent assigned to one ticket should only be able to refund that
one customer, up to half the budget. The child mandate encodes
exactly that — the sub-agent cannot ask for, or be granted, anything
broader.

### Tool discovery and unsigned drafts for human review

**What it is.** `discover_tools()` normalizes heterogeneous tool
descriptions — plain dicts, callables, or name/description objects —
into `ToolInfo`s. `draft_mandate()` turns them into an unsigned
proposal: every tool becomes a candidate action and a candidate
resource `tool:<name>`. A draft has no signature, no id, and no
expiry, and grants nothing. `draft_to_issue_kwargs()` converts an
edited draft into `issue()` arguments.

**What it enables.** A human reviews the exact actions, resources,
amount, and TTL an agent would receive, edits the proposal (for
example, replacing `tool:<name>` candidates with real resources), and
only then does `issue()` create a signed mandate.

**How to use it.**

```python
from mandate_chain import (
    discover_tools, draft_mandate, draft_to_issue_kwargs, issue,
)


def read_ticket(ctx):
    """Read support ticket #42."""
    return ctx["ticket:42"]


tools = discover_tools([
    {"name": "refund", "description": "Refund a customer.",
     "parameters": {"amount": "number"}},
    read_ticket,
])

# Unsigned draft: a proposal for human review, nothing more.
draft = draft_mandate(tools, issuer="alice", subject="orchestrator",
                      intent="resolve support ticket #42",
                      scopes=["support"])
assert draft["status"] == "draft"
assert not any(k in draft for k in ("signature", "id", "expires_at"))
assert draft["actions"] == ["refund", "read_ticket"]
assert draft["resources"] == ["tool:refund", "tool:read_ticket"]

# Human review: replace tool: candidates with real resources, cap
# the amount. Only then issue the real, signed mandate.
draft["resources"] = ["customer:7", "ticket:42"]
draft["max_amount"] = 100.0
root = issue(key=b"alice-key", **draft_to_issue_kwargs(draft))
assert root.signature
assert root.actions == frozenset({"refund", "read_ticket"})
print("discovery and draft ok")
```

**Scenario it solves.** An agent arrives with a bag of tools of
unknown provenance. Discovery inventories what it can actually do,
the draft shows a human the narrowest sensible grant, and the human
trims it before anything is signed.

### Guard adapter for existing agents

**What it is.** `Guard` holds a registry, ledger, keys, and chain,
and guards tool calls through `Executor` — adding no gate logic of
its own. `guarded_tool()` is the one-shot equivalent for a single
registered action. `Guard` is fail-closed: missing keys or a missing
chain surface as `BadSignature` / `BrokenChain` at call time.

**What it enables.** An existing agent adopts mandate gating and
rollback without rewriting its tools: register each tool as an
`ActionSpec`, then call `guard.call(...)` instead of the tool
directly. Actions or resources outside the leaf mandate raise
`IntentMismatch`.

**How to use it.**

```python
from mandate_chain import (
    ActionSpec, Guard, Ledger, MandateError, Registry, Reversibility,
    issue,
)

ALICE = b"alice-key"
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42",
             actions=["read_ticket", "refund"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600)


def do_read(c):
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


reg = Registry()
reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE,
                        do_read, undo_read))
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
# Registered locally but not in the mandate: must be denied.
reg.register(ActionSpec("delete_ticket", Reversibility.COMPENSABLE,
                        lambda c: c.__setitem__("deleted", True),
                        lambda c, r: c.pop("deleted", None)))

guard = Guard(reg, Ledger(), {"alice": ALICE}, chain=[root])
ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}

assert guard.call("refund", "customer:7", ctx, amount=25.0,
                  run_id="g1") == 25.0
assert ctx["customer:7"]["balance"] == 25.0

try:
    guard.call("delete_ticket", "ticket:42", ctx, run_id="g2")
    raise AssertionError("unlisted action should be denied")
except MandateError:
    pass
assert "deleted" not in ctx
print("guard adapter ok")
```

Pass `run_journal=SqliteRunJournal(path)` to make rollback restart-safe
through a `Guard`: the journal, rather than the in-memory executor
state, holds the completed steps, so after a restart a new `Guard`
over the same journal file can roll back a run executed by a previous
instance. The journal stores only action names, so re-register the
same specs in the new `Guard`'s registry first; the journal is
caller-owned — `Guard` never closes it. Omitting `run_journal` keeps
the in-memory default, unchanged. Pair it with `SqliteLedger` when
receipt evidence must also survive the restart.

```python
guard = Guard(reg, Ledger(), {"alice": ALICE}, chain=[root],
              run_journal=SqliteRunJournal(path))
```

**Scenario it solves.** An agent framework already has working
tools. Wrapping them in a `Guard` makes every call pass through the
mandate chain — a tool the human never approved simply does not run.

### Durable revocation store

**What it is.** `SqliteRevocationStore(path)` persists revoked
mandate ids in a SQLite file, using only the standard-library
`sqlite3`. `Guard(..., revocation_store=store)` consults it fresh on
every `call` / `call_async` and merges its revocations as a union with
any per-call `revoked=` argument. Revocations are permanent: there is
no un-revoke, and a caller passing `revoked=()` cannot clear a store
revocation. `RevocationSet` provides the same surface in process
memory, for tests and single-process use. The store is caller-owned;
`Guard` never closes it.

**What it enables.** A mandate revoked mid-run stops working on the
next call, without anyone remembering to thread a `revoked=` list
through every call site. Revocations survive process restarts, so a
new `Guard` over the same file enforces them immediately.

**How to use it.**

```python
import os
import tempfile

from mandate_chain import (
    ActionSpec, Guard, Ledger, Registry, RevocationSet, Reversibility,
    RevokedMandate, SqliteRevocationStore, issue,
)

ALICE = b"alice-key"
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["refund"],
             resources=["customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600)


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


reg = Registry()
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))

with tempfile.TemporaryDirectory() as tmp:
    store = SqliteRevocationStore(os.path.join(tmp, "revocations.db"))
    guard = Guard(reg, Ledger(), {"alice": ALICE}, chain=[root],
                  revocation_store=store)
    ctx = {"customer:7": {"balance": 0.0}}

    # Works while the mandate is live.
    assert guard.call("refund", "customer:7", ctx, amount=25.0,
                      run_id="r1") == 25.0

    # Revoke mid-run: the next call is denied, with no per-call
    # revoked= argument at all.
    store.revoke(root.id, reason="compromised")
    try:
        guard.call("refund", "customer:7", ctx, amount=25.0, run_id="r2")
        raise AssertionError("revoked mandate should be denied")
    except RevokedMandate:
        pass
    assert ctx["customer:7"]["balance"] == 25.0
    store.close()

    # Revocations survive a restart: reopening the file enforces them.
    reopened = SqliteRevocationStore(os.path.join(tmp, "revocations.db"))
    assert reopened.is_revoked(root.id)
    assert reopened.all() == {root.id}
    reopened.close()

print("durable revocation store ok")
```

`RevocationSet` is the in-memory equivalent for tests and
single-process agents:

```python
from mandate_chain import RevocationSet, issue

root = issue(key=b"alice-key", issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["refund"],
             resources=["customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600)

store = RevocationSet()
store.revoke(root.id)  # idempotent; revocations are permanent
assert store.is_revoked(root.id)
assert store.all() == {root.id}
print("revocation set ok")
```

**Scenario it solves.** An orchestrator revokes a sub-agent's mandate
because a key leaked, while that sub-agent is mid-run. With a per-call
`revoked=` list, every call site would have to learn about the
revocation. With a durable store consulted by `Guard`, the very next
call — in this process or after a restart — is denied with
`RevokedMandate`, and nothing can un-revoke it by accident.

### MCP adapter

**What it is.** A thin, stdlib-only adapter between MCP JSON shapes and
mandate-chain — no MCP SDK. `mcp_tools_to_discovery()` converts MCP
`tools/list` dicts (`name`, `description`, `inputSchema`) into the same
`ToolInfo` list `discover_tools()` produces, tagging tools without an
explicit `source` as `source="mcp"`. `mcp_draft_mandate()` turns MCP
tools into an unsigned draft for human review. `McpGuard` wraps an
existing `Guard`: an MCP `tools/call` (tool name + JSON arguments)
becomes `Guard.call(action=<name>, resource=resource_of(name, arguments),
...)`, returning an MCP-style `{"content": [{"type": "text", ...}],
"isError": False}` result on success. `McpGuard.call_async` mirrors
`Guard.call_async`.

**What it enables.** An MCP client or server adopts mandate gating
without hand-converting `inputSchema` into discovery input or wiring
`tools/call` through `Guard` by hand. The resource is never guessed:
the caller supplies `resource_of(tool, arguments) -> str`, and the
amount is passed explicitly with `amount=`. Denials propagate as the
usual `IntentMismatch` / `IrreversibleHold` / `MandateError` exceptions,
and arguments are not injected into `ctx` — specs read state from
`ctx[resource]` as everywhere else.

**How to use it.**

```python
from mandate_chain import (
    ActionSpec, Guard, IntentMismatch, Ledger, McpGuard, Registry,
    Reversibility, draft_to_issue_kwargs, issue, mcp_draft_mandate,
    mcp_tools_to_discovery,
)

ALICE = b"alice-key"
mcp_tools = [
    {"name": "refund", "description": "Refund a customer.",
     "inputSchema": {"type": "object",
                     "properties": {"customer_id": {"type": "string"}}}},
    {"name": "send_email", "description": "Email a customer (irreversible).",
     "inputSchema": {"type": "object",
                     "properties": {"ticket_id": {"type": "string"}}}},
]

infos = mcp_tools_to_discovery(mcp_tools)
assert infos[0].parameters["properties"]["customer_id"]["type"] == "string"
assert infos[0].source == "mcp"

# Unsigned draft for human review — grants nothing, signs nothing.
draft = mcp_draft_mandate(mcp_tools, issuer="alice",
                          subject="orchestrator",
                          intent="resolve ticket #42", max_amount=100.0)
assert draft["actions"] == ["refund", "send_email"]
# Human review: replace tool: candidates with real resources, then issue.
draft["resources"] = ["customer:7", "ticket:42"]
root = issue(key=ALICE, **draft_to_issue_kwargs(draft))


def resource_of(tool, arguments):
    if tool == "refund":
        return f"customer:{arguments['customer_id']}"
    return f"ticket:{arguments['ticket_id']}"


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


reg = Registry()
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
guard = Guard(reg, Ledger(), {"alice": ALICE}, chain=[root])
mcp = McpGuard(guard, resource_of=resource_of)
ctx = {"customer:7": {"balance": 0.0}}

result = mcp.call("refund", {"customer_id": "7"}, ctx=ctx, amount=25.0)
assert result == {"content": [{"type": "text", "text": "25.0"}],
                  "isError": False}
assert ctx["customer:7"]["balance"] == 25.0

# Resource derived from arguments: customer 999 is not in the mandate.
try:
    mcp.call("refund", {"customer_id": "999"}, ctx=ctx, amount=25.0)
    raise AssertionError("unlisted resource should be denied")
except IntentMismatch:
    pass
print("mcp adapter ok")
```

**Scenario it solves.** An agent speaks MCP. Its `tools/list` becomes
discovery input and an unsigned draft, and every `tools/call` passes
through the mandate gate — a tool the human never approved, a resource
derived from the arguments that is not in the mandate, or an amount over
the cap simply does not run.

### Async execution

**What it is.** `Executor.execute_async` / `Executor.rollback_async`
and `Guard.call_async` / `Guard.rollback_async` are async counterparts
of the sync API, with identical gating, receipts, journal recording,
irreversible hold, and reverse-order compensation. An `ActionSpec`'s
`execute` / `compensate` may be `async def` — detected with
`inspect.iscoroutinefunction`, with an `inspect.isawaitable` fallback
for callables that merely return a coroutine — and the two may
independently be sync or async, as may steps within one run.

**What it enables.** Async agent frameworks and MCP clients run tools
through the mandate gate without blocking the event loop or gluing
`asyncio.to_thread` around every call. Sync specs still work unchanged
in the sync path, and a run can mix sync and async steps.

**How to use it.**

```python
import asyncio

from mandate_chain import (
    ActionSpec, Guard, IrreversibleHold, Ledger, Registry,
    Reversibility, issue,
)

ALICE = b"alice-key"
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42",
             actions=["read_ticket", "refund", "send_email"],
             resources=["ticket:42", "customer:7", "inbox"],
             scopes=["support"], max_amount=100.0, ttl=600)


async def do_refund(c):
    await asyncio.sleep(0)  # stand-in for an async provider call
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


async def undo_refund(c, amount):
    await asyncio.sleep(0)
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def do_read(c):
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


async def do_send(c):
    c["inbox"] = {"sent": True}
    return True


reg = Registry()
reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE,
                        do_read, undo_read))
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, do_send))
guard = Guard(reg, Ledger(), {"alice": ALICE}, chain=[root])
ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}


async def main():
    # Mixed sync and async steps in one run.
    assert await guard.call_async("refund", "customer:7", ctx, amount=25.0,
                                  run_id="async-1") == 25.0
    await guard.call_async("read_ticket", "ticket:42", ctx, run_id="async-1")
    assert ctx["customer:7"]["balance"] == 25.0

    # The irreversible hold applies exactly as in the sync path.
    try:
        await guard.call_async("send_email", "inbox", ctx, run_id="async-2")
        raise AssertionError("send_email should have been held")
    except IrreversibleHold:
        pass
    assert "inbox" not in ctx

    # Rollback awaits async compensations, in reverse order.
    assert await guard.rollback_async("async-1", ctx) == [
        "read_ticket", "refund"]
    assert ctx["customer:7"]["balance"] == 0.0
    assert "viewed" not in ctx["ticket:42"]
    assert guard.ledger.verify()
    print("async execution ok")


asyncio.run(main())
```

Sync callables invoked from the async path are called directly — no
`asyncio.to_thread` — so a blocking sync callable blocks the event
loop, as do the synchronous ledger and run-journal writes. Keep
blocking work in async specs, or wrap it yourself. Async specs must
be run through the `*_async` methods; the sync path calls them
un-awaited.

**Scenario it solves.** An async agent framework's tools are coroutines
hitting a payment or MCP provider. Instead of `to_thread` glue in every
app, the tools register as `ActionSpec`s and `Guard.call_async` gates,
receipts, and compensates them — a held irreversible action and a
failed step unwind exactly as they do synchronously.

### Action gating, reversibility classes, and the irreversible hold

**What it is.** `Gate.authorize()` checks one action against the
verified leaf mandate only: action and resource must be listed, and
the amount must not exceed the leaf's `max_amount` (expiry and
revocation are checked too). Each `ActionSpec` declares a
reversibility class: `REVERSIBLE` (a true inverse; requires a
`compensate` callable), `COMPENSABLE` (a corrective action exists;
requires `compensate`), or `IRREVERSIBLE` (no compensation exists;
must not define `compensate`). An irreversible action attempted
without `confirm=True` is not run — a `held` receipt is appended and
`IrreversibleHold` is raised.

**What it enables.** Authorization is decided per action against the
narrowest mandate, and irreversible effects require an explicit human
confirmation, with the hold itself recorded as evidence.

**How to use it.**

```python
from mandate_chain import (
    ActionSpec, Executor, IntentMismatch, IrreversibleHold, Ledger,
    Registry, Reversibility, issue,
)

ALICE = b"alice-key"
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42",
             actions=["read_ticket", "refund", "send_email"],
             resources=["ticket:42", "customer:7", "inbox"],
             scopes=["support"], max_amount=100.0, ttl=600)


def do_read(c):
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def do_send(c):
    c["inbox"] = {"sent": True}
    return True


reg = Registry()
reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE,
                        do_read, undo_read))
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
reg.register(ActionSpec("send_email", Reversibility.IRREVERSIBLE, do_send))

ex = Executor(reg, Ledger())
ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}
keys = {"alice": ALICE}

ex.execute(run_id="r1", chain=[root], keys=keys, action="read_ticket",
           resource="ticket:42", ctx=ctx)

# Amount above the leaf's cap is denied.
try:
    ex.execute(run_id="r1", chain=[root], keys=keys, action="refund",
               resource="customer:7", ctx=ctx, amount=101.0)
    raise AssertionError("over-cap refund should be denied")
except IntentMismatch:
    pass

# Irreversible action is held without confirmation.
try:
    ex.execute(run_id="r2", chain=[root], keys=keys, action="send_email",
               resource="inbox", ctx=ctx)
    raise AssertionError("send_email should have been held")
except IrreversibleHold:
    pass
assert "inbox" not in ctx
assert ex.ledger.receipts[-1].result == "held"

# With explicit confirmation it runs.
ex.execute(run_id="r2", chain=[root], keys=keys, action="send_email",
           resource="inbox", ctx=ctx, confirm=True)
assert ctx["inbox"] == {"sent": True}
assert ex.ledger.verify()
print("gating and hold ok")
```

**Scenario it solves.** Sending an email or settling a payment
cannot be undone. The gate holds the action until a human confirms,
and both the hold and the confirmed execution are receipted — so the
record shows the action was not accidental.

### Hash-chained receipt ledger

**What it is.** `Ledger` is an append-only, hash-chained receipt
store. Each receipt records the run, mandate, action, resource,
amount, and the state hashes before and after the step, plus
`prev_hash` — the previous receipt's hash. The receipt's own hash is
SHA-256 over its canonical JSON, and `verify()` re-checks sequence,
linkage, and hashes. `Ledger(path=...)` optionally mirrors receipts
to a JSONL file (write-only; it is not reloaded on open).

**What it enables.** Tamper-evident evidence of what ran: editing
any receipt, or removing one from the middle, breaks `verify()`.
`for_run(run_id)` retrieves all receipts for one run.

**How to use it.**

```python
from dataclasses import replace

from mandate_chain import Ledger
from mandate_chain.ledger import state_hash

led = Ledger()
r0 = led.append(run_id="demo-1", mandate_id="m1", action="refund",
                resource="customer:7", amount=25.0,
                before_hash=state_hash({"balance": 0.0}),
                after_hash=state_hash({"balance": 25.0}),
                result="executed")
led.append(run_id="demo-1", mandate_id="", action="refund",
           resource="customer:7", amount=None,
           before_hash=state_hash({"balance": 25.0}),
           after_hash=state_hash({"balance": 0.0}),
           result="compensated")

assert led.verify()
assert [r.seq for r in led.receipts] == [0, 1]
assert [r.result for r in led.for_run("demo-1")] == ["executed", "compensated"]

# Editing history breaks verification.
led.receipts[0] = replace(r0, after_hash=state_hash({"balance": 999.0}))
assert not led.verify()
print("hash-chained ledger ok")
```

**Scenario it solves.** After a run, an auditor asks what happened
and whether the record was altered. The hash chain answers both: any
edit or deletion invalidates the chain, and the receipts show each
step's before/after state.

### Durable SQLite ledger

**What it is.** `SqliteLedger` is a drop-in replacement for `Ledger`
backed by a SQLite file, using only the standard-library `sqlite3`.
It has the same surface — `append(...)`, `verify()`, `for_run()`,
`.receipts`, `.path` — plus `close()` and context-manager support,
and computes receipt hashes identically, so receipts verify across
backends. The chain state is recovered from the last row on open.

**What it enables.** Receipt evidence survives process restarts and
can be verified from disk alone; sequence and chain tip continue
where they left off. `Executor` works unchanged with it. Durability
covers receipt *evidence*, not live state — `Executor._runs` is
in-memory by default, so rollback still requires the live `Executor`
that ran the steps, unless a durable run journal is configured (see
[Durable run journal](#durable-run-journal)).

**How to use it.**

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

**Scenario it solves.** A service restarts mid-incident. The ledger
file alone proves which actions executed, which were held, and which
were compensated — and new receipts continue the same hash chain.

### Durable run journal

**What it is.** `SqliteRunJournal` persists the completed steps of a
run — `run_id`, per-run `seq`, `action`, `resource`, and the
before/after values and result, as JSON text — in a SQLite file,
using only the standard-library `sqlite3`. Passing
`run_journal=` to `Executor` makes the journal the source of truth
for rollback instead of the in-memory `Executor._runs`; without it,
behavior is unchanged. Compensation callables are still code, not
data: the journal stores only action names, so a new `Executor`
resolves each step against a `Registry` with the same specs
re-registered.

**What it enables.** Rollback survives a process restart. A new
`Executor` over the same journal file can compensate a run executed
by a previous instance — the journal is dropped after rollback, and
values that are not JSON-native round-trip via `str()`, the same
convention as `state_hash`.

**How to use it.**

```python
import os
import tempfile

from mandate_chain import (
    ActionSpec, Executor, Registry, Reversibility, SqliteLedger,
    SqliteRunJournal, issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42", actions=["refund"],
             resources=["customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600)


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def make_registry():
    reg = Registry()
    reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                            do_refund, undo_refund))
    return reg


with tempfile.TemporaryDirectory() as tmp:
    ledger_path = os.path.join(tmp, "ledger.db")
    journal_path = os.path.join(tmp, "journal.db")

    ledger = SqliteLedger(ledger_path)
    journal = SqliteRunJournal(journal_path)
    ex = Executor(make_registry(), ledger, run_journal=journal)
    ctx = {"customer:7": {"balance": 0.0}}
    ex.execute(run_id="demo-1", chain=[root], keys=KEYS, action="refund",
               resource="customer:7", ctx=ctx, amount=25.0)
    assert ctx["customer:7"]["balance"] == 25.0
    journal.close()
    ledger.close()

    # Restart: a brand-new Executor over the same files rolls back.
    ledger = SqliteLedger(ledger_path)
    journal = SqliteRunJournal(journal_path)
    ex = Executor(make_registry(), ledger, run_journal=journal)
    assert ex.rollback("demo-1", ctx=ctx, keys=KEYS) == ["refund"]
    assert ctx["customer:7"]["balance"] == 0.0
    assert journal.steps("demo-1") == []
    assert ledger.verify()
    journal.close()
    ledger.close()
print("durable run journal ok")
```

**Scenario it solves.** A long-running agent executes a refund, then
the process restarts before the run finishes. The ledger still proves
the refund ran, but without a journal the rollback state was gone.
With `SqliteRunJournal`, the new process re-registers the specs and
rolls the refund back from disk alone.

### Reverse-order guarded compensation

**What it is.** `Executor.rollback()` compensates a run's completed
steps in reverse order of execution, using each step's recorded
before/after state. If a resource no longer matches the recorded
after-state, compensation is skipped and receipted as
`compensation-skipped` — the resource changed externally, and
compensation must not overwrite someone else's write. A compensation
that raises is receipted as `compensation-failed`, unwinding
continues, and `CompensationError` is raised at the end. If a step
raises during `execute()`, the run's earlier steps are unwound in
reverse order before the error propagates.

**What it enables.** Multi-step runs can be undone safely: effects
are reversed in the order that restores prior state, and external
changes are escalated instead of clobbered.

**How to use it.**

```python
from mandate_chain import (
    ActionSpec, Executor, Ledger, Registry, Reversibility, issue,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket #42",
             actions=["read_ticket", "refund"],
             resources=["ticket:42", "customer:7"], scopes=["support"],
             max_amount=100.0, ttl=600)


def do_read(c):
    c["ticket:42"]["viewed"] = True
    return c["ticket:42"]


def undo_read(c, result):
    c["ticket:42"].pop("viewed", None)


def do_refund(c):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


reg = Registry()
reg.register(ActionSpec("read_ticket", Reversibility.REVERSIBLE,
                        do_read, undo_read))
reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                        do_refund, undo_refund))
ex = Executor(reg, Ledger())

ctx = {"ticket:42": {"status": "open"}, "customer:7": {"balance": 0.0}}
ex.execute(run_id="run-1", chain=[root], keys=KEYS, action="read_ticket",
           resource="ticket:42", ctx=ctx)
ex.execute(run_id="run-1", chain=[root], keys=KEYS, action="refund",
           resource="customer:7", ctx=ctx, amount=25.0)

# Compensated in reverse order of execution.
assert ex.rollback("run-1", ctx=ctx, keys=KEYS) == ["refund", "read_ticket"]
assert ctx["customer:7"]["balance"] == 0.0
assert "viewed" not in ctx["ticket:42"]

# If the resource changed externally, compensation is skipped.
ex.execute(run_id="run-2", chain=[root], keys=KEYS, action="refund",
           resource="customer:7", ctx=ctx, amount=25.0)
ctx["customer:7"]["balance"] = 999.0  # someone else wrote it
assert ex.rollback("run-2", ctx=ctx, keys=KEYS) == []
assert ctx["customer:7"]["balance"] == 999.0
assert ex.ledger.receipts[-1].result == "compensation-skipped"
assert ex.ledger.verify()
print("compensation ok")
```

**Scenario it solves.** A run reads a ticket, then refunds a customer,
then fails. Rollback reverses the refund first, then the read. If a
support agent meanwhile adjusted the balance by hand, the refund
compensation is skipped and escalated — never overwriting their
change.

### HMAC and Ed25519 signing

**What it is.** Signatures are pluggable; the mandate model does not
change. `issue()` / `delegate()` accept exactly one of `key=` or
`signer=`; `verify_chain()` accepts exactly one of `keys=` or
`verifiers=`, whose values may be `bytes` (HMAC) or `Signer` /
`Verifier` objects. The mapping key is authoritative; `public_id`
on a signer is convenience metadata. `HmacSigner` is the stdlib-only
default: HMAC-SHA256 with a shared key, byte-for-byte identical to
the legacy `key=` behavior. `Ed25519Signer` / `Ed25519Verifier`
provide asymmetric signing via the optional `cryptography` extra;
a signer can also verify its own signatures, deriving the public key
from the private key.

**What it enables.** Demo and single-principal setups use HMAC with
no extra dependencies. Multi-party setups use Ed25519: the issuer
signs with a private key, and anyone holding the public key verifies
— no shared secret to distribute. `Executor`, `Gate`, and `Guard`
work unchanged with Ed25519 chains: they accept only `keys=`, so
pass verifier objects inside that mapping.

**How to use it — HMAC:**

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

**How to use it — Ed25519** (requires `pip install -e '.[ed25519]'`; without the extra, constructing a signer raises `CryptographyUnavailable`):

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

**Scenario it solves.** A human in one organization issues mandates
that agents in another organization must verify. With Ed25519, only
the public key needs to travel; the private signing key never leaves
the issuer.

### Command-line verification

**What it is.** `python -m mandate_chain` (or the installed
`mandate-chain` command) verifies artifacts from the shell, with no
Python code to write. `verify-chain <chain.json> --keys <keys.json>`
loads a JSON array of mandate objects and runs `verify_chain`;
`verify-ledger <ledger.jsonl>` loads a JSONL ledger written by
`Ledger(path=...)` and re-checks the hash chain. Running with no
arguments (or `demo`) still runs the built-in demo.

**What it enables.** An operator can audit a delegation chain or a
run's evidence independently of the code that produced it. A good
chain or ledger prints `OK` and exits 0; a tampered ledger exits
non-zero and names the failing receipt index on stderr, and a bad
chain exits non-zero with the error type (e.g. `BadSignature`) on
stderr. Missing or malformed files also exit non-zero; usage errors
exit 2. Keys are keyed by **issuer** name and given as raw UTF-8
strings (the HMAC demo-key convention — no base64, no PEM/Ed25519
keys on the command line).

**How to use it.**

```bash
python3 - <<'PY'
import json
from mandate_chain import Ledger, delegate, issue

ALICE, ORCH = b"alice-key", b"orch-key"
root = issue(key=ALICE, issuer="alice", subject="orchestrator",
             intent="resolve ticket", actions=["read", "refund"],
             resources=["ticket:1", "customer:1"], scopes=["support"],
             max_amount=100.0, ttl=3600, max_depth=2, allow_redelegation=True)
child = delegate(root, key=ORCH, subject="support-agent",
                 intent="refund customer 1", actions=["refund"],
                 resources=["customer:1"], scopes=["support"], max_amount=50.0)
json.dump([m.to_dict() for m in (root, child)], open("chain.json", "w"))
json.dump({"alice": "alice-key", "orchestrator": "orch-key"}, open("keys.json", "w"))

ledger = Ledger(path="ledger.jsonl")
ledger.append(run_id="r1", mandate_id=root.id, action="refund",
              resource="customer:1", amount=25.0,
              before_hash="0" * 64, after_hash="a" * 64, result="executed")
PY
python3 -m mandate_chain verify-chain chain.json --keys keys.json
# chain OK: leaf support-agent (<id>)
python3 -m mandate_chain verify-ledger ledger.jsonl
# ledger OK: 1 receipts
```

**Scenario it solves.** An auditor receives a `chain.json` and the
`ledger.jsonl` for a completed run. Two commands — no trust in the
transport, no import of the agent's code — prove the delegation was
signed and un-narrowed, and that the receipt history was not edited
after the fact.

## Scenarios

### Support refund

A support orchestrator discovers its tools and drafts a mandate for
a ticket. The draft is unsigned and proposes `tool:<name>` resources;
a human replaces them with `ticket:42`, `customer:7`, and `inbox`,
caps the amount at 100, and issues the mandate. Under a `Guard`, the
orchestrator reads the ticket and refunds 25.0. An attempt to send
email is held as irreversible. If the run must be undone, rollback
compensates the refund first, then the read, and the hash-chained
ledger verifies. This is the flow in the [Quickstart](#quickstart).

### Payment / settlement hold

A settlement action is registered as `IRREVERSIBLE`, because a
settled payment cannot be taken back. Before the action can run,
`Gate` verifies the full chain offline and checks the leaf's amount
cap. An unconfirmed attempt is held and receipted as `held` — the
record shows the action was attempted but not performed. Only a
human's explicit `confirm=True` lets it execute, and that execution
is receipted too. The scenario uses the gating and hold features;
no payment-specific integration is implied.

### Multi-hop delegation

A human issues a root mandate with `max_depth=3` to an orchestrator.
The orchestrator delegates a narrower mandate to a support agent,
which delegates a still narrower one to a billing agent — each hop
dropping actions, resources, or amount. Both intermediate mandates
must allow redelegation (required for hops from depth ≥ 1), and no
hop may exceed `max_depth`. A billing agent that tries to act on a
resource or amount outside its leaf mandate is denied by the gate.
The chain verifies offline at every step, so each hop's narrowing is
provable rather than trusted.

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

## Examples

Runnable examples, each printing `PASS`/`FAIL` per check and exiting
non-zero on failure (run from the repo root with
`PYTHONPATH=. python3 examples/<name>.py`):

- `examples/support_agent.py` — narrowed delegation to a sub-agent, then rollback.
- `examples/guard_demo.py` — discovery, draft review, guarded run, and rollback.
- `examples/sqlite_demo.py` — durable SQLite ledger: append, close, reopen, verify.
- `examples/async_demo.py` — async refund via `Guard.call_async`, mixed sync/async steps, `rollback_async`.
- `examples/revocation_demo.py` — `SqliteRevocationStore`: revoke mid-run, next call denied with `RevokedMandate`.
- `examples/mcp_demo.py` — MCP `tools/list` → draft → issue, gated `McpGuard.call`, over-cap denied.

## Guarantees and Limitations

### Guarantees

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

### Limitations

- **HMAC is the stdlib-only default and uses symmetric keys** — any
  holder of a shared key can both sign and verify as that issuer.
  Do not use HMAC keys you cannot distribute safely. For asymmetric
  signing, use Ed25519 via the optional `cryptography` extra.
- **Not a model guardrail.** A mandate bounds *authority*, not
  *judgment*. It does not judge whether an allowed action is wise.
- **Not a full IAM system.** No user management, no identity
  provider, no account lifecycle.
- **Run state is in-memory by default.** `Executor._runs` lives only
  in the process. A restart preserves ledger evidence (`SqliteLedger`
  verifies from disk alone) but rollback requires the live `Executor`
  that ran the steps — unless a `SqliteRunJournal` is configured via
  `Executor(..., run_journal=...)`, in which case rollback survives
  the restart (compensation callables still come from the live
  `Registry`).
- **Not a production multi-tenant store.** `Ledger` is in-memory
  with an optional JSONL mirror; `SqliteLedger` adds durable,
  single-writer SQLite persistence. Neither is a multi-tenant
  store.
- **Discovery and drafts grant nothing.** `discover_tools` and
  `draft_mandate` never sign or persist; a human must review and
  edit the draft before `issue()` creates a mandate.
- **Async paths call sync code directly.** Sync `execute` /
  `compensate` callables, `Gate.authorize`, and ledger / run-journal
  writes block the event loop when used through `*_async`; no
  `asyncio.to_thread` hop is added. Roll back async-executed runs
  with `rollback_async` — the sync `rollback` does not await async
  compensations.

## API reference

All names below are exported from `mandate_chain`.

| Name | Signature |
|---|---|
| `issue` | `issue(*, key=None, signer=None, issuer, subject, intent, actions, resources, scopes=(), max_amount=None, expires_at=None, ttl=3600.0, max_depth=1, allow_redelegation=False)` |
| `delegate` | `delegate(parent, *, key=None, signer=None, subject, intent, actions, resources, scopes=(), max_amount=None, expires_at=None, ttl=3600.0, allow_redelegation=None)` |
| `verify_chain` | `verify_chain(chain, *, keys=None, verifiers=None, now=None, revoked=())` |
| `Mandate` | frozen dataclass: `id, issuer, subject, intent, actions, resources, scopes, max_amount, expires_at, depth, max_depth, allow_redelegation, parent_id, signature` |
| `Gate.authorize` | `authorize(chain, *, keys, action, resource, amount=None, now=None, revoked=())` |
| `Executor` | `Executor(registry, ledger, run_journal=None)`; `execute(*, run_id, chain, keys, action, resource, ctx, amount=None, confirm=False, now=None, revoked=())`; `rollback(run_id, *, ctx, keys)`; async counterparts `execute_async(...)` / `rollback_async(run_id, *, ctx, keys)` with identical signatures |
| `Registry` | `register(spec)` / `get(name)` |
| `ActionSpec` | `ActionSpec(name, reversibility, execute, compensate=None)` |
| `Reversibility` | `REVERSIBLE` / `COMPENSABLE` / `IRREVERSIBLE` |
| `Guard` | `Guard(registry=None, ledger=None, keys=None, chain=None, run_journal=None, revocation_store=None)`; `call(action, resource, ctx, amount=None, confirm=False, run_id=None, chain=None, now=None, revoked=None)`; `rollback(run_id, ctx, keys=None)`; async counterparts `call_async(...)` / `rollback_async(run_id, ctx, keys=None)` |
| `McpGuard` | `McpGuard(guard, *, resource_of)`; `call(name, arguments=None, *, ctx, amount=None, confirm=False, run_id=None, chain=None, now=None, revoked=None)`; `rollback(run_id, ctx, keys=None)`; async counterparts `call_async(...)` / `rollback_async(run_id, ctx, keys=None)` |
| `mcp_tools_to_discovery` | `mcp_tools_to_discovery(mcp_tools)` |
| `mcp_draft_mandate` | `mcp_draft_mandate(mcp_tools, *, issuer, subject, intent, **draft_kwargs)` |
| `guarded_tool` | `guarded_tool(spec, *, chain, keys, resource, ctx, amount=None, confirm=False, now=None, revoked=(), executor=None, run_id=None)` |
| `discover_tools` | `discover_tools(tools)` |
| `draft_mandate` | `draft_mandate(tools, *, issuer, subject, intent, max_depth=1, allow_redelegation=False, ttl=3600, max_amount=None, scopes=())` |
| `draft_to_issue_kwargs` | `draft_to_issue_kwargs(draft)` |
| `ToolInfo` | frozen dataclass: `name, description="", parameters={}, source="function"` |
| `Ledger` | `Ledger(path=None)`; `append(*, run_id, mandate_id, action, resource, amount, before_hash, after_hash, result)`; `verify()`; `for_run(run_id)`; `.receipts`, `.path` |
| `SqliteLedger` | `SqliteLedger(path)` — same surface as `Ledger`, plus `close()` and context-manager support |
| `SqliteRunJournal` | `SqliteRunJournal(path)`; `record(run_id, action, resource, before, after, result)`; `steps(run_id)`; `drop(run_id)`; `close()` and context-manager support |
| `RunStep` | frozen dataclass: `run_id, seq, action, resource, before_value, after_value, result` |
| `SqliteRevocationStore` | `SqliteRevocationStore(path)`; `revoke(mandate_id, reason="")`; `is_revoked(mandate_id) -> bool`; `all() -> set[str]`; `close()` and context-manager support. Revocations are permanent (no un-revoke) |
| `RevocationSet` | In-memory equivalent of `SqliteRevocationStore` with the same surface, for tests and single-process use |
| `Receipt` | frozen dataclass: `seq, run_id, mandate_id, action, resource, amount, before_hash, after_hash, result, prev_hash, ts, hash` |
| `HmacSigner` | `HmacSigner(key: bytes, *, public_id=None)` |
| `Ed25519Signer` | `Ed25519Signer(private_pem, *, public_id=None)` |
| `Ed25519Verifier` | `Ed25519Verifier(public_pem, *, public_id=None)` |
| `Signer` / `Verifier` | Protocols: `sign(canonical) -> str` / `verify(canonical, signature) -> bool` |
| Exceptions | `MandateError`, `BadSignature`, `BrokenChain`, `DepthExceeded`, `ExpiredMandate`, `IntentMismatch`, `RedelegationForbidden`, `RevokedMandate`, `WidenedAuthority`, `IrreversibleHold`, `CompensationError`, `CryptographyUnavailable` |

## License

MIT — see `LICENSE`.
