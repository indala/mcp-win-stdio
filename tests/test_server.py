"""
Unit and integration tests for mws server (Universal On-Demand MCP Gateway & Tool Router).
"""

import sys
from pathlib import Path

# Ensure root src and all package src paths are on sys.path
for p in Path("packages").glob("*/src"):
    sys.path.insert(0, str(p.resolve()))
sys.path.insert(0, str(Path("src").resolve()))

from mcp_win_stdio.server.catalog import (
    describe_tool as catalog_describe_tool,
)
from mcp_win_stdio.server.catalog import (
    generate_compact_signature,
    get_server_catalog,
    get_server_tools,
    normalize_arguments,
    search_tools,
)
from mcp_win_stdio.server.discovery import discover_available_servers
from mcp_win_stdio.server.process_pool import GLOBAL_POOL, MCPProcess, ProcessPool
from mcp_win_stdio.server.server import (
    call_tool,
    delete_workflow,
    describe_tool,
    get_active_sessions,
    get_server_prompt,
    list_server_prompts,
    list_server_resource_templates,
    list_server_resources,
    list_servers,
    list_workflows,
    read_server_resource,
    run_workflow,
    save_workflow,
    stop_server,
    use_server,
)


def test_dynamic_server_discovery():
    """Verify that servers are discovered 100% dynamically without hardcoding."""
    servers = discover_available_servers()
    assert isinstance(servers, dict)
    assert len(servers) >= 9

    # Core built-ins should be discovered dynamically
    for srv in ("excel", "word", "explorer", "tsc", "db", "git", "ssh", "rag", "excel-db"):
        assert srv in servers, f"Expected dynamically discovered server '{srv}'"
        assert servers[srv]["type"] == "builtin"
        assert "command" in servers[srv]
        assert "args" in servers[srv]


def test_server_catalog():
    """Verify get_server_catalog builds live status and dynamic tool counts."""
    catalog = get_server_catalog(include_tools=True, refresh=False)
    assert "total_servers" in catalog
    assert "servers" in catalog
    assert catalog["total_servers"] >= 9

    # Check db in catalog
    assert "db" in catalog["servers"]
    db_entry = catalog["servers"]["db"]
    assert db_entry["tool_count"] >= 34
    assert "read_query" in db_entry["tools"]
    assert "list_connections" in db_entry["tools"]

    # Check tsc in catalog
    assert "tsc" in catalog["servers"]
    tsc_entry = catalog["servers"]["tsc"]
    assert tsc_entry["tool_count"] == 12
    assert "list_projects" in tsc_entry["tools"]


def test_search_tools():
    """Verify natural language search across tools returning compact signatures and full schemas."""
    # 1. Search for SQL / query tools with default compact mode
    matches = search_tools(query="safe select query json sql", server="db", limit=5)
    assert len(matches) > 0
    top_tool = matches[0]
    assert top_tool["server"] == "db"
    assert top_tool["tool"] == "read_query"
    assert "signature" in top_tool
    assert "parameters" not in top_tool

    # 2. Detailed search returns complete JSON schema
    detailed_matches = search_tools(query="safe select query json sql", server="db", limit=5, detail=True)
    assert len(detailed_matches) > 0
    assert "parameters" in detailed_matches[0]
    assert "sql" in detailed_matches[0]["parameters"]["properties"]

    # 3. Cross-server search
    ts_matches = search_tools(query="typescript error suggestions", limit=5)
    assert any(m["server"] == "tsc" for m in ts_matches)


def test_describe_tool():
    """Verify catalog_describe_tool returns exact parameters and docstring."""
    desc = catalog_describe_tool("db", "read_query")
    assert desc is not None
    assert desc["server"] == "db"
    assert desc["tool"] == "read_query"
    assert "parameters" in desc
    assert "sql" in desc["parameters"]["properties"]
    assert "limit" in desc["parameters"]["properties"]

    # Non-existent tool returns None
    assert catalog_describe_tool("db", "non_existent_tool_xyz") is None


