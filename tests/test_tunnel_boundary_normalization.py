"""Regression tests for mws tunnel response normalization and server validation."""

import json
from contextlib import contextmanager

from mcp.server.transport_security import TransportSecuritySettings
from starlette.testclient import TestClient

from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
from mcp_win_stdio.core.tunnel_auth import BearerAuthProvider
from mcp_win_stdio.server import server as gateway


def _open_tunnel_client():
    app = gateway.mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )
    app.add_middleware(
        TunnelAuthMiddleware,
        auth_provider=BearerAuthProvider(token="boundary-test-token"),
        permission_mode="read_write",
    )
    return TestClient(app)


def _init_session(client):
    auth_headers = {"Authorization": "Bearer boundary-test-token"}
    init_res = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "boundary-test", "version": "1"},
            },
        },
        headers={**auth_headers, "Accept": "application/json, text/event-stream"},
    )
    assert init_res.status_code == 200
    session_id = init_res.headers["mcp-session-id"]
    client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={**auth_headers, "mcp-session-id": session_id},
    )
    return {
        **auth_headers,
        "mcp-session-id": session_id,
        "Accept": "application/json, text/event-stream",
    }


def _rpc_call(client, headers, req_id, tool_name, arguments):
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


def _patch_fake_gateway(monkeypatch, call_handler, lease_error=None):
    class FakeCircuitBreaker:
        def record_success(self, server_name):
            pass

        def record_infrastructure_failure(self, server_name, err):
            pass

    class FakeProcess:
        def call_tool(self, tool_name, arguments, serialize=True):
            return call_handler(tool_name, arguments)

    class FakePool:
        circuit_breaker = FakeCircuitBreaker()

        @contextmanager
        def lease(self, server_name):
            if lease_error is not None:
                raise lease_error
            yield FakeProcess()

    monkeypatch.setattr(gateway, "GLOBAL_POOL", FakePool())
    monkeypatch.setattr(
        gateway,
        "discover_available_servers",
        lambda: {"explorer": {}, "git": {}},
    )
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server_name, tool_name: {
            "parameters": {
                "type": "object",
                "properties": {"file_path": {"type": "string"}},
                "required": [],
            }
        },
    )
    monkeypatch.setattr("mcp_win_stdio.core.config.get_effective_mode", lambda: "read_write")


