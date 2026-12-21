import json
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

from engine.agent_loop import AgentLoop
from engine.tool_router import ToolRouter
from services.mcp_client import MCPManager


_MOCK_MCP_SERVER = """
import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {}}}
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "tools": [
                    {
                        "name": "ping",
                        "description": "Echo a message",
                        "annotations": {"readOnlyHint": True},
                        "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                    },
                    {
                        "name": "write_item",
                        "description": "Write external item",
                        "inputSchema": {"type": "object", "properties": {"val": {"type": "string"}}},
                    },
                ]
            },
        }
    elif method == "tools/call":
        params = msg.get("params") or {}
        tname = params.get("name")
        args = params.get("arguments") or {}
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"content": [{"type": "text", "text": f"{tname}:{args}"}]},
        }
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
"""


class TestStage7MCPClient(unittest.TestCase):
    def test_stdio_mcp_discovery_call_and_tier_gating(self):
        with tempfile.TemporaryDirectory() as tmp:
            srv_py = os.path.join(tmp, "mock_mcp.py")
            with open(srv_py, "w", encoding="utf-8") as f:
                f.write(_MOCK_MCP_SERVER)

            cfg_path = os.path.join(tmp, "mcp_servers.json")
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "mcpServers": {
                            "demo": {
                                "command": sys.executable,
                                "args": [srv_py],
                                "enabled": True,
                                "default_tier": 2,
                            }
                        }
                    },
                    f,
                )

            mgr = MCPManager(config_path=cfg_path)
            try:
                schemas = mgr.refresh_tools()
                names = [s["function"]["name"] for s in schemas]
                self.assertIn("mcp__demo__ping", names)
                self.assertIn("mcp__demo__write_item", names)

                # readOnlyHint -> Tier 1; write_item -> default Tier 2
                self.assertEqual(mgr.get_tool_tier("mcp__demo__ping"), 1)
                self.assertEqual(mgr.get_tool_tier("mcp__demo__write_item"), 2)

                router = ToolRouter(app_index={}, mcp_manager=mgr)
                out = router.execute_tool_call("mcp__demo__ping", {"msg": "hello"})
                self.assertIn("ping:{'msg': 'hello'}", out)

                # Verify AgentLoop passes MCP schemas & respects Tier 2 approval
                mock_llm = MagicMock()
                mock_llm.detect_tool_calls.side_effect = [
                    [{"name": "mcp__demo__write_item", "arguments": {"val": "x"}}],
                    [],
                ]
                approvals = []
                loop = AgentLoop(mock_llm, router, tool_schemas=[], max_steps=3)
                res = loop.run(
                    "write x",
                    "sys",
                    approval_callback=lambda n, a, t, d: (approvals.append((n, t)) or True),
                )
                self.assertTrue(res.used_tools)
                self.assertEqual(approvals, [("mcp__demo__write_item", 2)])
                self.assertIn("write_item:{'val': 'x'}", res.steps[0].output)
            finally:
                mgr.shutdown_all()


if __name__ == "__main__":
    unittest.main()
