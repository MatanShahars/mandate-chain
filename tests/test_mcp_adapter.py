import asyncio
import unittest

from mandate_chain import (
    ActionSpec,
    Guard,
    IntentMismatch,
    IrreversibleHold,
    Ledger,
    MandateError,
    Registry,
    Reversibility,
    issue,
    verify_chain,
)
from mandate_chain.discovery import draft_to_issue_kwargs
from mandate_chain.mcp_adapter import (
    McpGuard,
    mcp_draft_mandate,
    mcp_tools_to_discovery,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def root_chain(**overrides):
    base = dict(
        key=ALICE,
        issuer="alice",
        subject="orchestrator",
        intent="resolve ticket",
        actions=["refund", "read", "send"],
        resources=["ticket:1", "customer:1"],
        scopes=["support"],
        max_amount=100.0,
        ttl=3600,
        max_depth=1,
    )
    base.update(overrides)
    return [issue(**base)]


def make_refund_spec():
    return ActionSpec(
        "refund",
        Reversibility.COMPENSABLE,
        lambda c: (
            c["customer:1"].__setitem__("balance", c["customer:1"]["balance"] + 25.0)
            or 25.0
        ),
        lambda c, amt: c["customer:1"].__setitem__(
            "balance", c["customer:1"]["balance"] - amt
        ),
    )


def make_read_spec():
    return ActionSpec(
        "read",
        Reversibility.REVERSIBLE,
        lambda c: c["ticket:1"].__setitem__("viewed", True) or c["ticket:1"],
        lambda c, result: c["ticket:1"].pop("viewed", None),
    )


def make_send_spec():
    return ActionSpec(
        "send",
        Reversibility.IRREVERSIBLE,
        lambda c: c.__setitem__("sent", True) or True,
    )


def resource_of(tool, arguments):
    if tool == "refund":
        return f"customer:{arguments['customer_id']}"
    if tool in ("read", "send"):
        return f"ticket:{arguments['ticket_id']}"
    return "ticket:1"


async def async_do_refund(c):
    await asyncio.sleep(0)
    c["customer:1"]["balance"] = round(c["customer:1"]["balance"] + 25.0, 2)
    return 25.0


async def async_undo_refund(c, amt):
    await asyncio.sleep(0)
    c["customer:1"]["balance"] = round(c["customer:1"]["balance"] - amt, 2)


async def async_do_send(c):
    await asyncio.sleep(0)
    c["sent"] = True
    return True


MCP_TOOLS = [
    {
        "name": "refund",
        "description": "Refund a customer.",
        "inputSchema": {
            "type": "object",
            "properties": {"customer_id": {"type": "string"}},
            "required": ["customer_id"],
        },
    },
    {
        "name": "read",
        "description": "Read a ticket.",
        "inputSchema": {
            "type": "object",
            "properties": {"ticket_id": {"type": "string"}},
        },
    },
]


class McpToolsToDiscoveryTests(unittest.TestCase):
    def test_preserves_name_description_input_schema_and_order(self):
        infos = mcp_tools_to_discovery(MCP_TOOLS)
        self.assertEqual([i.name for i in infos], ["refund", "read"])
        self.assertEqual(infos[0].description, "Refund a customer.")
        self.assertEqual(infos[0].parameters, MCP_TOOLS[0]["inputSchema"])
        self.assertEqual(infos[1].parameters, MCP_TOOLS[1]["inputSchema"])
        self.assertEqual(infos[0].source, "mcp")
        self.assertEqual(infos[1].source, "mcp")

    def test_preserves_explicit_source(self):
        infos = mcp_tools_to_discovery(
            [
                {
                    "name": "lookup",
                    "source": "mcp:customers",
                    "inputSchema": {"type": "object"},
                },
                {"name": "other"},
            ]
        )
        self.assertEqual(infos[0].source, "mcp:customers")
        self.assertEqual(infos[1].source, "mcp")

    def test_does_not_mutate_caller_dicts_and_isolates_input(self):
        tool = {
            "name": "refund",
            "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}},
        }
        (info,) = mcp_tools_to_discovery([tool])
        self.assertNotIn("source", tool)
        tool["inputSchema"]["properties"]["id"]["type"] = "number"
        self.assertEqual(info.parameters["properties"]["id"]["type"], "string")

    def test_defaults_missing_schema_and_description(self):
        (info,) = mcp_tools_to_discovery([{"name": "write"}])
        self.assertEqual(info.description, "")
        self.assertEqual(info.parameters, {})
        self.assertEqual(info.source, "mcp")

    def test_ignores_extra_mcp_keys(self):
        (info,) = mcp_tools_to_discovery(
            [
                {
                    "name": "x",
                    "description": "d",
                    "inputSchema": {"type": "object"},
                    "outputSchema": {"type": "object"},
                    "annotations": {"title": "X"},
                },
            ]
        )
        self.assertEqual(info.parameters, {"type": "object"})
        self.assertEqual(
            set(info.to_dict()), {"name", "description", "parameters", "source"}
        )

    def test_duplicate_names_rejected(self):
        with self.assertRaises(ValueError):
            mcp_tools_to_discovery([{"name": "dup"}, {"name": "dup"}])

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            mcp_tools_to_discovery([{"name": "x", "inputSchema": "nope"}])
        with self.assertRaises(ValueError):
            mcp_tools_to_discovery([{"description": "no name"}])
        with self.assertRaises(ValueError):
            mcp_tools_to_discovery([{"name": "  "}])
        for bad in ({"name": "single dict"}, None, "a string", 42):
            with self.subTest(bad=bad), self.assertRaises(TypeError):
                mcp_tools_to_discovery(bad)
        self.assertEqual(mcp_tools_to_discovery([]), [])


class McpDraftTests(unittest.TestCase):
    def test_draft_from_mcp_tools(self):
        draft = mcp_draft_mandate(
            MCP_TOOLS, issuer="alice", subject="agent", intent="help"
        )
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(draft["actions"], ["refund", "read"])
        self.assertEqual(draft["resources"], ["tool:refund", "tool:read"])
        self.assertEqual(
            [t["parameters"] for t in draft["tools"]],
            [t["inputSchema"] for t in MCP_TOOLS],
        )
        self.assertEqual([t["source"] for t in draft["tools"]], ["mcp", "mcp"])
        for key in ("signature", "id", "expires_at"):
            self.assertNotIn(key, draft)

    def test_draft_round_trips_to_issue(self):
        draft = mcp_draft_mandate(
            MCP_TOOLS,
            issuer="alice",
            subject="agent",
            intent="help",
            max_amount=50.0,
            ttl=900,
        )
        draft["resources"] = ["customer:1", "ticket:1"]
        mandate = issue(key=ALICE, **draft_to_issue_kwargs(draft))
        self.assertTrue(mandate.signature)
        self.assertEqual(mandate.actions, frozenset({"refund", "read"}))
        self.assertEqual(mandate.resources, frozenset({"customer:1", "ticket:1"}))
        self.assertEqual(mandate.max_amount, 50.0)
        self.assertIs(verify_chain([mandate], keys=KEYS), mandate)

    def test_draft_forwards_kwargs(self):
        draft = mcp_draft_mandate(
            MCP_TOOLS,
            issuer="alice",
            subject="agent",
            intent="help",
            max_depth=2,
            ttl=600,
            max_amount=25.0,
            scopes=["support"],
            allow_redelegation=True,
        )
        self.assertEqual(draft["max_depth"], 2)
        self.assertEqual(draft["ttl"], 600)
        self.assertEqual(draft["max_amount"], 25.0)
        self.assertEqual(draft["scopes"], ["support"])
        self.assertTrue(draft["allow_redelegation"])

    def test_draft_empty_raises(self):
        with self.assertRaises(ValueError):
            mcp_draft_mandate([], issuer="alice", subject="agent", intent="help")


class McpGuardTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        for spec in (make_refund_spec(), make_read_spec(), make_send_spec()):
            self.reg.register(spec)
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}
        self.guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        self.mcp = McpGuard(self.guard, resource_of=resource_of)

    def test_allowed_call_returns_mcp_content_and_executes(self):
        result = self.mcp.call(
            "refund", {"customer_id": "1"}, ctx=self.ctx, amount=25.0, run_id="m1"
        )
        self.assertEqual(
            result, {"content": [{"type": "text", "text": "25.0"}], "isError": False}
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertEqual(self.ledger.receipts[-1].result, "executed")
        self.assertEqual(self.ledger.receipts[-1].run_id, "m1")
        self.assertEqual(self.guard.last_run_id, "m1")
        self.assertTrue(self.ledger.verify())

    def test_resource_of_receives_name_and_arguments(self):
        calls = []

        def recording(tool, arguments):
            calls.append((tool, arguments))
            return resource_of(tool, arguments)

        mcp = McpGuard(self.guard, resource_of=recording)
        mcp.call("refund", {"customer_id": "1"}, ctx=self.ctx, amount=25.0)
        self.assertEqual(calls, [("refund", {"customer_id": "1"})])

    def test_resource_derived_unknown_customer_denied(self):
        before = len(self.ledger.receipts)
        with self.assertRaises(IntentMismatch):
            self.mcp.call(
                "refund", {"customer_id": "999"}, ctx=self.ctx, amount=25.0, run_id="m2"
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(len(self.ledger.receipts), before)

    def test_unlisted_action_denied(self):
        narrow = root_chain(actions=["read"], resources=["ticket:1"])
        mcp = McpGuard(
            Guard(self.reg, self.ledger, KEYS, chain=narrow), resource_of=resource_of
        )
        with self.assertRaises(IntentMismatch):
            mcp.call("refund", {"customer_id": "1"}, ctx=self.ctx, run_id="m3")
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    def test_unregistered_action_denied(self):
        with self.assertRaises(MandateError):
            self.mcp.call("nonexistent", {}, ctx=self.ctx, run_id="m4")

    def test_amount_over_cap_denied_at_cap_allowed(self):
        with self.assertRaises(IntentMismatch):
            self.mcp.call(
                "refund", {"customer_id": "1"}, ctx=self.ctx, amount=101.0, run_id="m5"
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        result = self.mcp.call(
            "refund", {"customer_id": "1"}, ctx=self.ctx, amount=100.0, run_id="m6"
        )
        self.assertFalse(result["isError"])
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)

    def test_irreversible_held_without_confirm_then_confirmed(self):
        with self.assertRaises(IrreversibleHold):
            self.mcp.call("send", {"ticket_id": "1"}, ctx=self.ctx, run_id="m7")
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")
        result = self.mcp.call(
            "send", {"ticket_id": "1"}, ctx=self.ctx, run_id="m8", confirm=True
        )
        self.assertEqual(
            result, {"content": [{"type": "text", "text": "true"}], "isError": False}
        )
        self.assertTrue(self.ctx["sent"])

    def test_resource_of_bad_return_rejected_before_guard(self):
        for bad in ("", None, 42):
            with self.subTest(bad=bad):
                mcp = McpGuard(self.guard, resource_of=lambda tool, arguments, b=bad: b)
                with self.assertRaises(ValueError):
                    mcp.call("refund", {"customer_id": "1"}, ctx=self.ctx)
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertEqual(self.ledger.receipts, [])

    def test_resource_of_raising_propagates(self):
        with self.assertRaises(KeyError):
            self.mcp.call("refund", {}, ctx=self.ctx)
        self.assertEqual(self.ledger.receipts, [])

    def test_arguments_none_and_non_dict(self):
        mcp = McpGuard(self.guard, resource_of=lambda tool, arguments: "customer:1")
        self.assertFalse(mcp.call("refund", None, ctx=self.ctx)["isError"])
        with self.assertRaises(TypeError):
            self.mcp.call("refund", ["customer_id"], ctx=self.ctx)

    def test_invalid_name_rejected_before_resource_of(self):
        calls = []

        def recording(tool, arguments):
            calls.append(tool)
            return "customer:1"

        mcp = McpGuard(self.guard, resource_of=recording)
        for bad in ("", "  ", 42):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                mcp.call(bad, {}, ctx=self.ctx)
        self.assertEqual(calls, [])

    def test_rollback_passthrough_restores(self):
        self.mcp.call("refund", {"customer_id": "1"}, ctx=self.ctx, amount=25.0)
        self.assertEqual(
            self.mcp.rollback(self.guard.last_run_id, self.ctx), ["refund"]
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)
        self.assertTrue(self.ledger.verify())

    def test_per_call_chain_override_and_run_id(self):
        mcp = McpGuard(Guard(self.reg, self.ledger, KEYS), resource_of=resource_of)
        result = mcp.call(
            "refund",
            {"customer_id": "1"},
            ctx=self.ctx,
            amount=25.0,
            run_id="m-chain",
            chain=self.chain,
        )
        self.assertFalse(result["isError"])
        self.assertEqual(self.ledger.receipts[-1].run_id, "m-chain")


class McpGuardAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ledger = Ledger()
        self.reg = Registry()
        self.reg.register(
            ActionSpec(
                "refund", Reversibility.COMPENSABLE, async_do_refund, async_undo_refund
            )
        )
        self.reg.register(make_read_spec())
        self.reg.register(ActionSpec("send", Reversibility.IRREVERSIBLE, async_do_send))
        self.chain = root_chain()
        self.ctx = {"customer:1": {"balance": 0.0}, "ticket:1": {"status": "open"}}
        self.guard = Guard(self.reg, self.ledger, KEYS, chain=self.chain)
        self.mcp = McpGuard(self.guard, resource_of=resource_of)

    async def test_async_allowed_call(self):
        result = await self.mcp.call_async(
            "refund", {"customer_id": "1"}, ctx=self.ctx, amount=25.0, run_id="am1"
        )
        self.assertEqual(
            result, {"content": [{"type": "text", "text": "25.0"}], "isError": False}
        )
        self.assertEqual(self.ctx["customer:1"]["balance"], 25.0)
        self.assertTrue(self.ledger.verify())

    async def test_async_denied(self):
        narrow = root_chain(actions=["read"], resources=["ticket:1"])
        mcp = McpGuard(
            Guard(self.reg, self.ledger, KEYS, chain=narrow), resource_of=resource_of
        )
        with self.assertRaises(IntentMismatch):
            await mcp.call_async(
                "refund", {"customer_id": "1"}, ctx=self.ctx, run_id="am2"
            )
        self.assertEqual(self.ctx["customer:1"]["balance"], 0.0)

    async def test_async_amount_over_cap_denied(self):
        with self.assertRaises(IntentMismatch):
            await self.mcp.call_async(
                "refund", {"customer_id": "1"}, ctx=self.ctx, amount=101.0, run_id="am3"
            )

    async def test_async_irreversible_held(self):
        with self.assertRaises(IrreversibleHold):
            await self.mcp.call_async(
                "send", {"ticket_id": "1"}, ctx=self.ctx, run_id="am4"
            )
        self.assertNotIn("sent", self.ctx)
        self.assertEqual(self.ledger.receipts[-1].result, "held")

    async def test_async_sync_spec_and_rollback_async(self):
        await self.mcp.call_async(
            "read", {"ticket_id": "1"}, ctx=self.ctx, run_id="am5"
        )
        self.assertTrue(self.ctx["ticket:1"]["viewed"])
        self.assertEqual(await self.mcp.rollback_async("am5", self.ctx), ["read"])
        self.assertNotIn("viewed", self.ctx["ticket:1"])


if __name__ == "__main__":
    unittest.main()