def test_process_pool_lazy_spawn_and_proxy():
    """Verify process pool lazily spawns child MCP process and executes tool call."""
    # Initial active sessions
    GLOBAL_POOL.shutdown_all()
    initial_sessions = GLOBAL_POOL.get_active_sessions()
    assert len(initial_sessions) == 0

    # Execute a tool via call_tool (spawns 'db' on-demand)
    res = call_tool(server="db", tool_name="list_connections", arguments={})
    assert res is not None
    assert "content" in res

    # Now 'db' should be an active session
    active = GLOBAL_POOL.get_active_sessions()
    assert len(active) == 1
    assert active[0]["server"] == "db"
    assert active[0]["tools_called"] >= 1

    # Graceful stop_server
    stop_res = stop_server("db")
    assert stop_res["stopped"] is True
    assert len(GLOBAL_POOL.get_active_sessions()) == 0


def test_call_tool_smart_routing():
    """Verify smart routing infers server when omitted, supports use_server, dot-notation, and merges kwargs."""
    GLOBAL_POOL.shutdown_all()

    # 1. Explicit use_server switches context
    ctx = use_server("db")
    assert ctx["success"] is True
    assert ctx["active_server"] == "db"

    # 2. Call list_connections without specifying server='db'
    res = call_tool(tool_name="list_connections")
    assert res is not None
    assert "content" in res

    # 3. Call via dot-notation: 'db.list_connections'
    dot_res = call_tool(tool_name="db.list_connections")
    assert dot_res is not None
    assert "content" in dot_res

    # 4. Unknown tool returns helpful error with available hints
    bad_res = call_tool(tool_name="unknown_tool_12345")
    assert bad_res.get("isError") is True
    assert "not found" in bad_res.get("error", "")

    GLOBAL_POOL.shutdown_all()


def test_server_meta_tools_api():
    """Verify FastMCP mws server functions return proper structures for agents."""
    # list_servers
    listing = list_servers(include_tools=False)
    assert "servers" in listing
    assert listing["total_servers"] >= 9

    # Verify each server has installed, status (active/inactive), tool_count, and description
    for s_name, s_info in listing["servers"].items():
        assert "installed" in s_info
        assert "status" in s_info
        assert s_info["status"] in ("active", "inactive", "not_installed")
        assert "tool_count" in s_info
        assert "description" in s_info

    # get_active_sessions
    sessions = get_active_sessions()
    assert isinstance(sessions, list)


