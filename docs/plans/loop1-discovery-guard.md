# Approved Plan — Loop 1: tool discovery + guard adapter

Approved by the orchestrator. All decisions in §6 were approved with the
recommended options. Source brief: `docs/plans/brief-loop1-discovery-guard.md`.
Branch: `feat/discovery-guard` (from `main`). Commit there; do not push,
do not merge. Stdlib only. No changes to `mandate.py`, `executor.py`, or
`ledger.py`.

Grounding (from inspection of the v0.1.0 codebase):

- `issue()` is keyword-only (`key, issuer, subject, intent, actions,
  resources, scopes=(), max_amount, expires_at/ttl, max_depth,
  allow_redelegation`) and returns a signed depth-0 `Mandate`.
- `Executor.execute(*, run_id, chain, keys, action, resource, ctx, amount,
  confirm, now, revoked)` delegates gating to `Gate.authorize` /
  `verify_chain` and raises `IrreversibleHold` for unconfirmed
  `IRREVERSIBLE` specs. `Executor.rollback(run_id, *, ctx, keys)`
  compensates in reverse order. `Registry.get()` raises `MandateError`
  for unregistered actions.
- Existing suite: 15 mandate + 8 executor tests = 23.

## 1. Files to create

| File | Contents |
|---|---|
| `mandate_chain/discovery.py` | `ToolInfo`, `discover_tools()`, `draft_mandate()`, `draft_to_issue_kwargs()` — stdlib only (`dataclasses`, `copy`), no imports from `mandate.py` (no signing). |
| `mandate_chain/guard.py` | `guarded_tool()` and `Guard` class — thin wrapper over existing `Registry`/`Ledger`/`Executor`; no new gating logic. |
| `tests/test_discovery.py` | Discovery/draft tests (below). |
| `tests/test_guard.py` | Guard tests (below). |
| `examples/guard_demo.py` | 3-tool fake agent, discovery → draft → guarded run → rollback, `PASS`/`FAIL` lines, non-zero exit on failure. |

## 2. Files to modify (additive only)

- `mandate_chain/__init__.py` — re-export the new names (`ToolInfo`,
  `discover_tools`, `draft_mandate`, `draft_to_issue_kwargs`, `Guard`,
  `guarded_tool`) and extend `__all__`. Existing exports untouched.
- `README.md` — one new short section, **"Integrating with an existing
  agent"**, inserted after *Quickstart* and before *Guarantees*:
  discover → unsigned draft → human review/edit →
  `issue(**draft_to_issue_kwargs(draft), key=…)` → `Guard`. Official
  tone, no chat/research history. No other README changes.
- `CHANGELOG.md` — add undated `## Unreleased` above `0.1.0`, listing
  discovery, guard adapter, demo, and tests. No version bump.

**Explicitly untouched:** `mandate.py`, `executor.py`, `ledger.py`,
`cli.py`, `__main__.py`, `pyproject.toml`, existing tests.

## 3. Key design decisions (all approved)

### Discovery (`discovery.py`)

- **`ToolInfo`**: frozen dataclass — `name: str`, `description: str = ""`,
  `parameters: dict = {}`, `source: str = "function"`. Frozen like
  `Mandate`/`Receipt`; parameters copied on construction to avoid aliasing
  caller dicts.
- **`discover_tools(tools)`** accepts, preserving input order:
  - **dicts**: `name` (required), `description` (default `""`),
    `parameters` (default `{}`), `source` (default `"function"`). Accept
    `input_schema`/`inputSchema` as aliases for `parameters` if
    `parameters` absent.
  - **callables**: `name = __name__`, `description` = first non-empty line
    of `__doc__` (or `""`), `parameters = {}`, `source = "function"`. No
    signature introspection: fabricating property types would invent
    schema the caller never declared.
  - **objects with `name`/`description`**: `parameters` from
    `.parameters` → `.input_schema` → `.inputSchema` → `.schema` → `{}`;
    `source` from `.source` → `"function"`.
  - **`ToolInfo` instances** pass through unchanged (idempotent), so
    `draft_mandate` accepts raw or pre-discovered input.
  - Duplicate names raise `ValueError`; missing/empty `name` raises
    `ValueError`; unsupported input type raises `TypeError`.
- **`draft_mandate(tools, *, issuer, subject, intent, max_depth=1,
  allow_redelegation=False, ttl=3600, max_amount=None, scopes=())`**:
  internally calls `discover_tools()`. Raises `ValueError` on an empty
  tool list. Returns a plain dict shaped like `issue()` kwargs plus
  review metadata:
  ```python
  {
      "status": "draft",
      "issuer": …, "subject": …, "intent": …,
      "actions": [tool names, discovery order],
      "resources": [f"tool:{name}" …],
      "scopes": list(scopes), "max_amount": …, "ttl": …,
      "max_depth": …, "allow_redelegation": …,
      "tools": [{name, description, parameters, source}, …],
  }
  ```
  - **Unsigned by omission**: no `signature`, `id`, `expires_at`,
    `depth`, or `parent_id` keys at all.
  - **`ttl`, not `expires_at`**: storing a computed expiry would freeze
    the window at draft time; `ttl` lets the real mandate's expiry start
    when a human actually issues it.
  - Defaults are the brief's (and `issue()`'s): `max_depth=1`,
    `allow_redelegation=False`, `scopes=()`. `max_amount=None` is kept
    per the brief signature — the draft is a *candidate ceiling* (all
    discovered tools), and narrowing the amount is a human decision.
- **`draft_to_issue_kwargs(draft)`**: returns a copy containing **only**
  `issue()` parameters (`issuer, subject, intent, actions, resources,
  scopes, max_amount, ttl, max_depth, allow_redelegation`) — no `key`,
  `status`, or `tools`. Derives `actions`/`resources` from the draft's
  own fields, **not** by re-deriving from `tools`, so human edits
  survive the round-trip. Missing required fields raise `ValueError`.
  No gating on `status`.

