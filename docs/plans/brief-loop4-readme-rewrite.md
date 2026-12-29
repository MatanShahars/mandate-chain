# BRIEF — Loop 4: official README rewrite + docs polish

Repo: /home/agent/mandate-chain. Prerequisite: Loops 1-3 merged by
orchestrator. Orchestrator: Hermes. Worker: opencode via Paseo, plan
FIRST, then build on the same session.

## Real need

The README still reads like a working draft: it contains research/chat
framing, a "not yet" disclaimer style, and sections added incrementally.
A public OSS user landing on the repo needs a complete, self-contained,
official explanation: what it is, the problem, how it works, install,
quickstart, guarantees, signing, ledgers, integration, limitations,
development, license. No mention of research process or chat history.

## Deliverable

1. Rewrite README.md completely as an official project README:
   - Title + one-line tagline + badges (license, Python, CI — CI badge
     only if .github/workflows/ci.yml is actually in the repo; check
     first; if not present, omit the badge, do not fabricate it).
   - What it is / Who it is for / Problem (standalone, no references to
     any research document).
   - How it works: 3-layer diagram in text, mandate lifecycle,
     narrowing rules, gating, ledger, compensation.
   - Install (pip install -e .; note no runtime dependencies).
   - Quickstart: complete runnable example (discovery -> draft -> human
     review -> issue -> Guard -> rollback), matching current APIs.
   - API reference table (issue, delegate, verify_chain, Gate, Executor,
     Guard, discover_tools, draft_mandate, Ledger, SqliteLedger, signers).
   - Guarantees and honest limitations (HMAC default, Ed25519 extra,
     in-memory Executor run state, not an IAM system).
   - Examples index (demo, guard_demo, sqlite_demo).
   - Development: tests, plan-then-build contribution note (no chat).
   - License.
   - Every code block must actually run (verify by extracting/running).
2. Keep RESEARCH.md untouched (it is a separate artifact, not part of
   the user-facing README).
3. CHANGELOG: Unreleased entry noting README rewrite.

## Hard constraints

- Docs only (+ CHANGELOG). No production code changes.
- Every snippet verified by execution before commit.
- Branch `docs/official-readme` from main. Commit, no push, no merge.
  Plan first (plan mode, final message = plan only).