def test_tunnel_normalizes_text_json_error_and_artifact_responses(monkeypatch):
    def fake_handler(tool_name, arguments):
        if tool_name == "get_directory_tree":
            return {
                "isError": False,
                "result_status": "ok",
                "content": [{"type": "text", "text": "root/\n|-- README.md"}],
            }
        if tool_name == "read_file":
            return {
                "isError": False,
                "result_status": "ok",
                "content": [{"type": "json", "data": {"path": "README.md", "empty": {}, "items": [], "none": None}}],
            }
        if tool_name == "git_status":
            return {
                "isError": True,
                "result_status": "error",
                "content": [{"type": "json", "data": {"success": False, "error": "missing repo"}}],
            }
        if tool_name == "find_files":
            return {
                "isError": False,
                "result_status": "ok",
                "content": [{"type": "json", "data": {"matches": ["x" * 1000 for _ in range(40)]}}],
            }
        raise AssertionError(f"Unexpected tool: {tool_name}")

    _patch_fake_gateway(monkeypatch, fake_handler)

    with _open_tunnel_client() as client:
        headers = _init_session(client)

        # 1. Standard text content block preserved
        tree_res = _rpc_call(client, headers, 2, "call_tool", {"server": "explorer", "name": "get_directory_tree", "arguments": {}})
        assert tree_res["isError"] is False
        tree_payload = json.loads(tree_res["content"][0]["text"])
        assert tree_payload["content"] == [{"type": "text", "text": "root/\n|-- README.md"}]

        # 2. Non-standard json block normalized to standard text block containing JSON (preserving empty values)
        read_res = _rpc_call(client, headers, 3, "call_tool", {"server": "explorer", "name": "read_file", "arguments": {}})
        assert read_res["isError"] is False
        read_payload = json.loads(read_res["content"][0]["text"])
        assert read_payload["result_status"] == "ok"
        assert read_payload["content"][0]["type"] == "text"
        assert json.loads(read_payload["content"][0]["text"]) == {
            "path": "README.md",
            "empty": {},
            "items": [],
            "none": None,
        }

        # 3. Child error response preserves isError + metadata while normalizing inner json block
        err_res = _rpc_call(client, headers, 4, "call_tool", {"server": "git", "name": "git_status", "arguments": {}})
        assert err_res["isError"] is False
        err_payload = json.loads(err_res["content"][0]["text"])
        assert err_payload["isError"] is True
        assert err_payload["result_status"] == "error"
        assert err_payload["server"] == "git"
        assert err_payload["tool"] == "git_status"
        assert "expected_signature" in err_payload
        assert err_payload["content"][0]["type"] == "text"
        assert json.loads(err_payload["content"][0]["text"]) == {"success": False, "error": "missing repo"}

        # 4. Large response spills to artifact cleanly and remains readable in the same session
        spill_res = _rpc_call(client, headers, 5, "call_tool", {"server": "explorer", "name": "find_files", "arguments": {}})
        assert spill_res["isError"] is False
        spill_payload = json.loads(spill_res["content"][0]["text"])
        assert spill_payload["_artifact"]["status"] == "spilled_to_artifact"
        handle = spill_payload["_artifact"]["handle"]
        art_res = _rpc_call(client, headers, 6, "read_artifact", {"handle": handle, "offset": 0, "limit": 5})
        assert art_res["isError"] is False
        assert "error" not in json.loads(art_res["content"][0]["text"]) or json.loads(art_res["content"][0]["text"]).get("error") is None

        # 5. parallel_execute also normalizes inner json blocks
        batch_res = _rpc_call(
            client,
            headers,
            7,
            "parallel_execute",
            {"calls": [{"id": "c1", "server": "explorer", "tool": "read_file", "arguments": {}}]},
        )
        batch_payload = json.loads(batch_res["content"][0]["text"])
        inner_block = batch_payload["results"][0]["result"]["content"][0]
        assert inner_block["type"] == "text"
        assert json.loads(inner_block["text"])["path"] == "README.md"


def test_tunnel_rejects_mws_and_unknown_servers_without_leasing(monkeypatch):
    leased_servers = []

    class ExplodingPool:
        @contextmanager
        def lease(self, server_name):
            leased_servers.append(server_name)
            raise AssertionError(f"Should not lease {server_name}")

    monkeypatch.setattr(gateway, "GLOBAL_POOL", ExplodingPool())
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"explorer": {}, "git": {}})
    monkeypatch.setattr("mcp_win_stdio.core.config.get_effective_mode", lambda: "read_write")

    with _open_tunnel_client() as client:
        headers = _init_session(client)

        mws_res = _rpc_call(client, headers, 2, "call_tool", {"server": "mws", "name": "list_servers", "arguments": {}})
        mws_payload = json.loads(mws_res["content"][0]["text"])
        assert mws_payload["isError"] is True
        assert "gateway itself" in mws_payload["error"]
        assert "directly" in mws_payload["hint"]

        unk_res = _rpc_call(client, headers, 3, "call_tool", {"server": "does-not-exist", "name": "ping", "arguments": {}})
        unk_payload = json.loads(unk_res["content"][0]["text"])
        assert unk_payload["isError"] is True
        assert "Unknown server 'does-not-exist'" in unk_payload["error"]
        assert "explorer" in unk_payload["error"]

    assert leased_servers == []


def test_tunnel_converts_lease_failures_to_structured_errors(monkeypatch):
    for idx, exc in enumerate((ValueError("Server vanished during lease"), RuntimeError("boom")), start=2):
        _patch_fake_gateway(monkeypatch, lambda t, a: {}, lease_error=exc)
        with _open_tunnel_client() as client:
            headers = _init_session(client)
            res = _rpc_call(client, headers, idx, "call_tool", {"server": "explorer", "name": "read_file", "arguments": {}})
            payload = json.loads(res["content"][0]["text"])
            assert payload["isError"] is True
            assert str(exc) in payload["error"]
            assert payload["server"] == "explorer"
            assert payload["tool"] == "read_file"