### Guard (`guard.py`)

- **`guarded_tool(spec, *, chain, keys, resource, ctx, amount=None,
  confirm=False, now=None, revoked=())`** — exact brief signature, plus
  two *optional* kwargs (`executor=None`, `run_id=None`) added at the end
  so the brief's call pattern stays valid. If no executor is given, it
  builds an ephemeral `Registry` + `Ledger`, registers `spec`, generates
  a `run_id`, and calls `Executor.execute`; if an executor is given, it
  registers the spec there and reuses it. Returns the
  `Executor.execute` result unchanged. No gate logic duplicated.
- **`Guard`** — holds `registry`, `ledger`, `keys`, and `chain`, and owns
  one `Executor(registry, ledger)`. Constructor:
  `Guard(registry=None, ledger=None, keys=None, chain=None)` (defaults
  create fresh `Registry()`/`Ledger()`/`{}`/`None`, in the brief's
  registry → ledger → keys order, chain fourth). Call-time overrides are
  also accepted:
  - `Guard.call(action, resource, ctx, amount=None, confirm=False,
    run_id=None, chain=None, now=None, revoked=None)` → delegates to
    `Executor.execute`, returns the plain result. If `run_id` is
    omitted, one is generated and exposed as `self.last_run_id`.
  - `Guard.rollback(run_id, ctx)` → `Executor.rollback(run_id, ctx=ctx,
    keys=self.keys)`, returns the compensated-action list.
  - Convenience `Guard.register(spec)` delegating to the registry.
  - Fail-closed: empty `keys`/`chain=None` surfaces as
    `BadSignature`/`BrokenChain` at call time, never silently passes.

### Example (`examples/guard_demo.py`)

Tools `read_ticket` (`REVERSIBLE`), `refund` (`COMPENSABLE`),
`send_email` (`IRREVERSIBLE`). Flow: `discover_tools` → print draft →
simulate human review by narrowing `draft["resources"]` from `tool:*` to
domain resources (`ticket:42`, `customer:7`, `inbox`) and issuing via
`draft_to_issue_kwargs` → `Guard` run: refund executes, unlisted action
denied, `send_email` held without `confirm`, then `Guard.rollback`
restores the balance. Each check prints `PASS`/`FAIL`; exit 0 only if
all pass. Runnable as `PYTHONPATH=. python3 examples/guard_demo.py`.

## 4. Test list

**`tests/test_discovery.py`**

1. Dict normalization: fields mapped; defaults for omitted
   `parameters`/`source`.
2. Callable normalization: `__name__`, first docstring line,
   `parameters={}`, `source="function"`; undocumented callable → `""`.
3. Object normalization: attribute access, `parameters`/`input_schema`
   alias, `source` attribute.
4. Mixed inputs + `ToolInfo` passthrough preserve order.
5. Missing name → `ValueError`; unsupported type → `TypeError`;
   duplicate names → `ValueError`.
6. Draft contains **only** discovered tools: `actions` = tool names,
   `resources` = `tool:<name>`, nothing extra; `scopes`/`max_amount`/
   `ttl`/`max_depth`/`allow_redelegation` pass through.
7. Draft is unsigned: `status == "draft"`; no `signature`/`id`/
   `expires_at` keys.
8. Empty tool list → `ValueError` (from `draft_mandate`).
9. `draft_to_issue_kwargs` round-trip: no `key`/`status`/`tools` in
   kwargs; `issue(key=…, **kwargs)` yields a mandate with matching
   fields, non-empty signature, and a passing `verify_chain`; a
   human-edited draft (action removed) round-trips with the edit intact.
10. `draft_mandate` accepts raw callables/dicts directly (not just
    `ToolInfo`).

**`tests/test_guard.py`**

1. Allowed call executes: balance changes, receipt `executed`,
   `ledger.verify()` true.
2. Unlisted action denied (`IntentMismatch`/`MandateError`), ctx
   unchanged; unlisted resource also denied; unregistered action →
   `MandateError`.
3. Irreversible held without `confirm` (`IrreversibleHold`, ctx
   unchanged, receipt `held`); same call with `confirm=True` executes.
4. Rollback through `Guard` restores state and returns `["refund"]`.
5. `guarded_tool` (ephemeral path): allowed executes, unlisted denied,
   irreversible held without confirm.
6. Amount over leaf `max_amount` denied via `Guard`.
7. `Guard.call` without `run_id` records `last_run_id`.

## 5. Risks

- **Signature drift vs. orchestrator tests.** Mitigated by optional
  kwargs and accepting `chain`/`keys`/`now`/`revoked` both at
  construction and per call; `call()` returns the plain result.
- **`tool:` resources vs. `Executor` state keys.** `Executor` hashes
  `ctx.get(resource)` before/after and skips compensation if that key
  changed externally. The demo therefore edits resources to domain keys
  during simulated human review; guard unit tests issue mandates
  directly with domain resources.
- **Draft shape expectations.** Storing `ttl` (not `expires_at`) and
  omitting `signature` entirely are deliberate.
- **Scope creep into existing modules** — guarded by the explicit
  no-change list and a final `git diff --name-only` check against
  `mandate.py`/`executor.py`/`ledger.py` before committing.

## 6. Verification gates

```bash
python3 -m unittest discover -s tests -v        # 23 existing + new, all green
python3 -m mandate_chain                          # demo unchanged
PYTHONPATH=. python3 examples/guard_demo.py       # all PASS, exit 0
git diff --name-only                              # confirm no mandate/executor/ledger changes
# commit on feat/discovery-guard; do NOT push, do NOT merge
```