def test_mcp_resources_and_prompts_are_proxied(monkeypatch):
    """Verify resources, templates, and prompts route to the selected child server."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from mcp_win_stdio.server import server as gateway

    calls = []

    class FakeProcess:
        def request_capability(self, method, params):
            calls.append((method, params))
            if method == "resources/read":
                return {"contents": [{"uri": params["uri"], "text": "hello"}]}
            responses = {
                "resources/list": {"resources": [{"uri": "file://readme"}]},
                "resources/templates/list": {"resourceTemplates": []},
                "prompts/list": {"prompts": [{"name": "summarize"}]},
                "prompts/get": {"messages": [{"role": "user", "content": {"type": "text", "text": "hello"}}]},
            }
            return responses[method]

    process = FakeProcess()
    pool = SimpleNamespace(
        get_or_spawn=Mock(return_value=process),
        circuit_breaker=SimpleNamespace(
            record_success=Mock(),
            record_infrastructure_failure=Mock(),
        ),
    )
    monkeypatch.setattr(gateway, "GLOBAL_POOL", pool)
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"docs": {}})

    assert list_server_resources("docs", cursor="next")["resources"][0]["uri"] == "file://readme"
    assert list_server_resource_templates("docs")["resourceTemplates"] == []
    assert read_server_resource("docs", "file://readme")["contents"][0]["text"] == "hello"
    assert list_server_prompts("docs")["prompts"][0]["name"] == "summarize"
    assert get_server_prompt("docs", "summarize", {"topic": "hello"})["messages"]
    assert calls == [
        ("resources/list", {"cursor": "next"}),
        ("resources/templates/list", {}),
        ("resources/read", {"uri": "file://readme"}),
        ("prompts/list", {}),
        ("prompts/get", {"name": "summarize", "arguments": {"topic": "hello"}}),
    ]


def test_mcp_capability_unknown_server_is_rejected(monkeypatch):
    """Unknown server names must not start a child process."""
    from unittest.mock import Mock

    from mcp_win_stdio.server import server as gateway

    pool = Mock()
    monkeypatch.setattr(gateway, "GLOBAL_POOL", pool)
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {})

    result = list_server_resources("missing")

    assert result["isError"] is True
    assert "Unknown server" in result["error"]
    pool.get_or_spawn.assert_not_called()


def test_mcp_capability_request_is_initialized_and_allowlisted():
    """Only supported MCP capability methods may be forwarded to child servers."""
    from unittest.mock import Mock

    import pytest

    process = object.__new__(MCPProcess)
    process.initialize = Mock()
    process.send_request = Mock(return_value={"resources": []})

    result = process.request_capability("resources/list", {"cursor": "next"})

    assert result == {"resources": []}
    process.initialize.assert_called_once_with()
    process.send_request.assert_called_once_with("resources/list", {"cursor": "next"}, timeout=60.0)
    with pytest.raises(ValueError, match="Unsupported MCP capability method"):
        process.request_capability("tools/call", {})


def test_mcp_capability_gateway_tools_are_registered():
    """Verify all resource and prompt gateway entry points are exposed by MWS."""
    import asyncio

    from mcp_win_stdio.server.server import mcp

    tool_names = {tool.name for tool in asyncio.run(mcp.list_tools())}

    assert {
        "list_server_resources",
        "list_server_resource_templates",
        "read_server_resource",
        "list_server_prompts",
        "get_server_prompt",
    }.issubset(tool_names)


def test_compact_signature_generation():
    """Verify generation of compact, human-readable signatures."""
    sig = generate_compact_signature(
        "preview_sheet",
        {
            "properties": {
                "file_path": {"type": "string"},
                "sheet_name": {"type": "string"},
                "nrows": {"type": "integer", "default": 10},
            },
            "required": ["file_path"],
        },
    )
    assert "file_path: string" in sig
    assert "sheet_name?: string" in sig
    assert "nrows?: integer = 10" in sig


def test_argument_normalization_and_aliases():
    """Verify smart aliasing and camelCase -> snake_case conversion."""
    # Test camelCase conversion against db.read_query (expects sql, limit, connection)
    args = {"sql": "SELECT 1;", "connectionName": "live_mysql"}
    norm = normalize_arguments("db", "read_query", args)
    assert norm["sql"] == "SELECT 1;"
    assert "connection" in norm  # mapped connectionName -> connection

    # Test shorthand alias mapping
    args2 = {"query": "SELECT 1;"}
    norm2 = normalize_arguments("db", "read_query", args2)
    assert "sql" in norm2
    assert norm2["sql"] == "SELECT 1;"


def test_server_workflow_tools():
    """Verify that mws server exposes and executes composite workflow tools."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmpdir:
        import os
        old_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)
            # 1. save_workflow
            saved = save_workflow(
                name="server_mock_wf",
                definition={
                    "title": "Mock Server Workflow",
                    "steps": [
                        {
                            "id": "s1",
                            "server": "explorer",
                            "tool": "workspace_summary",
                            "arguments": {"path": "."},
                        }
                    ],
                },
                scope="project",
            )
            assert saved["status"] == "success"

            # 2. list_workflows
            wfs = list_workflows()
            assert any(w["name"] == "server_mock_wf" for w in wfs)

            # 3. delete_workflow
            deleted = delete_workflow("server_mock_wf")
            assert deleted["deleted"] is True
        finally:
            os.chdir(old_cwd)


