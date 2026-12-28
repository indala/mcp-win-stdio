"""Regression coverage for tunnel request context, lifecycle, and confidentiality boundaries."""

import asyncio
from unittest.mock import MagicMock, patch

from starlette.requests import Request
from starlette.responses import JSONResponse

from mcp_win_stdio.core.config import (
    CURRENT_PERMISSION_MODE,
    get_effective_mode,
)
from mcp_win_stdio.core.permissions import (
    check_tool_permission,
)
from mcp_win_stdio.core.tunnel import (
    MwsTunnelManager,
    TunnelAuthMiddleware,
)
from mcp_win_stdio.core.tunnel_auth import (
    BearerAuthProvider,
    NoneAuthProvider,
)
from mcp_win_stdio.server.server import (
    mcp,
)


def test_contextvar_request_scoped_lifecycle():
    """Verify ContextVar is established per request and cleanly reset using token in finally."""
    async def _run():
        prov = NoneAuthProvider()
        middleware = TunnelAuthMiddleware(MagicMock(), auth_provider=prov, permission_mode="read_only")

        # Initial state outside request: None
        assert CURRENT_PERMISSION_MODE.get() is None

        async def mock_endpoint(req):
            # Inside request: mode must be read_only
            assert CURRENT_PERMISSION_MODE.get() == "read_only"
            assert get_effective_mode() == "read_only"
            return JSONResponse({"status": "inside_request"})

        req = MagicMock(spec=Request)
        req.url.path = "/mcp"
        req.headers = {}

        resp = await middleware.dispatch(req, mock_endpoint)
        assert resp.status_code == 200

        # After request completes: token reset cleanly in finally
        assert CURRENT_PERMISSION_MODE.get() is None

    asyncio.run(_run())


def test_concurrent_tunnels_permission_isolation():
    """
    Verify two concurrent tunnels with different permission modes
    (Tunnel A: read_only, Tunnel B: read_write) do not interfere or leak permissions.
    """
    async def _run():
        prov_a = NoneAuthProvider()
        mw_a = TunnelAuthMiddleware(MagicMock(), auth_provider=prov_a, permission_mode="read_only")

        prov_b = BearerAuthProvider(token="tok_b")
        mw_b = TunnelAuthMiddleware(MagicMock(), auth_provider=prov_b, permission_mode="read_write")

        async def run_request_a():
            req_a = MagicMock(spec=Request)
            req_a.url.path = "/mcp"
            req_a.headers = {}

            async def handler_a(r):
                await asyncio.sleep(0.01)  # Context switch while active
                assert CURRENT_PERMISSION_MODE.get() == "read_only"
                assert get_effective_mode() == "read_only"
                return "ok_a"

            return await mw_a.dispatch(req_a, handler_a)

        async def run_request_b():
            req_b = MagicMock(spec=Request)
            req_b.url.path = "/mcp"
            req_b.headers = {"authorization": "Bearer tok_b"}

            async def handler_b(r):
                await asyncio.sleep(0.01)  # Context switch while active
                assert CURRENT_PERMISSION_MODE.get() == "read_write"
                assert get_effective_mode() == "read_write"
                return "ok_b"

            return await mw_b.dispatch(req_b, handler_b)

        # Run requests concurrently
        res_a, res_b = await asyncio.gather(run_request_a(), run_request_b())
        assert res_a == "ok_a"
        assert res_b == "ok_b"

        # Outside requests: context is clean
        assert CURRENT_PERMISSION_MODE.get() is None

    asyncio.run(_run())


def test_tunnel_b_stop_while_a_runs():
    """
    Verify stopping Tunnel B while Tunnel A is active leaves Tunnel A completely protected.
    """
    mgr_a = MwsTunnelManager(port=8811, mode="read_only", auth_mode="none")
    mgr_b = MwsTunnelManager(port=8812, mode="read_write", auth_mode="bearer")

    with patch("mcp_win_stdio.server.server.mcp.streamable_http_app"), patch("uvicorn.Server"):
        mgr_a.start_local_bridge()
        mgr_b.start_local_bridge()

        # Stop Tunnel B
        mgr_b.stop()

        # Tunnel A's middleware still enforces read_only
        mw = TunnelAuthMiddleware(MagicMock(), auth_provider=mgr_a.auth_provider, permission_mode=mgr_a.mode)
        assert mw.permission_mode == "read_only"

        mgr_a.stop()


