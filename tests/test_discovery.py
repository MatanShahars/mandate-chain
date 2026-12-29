import unittest

from mandate_chain import issue, verify_chain
from mandate_chain.discovery import (
    ToolInfo,
    discover_tools,
    draft_mandate,
    draft_to_issue_kwargs,
)

ALICE = b"alice-key"
KEYS = {"alice": ALICE}


def read_ticket(ticket_id):
    """Read a support ticket by id.

    Extra detail on the second line.
    """
    return ticket_id


def undocumented():
    return None


class FakeMcpTool:
    def __init__(self):
        self.name = "lookup"
        self.description = "Look up a customer"
        self.input_schema = {"type": "object", "properties": {"id": {"type": "string"}}}
        self.source = "mcp:customers"


class DiscoveryTests(unittest.TestCase):
    def test_discover_dict_tools(self):
        infos = discover_tools(
            [
                {
                    "name": "read",
                    "description": "Read it",
                    "parameters": {"type": "object"},
                    "source": "mcp:server",
                },
                {"name": "write"},
            ]
        )
        self.assertEqual([i.name for i in infos], ["read", "write"])
        self.assertEqual(infos[0].description, "Read it")
        self.assertEqual(infos[0].parameters, {"type": "object"})
        self.assertEqual(infos[0].source, "mcp:server")
        self.assertEqual(infos[1].description, "")
        self.assertEqual(infos[1].parameters, {})
        self.assertEqual(infos[1].source, "function")

    def test_discover_dict_input_schema_alias(self):
        infos = discover_tools([{"name": "x", "inputSchema": {"type": "object"}}])
        self.assertEqual(infos[0].parameters, {"type": "object"})

    def test_discover_callable(self):
        infos = discover_tools([read_ticket])
        self.assertEqual(infos[0].name, "read_ticket")
        self.assertEqual(infos[0].description, "Read a support ticket by id.")
        self.assertEqual(infos[0].parameters, {})
        self.assertEqual(infos[0].source, "function")
        self.assertEqual(discover_tools([undocumented])[0].description, "")

    def test_discover_object(self):
        infos = discover_tools([FakeMcpTool()])
        self.assertEqual(infos[0].name, "lookup")
        self.assertEqual(infos[0].description, "Look up a customer")
        self.assertEqual(infos[0].parameters["type"], "object")
        self.assertEqual(infos[0].source, "mcp:customers")

    def test_discover_mixed_and_toolinfo_passthrough_preserve_order(self):
        pre = ToolInfo("pre", "already normalized")
        infos = discover_tools([read_ticket, {"name": "dict_tool"}, FakeMcpTool(), pre])
        self.assertEqual(
            [i.name for i in infos], ["read_ticket", "dict_tool", "lookup", "pre"]
        )
        self.assertIs(infos[-1], pre)

    def test_discover_missing_name_raises(self):
        with self.assertRaises(ValueError):
            discover_tools([{"description": "no name"}])
        with self.assertRaises(ValueError):
            discover_tools([{"name": "  "}])

    def test_discover_unsupported_type_raises(self):
        with self.assertRaises(TypeError):
            discover_tools([42])
        with self.assertRaises(TypeError):
            discover_tools({"name": "single dict, not a list"})

    def test_discover_duplicate_names_raises(self):
        with self.assertRaises(ValueError):
            discover_tools([{"name": "dup"}, {"name": "dup"}])

    def test_discover_empty_returns_empty_list(self):
        self.assertEqual(discover_tools([]), [])

    def test_draft_contains_only_discovered_tools(self):
        draft = draft_mandate(
            [{"name": "read"}, read_ticket],
            issuer="alice",
            subject="agent",
            intent="help",
            max_depth=2,
            ttl=600,
            max_amount=25.0,
            scopes=["support"],
        )
        self.assertEqual(draft["actions"], ["read", "read_ticket"])
        self.assertEqual(draft["resources"], ["tool:read", "tool:read_ticket"])
        self.assertEqual(draft["scopes"], ["support"])
        self.assertEqual(draft["max_amount"], 25.0)
        self.assertEqual(draft["ttl"], 600)
        self.assertEqual(draft["max_depth"], 2)
        self.assertFalse(draft["allow_redelegation"])
        self.assertEqual([t["name"] for t in draft["tools"]], ["read", "read_ticket"])

    def test_draft_unsigned_and_status(self):
        draft = draft_mandate(
            [{"name": "read"}], issuer="alice", subject="agent", intent="help"
        )
        self.assertEqual(draft["status"], "draft")
        for key in ("signature", "id", "expires_at", "depth", "parent_id"):
            self.assertNotIn(key, draft)

    def test_draft_empty_raises(self):
        with self.assertRaises(ValueError):
            draft_mandate([], issuer="alice", subject="agent", intent="help")

    def test_draft_accepts_raw_tools(self):
        draft = draft_mandate(
            [read_ticket, {"name": "other"}],
            issuer="alice",
            subject="agent",
            intent="help",
        )
        self.assertEqual(draft["actions"], ["read_ticket", "other"])

    def test_draft_to_issue_kwargs_round_trips(self):
        draft = draft_mandate(
            [{"name": "read"}, {"name": "refund"}],
            issuer="alice",
            subject="agent",
            intent="help",
            scopes=["support"],
            max_amount=50.0,
            ttl=900,
        )
        kwargs = draft_to_issue_kwargs(draft)
        for forbidden in ("key", "status", "tools", "signature"):
            self.assertNotIn(forbidden, kwargs)
        mandate = issue(key=ALICE, **kwargs)
        self.assertTrue(mandate.signature)
        self.assertEqual(mandate.depth, 0)
        self.assertEqual(mandate.issuer, "alice")
        self.assertEqual(mandate.subject, "agent")
        self.assertEqual(mandate.intent, "help")
        self.assertEqual(set(mandate.actions), {"read", "refund"})
        self.assertEqual(set(mandate.resources), {"tool:read", "tool:refund"})
        self.assertEqual(mandate.max_amount, 50.0)
        self.assertEqual(mandate.scopes, frozenset({"support"}))
        self.assertIs(verify_chain([mandate], keys=KEYS), mandate)

    def test_draft_to_issue_kwargs_respects_human_edits(self):
        draft = draft_mandate(
            [{"name": "read"}, {"name": "refund"}, {"name": "send"}],
            issuer="alice",
            subject="agent",
            intent="help",
        )
        draft["actions"] = ["refund"]  # human narrows
        draft["resources"] = ["customer:1"]  # human edits resource
        mandate = issue(key=ALICE, **draft_to_issue_kwargs(draft))
        self.assertEqual(mandate.actions, frozenset({"refund"}))
        self.assertEqual(mandate.resources, frozenset({"customer:1"}))

    def test_draft_to_issue_kwargs_missing_field_raises(self):
        with self.assertRaises(ValueError):
            draft_to_issue_kwargs({"issuer": "alice"})


if __name__ == "__main__":
    unittest.main()