def test_manage_context_and_stack_injection():
    """Verify manage_context tool and context stack resolution in call_tool."""
    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import manage_context

    GLOBAL_CONTEXT.clear()

    # 1. Set and get context
    res = manage_context(action="set", type="db_connection", value="test_pg_db")
    assert res["status"] == "success"
    assert res["active"] == "test_pg_db"

    check = manage_context(action="get", type="db_connection")
    assert check["active"] == "test_pg_db"

    # 2. Push temporary override
    res_push = manage_context(action="push", type="db_connection", value="temp_analytics")
    assert res_push["status"] == "success"
    assert res_push["active"] == "temp_analytics"
    assert res_push["depth"] == 2

    # 3. Pop restores previous
    res_pop = manage_context(action="pop", type="db_connection")
    assert res_pop["status"] == "success"
    assert res_pop["popped"] == "temp_analytics"
    assert res_pop["active"] == "test_pg_db"

    # 4. Snapshot contains all contexts
    snap = manage_context(action="get")
    assert "contexts" in snap
    assert snap["contexts"]["db_connection"]["active"] == "test_pg_db"

    # 5. List active sessions
    sess_list = manage_context(action="list_sessions")
    assert sess_list["status"] == "success"
    assert any(s["session_id"] == "default" for s in sess_list["sessions"])

    GLOBAL_CONTEXT.clear()


def test_tool_schemas_anti_spoofing():
    """Verify public tools do NOT accept caller-supplied session_id."""
    import inspect

    from mcp_win_stdio.server.server import call_tool, manage_context, use_server

    for fn in (use_server, manage_context, call_tool):
        sig = inspect.signature(fn)
        assert "session_id" not in sig.parameters


def test_transport_session_isolation():
    """Verify distinct transport contexts resolve to isolated session environments."""
    from unittest.mock import MagicMock

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import manage_context

    GLOBAL_CONTEXT.clear()

    # Client A context
    ctx_a = MagicMock()
    conn_a = MagicMock()
    conn_a.session_id = "client_alpha"
    sess_a = MagicMock()
    sess_a._connection = conn_a
    ctx_a.request_context.session = sess_a

    # Client B context
    ctx_b = MagicMock()
    conn_b = MagicMock()
    conn_b.session_id = "client_beta"
    sess_b = MagicMock()
    sess_b._connection = conn_b
    ctx_b.request_context.session = sess_b

    # Client A sets database to db_alpha
    res_a = manage_context(action="set", type="db_connection", value="db_alpha", ctx=ctx_a)
    assert res_a["status"] == "success"
    assert res_a["session_id"] == "client_alpha"

    # Client B sets database to db_beta
    res_b = manage_context(action="set", type="db_connection", value="db_beta", ctx=ctx_b)
    assert res_b["status"] == "success"
    assert res_b["session_id"] == "client_beta"

    # Verify Client A sees db_alpha
    res_a_db = manage_context(action="get", type="db_connection", ctx=ctx_a)
    assert res_a_db["active"] == "db_alpha"

    # Verify Client B sees db_beta
    res_b_db = manage_context(action="get", type="db_connection", ctx=ctx_b)
    assert res_b_db["active"] == "db_beta"

    # Verify stdio / default session is untouched
    res_def = manage_context(action="get", type="workspace", ctx=None)
    assert res_def["active"] is None

    GLOBAL_CONTEXT.clear()


def test_missing_transport_identity_fails_safely():
    """Verify transport call without identifiable session fails safely with RuntimeError."""
    import pytest

    from mcp_win_stdio.server.server import manage_context

    anon_ctx = object()
    with pytest.raises(RuntimeError, match="Unable to resolve trusted transport identity"):
        manage_context(action="set", type="ssh_host", value="isolated-box", ctx=anon_ctx)


def test_spoofed_headers_are_rejected():
    """Verify raw request headers cannot be used to spoof another client's session ID."""
    import pytest

    from mcp_win_stdio.server.server import manage_context

    # An attacker provides an untrusted context containing spoofed headers
    class SpoofedContext:
        headers = {"mcp-session-id": "victim_session_id"}
        request_context = None
        session = None

    spoofed_ctx = SpoofedContext()

    with pytest.raises(RuntimeError, match="Unable to resolve trusted transport identity"):
        manage_context(action="get", type="workspace", ctx=spoofed_ctx)