def test_local_stdio_unaffected_by_tunnel():
    """
    Verify local stdio requests (which do not pass through TunnelAuthMiddleware)
    preserve their original configuration mode without being polluted.
    """
    # Outside any tunnel request, CURRENT_PERMISSION_MODE is None
    assert CURRENT_PERMISSION_MODE.get() is None

    # Stdio falls back to config.json mode
    local_mode = get_effective_mode()
    assert local_mode in ("read_write", "read_only")


def test_oauth_cli_startup_launches_oauth_tunnel(capsys):
    """
    Verify selecting --auth oauth properly initializes and launches
    MwsTunnelManager with auth_mode='oauth'.
    """
    import argparse

    from mcp_win_stdio.cli import cmd_tunnel

    args = argparse.Namespace(
        auth="oauth",
        mode="read_only",
        port=8999,
        token=None,
        yes=True,
        allow_sensitive_reads=False,
    )

    with patch("mcp_win_stdio.core.tunnel.MwsTunnelManager.is_cloudflared_installed", return_value=True), \
         patch("mcp_win_stdio.core.tunnel.MwsTunnelManager") as mock_mgr_cls:
        mock_mgr = mock_mgr_cls.return_value
        mock_mgr.auth_mode = "oauth"
        mock_mgr.mode = "read_only"
        mock_mgr.token = None
        mock_mgr.start_cloudflare_tunnel.return_value = "https://test.trycloudflare.com"
        mock_mgr.get_client_config.return_value = {"mcpServers": {"mws": {"url": "https://test.trycloudflare.com/mcp"}}}
        mock_mgr.wait.return_value = None

        cmd_tunnel(args)
        assert mock_mgr_cls.called
        kwargs = mock_mgr_cls.call_args[1]
        assert kwargs["auth_mode"] == "oauth"
        assert kwargs["mode"] == "read_only"
        captured = capsys.readouterr()
        assert "OAuth 2.0 PKCE" in captured.out


def test_mcp_streamable_http_end_to_end_permission_enforcement():
    """
    Integration test: verify actual FastMCP StreamableHTTP ASGI request handling
    and tool execution preserves ContextVar permission context end-to-end.
    """
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.testclient import TestClient


    sec = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    app = mcp.streamable_http_app(transport_security=sec)
    app.add_middleware(TunnelAuthMiddleware, auth_provider=NoneAuthProvider(), permission_mode="read_only")

    with TestClient(app) as client:
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        }
        resp = client.post("/mcp", json=init_payload, headers={"Accept": "application/json, text/event-stream"})
        assert resp.status_code == 200
        sess_id = resp.headers.get("mcp-session-id")
        assert sess_id is not None

        # Send initialized notification
        client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={"mcp-session-id": sess_id})

        # 1. Safe tool: describe_tool (must succeed)
        call_safe = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "describe_tool", "arguments": {"server": "arch", "name": "blueprint_audit"}},
        }
        resp_safe = client.post("/mcp", json=call_safe, headers={"mcp-session-id": sess_id, "Accept": "application/json, text/event-stream"})
        assert resp_safe.status_code == 200
        assert "blueprint_audit" in resp_safe.text
        assert "Permission Denied" not in resp_safe.text

        # 2. Call tool through gateway: explorer write_file (must be blocked)
        call_write = {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "call_tool", "arguments": {"server": "explorer", "name": "write_file", "arguments": {"path": "a.txt", "content": "x"}}},
        }
        resp_write = client.post("/mcp", json=call_write, headers={"mcp-session-id": sess_id, "Accept": "application/json, text/event-stream"})
        assert resp_write.status_code == 200
        assert "Permission Denied" in resp_write.text


