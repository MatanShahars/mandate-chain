# BRIEF — Loop 1: tool discovery + guard adapter

Repo: /home/agent/mandate-chain (public, main = v0.1.0, 23 tests green).
Orchestrator: Hermes. Worker: opencode via Paseo, plan FIRST, then build.

## Real need (user-identified, must stay in scope)

The current library enforces mandates, but does NOT discover what an
agent can do, and does NOT help a human draft limits. The user asked:
"does the system understand which systems the agent is connected to and
what limits I want?" — correct answer today: no. Loop 1 closes the
discovery half without auto-granting anything.

## Deliverable

1. `mandate_chain/discovery.py` — pure-stdlib, framework-agnostic:
   - `ToolInfo` dataclass: name, description, parameters (JSON-schema-ish
     dict), source (e.g. "mcp:server", "function").
   - `discover_tools(tools)` normalizes plain dicts, callables, or
     objects with `name`/`description` into `ToolInfo` list.
   - `draft_mandate(tools, *, issuer, subject, intent, max_depth=1,
     allow_redelegation=False, ttl=3600, max_amount=None, scopes=())` —
     returns an UNSIGNED draft dict proposing the narrowest sensible
     root mandate: every discovered tool as a candidate action, every
     tool as a candidate resource `tool:<name>`, NO signing, NO
     persistence. A human reviews/edits, then `issue()` creates the
     real mandate. Draft must be explicitly marked `"status": "draft"`.
   - `draft_to_issue_kwargs(draft)` helper converting an approved draft
     back to `issue()` arguments (minus key).
   - Tests: normalization of dict/callable/object inputs, draft contains
     only discovered tools, draft is unsigned, draft_to_issue_kwargs
     round-trips, empty tool list raises.
2. `mandate_chain/guard.py` — thin adapter so existing agents can use
   the library without rewriting tools:
   - `guarded_tool(spec, *, chain, keys, resource, ctx, amount=None,
     confirm=False, now=None, revoked=())` — a function wrapping a
     registered `ActionSpec` through `Executor.execute`.
   - `Guard` class holding registry + ledger + keys; `Guard.call(action,
     resource, ctx, amount=None, confirm=False)` and `Guard.rollback(run_id, ctx)`.
   - Tests: allowed call executes, unlisted action denied, irreversible
     held without confirm, rollback through guard restores state.
3. `examples/guard_demo.py` — a fake agent with 3 tools (one irreversible),
   discovery draft printed, then a guarded run + rollback. Must run with
   `PYTHONPATH=. python3 examples/guard_demo.py` and print PASS/FAIL lines.
4. README: add a short "Integrating with an existing agent" section
   (official tone, no chat/research history). Do NOT rewrite the whole
   README in this loop.
5. CHANGELOG: add `## Unreleased` entry.

## Hard constraints

- Python stdlib only. No new dependencies.
- Do not change existing public APIs or behavior in mandate.py /
  executor.py / ledger.py. New modules only, plus tests/examples/docs.
- Work on branch `feat/discovery-guard` from main. Commit there; do NOT
  push, do NOT merge. Orchestrator verifies and pushes.
- Tests must pass: `python3 -m unittest discover -s tests -v`
  and `python3 -m mandate_chain` and the new example.
- Plan first: in plan mode, return the plan as your final message
  (files, key design decisions, test list, risks). No code in plan mode.
- If anything blocks (local model stall, missing API), stop and report
  exactly what is blocked; do not invent a workaround silently.