def test_session_enumeration_protection():
    """Verify manage_context(action='list_sessions') returns only the calling client's session info."""
    from unittest.mock import MagicMock

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import manage_context

    GLOBAL_CONTEXT.clear()

    # Pre-populate session alpha and session beta
    GLOBAL_CONTEXT.set("workspace", "/repo/alpha", session_id="alpha_sid")
    GLOBAL_CONTEXT.set("workspace", "/repo/beta", session_id="beta_sid")

    # Client A calls list_sessions
    ctx_a = MagicMock()
    conn_a = MagicMock()
    conn_a.session_id = "alpha_sid"
    sess_a = MagicMock()
    sess_a._connection = conn_a
    ctx_a.request_context.session = sess_a

    res = manage_context(action="list_sessions", ctx=ctx_a)
    assert res["status"] == "success"
    sessions = res["sessions"]
    # Only caller's session is returned
    assert len(sessions) == 1
    assert sessions[0]["session_id"] == "alpha_sid"
    # Beta's session is NOT visible
    assert all(s["session_id"] != "beta_sid" for s in sessions)

    GLOBAL_CONTEXT.clear()


def test_transport_session_persistence_across_multiple_calls():
    """Verify real transport connection state persists session context across multiple tool calls."""
    from unittest.mock import MagicMock

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import manage_context

    GLOBAL_CONTEXT.clear()

    # Real transport connection with state dict
    conn = MagicMock()
    conn.session_id = None
    conn.state = {}
    sess = MagicMock()
    sess._connection = conn

    # FastMCP creates a Context for request 1
    ctx1 = MagicMock()
    ctx1.request_context.session = sess

    # Request 1 sets context
    res1 = manage_context(action="set", type="workspace", value="/persistent/project", ctx=ctx1)
    assert res1["status"] == "success"

    # FastMCP creates a new Context instance for request 2, but shares the same connection session
    ctx2 = MagicMock()
    ctx2.request_context.session = sess

    # Request 2 gets context and verifies it persisted
    res2 = manage_context(action="get", type="workspace", ctx=ctx2)
    assert res2["status"] == "success"
    assert res2["active"] == "/persistent/project"

    GLOBAL_CONTEXT.clear()


