# Research: why mandate-chain, and why it did not exist yet

Date: 2026-12-29. Method, counts, and honest verdict.

## Method

Two rounds of GitHub API repository search (`gh api search/repositories`,
`in:name,description` and `in:name,description,readme`):

- Round 1: 30 queries across 8 wedges, 435 hits returned.
- Round 2 (name/description only, de-noised): 31 queries, 586 hits returned.
- Phrase searches: 8 distinctive phrases (`agent mandate`, `attenuat agent`,
  `delegation chain agent`, `intent bound grant`, ...).
- Code search: 4 queries.
- Closest-project inspection: 6 repos via `gh repo view` (stars, activity, scope).

Web/community sweep: ~30 searches over Reddit (r/AI_Agents, r/LocalLLaMA),
Hacker News launches, GitHub issues (Anthropic, llm4s), and vendor/research
pages. Total screened: >1,000 repo hits; top ~40 inspected by description;
~15 read in depth.

**Not claimed:** thousands of sources read in full. The claim is a
systematic, reproducible sweep with counts above, not an exhaustive census.
GitHub search is best-match, not exhaustive; absence below means "no
adopted/unified solution found in this sweep", not "provably zero".

## Candidate wedges screened

| Wedge | Verdict |
|---|---|
| Action undo / compensation | Fragments only: `agent-undo` (0–8★, file snapshots), `agent-rollback` (0★), `penelope-loom` (0★, Oct 2026, compensation-gated). No mandate gate. |
| Delegation / authorization | `atlas` (143★, Go, SPIFFE capability delegation) — no receipts/undo. Cerbos/Auth0 — policy, not hop attenuation. |
| Semantic conflict between agents | `foremerge` (414★) — coding agents over Git only. No enterprise-workflow semantic conflicts. |
| Agent memory governance | Crowded: Mem0, Zep, decay/forgotten-memory repos. Rejected. |
| Approval inbox | Crowded: `open-multi-agent` (7.2k★, durable approvals), Tencent LoopForge. Rejected as differentiator. |
| MCP runtime guard | Scanners exist (Snyk agent-scan, NVIDIA SkillSpector). Runtime intent gate missing, but niche vs delegation. |
| SaaS simulation twin | `future-agi` (7.4k★) eval/simulation; no stateful SaaS twin standard. Build cost too high tonight. |
| Cost → outcome attribution | Tracking exists (`codeburn`, AgentOps). Outcome attribution needs identity layer first. |

## Community pain (primary sources)

- r/AI_Agents: "once a message is sent, there's no way to take it back";
  undo-budget threads classify actions by reversibility; approval gates
  reframed as "undo buttons we haven't built yet".
- r/LocalLLaMA: approval fatigue ("after the fifteenth prompt, individuals
  tend to just hit yes"); `allow always` after a week.
- anthropics/claude-code#20264: subagents unconditionally inherit
  `bypassPermissions`, cannot be overridden.
- anthropics/claude-code docs: subagents inherit parent permission rules.
- Hacker News, Launch HN Alter (YC S25): multi-agent hops need subset
  delegation, audited; commenters independently describe the "delegation
  can only shrink" pattern.
- llm4s#2454: "Let a tool declare how to undo its side effect... Neither
  LangGraph Platform nor Deep Agents offer this." (Framework-specific,
  closed Dec 2026.)

## Giants check

- Anthropic: permission inheritance is the documented behavior; the
  restrictive-subagent feature request (#20264) is unimplemented.
- Google / OpenAI: `MCP`/`A2A` standardize connectivity, not mandate
  attenuation or compensation. No public mandate-chain product found.
- AWS Bedrock AgentCore, Azure Foundry: registries, tracing, cost — no
  monotonic delegation + compensation primitive found.
- YC startups (Alter, Vernot, AgentJam) are access-control/delegation
  *services* in payments or multi-user settings — not an open,
  framework-agnostic mandate + receipt + undo library.

## The gap that remains

No project found combines, in one open library:

1. Intent-bound, monotonically attenuating, offline-verifiable delegation chains
2. A hash-chained receipt ledger tying every action to its mandate
3. Reversibility-classed actions with guarded reverse-order compensation

That combination — not any single piece — is what mandate-chain ships.
It is a v0.1: HMAC signing, in-memory/JSONL ledger, dict-backed context.
Asymmetric signing, durable stores, and an MCP adapter are roadmap, not
claims.