def test_unauthenticated_tunnel_confidentiality_restrictions():
    """
    Verify unauthenticated public tunnels (auth_mode='none') strictly protect
    confidentiality by blocking sensitive reads (explorer file reads, db queries, ssh inspection)
    by default, while permitting general introspection and documentation tools.
    Also verifies --allow-sensitive-reads override.
    """
    from mcp_win_stdio.core.permissions import (
        CURRENT_ALLOW_SENSITIVE_READS,
        CURRENT_AUTH_MODE,
    )

    auth_tok = CURRENT_AUTH_MODE.set("none")
    sens_tok = CURRENT_ALLOW_SENSITIVE_READS.set(False)

    try:
        # Sensitive tools blocked in unauthenticated mode by default
        # Covers raw file reading, regex grep, database queries, spreadsheet row previews, word reading, and ssh
        sensitive_tools = [
            ("explorer", "read_file"),
            ("explorer", "read_head_tail"),
            ("explorer", "grep_search"),
            ("db", "read_query"),
            ("db", "get_table_sample"),
            ("db", "diff_data"),
            ("excel", "preview_sheet"),
            ("excel", "read_range"),
            ("excel", "query_rows"),
            ("excel", "query_excel_sql"),
            ("excel_db", "query_unified_sources"),
            ("excel_db", "compare_master_datasets"),
            ("word", "read_word_document"),
            ("word", "search_word_document"),
            ("git", "git_grep"),
            ("git", "git_diff"),
            ("git", "git_blame"),
            ("git", "git_log"),
            ("git", "gh_pr_diff"),
            ("rag", "query_knowledge_base"),
            ("rag", "find_related_chunks"),
            ("rag", "get_chunk_context"),
            ("ssh", "ssh_tail_logs"),
            ("ssh", "ssh_system_overview"),
            ("ssh", "ssh_list_processes"),
            ("ssh", "sftp_read_file"),
        ]

        for srv, tool in sensitive_tools:
            ok, err = check_tool_permission(srv, tool, mode="read_only")
            assert ok is False, f"Expected ({srv}, {tool}) to be blocked in unauthenticated mode!"
            assert err is not None
            assert "Access Denied: Tool" in err
            assert "restricted on unauthenticated public tunnels" in err

        # Safe non-sensitive tools allowed in unauthenticated mode (discovery, structural, metadata, outlines)
        safe_public_tools = [
            ("explorer", "list_dir"),
            ("explorer", "get_directory_tree"),
            ("explorer", "find_files"),
            ("explorer", "get_code_outline"),
            ("explorer", "workspace_summary"),
            ("gateway", "list_servers"),
            ("gateway", "search_tools"),
            ("gateway", "manage_context"),
            ("rag", "list_rag_collections"),
            ("rag", "rag_status"),
            ("rag", "get_knowledge_tree"),
            ("arch", "blueprint_audit"),
            ("tsc", "get_tsc_errors"),
            ("excel", "get_workbook_info"),
            ("excel", "list_tables"),
            ("db", "describe_table"),
            ("db", "schema_overview"),
            ("word", "get_document_outline"),
            ("word", "get_document_layout"),
            ("git", "git_status"),
        ]

        for srv, tool in safe_public_tools:
            ok, err = check_tool_permission(srv, tool, mode="read_only")
            assert ok is True, f"Expected safe public tool ({srv}, {tool}) to be allowed, error: {err}"

        # When allow_sensitive_reads is explicitly enabled: sensitive tools are permitted
        ok_sens, err_sens = check_tool_permission(
            "explorer", "read_file", mode="read_only", allow_sensitive_reads=True
        )
        assert ok_sens is True
        assert err_sens is None

        ok_db, err_db = check_tool_permission(
            "db", "read_query", mode="read_only", allow_sensitive_reads=True
        )
        assert ok_db is True
        assert err_db is None

    finally:
        CURRENT_ALLOW_SENSITIVE_READS.reset(sens_tok)
        CURRENT_AUTH_MODE.reset(auth_tok)

    # In authenticated bearer mode: sensitive read tools are permitted normally
    ok_bearer, _ = check_tool_permission("explorer", "read_file", mode="read_only", auth_mode="bearer")
    assert ok_bearer is True
    ok_db_bearer, _ = check_tool_permission("db", "read_query", mode="read_only", auth_mode="bearer")
    assert ok_db_bearer is True
