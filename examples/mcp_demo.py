"""MCP demo: MCP tool dicts -> draft -> issue -> gated McpGuard.call.

An MCP ``tools/list`` entry becomes a discovery ``ToolInfo`` and an
unsigned draft for human review, which is edited and issued. A
``McpGuard`` then gates ``tools/call`` invocations: a refund within
the cap runs, and one over the cap is denied with ``IntentMismatch``.

Run:  PYTHONPATH=. python3 examples/mcp_demo.py
Prints PASS/FAIL per check; exits non-zero if any check fails.
"""
import sys

from mandate_chain import (
    ActionSpec, Guard, IntentMismatch, Ledger, McpGuard, Registry,
    Reversibility, draft_to_issue_kwargs, issue, mcp_draft_mandate,
    mcp_tools_to_discovery, verify_chain,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}

FAILURES = []


def check(label, condition):
    print(f"{'PASS' if condition else 'FAIL'}: {label}")
    if not condition:
        FAILURES.append(label)


def do_refund(c):
    """Refund customer 7 by 25.0."""
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] + 25.0, 2)
    return 25.0


def undo_refund(c, amount):
    c["customer:7"]["balance"] = round(c["customer:7"]["balance"] - amount, 2)


def resource_of(tool, arguments):
    # The resource is never guessed from the tool name alone: it is
    # derived from the validated arguments.
    if tool == "refund":
        return f"customer:{arguments['customer_id']}"
    raise ValueError(f"unknown tool: {tool!r}")


def main():
    mcp_tools = [
        {"name": "refund", "description": "Refund a customer.",
         "inputSchema": {"type": "object",
                         "properties": {"customer_id": {"type": "string"}}}},
    ]

    # 1. MCP tools/list dicts become discovery ToolInfos.
    infos = mcp_tools_to_discovery(mcp_tools)
    check("MCP tool tagged as mcp",
          infos[0].source == "mcp"
          and infos[0].parameters["properties"]["customer_id"]["type"]
          == "string")

    # 2. Unsigned draft for human review — grants nothing, signs nothing.
    draft = mcp_draft_mandate(mcp_tools, issuer="alice",
                              subject="orchestrator",
                              intent="resolve ticket #42",
                              max_amount=100.0)
    check("draft is marked as a draft", draft["status"] == "draft")
    check("draft is unsigned (no signature/id/expires_at)",
          not any(k in draft for k in ("signature", "id", "expires_at")))
    check("draft actions are only the MCP tools", draft["actions"] == ["refund"])

    # 3. Human review: map the tool: candidate to a real resource, issue.
    draft["resources"] = ["customer:7"]
    root = issue(key=ALICE, **draft_to_issue_kwargs(draft))
    check("issued mandate is signed", bool(root.signature))
    check("issued mandate verifies", verify_chain([root], keys=KEYS) is root)

    # 4. Gated tools/call through McpGuard.
    reg = Registry()
    reg.register(ActionSpec("refund", Reversibility.COMPENSABLE,
                            do_refund, undo_refund))
    guard = Guard(reg, Ledger(), KEYS, chain=[root])
    mcp = McpGuard(guard, resource_of=resource_of)
    ctx = {"customer:7": {"balance": 0.0}}

    result = mcp.call("refund", {"customer_id": "7"}, ctx=ctx,
                      amount=25.0, run_id="mcp-1")
    check("allowed MCP call returns MCP content shape",
          result == {"content": [{"type": "text", "text": "25.0"}],
                     "isError": False}
          and ctx["customer:7"]["balance"] == 25.0)

    try:
        mcp.call("refund", {"customer_id": "7"}, ctx=ctx,
                 amount=101.0, run_id="mcp-2")
        check("amount over cap denied", False)
    except IntentMismatch:
        check("amount over cap denied", ctx["customer:7"]["balance"] == 25.0)

    print("RESULT:", "FAIL" if FAILURES else "PASS")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