def test_e2e_mcp_transport_session_isolation_and_persistence():
    """
    End-to-end integration test verifying that real MCP ClientSession invocations
    over the transport share context across calls on the same connection,
    while a concurrent client on a separate connection is strictly isolated.
    """
    import json

    import anyio
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from mcp_win_stdio.server.server import mcp

    lowlevel_server = getattr(mcp, "_lowlevel_server", None) or mcp._mcp_server

    async def scenario():
        # Client 1 connects
        async with create_client_server_memory_streams() as (c1_stream, s1_stream):
            async with anyio.create_task_group() as tg1:
                tg1.start_soon(
                    lowlevel_server.run,
                    s1_stream[0],
                    s1_stream[1],
                    lowlevel_server.create_initialization_options(),
                )
                async with ClientSession(c1_stream[0], c1_stream[1]) as session1:
                    await session1.initialize()
                    # Client 1 sets its workspace
                    r1 = await session1.call_tool("manage_context", {"action": "set", "type": "workspace", "value": "/client1/ws"})
                    data1 = json.loads(r1.content[0].text)
                    assert data1["status"] == "success"
                    c1_sid = data1["session_id"]
                    assert c1_sid.startswith("mcp_conn_")

                    # Client 1 calls manage_context a second time: context persisted and session_id identical
                    r1_persisted = await session1.call_tool("manage_context", {"action": "get", "type": "workspace"})
                    data1_p = json.loads(r1_persisted.content[0].text)
                    assert data1_p["status"] == "success"
                    assert data1_p["session_id"] == c1_sid
                    assert data1_p["active"] == "/client1/ws"

                    # Client 2 connects concurrently over a separate transport connection
                    async with create_client_server_memory_streams() as (c2_stream, s2_stream):
                        async with anyio.create_task_group() as tg2:
                            tg2.start_soon(
                                lowlevel_server.run,
                                s2_stream[0],
                                s2_stream[1],
                                lowlevel_server.create_initialization_options(),
                            )
                            async with ClientSession(c2_stream[0], c2_stream[1]) as session2:
                                await session2.initialize()
                                # Client 2 must have an empty initial workspace (no leak from client 1)
                                r2_init = await session2.call_tool("manage_context", {"action": "get", "type": "workspace"})
                                data2_init = json.loads(r2_init.content[0].text)
                                assert data2_init["status"] == "success"
                                c2_sid = data2_init["session_id"]
                                assert c2_sid != c1_sid
                                assert data2_init["active"] is None

                                # Client 2 sets its own workspace
                                r2_set = await session2.call_tool("manage_context", {"action": "set", "type": "workspace", "value": "/client2/ws"})
                                data2_set = json.loads(r2_set.content[0].text)
                                assert data2_set["status"] == "success"
                                assert data2_set["session_id"] == c2_sid
                                assert data2_set["active"] == "/client2/ws"
                            tg2.cancel_scope.cancel()

                    # Re-verify Client 1 context was NOT overwritten by Client 2
                    r1_recheck = await session1.call_tool("manage_context", {"action": "get", "type": "workspace"})
                    data1_recheck = json.loads(r1_recheck.content[0].text)
                    assert data1_recheck["status"] == "success"
                    assert data1_recheck["session_id"] == c1_sid
                    assert data1_recheck["active"] == "/client1/ws"
                tg1.cancel_scope.cancel()

    anyio.run(scenario)


def test_agent_server_tool_disambiguation():
    """Verify that confusing a server name for a tool name is gracefully intercepted."""
    # 1. Agent calls describe_tool(name="db")
    res_desc = describe_tool(name="db")
    assert "notice" in res_desc
    assert "'db' is a sub-server, not a single tool." in res_desc["notice"]
    assert res_desc["server"] == "db"
    assert "available_tools" in res_desc
    assert len(res_desc["available_tools"]) > 0

    # 2. Agent calls call_tool(name="db")
    res_call = call_tool(name="db")
    assert res_call.get("isError") is True
    assert "'db' is a sub-server, not a tool." in res_call["error"]
    assert res_call["server"] == "db"
    assert "available_tools" in res_call
    assert "hint" in res_call


def test_dynamic_gateway_instructions_and_tool_descriptions():
    """Verify mcp.instructions and meta-tool descriptions dynamically reflect installed servers."""
    from unittest.mock import patch

    from mcp_win_stdio.server import server as srv_mod

    # 1. Default startup instructions and tool descriptions include discovered servers
    instructions = srv_mod.mcp.instructions or ""
    assert "Installed servers at startup" in instructions
    assert "db:" in instructions
    assert "tsc_project" not in instructions
    assert "'workspace'" in instructions

    tools_map = srv_mod.mcp._tool_manager._tools
    assert "Installed servers available via mws:" in tools_map["search_tools"].description
    assert "Installed servers available via mws:" in tools_map["list_servers"].description
    assert "Installed servers available via mws:" in tools_map["call_tool"].description

    # 2. Mocked dynamic server set (e.g. only 1 builtin + 1 custom plugin with control chars)
    fake_servers = {
        "db": {"type": "builtin", "description": "Built-in db MCP server"},
        "my-plugin": {"type": "plugin", "description": "Custom CRM\x00\n  sync plugin"},
    }
    try:
        with patch.object(srv_mod, "discover_available_servers", return_value=fake_servers):
            dyn_instructions = srv_mod.build_gateway_instructions()
            assert "Installed servers at startup (2):" in dyn_instructions
            assert "- db:" in dyn_instructions
            assert "- my-plugin: Custom CRM sync plugin" in dyn_instructions
            assert "\x00" not in dyn_instructions
            assert "- excel:" not in dyn_instructions

            # Idempotent tool description update
            srv_mod._apply_dynamic_tool_descriptions()
            srv_mod._apply_dynamic_tool_descriptions()
            search_desc = tools_map["search_tools"].description
            assert search_desc.count(srv_mod._DYNAMIC_SUMMARY_MARKER) == 1
            assert "- my-plugin: Custom CRM sync plugin" in search_desc
            assert "db, my-plugin" in tools_map["call_tool"].description

        # 3. Total character budget caps many plugins gracefully
        many_plugins = {
            f"plugin-{i:02d}": {"type": "plugin", "description": "x" * 120}
            for i in range(30)
        }
        with patch.object(srv_mod, "discover_available_servers", return_value=many_plugins):
            capped_instructions = srv_mod.build_gateway_instructions()
            assert "Installed servers at startup (30):" in capped_instructions
            assert "(+" in capped_instructions
            assert len(capped_instructions) < 2800
    finally:
        # Restore real descriptions so subsequent tests see the actual environment
        srv_mod._apply_dynamic_tool_descriptions()


