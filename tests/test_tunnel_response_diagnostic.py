"""Temporary raw MCP transport diagnostic for gateway child-tool responses."""

import hashlib
import json
from contextlib import contextmanager

from mcp.server.transport_security import TransportSecuritySettings
from starlette.testclient import TestClient

from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
from mcp_win_stdio.core.tunnel_auth import BearerAuthProvider
from mcp_win_stdio.server import server as gateway


def test_capture_raw_http_response_for_nested_child_tool(monkeypatch):
    marker = "mws-transport-diagnostic-marker"

    class FakeProcess:
        def call_tool(self, tool_name, arguments, serialize=True):
            assert tool_name == "read_file"
            return {
                "isError": False,
                "content": [{"type": "text", "text": marker}],
            }

    class FakeCircuitBreaker:
        def record_success(self, server_name):
            assert server_name == "explorer"

    class FakePool:
        circuit_breaker = FakeCircuitBreaker()

        @contextmanager
        def lease(self, server_name):
            assert server_name == "explorer"
            yield FakeProcess()

    monkeypatch.setattr(gateway, "GLOBAL_POOL", FakePool())
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"explorer": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server_name, tool_name: {
            "parameters": {
                "type": "object",
                "properties": {"file_path": {"type": "string"}},
                "required": ["file_path"],
            }
        },
    )
    monkeypatch.setattr(
        "mcp_win_stdio.core.config.get_effective_mode",
        lambda: "read_write",
    )

    app = gateway.mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )
    app.add_middleware(
        TunnelAuthMiddleware,
        auth_provider=BearerAuthProvider(token="diagnostic-only-token"),
        permission_mode="read_write",
    )
    auth_headers = {"Authorization": "Bearer diagnostic-only-token"}

    with TestClient(app) as client:
        init_response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "transport-diagnostic", "version": "1"},
                },
            },
            headers={**auth_headers, "Accept": "application/json, text/event-stream"},
        )
        assert init_response.status_code == 200
        session_id = init_response.headers["mcp-session-id"]
        client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            headers={**auth_headers, "mcp-session-id": session_id},
        )
        response = client.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "call_tool",
                    "arguments": {
                        "server": "explorer",
                        "name": "read_file",
                        "arguments": {"file_path": "diagnostic.txt"},
                    },
                },
            },
            headers={
                **auth_headers,
                "mcp-session-id": session_id,
                "Accept": "application/json, text/event-stream",
            },
        )

    data_lines = [line[6:] for line in response.text.splitlines() if line.startswith("data: ")]
    assert response.status_code == 200
    assert data_lines
    raw_rpc_response = json.loads(data_lines[-1])
    assert raw_rpc_response["id"] == 2
    result = raw_rpc_response["result"]
    assert result["isError"] is False
    assert result.get("structuredContent") is None
    outer_text = result["content"][0]["text"]
    outer_result = json.loads(outer_text)
    assert outer_result.get("content", [{}])[0].get("text") == marker, outer_text

    diagnostic = {
        "request_id": raw_rpc_response["id"],
        "outer_tool": "call_tool",
        "target_server": "explorer",
        "target_tool": "read_file",
        "raw_rpc_response": raw_rpc_response,
        "isError": result["isError"],
        "structuredContent_present": result.get("structuredContent") is not None,
        "content_types": [item.get("type") for item in result.get("content", [])],
        "content_text_sha256": hashlib.sha256(outer_text.encode("utf-8")).hexdigest(),
        "content_text_contains_child_marker": marker in outer_text,
    }
    print("RAW_LOCAL_MCP_DIAGNOSTIC=" + json.dumps(diagnostic, sort_keys=True))
