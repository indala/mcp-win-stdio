"""Shared MCP Streamable HTTP initialization and RPC helpers for tests."""

from __future__ import annotations

import json
from typing import Any


def initialize_mcp_session(
    client: Any,
    headers: dict[str, str],
    *,
    client_name: str = "test_agent",
    version: str = "1.0",
    send_initialized: bool = False,
    require_session_id: bool = False,
) -> Any:
    """Perform MCP initialize POST /mcp and attach mcp-session-id to headers when issued."""
    r_init = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": client_name, "version": version},
            },
        },
        headers=headers,
    )
    assert r_init.status_code == 200, f"Init failed: {r_init.text}"
    mcp_sess = r_init.headers.get("mcp-session-id")
    if require_session_id:
        assert mcp_sess is not None
    if mcp_sess:
        headers["mcp-session-id"] = mcp_sess
    if send_initialized and mcp_sess:
        client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={"Authorization": headers["Authorization"], "mcp-session-id": mcp_sess}
            if "Authorization" in headers
            else {"mcp-session-id": mcp_sess},
        )
    return r_init


def call_mcp_tool_sse(
    client: Any,
    headers: dict[str, str],
    req_id: int,
    tool_name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Call an MCP tool over Streamable HTTP and return the final SSE JSON-RPC result."""
    res = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        headers=headers,
    )
    assert res.status_code == 200
    data_lines = [line[6:] for line in res.text.splitlines() if line.startswith("data: ")]
    assert data_lines, res.text
    rpc = json.loads(data_lines[-1])
    assert rpc["id"] == req_id
    return rpc["result"]