def test_process_pool_preserves_large_payload_for_artifact_spill():
    """Verify >120K child responses are not truncated before gateway artifact spilling."""
    import json
    from unittest.mock import patch

    from mcp_win_stdio.server.process_pool import MCPProcess
    from mcp_win_stdio.server.server import GLOBAL_POOL, call_tool, read_artifact

    child = MCPProcess("db", "python", [])
    large_rows = [{"id": i, "payload": "x" * 200} for i in range(700)]
    raw_json = json.dumps({"rows": large_rows})
    assert len(raw_json) > 120_000

    # 1. Success payload >120K spills directly to artifact without json.loads/dumps double-buffering
    with patch("mcp_win_stdio.server.process_pool.json.loads", side_effect=AssertionError("should not parse >120K JSON")):
        formatted = child._format_result({"isError": False, "content": [{"type": "text", "text": raw_json}]})
    assert formatted["isError"] is False
    assert formatted["content"][0]["type"] == "json"
    assert formatted["content"][0]["data"]["_artifact"]["status"] == "spilled_to_artifact"
    assert formatted["content"][0]["data"]["_artifact"]["size_bytes"] > 120_000

    # 2. Error payload >120K is still truncated to protect context
    err_formatted = child._format_result({"isError": True, "content": [{"type": "text", "text": "E" * 130_000}]})
    assert err_formatted["isError"] is True
    assert "[Truncated:" in err_formatted["content"][0]["text"]

    # 3. End-to-end call_tool spills the complete >120K payload into a readable artifact
    with patch.object(GLOBAL_POOL, "get_or_spawn") as mock_spawn:
        mock_spawn.return_value.call_tool.return_value = formatted
        res = call_tool(server="db", name="read_query", arguments={"sql": "SELECT 1;"})
        artifact_meta = res["content"][0]["data"]["_artifact"]
        assert artifact_meta["status"] == "spilled_to_artifact"
        assert artifact_meta["size_bytes"] > 120_000
        handle = artifact_meta["handle"]
        art = read_artifact(handle=handle, offset=0, limit=100)
        assert art.get("error") is None

    # 4. Plain-text log >120K starting with '{' (malformed JSON) still reads bounded via read_artifact
    brace_log = "{2026-11-28} [INFO] startup\n" + ("log line\n" * 15_000)
    assert len(brace_log) > 120_000
    formatted_log = child._format_result({"isError": False, "content": [{"type": "text", "text": brace_log}]})
    log_handle = formatted_log["content"][0]["data"]["_artifact"]["handle"]
    log_art = read_artifact(handle=log_handle, offset=0, limit=50)
    assert log_art.get("isError") is not True
    assert log_art.get("error") is None
    assert log_art.get("returned_items") == 50
    assert log_art.get("has_more") is True
    assert log_art.get("total_items") == 15_001
    assert len(json.dumps(log_art)) < 16_000


