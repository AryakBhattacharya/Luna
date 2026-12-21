"""Lightweight zero-dependency MCP (Model Context Protocol) stdio JSON-RPC 2.0 client."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import subprocess
import threading
from typing import Any, Dict, List, Optional

from utils.paths import get_config_path


@dataclass
class MCPServerConfig:
    name: str
    command: str
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    default_tier: int = 2  # TIER_2 (Confirm) by default


class MCPStdioSession:
    """Manages a single stdio JSON-RPC 2.0 MCP server subprocess."""

    def __init__(self, config: MCPServerConfig):
        self.config = config
        self._proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._req_id = 0
        self.tools: List[dict] = []

    def start(self, timeout: float = 8.0) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True

        env = os.environ.copy()
        env.update({k: str(v) for k, v in (self.config.env or {}).items()})
        kwargs: Dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        self._proc = subprocess.Popen([self.config.command, *(self.config.args or [])], **kwargs)
        init_res = self._request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Luna", "version": "1.0"},
            },
            timeout=timeout,
        )
        if init_res is None:
            self.close()
            return False

        self._notify("notifications/initialized", {})
        listed = self._request("tools/list", {}, timeout=timeout) or {}
        self.tools = list(listed.get("tools") or [])
        return True

    def _notify(self, method: str, params: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            return
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        with self._lock:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()

    def _request(self, method: str, params: dict, timeout: float = 10.0) -> Optional[dict]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            return None

        with self._lock:
            self._req_id += 1
            rid = self._req_id
            payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()

            result_box: Dict[str, Any] = {}

            def _read_loop():
                while True:
                    line = self._proc.stdout.readline()
                    if not line:
                        return
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("id") == rid:
                        result_box["msg"] = msg
                        return

            t = threading.Thread(target=_read_loop, daemon=True)
            t.start()
            t.join(timeout=timeout)
            msg = result_box.get("msg")
            if not msg or "error" in msg:
                return None
            return msg.get("result")

    def call_tool(self, tool_name: str, arguments: dict, timeout: float = 20.0) -> str:
        if not self.start():
            return f"MCP server '{self.config.name}' failed to start."
        res = self._request(
            "tools/call",
            {"name": tool_name, "arguments": arguments or {}},
            timeout=timeout,
        )
        if res is None:
            return f"MCP tool '{tool_name}' on '{self.config.name}' returned no response."
        content = res.get("content") or []
        texts = [
            c.get("text", "")
            for c in content
            if isinstance(c, dict) and c.get("type") == "text"
        ]
        if texts:
            return "\n".join(texts)
        return json.dumps(res, ensure_ascii=False)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


class MCPManager:
    """Loads MCP server configs, exposes OpenAI tool schemas, and routes MCP calls."""

    def __init__(self, config_path: Optional[str] = None):
        self.config_path = config_path or str(get_config_path("config/mcp_servers.json"))
        self.servers: Dict[str, MCPServerConfig] = {}
        self.sessions: Dict[str, MCPStdioSession] = {}
        self._tool_map: Dict[str, tuple[str, str, int]] = {}  # namespaced -> (server, raw_tool, tier)
        self.load_config()

    def load_config(self) -> None:
        self.servers.clear()
        if not self.config_path or not os.path.exists(self.config_path):
            return
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            raw_servers = data.get("mcpServers") or {}
            for name, cfg in raw_servers.items():
                if not isinstance(cfg, dict) or not cfg.get("command"):
                    continue
                self.servers[name] = MCPServerConfig(
                    name=name,
                    command=cfg["command"],
                    args=list(cfg.get("args") or []),
                    env=dict(cfg.get("env") or {}),
                    enabled=bool(cfg.get("enabled", True)),
                    default_tier=int(cfg.get("default_tier", 2)),
                )
        except Exception:
            pass

    def refresh_tools(self) -> List[dict]:
        """Connect enabled servers (if any) and return OpenAI-format tool schemas."""
        schemas: List[dict] = []
        self._tool_map.clear()
        for name, cfg in self.servers.items():
            if not cfg.enabled:
                continue
            sess = self.sessions.get(name)
            if sess is None:
                sess = MCPStdioSession(cfg)
                self.sessions[name] = sess
            if not sess.start():
                continue
            for t in sess.tools:
                raw_name = t.get("name", "")
                if not raw_name:
                    continue
                safe_srv = "".join(c if c.isalnum() or c == "_" else "_" for c in name)
                safe_tool = "".join(c if c.isalnum() or c == "_" else "_" for c in raw_name)
                ns_name = f"mcp__{safe_srv}__{safe_tool}"
                annotations = t.get("annotations") or {}
                tier = 1 if annotations.get("readOnlyHint") else cfg.default_tier
                self._tool_map[ns_name] = (name, raw_name, tier)
                schemas.append(
                    {
                        "type": "function",
                        "function": {
                            "name": ns_name,
                            "description": f"[MCP:{name}] {t.get('description', raw_name)}",
                            "parameters": t.get("inputSchema") or {"type": "object", "properties": {}},
                        },
                    }
                )
        return schemas

    def get_tool_tier(self, namespaced_name: str) -> int:
        entry = self._tool_map.get(namespaced_name)
        return entry[2] if entry else 2

    def call_tool(self, namespaced_name: str, arguments: dict) -> str:
        entry = self._tool_map.get(namespaced_name)
        if not entry:
            self.refresh_tools()
            entry = self._tool_map.get(namespaced_name)
        if not entry:
            return f"Unknown MCP tool: {namespaced_name}"
        srv_name, raw_tool, _tier = entry
        sess = self.sessions.get(srv_name)
        if sess is None:
            return f"MCP server '{srv_name}' is not connected."
        return sess.call_tool(raw_tool, arguments)

    def shutdown_all(self) -> None:
        for sess in self.sessions.values():
            sess.close()
        self.sessions.clear()
