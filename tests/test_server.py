"""
Unit and integration tests for mws server (Universal On-Demand MCP Gateway & Tool Router).
"""

import os
import sys
from pathlib import Path

import pytest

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
    normalize_arguments,
    search_tools,
)
from mcp_win_stdio.server.discovery import discover_available_servers
from mcp_win_stdio.server.process_pool import GLOBAL_POOL, MCPProcess, ProcessPool
from mcp_win_stdio.server.server import (
    call_tool,
    create_engineering_report,
    delete_workflow,
    describe_tool,
    get_server_prompt,
    list_server_prompts,
    list_server_resource_templates,
    list_server_resources,
    list_servers,
    list_workflows,
    parallel_execute,
    plan_engineering_task,
    read_server_resource,
    save_workflow,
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


def test_plan_engineering_task_gateway_delegates_without_executing(monkeypatch):
    """Verify the MCP gateway tool delegates to the planning-only implementation."""
    import mcp_win_stdio.server.server as gateway_module

    expected = {"status": "plan_ready", "execution_started": False}
    captured = {}

    def fake_planner(**kwargs):
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(gateway_module, "build_engineering_plan", fake_planner)
    result = plan_engineering_task(
        task="Audit the author submission lifecycle",
        project_path="E:/projects/sample-app",
        max_tools_per_stage=2,
    )

    assert result is expected
    assert captured == {
        "task": "Audit the author submission lifecycle",
        "project_path": "E:/projects/sample-app",
        "max_tools_per_stage": 2,
    }


def test_create_engineering_report_gateway_delegates_to_validator(monkeypatch):
    """Verify report creation is delegated to the validating report writer."""
    import mcp_win_stdio.server.server as gateway_module

    expected = {"status": "created", "report_id": "eng-test"}
    captured = {}

    def fake_report_writer(**kwargs):
        captured.update(kwargs)
        return expected

    monkeypatch.setattr(gateway_module, "build_engineering_report", fake_report_writer)
    result = create_engineering_report(
        task="Audit the author submission lifecycle",
        project_path="E:/projects/sample-app",
        intent="engineering_audit",
        plan_id="plan-abc",
        planned_stage_ids=["trace"],
        evidence=[{"stage_id": "trace", "server": "explorer", "tool": "read_file"}],
    )

    assert result is expected
    assert captured["task"] == "Audit the author submission lifecycle"
    assert captured["project_path"] == "E:/projects/sample-app"
    assert captured["plan_id"] == "plan-abc"
    assert captured["planned_stage_ids"] == ["trace"]
    assert len(captured["evidence"]) == 1


def test_parallel_execute_delegates_to_dag_scheduler_and_call_tool(monkeypatch):
    """Batch calls use strict preflight and the normal per-call gateway dispatch path."""
    import mcp_win_stdio.server.server as gateway_module

    captured = {}
    ctx = object()
    expected = {
        "status": "success",
        "duration_ms": 12.5,
        "trace": [
            {"step_id": "db_read", "status": "success", "duration_ms": 5.0, "output": {"rows": []}},
            {"step_id": "git_status", "status": "success", "duration_ms": 7.5, "output": {"branch": "main"}},
        ],
    }

    monkeypatch.setattr(gateway_module, "discover_available_servers", lambda: {"db": {}, "git": {}})
    monkeypatch.setattr(
        gateway_module,
        "catalog_describe_tool",
        lambda server, tool: {"parameters": {"type": "object", "properties": {}, "required": []}},
    )

    def fake_call_tool(**kwargs):
        captured.setdefault("calls", []).append(kwargs)
        return {"status": "success"}

    def fake_run_workflow(*, name_or_def, call_tool_fn):
        captured["workflow"] = name_or_def
        call_tool_fn("db", "read_query", {"query": "SELECT 1"})
        call_tool_fn("git", "git_status", {})
        return dict(expected)

    monkeypatch.setattr(gateway_module, "call_tool", fake_call_tool)
    monkeypatch.setattr(gateway_module, "core_run_workflow", fake_run_workflow)

    result = parallel_execute(
        calls=[
            {"id": "db_read", "server": "db", "tool": "read_query", "arguments": {"query": "SELECT 1"}},
            {"id": "git_status", "server": "git", "tool": "git_status", "arguments": {}},
        ],
        ctx=ctx,
    )

    assert result["status"] == "success"
    assert result["execution_mode"] == "dag"
    assert result["same_server_policy"] == "audited_tool_policy"
    assert result["summary"] == {"total": 2, "succeeded": 2, "failed": 0, "skipped": 0}
    assert [item["id"] for item in result["results"]] == ["db_read", "git_status"]
    assert result["results"][1]["result"] == {"branch": "main"}
    assert captured["workflow"]["execution_mode"] == "dag"
    assert [step["id"] for step in captured["workflow"]["steps"]] == ["db_read", "git_status"]
    assert captured["workflow"]["steps"][0]["halt_on_failure"] is False
    assert captured["workflow"]["steps"][0]["continue_on_error"] is True
    assert captured["calls"] == [
        {"name": "read_query", "arguments": {"query": "SELECT 1"}, "server": "db", "ctx": ctx},
        {"name": "git_status", "arguments": {}, "server": "git", "ctx": ctx},
    ]


def test_parallel_execute_enforces_child_permissions_in_read_only(monkeypatch):
    import mcp_win_stdio.server.server as gateway_module
    from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE

    monkeypatch.setattr(gateway_module, "discover_available_servers", lambda: {"db": {}})
    monkeypatch.setattr(
        gateway_module,
        "catalog_describe_tool",
        lambda server, tool: {
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            }
        },
    )
    monkeypatch.setattr(gateway_module, "validate_workflow_preflight", lambda workflow, catalog_describe_fn, validate_required_arguments=True: [])
    monkeypatch.setattr(
        gateway_module.GLOBAL_POOL,
        "lease",
        lambda server: (_ for _ in ()).throw(AssertionError("Denied call must not spawn child process")),
    )

    token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        result = parallel_execute(calls=[
            {"id": "write_query", "server": "db", "tool": "execute_query", "arguments": {"query": "DELETE FROM records"}},
        ])
    finally:
        CURRENT_PERMISSION_MODE.reset(token)

    assert result["status"] == "failed"
    assert result["summary"]["failed"] == 1
    assert "Permission Denied" in result["results"][0]["result"]["error"]


def test_parallel_execute_preserves_partial_results(monkeypatch):
    import mcp_win_stdio.server.server as gateway_module

    monkeypatch.setattr(gateway_module, "discover_available_servers", lambda: {"db": {}, "git": {}, "excel": {}})
    monkeypatch.setattr(
        gateway_module,
        "catalog_describe_tool",
        lambda server, tool: {"parameters": {"type": "object", "properties": {}, "required": []}},
    )
    monkeypatch.setattr(
        gateway_module,
        "core_run_workflow",
        lambda **kwargs: {
            "duration_ms": 19,
            "trace": [
                {"step_id": "ok", "status": "success", "duration_ms": 5, "output": {"value": 1}},
                {"step_id": "bad", "status": "error", "duration_ms": 7, "output": {"isError": True, "error": "denied"}},
                {"step_id": "downstream", "status": "skipped", "output": None},
            ],
        },
    )

    result = parallel_execute(calls=[
        {"id": "ok", "server": "db", "tool": "read_query"},
        {"id": "bad", "server": "git", "tool": "git_status"},
        {"id": "downstream", "server": "excel", "tool": "preview_sheet", "depends_on": ["bad"]},
    ])

    assert result["status"] == "partial"
    assert result["summary"] == {"total": 3, "succeeded": 1, "failed": 1, "skipped": 1}
    assert [item["id"] for item in result["results"]] == ["ok", "bad", "downstream"]
    assert result["results"][1]["result"]["error"] == "denied"
    assert result["results"][2]["status"] == "skipped"


def test_parallel_execute_rejects_invalid_batches_before_execution(monkeypatch):
    import mcp_win_stdio.server.server as gateway_module

    monkeypatch.setattr(gateway_module, "discover_available_servers", lambda: {"db": {}})
    monkeypatch.setattr(
        gateway_module,
        "catalog_describe_tool",
        lambda server, tool: None if tool == "missing_tool" else {"parameters": {"type": "object", "properties": {}, "required": []}},
    )

    assert parallel_execute(calls=[])["status"] == "error"
    assert parallel_execute(calls=[{"id": "same", "server": "db", "tool": "read_query"},
                                   {"id": "same", "server": "db", "tool": "read_query"}])["status"] == "error"
    assert parallel_execute(calls=[{"id": "bad", "server": "unknown", "tool": "read_query"}])["status"] == "error"
    assert parallel_execute(calls=[{"id": "bad", "server": "db", "tool": "read_query", "arguments": []}])["status"] == "error"
    assert parallel_execute(calls=[{"id": "bad", "server": "db", "tool": "missing_tool"}])["status"] == "error"
    assert parallel_execute(calls=[{"id": f"call_{index}", "server": "db", "tool": "read_query"} for index in range(33)])["status"] == "error"
    assert parallel_execute(calls=[{"id": "bad", "server": "db", "tool": "read_query", "depends_on": ["missing"]}])["status"] == "preflight_failed"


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

    # Process shutdown remains an internal lifecycle operation, not an MCP tool.
    assert GLOBAL_POOL.stop_server("db") is True
    assert len(GLOBAL_POOL.get_active_sessions()) == 0


def test_call_tool_smart_routing():
    """Resolve unique tools from the catalog without any active-server context."""
    from unittest.mock import patch

    GLOBAL_POOL.shutdown_all()

    # A globally unique tool is routed without selecting/activating its server.
    res = call_tool(tool_name="list_connections")
    assert res is not None
    assert "content" in res

    # Dot notation remains an explicit, compact server-qualified route.
    dot_res = call_tool(tool_name="db.list_connections")
    assert dot_res is not None
    assert "content" in dot_res

    # Ambiguous names fail closed and cannot be disambiguated by stale server context.
    with patch("mcp_win_stdio.server.server.find_servers_for_tool", return_value=["db", "excel"]):
        ambiguous = call_tool(name="shared_tool")
    assert ambiguous.get("isError") is True
    assert ambiguous["candidate_servers"] == ["db", "excel"]
    assert "Specify the 'server' parameter" in ambiguous["error"]
    assert "active_server" not in ambiguous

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

    # Agent-facing listings expose capabilities, not package-installation details.
    for s_name, s_info in listing["servers"].items():
        assert "installed" not in s_info
        assert "is_installed" not in s_info
        assert "status" not in s_info
        assert "type" not in s_info
        assert "tool_count" in s_info
        assert "description" in s_info


def test_get_active_sessions_never_reports_negative_idle_or_uptime(monkeypatch):
    """Newly spawned child processes or lock-contended calls must never report negative idle_seconds."""
    import time as time_mod
    from types import SimpleNamespace

    from mcp_win_stdio.server.process_pool import ProcessPool

    pool = ProcessPool()
    try:
        future_ts = time_mod.time() + 5.0
        fake_proc = SimpleNamespace(
            pid=12345,
            started_at=future_ts,
            last_active_at=future_ts,
            tools_called_count=1,
            is_alive=lambda: True,
            is_available=lambda: True,
            has_pending_requests=lambda: False,
        )
        pool._processes["hostinger-dns"] = fake_proc  # type: ignore[assignment]

        sessions = pool.get_active_sessions()
        assert len(sessions) == 1
        assert sessions[0]["idle_seconds"] >= 0.0
        assert sessions[0]["uptime_seconds"] >= 0.0
    finally:
        pool._processes.clear()
        pool.stop_background_reaper()


def test_process_pool_shutdown_idempotent_and_preserves_keyboard_interrupt():
    """Repeated shutdown_all() is idempotent; KeyboardInterrupt still cleans remaining procs and re-raises."""
    from unittest.mock import Mock

    import pytest

    from mcp_win_stdio.server.process_pool import ProcessPool

    pool = ProcessPool()
    p1 = Mock()
    p1.terminate.side_effect = KeyboardInterrupt("ctrl-c")
    p2 = Mock()
    pool._processes["srv1"] = p1
    pool._processes["srv2"] = p2

    with pytest.raises(KeyboardInterrupt):
        pool.shutdown_all()

    p1.terminate.assert_called_once()
    p2.terminate.assert_called_once()
    assert pool._processes == {}

    # Repeated call is a safe no-op
    pool.shutdown_all()
    p1.terminate.assert_called_once()
    p2.terminate.assert_called_once()

    # _atexit_shutdown finishes cleanup even when KeyboardInterrupt occurs during cleanup
    p3 = Mock()
    p3.terminate.side_effect = KeyboardInterrupt("second ctrl-c")
    p4 = Mock()
    pool._processes["srv3"] = p3
    pool._processes["srv4"] = p4
    pool._atexit_shutdown()
    p3.terminate.assert_called_once()
    p4.terminate.assert_called_once()
    assert pool._processes == {}


def test_mcp_resources_and_prompts_are_proxied(monkeypatch):
    """Verify resources, templates, and prompts route to the selected child server."""
    from contextlib import nullcontext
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
        lease=Mock(side_effect=lambda _server: nullcontext(process)),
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
    pool.lease.assert_not_called()


def test_mcp_capability_request_is_initialized_and_allowlisted():
    """Only supported MCP capability methods may be forwarded to child servers."""
    import threading
    from unittest.mock import Mock

    import pytest

    process = object.__new__(MCPProcess)
    process._operation_lock = threading.RLock()
    process._pending_lock = threading.Lock()
    process._detached_request_ids = set()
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
        "plan_engineering_task",
        "create_engineering_report",
        "parallel_execute",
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

    # Server activation is no longer a session context; call_tool takes server directly.
    server_context = manage_context(action="set", type="server", value="db")
    assert server_context["status"] == "error"
    assert "Pass the server directly to call_tool" in server_context["error"]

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
    assert "server" not in snap["contexts"]
    assert snap["contexts"]["db_connection"]["active"] == "test_pg_db"

    # 5. List active sessions
    sess_list = manage_context(action="list_sessions")
    assert sess_list["status"] == "success"
    assert any(s["session_id"] == "default" for s in sess_list["sessions"])

    GLOBAL_CONTEXT.clear()


def test_tool_schemas_anti_spoofing():
    """Verify public tools do NOT accept caller-supplied session_id."""
    import inspect

    from mcp_win_stdio.server.server import call_tool, manage_context

    for fn in (manage_context, call_tool):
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
    from contextlib import ExitStack
    from unittest.mock import MagicMock

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import manage_context

    GLOBAL_CONTEXT.clear()

    # Real transport connection with state dict
    conn = MagicMock()
    conn.session_id = None
    conn.state = {}
    conn.exit_stack = ExitStack()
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

    session_id = conn.state["_mws_session_id"]
    assert session_id in GLOBAL_CONTEXT._sessions
    conn.exit_stack.close()
    assert session_id not in GLOBAL_CONTEXT._sessions

    GLOBAL_CONTEXT.clear()


def test_streamable_http_session_termination_releases_context_session():
    """Verify HTTP session termination releases the transport-owned context."""
    import inspect
    import time

    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.testclient import TestClient

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.core.tunnel import TunnelAuthMiddleware
    from mcp_win_stdio.core.tunnel_auth import NoneAuthProvider
    from mcp_win_stdio.server.server import mcp

    app_options: dict = {
        "transport_security": TransportSecuritySettings(enable_dns_rebinding_protection=False),
    }
    supports_idle_timeout = "session_idle_timeout" in inspect.signature(
        mcp.streamable_http_app
    ).parameters
    if supports_idle_timeout:
        app_options["session_idle_timeout"] = 0.5
    app = mcp.streamable_http_app(**app_options)
    app.add_middleware(
        TunnelAuthMiddleware,
        auth_provider=NoneAuthProvider(),
        permission_mode="read_only",
    )
    session_id = None
    try:
        with TestClient(app) as client:
            init_resp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {},
                        "clientInfo": {"name": "lifecycle-test", "version": "1.0"},
                    },
                },
                headers={"Accept": "application/json, text/event-stream"},
            )
            assert init_resp.status_code == 200
            session_id = init_resp.headers["mcp-session-id"]
            client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                headers={"mcp-session-id": session_id},
            )

            call_resp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "manage_context",
                        "arguments": {
                            "action": "get",
                            "type": "workspace",
                        },
                    },
                },
                headers={
                    "mcp-session-id": session_id,
                    "Accept": "application/json, text/event-stream",
                },
            )
            assert call_resp.status_code == 200
            assert session_id in call_resp.text
            assert session_id in GLOBAL_CONTEXT._sessions
            assert GLOBAL_CONTEXT.get("workspace", session_id=session_id) is None

            error_resp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "call_tool",
                        "arguments": {"name": "unused", "arguments": "not-json"},
                    },
                },
                headers={
                    "mcp-session-id": session_id,
                    "Accept": "application/json, text/event-stream",
                },
            )
            assert error_resp.status_code == 200
            assert "could not parse string as JSON" in error_resp.text
            assert session_id in GLOBAL_CONTEXT._sessions

            if not supports_idle_timeout:
                close_resp = client.delete(
                    "/mcp",
                    headers={"mcp-session-id": session_id},
                )
                assert close_resp.status_code == 200

            deadline = time.monotonic() + 3.0
            while session_id in GLOBAL_CONTEXT._sessions and time.monotonic() < deadline:
                time.sleep(0.01)
            assert session_id not in GLOBAL_CONTEXT._sessions
    finally:
        if session_id:
            GLOBAL_CONTEXT.release_session(session_id)


def test_call_tool_and_manage_context_share_transport_context_cleanup():
    """Verify all gateway context-using entry points share one transport identity."""
    from contextlib import ExitStack
    from types import SimpleNamespace
    from unittest.mock import patch

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server import server as server_module

    conn = SimpleNamespace(session_id=None, state={}, exit_stack=ExitStack())
    ctx = SimpleNamespace(request_context=SimpleNamespace(session=SimpleNamespace(_connection=conn)))
    previous_sessions = set(GLOBAL_CONTEXT._sessions)

    try:
        set_result = server_module.manage_context(
            action="set",
            type="workspace",
            value="/shared/transport",
            ctx=ctx,
        )
        session_id = set_result["session_id"]

        with patch.object(server_module, "discover_available_servers", return_value={"arch": {}}), patch.object(
            server_module,
            "get_server_catalog",
            return_value={
                "servers": {
                    "arch": {
                        "tools": [],
                        "status": "ready",
                        "installed": True,
                        "description": "test server",
                    }
                }
            },
        ):
            context_result = server_module.manage_context(action="get", ctx=ctx)
            tool_result = server_module.call_tool(name="", ctx=ctx)

        assert context_result["contexts"]["workspace"]["active"] == "/shared/transport"
        assert tool_result["isError"] is True
        assert set(GLOBAL_CONTEXT._sessions) - previous_sessions == {session_id}
        assert conn.state["_mws_session_id"] == session_id
    finally:
        conn.exit_stack.close()
        if "session_id" in locals():
            GLOBAL_CONTEXT.release_session(session_id)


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

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.server import mcp

    lowlevel_server = getattr(mcp, "_lowlevel_server", None) or mcp._mcp_server
    created_session_ids = []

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
                    data1 = json.loads(r1.content[0].text)  # type: ignore[union-attr]
                    assert data1["status"] == "success"
                    c1_sid = data1["session_id"]
                    assert c1_sid.startswith("mcp_conn_")
                    created_session_ids.append(c1_sid)

                    # Client 1 calls manage_context a second time: context persisted and session_id identical
                    r1_persisted = await session1.call_tool("manage_context", {"action": "get", "type": "workspace"})
                    data1_p = json.loads(r1_persisted.content[0].text)  # type: ignore[union-attr]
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
                                data2_init = json.loads(r2_init.content[0].text)  # type: ignore[union-attr]
                                assert data2_init["status"] == "success"
                                c2_sid = data2_init["session_id"]
                                assert c2_sid != c1_sid
                                created_session_ids.append(c2_sid)
                                assert data2_init["active"] is None

                                # Client 2 sets its own workspace
                                r2_set = await session2.call_tool("manage_context", {"action": "set", "type": "workspace", "value": "/client2/ws"})
                                data2_set = json.loads(r2_set.content[0].text)  # type: ignore[union-attr]
                                assert data2_set["status"] == "success"
                                assert data2_set["session_id"] == c2_sid
                                assert data2_set["active"] == "/client2/ws"
                            tg2.cancel_scope.cancel()

                    # Re-verify Client 1 context was NOT overwritten by Client 2
                    r1_recheck = await session1.call_tool("manage_context", {"action": "get", "type": "workspace"})
                    data1_recheck = json.loads(r1_recheck.content[0].text)  # type: ignore[union-attr]
                    assert data1_recheck["status"] == "success"
                    assert data1_recheck["session_id"] == c1_sid
                    assert data1_recheck["active"] == "/client1/ws"
                tg1.cancel_scope.cancel()

    anyio.run(scenario)
    assert all(sid not in GLOBAL_CONTEXT._sessions for sid in created_session_ids)


def test_e2e_mcp_transport_terminal_persistence_and_isolation(tmp_path: Path):
    """
    End-to-end integration test exercising terminal configuration, workspace aliases,
    command execution, manage_context, two-client isolation, and connection-close cleanup
    over real MCP ClientSession transports.
    """
    import json
    import sys
    from unittest.mock import patch

    import anyio
    from mcp.client.session import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.process_pool import GLOBAL_POOL
    from mcp_win_stdio.server.server import mcp

    ws_a = tmp_path / "client_a_ws"
    ws_b = tmp_path / "client_b_ws"
    ws_a.mkdir()
    ws_b.mkdir()

    lowlevel_server = getattr(mcp, "_lowlevel_server", None) or mcp._mcp_server
    created_session_ids: list[str] = []

    def _unwrap_client_result(res) -> dict:
        raw = json.loads(res.content[0].text)
        if isinstance(raw, dict) and isinstance(raw.get("content"), list):
            for item in raw["content"]:
                if isinstance(item, dict) and item.get("type") == "json" and isinstance(item.get("data"), dict):
                    return item["data"]
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    try:
                        parsed = json.loads(item["text"])
                        if isinstance(parsed, dict):
                            return parsed
                    except ValueError:
                        pass
        return raw

    async def scenario():
        async with create_client_server_memory_streams() as (c1_stream, s1_stream):
            async with anyio.create_task_group() as tg1:
                tg1.start_soon(
                    lowlevel_server.run,
                    s1_stream[0],
                    s1_stream[1],
                    lowlevel_server.create_initialization_options(),
                )
                async with ClientSession(c1_stream[0], c1_stream[1]) as session_a:
                    await session_a.initialize()

                    # Capture Client A session_id
                    a_info = _unwrap_client_result(
                        await session_a.call_tool("manage_context", {"action": "session_info"})
                    )
                    sid_a = a_info["sessions"][0]["session_id"]
                    created_session_ids.append(sid_a)

                    # 1. Configure a terminal workspace
                    cfg_a = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {"server": "terminal", "name": "terminal_configure", "arguments": {"workspace": str(ws_a)}},
                        )
                    )
                    assert cfg_a["status"] == "success"
                    assert Path(cfg_a["config"]["workspace"]).resolve() == ws_a.resolve()

                    # 2. Register an alias with select=True
                    add_a = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {
                                "server": "terminal",
                                "name": "terminal_workspace_add",
                                "arguments": {"alias": "proj", "path": str(ws_a), "select": True},
                            },
                        )
                    )
                    assert add_a["status"] == "success"
                    assert add_a["selected"] is True

                    # 3. List workspaces and verify alias and active workspace are present
                    list_a = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                        )
                    )
                    assert list_a["status"] == "success"
                    assert list_a["count"] == 1
                    assert Path(list_a["aliases"]["proj"]).resolve() == ws_a.resolve()
                    assert Path(list_a["active_workspace"]).resolve() == ws_a.resolve()
                    assert list_a["active_alias"] == "proj"

                    # 4. Run a command without passing workspace; verify it executes in ws_a
                    run_a = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {
                                "server": "terminal",
                                "name": "terminal_run",
                                "arguments": {
                                    "command": sys.executable,
                                    "args": ["-c", "import os; print(os.getcwd())"],
                                },
                            },
                        )
                    )
                    assert run_a["status"] == "success"
                    assert run_a["success"] is True
                    assert Path(run_a["steps"][0]["stdout"].strip()).resolve() == ws_a.resolve()

                    # 5. Configure another terminal property without changing workspace; verify workspace & alias intact
                    reconf_a = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {
                                "server": "terminal",
                                "name": "terminal_configure",
                                "arguments": {"type": "cmd"},
                            },
                        )
                    )
                    assert reconf_a["status"] == "success"
                    assert reconf_a["config"]["type"] == "cmd"
                    assert Path(reconf_a["config"]["workspace"]).resolve() == ws_a.resolve()

                    list_a2 = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                        )
                    )
                    assert list_a2["active_alias"] == "proj"
                    assert Path(list_a2["active_workspace"]).resolve() == ws_a.resolve()

                    # 6. Verify terminal context through manage_context
                    ctx_a = _unwrap_client_result(
                        await session_a.call_tool("manage_context", {"action": "get", "type": "terminal"})
                    )
                    assert ctx_a["status"] == "success"
                    assert ctx_a["session_id"] == sid_a
                    assert ctx_a["active"]["type"] == "cmd"
                    assert ctx_a["active"]["active_alias"] == "proj"
                    assert Path(ctx_a["active"]["workspace"]).resolve() == ws_a.resolve()

                    # Client B, independent connection
                    async with create_client_server_memory_streams() as (c2_stream, s2_stream):
                        async with anyio.create_task_group() as tg2:
                            tg2.start_soon(
                                lowlevel_server.run,
                                s2_stream[0],
                                s2_stream[1],
                                lowlevel_server.create_initialization_options(),
                            )
                            async with ClientSession(c2_stream[0], c2_stream[1]) as session_b:
                                await session_b.initialize()

                                b_info = _unwrap_client_result(
                                    await session_b.call_tool("manage_context", {"action": "session_info"})
                                )
                                sid_b = b_info["sessions"][0]["session_id"]
                                assert sid_b != sid_a
                                created_session_ids.append(sid_b)

                                # 1. Verify Client B starts with no terminal configuration or aliases
                                list_b_init = _unwrap_client_result(
                                    await session_b.call_tool(
                                        "call_tool",
                                        {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                                    )
                                )
                                assert list_b_init["status"] == "success"
                                assert list_b_init["aliases"] == {}
                                assert list_b_init["active_workspace"] is None
                                assert list_b_init["active_alias"] is None
                                assert list_b_init["count"] == 0

                                ctx_b_init = _unwrap_client_result(
                                    await session_b.call_tool("manage_context", {"action": "get", "type": "terminal"})
                                )
                                assert ctx_b_init["active"] is None

                                # 2. Register its own alias using the same alias name ("proj") but ws_b
                                add_b = _unwrap_client_result(
                                    await session_b.call_tool(
                                        "call_tool",
                                        {
                                            "server": "terminal",
                                            "name": "terminal_workspace_add",
                                            "arguments": {"alias": "proj", "path": str(ws_b), "select": True},
                                        },
                                    )
                                )
                                assert add_b["status"] == "success"
                                assert add_b["selected"] is True

                                # 3. Verify Client B's workspace and aliases are isolated from Client A
                                list_b = _unwrap_client_result(
                                    await session_b.call_tool(
                                        "call_tool",
                                        {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                                    )
                                )
                                assert list_b["count"] == 1
                                assert Path(list_b["aliases"]["proj"]).resolve() == ws_b.resolve()
                                assert Path(list_b["active_workspace"]).resolve() == ws_b.resolve()
                                assert list_b["active_alias"] == "proj"

                                run_b = _unwrap_client_result(
                                    await session_b.call_tool(
                                        "call_tool",
                                        {
                                            "server": "terminal",
                                            "name": "terminal_run",
                                            "arguments": {
                                                "command": sys.executable,
                                                "args": ["-c", "import os; print(os.getcwd())"],
                                            },
                                        },
                                    )
                                )
                                assert run_b["status"] == "success"
                                assert Path(run_b["steps"][0]["stdout"].strip()).resolve() == ws_b.resolve()
                            tg2.cancel_scope.cancel()

                    # Client B's connection closed -> its session must be cleaned up
                    assert sid_b not in GLOBAL_CONTEXT._sessions

                    # Recheck Client A: original alias and workspace must still exist and not be overwritten
                    list_a_recheck = _unwrap_client_result(
                        await session_a.call_tool(
                            "call_tool",
                            {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                        )
                    )
                    assert list_a_recheck["count"] == 1
                    assert Path(list_a_recheck["aliases"]["proj"]).resolve() == ws_a.resolve()
                    assert Path(list_a_recheck["active_workspace"]).resolve() == ws_a.resolve()
                    assert list_a_recheck["active_alias"] == "proj"
                tg1.cancel_scope.cancel()

    try:
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            anyio.run(scenario)
        assert all(sid not in GLOBAL_CONTEXT._sessions for sid in created_session_ids)
    finally:
        GLOBAL_POOL.stop_server("terminal")
        for sid in created_session_ids:
            GLOBAL_CONTEXT.release_session(sid)


def test_e2e_mcp_modern_envelope_stream_terminal_persistence_and_isolation(tmp_path: Path):
    """
    End-to-end integration test over the MCP 2026-07-28 per-request-envelope stream
    protocol (_serve_modern_stream, where Connection.from_envelope is built per request)
    verifying terminal persistence, two-client isolation, and stream-close cleanup.
    """
    import gc
    import json
    from unittest.mock import patch

    import anyio
    from mcp import types
    from mcp.shared.memory import create_client_server_memory_streams
    from mcp.shared.message import SessionMessage

    from mcp_win_stdio.core.context import GLOBAL_CONTEXT
    from mcp_win_stdio.server.process_pool import GLOBAL_POOL
    from mcp_win_stdio.server.server import mcp

    ws_a = tmp_path / "modern_a"
    ws_b = tmp_path / "modern_b"
    ws_a.mkdir()
    ws_b.mkdir()

    lowlevel_server = getattr(mcp, "_lowlevel_server", None) or mcp._mcp_server
    created_session_ids: list[str] = []

    async def _modern_call(c_stream, req_id: int, tool_name: str, arguments: dict) -> dict:
        req = types.JSONRPCRequest(
            jsonrpc="2.0",
            id=req_id,
            method="tools/call",
            params={
                "name": tool_name,
                "arguments": arguments,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        )
        await c_stream[1].send(SessionMessage(req))
        resp = await c_stream[0].receive()
        raw = json.loads(resp.message.result["content"][0]["text"])
        if isinstance(raw, dict) and isinstance(raw.get("content"), list):
            for item in raw["content"]:
                if isinstance(item, dict) and item.get("type") == "json" and isinstance(item.get("data"), dict):
                    return item["data"]
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    try:
                        parsed = json.loads(item["text"])
                        if isinstance(parsed, dict):
                            return parsed
                    except ValueError:
                        pass
        return raw

    async def scenario():
        async with create_client_server_memory_streams() as (c1_stream, s1_stream):
            async with anyio.create_task_group() as tg1:
                tg1.start_soon(
                    lowlevel_server.run,
                    s1_stream[0],
                    s1_stream[1],
                    lowlevel_server.create_initialization_options(),
                )
                info_a = await _modern_call(c1_stream, 1, "manage_context", {"action": "session_info"})
                sid_a = info_a["sessions"][0]["session_id"]
                created_session_ids.append(sid_a)

                cfg_a = await _modern_call(
                    c1_stream,
                    2,
                    "call_tool",
                    {"server": "terminal", "name": "terminal_configure", "arguments": {"workspace": str(ws_a)}},
                )
                assert cfg_a["status"] == "success"

                add_a = await _modern_call(
                    c1_stream,
                    3,
                    "call_tool",
                    {
                        "server": "terminal",
                        "name": "terminal_workspace_add",
                        "arguments": {"alias": "root", "path": str(ws_a), "select": True},
                    },
                )
                assert add_a["status"] == "success"

                list_a = await _modern_call(
                    c1_stream,
                    4,
                    "call_tool",
                    {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                )
                assert list_a["count"] == 1
                assert Path(list_a["aliases"]["root"]).resolve() == ws_a.resolve()
                assert Path(list_a["active_workspace"]).resolve() == ws_a.resolve()
                assert list_a["active_alias"] == "root"

                async with create_client_server_memory_streams() as (c2_stream, s2_stream):
                    async with anyio.create_task_group() as tg2:
                        tg2.start_soon(
                            lowlevel_server.run,
                            s2_stream[0],
                            s2_stream[1],
                            lowlevel_server.create_initialization_options(),
                        )
                        info_b = await _modern_call(c2_stream, 1, "manage_context", {"action": "session_info"})
                        sid_b = info_b["sessions"][0]["session_id"]
                        assert sid_b != sid_a
                        created_session_ids.append(sid_b)

                        list_b_init = await _modern_call(
                            c2_stream,
                            2,
                            "call_tool",
                            {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                        )
                        assert list_b_init["aliases"] == {}
                        assert list_b_init["active_workspace"] is None

                        await _modern_call(
                            c2_stream,
                            3,
                            "call_tool",
                            {
                                "server": "terminal",
                                "name": "terminal_workspace_add",
                                "arguments": {"alias": "root", "path": str(ws_b), "select": True},
                            },
                        )
                        list_b = await _modern_call(
                            c2_stream,
                            4,
                            "call_tool",
                            {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                        )
                        assert Path(list_b["active_workspace"]).resolve() == ws_b.resolve()
                        tg2.cancel_scope.cancel()

                list_a_recheck = await _modern_call(
                    c1_stream,
                    5,
                    "call_tool",
                    {"server": "terminal", "name": "terminal_workspace_list", "arguments": {}},
                )
                assert Path(list_a_recheck["active_workspace"]).resolve() == ws_a.resolve()
                assert list_a_recheck["active_alias"] == "root"
                tg1.cancel_scope.cancel()

    try:
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            anyio.run(scenario)
        gc.collect()
        assert all(sid not in GLOBAL_CONTEXT._sessions for sid in created_session_ids)
    finally:
        GLOBAL_POOL.stop_server("terminal")
        for sid in created_session_ids:
            GLOBAL_CONTEXT.release_session(sid)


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
    """Verify gateway instructions include available servers + agent guidance without internal type/status jargon."""
    from unittest.mock import patch

    from mcp_win_stdio.server import server as srv_mod

    instructions = srv_mod.mcp.instructions or ""
    assert "Available Servers & Capabilities" in instructions
    assert "Agent Guidance" in instructions
    assert "list_servers" in instructions
    assert "call_tool" in instructions
    assert "describe_tool" in instructions
    assert "'workspace'" in instructions
    assert "'terminal'" in instructions
    assert "tsc_project" not in instructions
    for forbidden in ("builtin", "foreign mcp", "type: foreign", "inactive"):
        assert forbidden not in instructions.lower()

    tools_map = srv_mod.mcp._tool_manager._tools
    assert "Installed servers available via mws:" in tools_map["list_servers"].description
    assert "inactive" not in tools_map["list_servers"].description.lower()
    assert len(tools_map) == 18
    assert "get_active_sessions" not in tools_map
    assert "call_server" not in tools_map
    assert "stop_server" not in tools_map
    for tool_name in ("search_tools", "call_tool"):
        assert "Installed servers available via mws:" not in tools_map[tool_name].description

    fake_servers = {
        "db": {"type": "builtin", "description": "Built-in db MCP server"},
        "remote-api": {"type": "foreign", "description": "Remote API server"},
        "my-plugin": {"type": "plugin", "description": "Custom CRM\x00\n  sync plugin"},
    }
    try:
        with patch.object(srv_mod, "discover_available_servers", return_value=fake_servers):
            dyn_instructions = srv_mod.build_gateway_instructions()
            assert "Built-in servers" not in dyn_instructions
            assert "Foreign MCP servers" not in dyn_instructions
            assert "External / Plugin servers" not in dyn_instructions
            assert "- `db`:" in dyn_instructions
            assert "- `remote-api`: Remote API server" in dyn_instructions
            assert "- `my-plugin`: Custom CRM sync plugin" in dyn_instructions
            assert "\x00" not in dyn_instructions

            # Idempotent inventory update appears only in list_servers
            srv_mod._apply_dynamic_tool_descriptions()
            srv_mod._apply_dynamic_tool_descriptions()
            list_desc = tools_map["list_servers"].description
            assert list_desc.count(srv_mod._DYNAMIC_SUMMARY_MARKER) == 1
            assert "- my-plugin: Custom CRM sync plugin" in list_desc
            assert srv_mod._DYNAMIC_SUMMARY_MARKER not in tools_map["search_tools"].description
            assert srv_mod._DYNAMIC_SUMMARY_MARKER not in tools_map["call_tool"].description

        many_plugins = {f"plugin-{i:02d}": {"type": "plugin", "description": "x" * 120} for i in range(40)}
        with patch.object(srv_mod, "discover_available_servers", return_value=many_plugins):
            capped_instructions = srv_mod.build_gateway_instructions()
            assert "more servers omitted" in capped_instructions

            srv_mod._apply_dynamic_tool_descriptions()
            capped_description = tools_map["list_servers"].description
            assert "(+" in capped_description
            assert len(capped_description) < 5000
    finally:
        srv_mod._apply_dynamic_tool_descriptions()


@pytest.fixture
def artifact_request_context():
    from mcp_win_stdio.core.permissions import (
        CURRENT_AUTHENTICATED,
        CURRENT_PRINCIPAL_ID,
        CURRENT_SESSION_ID,
    )

    principal_token = CURRENT_PRINCIPAL_ID.set("pool-artifact-principal")
    session_token = CURRENT_SESSION_ID.set("pool-artifact-session")
    authenticated_token = CURRENT_AUTHENTICATED.set(True)
    yield
    CURRENT_AUTHENTICATED.reset(authenticated_token)
    CURRENT_SESSION_ID.reset(session_token)
    CURRENT_PRINCIPAL_ID.reset(principal_token)


def test_process_pool_preserves_large_payload_for_artifact_spill(artifact_request_context):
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
    with patch.object(GLOBAL_POOL, "lease") as mock_lease:
        mock_lease.return_value.__enter__.return_value.call_tool.return_value = formatted
        res = call_tool(server="db", name="read_query", arguments={"sql": "SELECT 1;"})
        artifact_meta = res["content"][0]["data"]["_artifact"]
        assert artifact_meta["status"] == "spilled_to_artifact"
        assert artifact_meta["size_bytes"] > 120_000
        handle = artifact_meta["handle"]
        art = read_artifact(handle=handle, offset=0, limit=100)
        assert art.get("error") is None

        mock_lease.return_value.__enter__.return_value.call_tool.return_value = {
            "isError": True,
            "content": [
                {
                    "type": "text",
                    "text": (
                        "Error executing tool: unsupported_format: query_excel_sql does not support CSV input. "
                        "Hint: convert the file to an Excel workbook."
                    ),
                }
            ],
        }
        error = call_tool(
            server="excel",
            name="query_excel_sql",
            arguments={"file_path": "sample.csv", "sql_query": "SELECT * FROM sheet"},
        )
        assert error["isError"] is True
        assert error["server"] == "excel"
        assert error["tool"] == "query_excel_sql"
        assert error["content"][0]["text"].startswith("Error executing tool: unsupported_format:")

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


def test_foreign_mcp_config_discovery_and_cli(tmp_path, monkeypatch, capsys):
    import argparse
    import json

    from mcp_win_stdio import cli
    from mcp_win_stdio.server import config as srv_cfg
    from mcp_win_stdio.server.discovery import discover_available_servers

    foreign_file = tmp_path / "foreign_mcp.json"
    custom_file = tmp_path / "server_custom.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "SERVER_CUSTOM_FILE", custom_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})

    # Old server_custom.json external_servers is ignored (no fallback)
    custom_file.write_text(
        json.dumps({"external_servers": {"legacy": {"command": "node", "args": ["old.js"]}}}),
        encoding="utf-8",
    )

    # Auto-test runs on add; mock _test_foreign_mcp_spec to verify it is invoked
    tested = []
    monkeypatch.setattr(cli, "_test_foreign_mcp_spec", lambda n, s: tested.append((n, s)) or True)

    # 1. Interactive add prompts name, cmd, Arg 1..N, Env KEY=VALUE, cwd, desc and auto-tests
    answers = iter(
        [
            "fs-ext",
            "npx",
            "-y",
            "@modelcontextprotocol/server-filesystem",
            str(tmp_path),
            "",  # end args
            "NODE_ENV=production",
            "",  # end env
            str(tmp_path),
            "External FS",
        ]
    )
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    cli.cmd_mcp_add(argparse.Namespace(name=None, command_bin=None, json=None))

    assert len(tested) == 1
    assert tested[0][0] == "fs-ext"
    saved = json.loads(foreign_file.read_text(encoding="utf-8"))
    assert "fs-ext" in saved["mcpServers"]
    assert saved["mcpServers"]["fs-ext"]["args"] == [
        "-y",
        "@modelcontextprotocol/server-filesystem",
        str(tmp_path),
    ]
    assert saved["mcpServers"]["fs-ext"]["env"] == {"NODE_ENV": "production"}
    assert saved["mcpServers"]["fs-ext"]["cwd"] == str(tmp_path)

    discovered = discover_available_servers()
    assert "fs-ext" in discovered
    assert discovered["fs-ext"]["type"] == "foreign"
    assert discovered["fs-ext"]["env"] == {"NODE_ENV": "production"}
    assert "legacy" not in discovered

    # 2. Disable/enable/view/remove lifecycle
    cli.cmd_mcp_toggle(argparse.Namespace(name="fs-ext"), enabled=False)
    assert "fs-ext" not in discover_available_servers()
    cli.cmd_mcp_toggle(argparse.Namespace(name="fs-ext"), enabled=True)
    assert "fs-ext" in discover_available_servers()
    cli.cmd_mcp_list(argparse.Namespace())
    assert "fs-ext" in capsys.readouterr().out
    cli.cmd_mcp_remove(argparse.Namespace(name="fs-ext"))
    assert "fs-ext" not in discover_available_servers()


def test_foreign_mcp_normalization_collisions_and_strict_validation(tmp_path, monkeypatch):
    import argparse
    import json
    from unittest.mock import MagicMock, patch

    import pytest

    from mcp_win_stdio import cli
    from mcp_win_stdio.server import catalog
    from mcp_win_stdio.server import config as srv_cfg
    from mcp_win_stdio.server.discovery import discover_available_servers
    from mcp_win_stdio.server.server import GLOBAL_POOL, call_tool

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})
    monkeypatch.setattr(catalog, "_IN_MEMORY_CACHE", {})
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(catalog, "_save_disk_cache", lambda _d: None)

    # 1. Uppercase and underscore names normalize cleanly while preserving display_name
    foreign_file.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "MyMCP": {"command": "python", "args": ["-V"]},
                    "my_foreign_mcp": {"command": "node", "args": ["srv.js"]},
                }
            }
        ),
        encoding="utf-8",
    )
    discovered = discover_available_servers()
    assert "mymcp" in discovered
    assert discovered["mymcp"]["display_name"] == "MyMCP"
    assert "my-foreign-mcp" in discovered
    assert discovered["my-foreign-mcp"]["display_name"] == "my_foreign_mcp"

    # 2. Tool listing & invocation resolve MyMCP, my_foreign_mcp, and my-foreign-mcp consistently
    mock_proc = MagicMock()
    mock_proc.list_tools.return_value = [{"name": "ping", "description": "Ping", "parameters": {}}]
    mock_proc.call_tool.return_value = {"isError": False, "content": [{"type": "text", "text": "pong"}]}
    with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"), patch.object(
        GLOBAL_POOL, "lease"
    ) as mock_lease:
        mock_lease.return_value.__enter__.return_value = mock_proc
        for alias in ("MyMCP", "mymcp", "my_foreign_mcp", "my-foreign-mcp"):
            hits = catalog.search_tools(query="ping", server=alias)
            assert len(hits) == 1
            assert hits[0]["name"] == "ping"
            res = call_tool(server=alias, name="ping", arguments={})
            assert res["isError"] is False

    # 3. Duplicate names after normalization raise ValueError (never silently overwrite)
    foreign_file.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "my_foreign_mcp": {"command": "node", "args": ["a.js"]},
                    "my-foreign-mcp": {"command": "node", "args": ["b.js"]},
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Duplicate foreign MCP"):
        discover_available_servers()

    # 4. Collision with built-in MCP server raises ValueError and is blocked on add
    foreign_file.write_text(
        json.dumps({"mcpServers": {"excel_db": {"command": "node", "args": ["bad.js"]}}}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="collides with builtin server"):
        discover_available_servers()

    # Reset to a valid config for CLI add/edit failure tests
    foreign_file.write_text(
        json.dumps({"mcpServers": {"valid_srv": {"command": "python", "args": ["ok.py"]}}}),
        encoding="utf-8",
    )
    assert cli._save_foreign_mcp_with_auto_test("DB", {"command": "python", "args": []}) is False
    assert cli._save_foreign_mcp_with_auto_test("valid-srv", {"command": "python", "args": []}) is False
    assert cli._save_foreign_mcp_with_auto_test("bad.name", {"command": "python", "args": []}) is False
    assert cli._save_foreign_mcp_with_auto_test("bad/name", {"command": "python", "args": []}) is False
    assert cli._save_foreign_mcp_with_auto_test("bad name", {"command": "python", "args": []}) is False

    # 5. Failed auto-test aborts add without saving & cleans up subprocess
    terminated = []

    class FailingProc:
        def __init__(self, *args, **kwargs):
            pass

        def initialize(self):
            raise TimeoutError("timed out")

        def terminate(self):
            terminated.append(True)

    monkeypatch.setattr("mcp_win_stdio.server.process_pool.MCPProcess", FailingProc)
    with pytest.raises(SystemExit):
        cli.cmd_mcp_add(
            argparse.Namespace(
                name="new_srv",
                command_bin="python",
                server_args=["bad.py"],
                env=[],
                cwd=None,
                desc=None,
                json=None,
            )
        )
    assert terminated == [True]
    saved_after_add = json.loads(foreign_file.read_text(encoding="utf-8"))
    assert "new_srv" not in saved_after_add["mcpServers"]

    # 6. Failed auto-test on edit preserves existing configuration untouched
    answers = iter(["broken_cmd", "n", "bad.py", "", "n", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))
    cli.cmd_mcp_edit(argparse.Namespace(name="valid_srv"))
    assert len(terminated) == 2
    saved_after_edit = json.loads(foreign_file.read_text(encoding="utf-8"))
    assert saved_after_edit["mcpServers"]["valid_srv"]["command"] == "python"


def test_process_pool_canonicalization_and_init_failure_cleanup(tmp_path, monkeypatch):
    import pytest

    from mcp_win_stdio.server.process_pool import CircuitBreaker

    pool = ProcessPool()
    pool.circuit_breaker = CircuitBreaker(state_file=tmp_path / "breaker.json")

    # Empty/whitespace names are rejected
    with pytest.raises(ValueError, match="Invalid empty server name"):
        with pool.lease("   "):
            pass
    with pytest.raises(ValueError, match="Invalid empty server name"):
        pool.stop_server("   ")

    monkeypatch.setattr(
        "mcp_win_stdio.server.process_pool.discover_available_servers",
        lambda: {"my-srv": {"name": "my-srv", "command": "python", "args": []}},
    )

    events = []

    def make_proc_cls(init_exc=None, term_exc=None):
        class StubProc:
            def __init__(self, name, command, args, env_overrides=None, cwd=None):
                events.append(("init_obj", name))
                self.ready = False
                self.leases = 0

            def initialize(self):
                if init_exc is not None:
                    raise init_exc
                self.ready = True

            def try_acquire_lease(self):
                if not self.ready:
                    return False
                self.leases += 1
                return True

            def release_lease(self):
                self.leases -= 1

            def mark_retiring(self, force=False):
                self.ready = False
                return True

            def is_alive(self):
                return True

            def is_available(self):
                return True

            def terminate(self):
                events.append(("terminate",))
                self.ready = False
                if term_exc is not None:
                    raise term_exc

        return StubProc

    # 1. Initialize failure, timeout, unexpected error, and cleanup failure all terminate & propagate
    for exc in (RuntimeError("boom"), TimeoutError("timed out"), KeyError("unexpected")):
        events.clear()
        pool.circuit_breaker.consecutive_failures.clear()
        pool.circuit_breaker.opened_at.clear()
        monkeypatch.setattr("mcp_win_stdio.server.process_pool.MCPProcess", make_proc_cls(init_exc=exc))
        with pytest.raises(type(exc)):
            with pool.lease("  My_Srv  "):
                pass
        assert events == [("init_obj", "my-srv"), ("terminate",)]
        assert "my-srv" not in pool._processes

    # Cleanup failure must not mask the original initialization exception
    events.clear()
    pool.circuit_breaker.consecutive_failures.clear()
    pool.circuit_breaker.opened_at.clear()
    monkeypatch.setattr(
        "mcp_win_stdio.server.process_pool.MCPProcess",
        make_proc_cls(init_exc=TimeoutError("init timeout"), term_exc=OSError("kill failed")),
    )
    with pytest.raises(TimeoutError, match="init timeout"):
        with pool.lease("my_srv"):
            pass
    assert events == [("init_obj", "my-srv"), ("terminate",)]

    # 2. Successful initialization is NOT terminated and stop_server canonicalizes
    events.clear()
    pool.circuit_breaker.consecutive_failures.clear()
    pool.circuit_breaker.opened_at.clear()
    monkeypatch.setattr("mcp_win_stdio.server.process_pool.MCPProcess", make_proc_cls())
    with pool.lease("  MY_SRV ") as proc:
        assert proc is not None
    assert events == [("init_obj", "my-srv")]
    assert pool.stop_server(" my-srv ") is True
    assert events == [("init_obj", "my-srv"), ("terminate",)]


def test_foreign_config_integrity_atomic_writes_and_concurrency(tmp_path, monkeypatch):
    import json
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from mcp_win_stdio.server import config as srv_cfg

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})

    # 1. Malformed JSON and invalid structures raise ValueError
    foreign_file.write_text("{bad json", encoding="utf-8")
    with pytest.raises(ValueError, match="Malformed JSON"):
        srv_cfg.read_foreign_mcp_config()

    foreign_file.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="top-level value must be an object"):
        srv_cfg.read_foreign_mcp_config()

    foreign_file.write_text('{"mcpServers": []}', encoding="utf-8")
    with pytest.raises(ValueError, match="'mcpServers' must be a JSON object"):
        srv_cfg.read_foreign_mcp_config()

    # 2. Atomic write failure preserves existing file and cleans temp files
    valid_payload = {"mcpServers": {"keep": {"command": "python", "args": []}}}
    srv_cfg.write_foreign_mcp_config(valid_payload)
    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", lambda _s, _d: (_ for _ in ()).throw(OSError("disk full")))
        with pytest.raises((OSError, ValueError), match="disk full"):
            srv_cfg.write_foreign_mcp_config({"mcpServers": {"broken": {"command": "x"}}})
    assert json.loads(foreign_file.read_text(encoding="utf-8")) == valid_payload
    assert not list(tmp_path.glob(".foreign_mcp_*.tmp"))

    # 3. Concurrent read-modify-write transactions do not overwrite each other
    def _add_entry(idx: int):
        with srv_cfg.foreign_mcp_transaction():
            cfg = srv_cfg.read_foreign_mcp_config()
            cfg["mcpServers"][f"srv_{idx}"] = {"command": "python", "args": [str(idx)]}
            srv_cfg.write_foreign_mcp_config(cfg)

    with ThreadPoolExecutor(max_workers=4) as ex:
        list(ex.map(_add_entry, range(10)))
    final_cfg = srv_cfg.read_foreign_mcp_config()
    for idx in range(10):
        assert f"srv_{idx}" in final_cfg["mcpServers"]


def test_real_stdio_foreign_mcp_end_to_end(tmp_path, monkeypatch):
    import argparse
    import sys
    from unittest.mock import patch

    from mcp_win_stdio import cli
    from mcp_win_stdio.server import catalog
    from mcp_win_stdio.server import config as srv_cfg
    from mcp_win_stdio.server import server as gw_server
    from mcp_win_stdio.server.discovery import discover_available_servers
    from mcp_win_stdio.server.process_pool import CircuitBreaker

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})
    monkeypatch.setattr(catalog, "_IN_MEMORY_CACHE", {})
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(catalog, "_save_disk_cache", lambda _d: None)

    pool = ProcessPool()
    pool.circuit_breaker = CircuitBreaker(state_file=tmp_path / "breaker.json")
    monkeypatch.setattr(gw_server, "GLOBAL_POOL", pool)
    monkeypatch.setattr(catalog, "GLOBAL_POOL", pool)

    # Minimal deterministic real stdio MCP server
    mcp_script = tmp_path / "echo_mcp.py"
    mcp_script.write_text(
        "\n".join(
            [
                "import json, sys",
                "for line in sys.stdin:",
                "    line = line.strip()",
                "    if not line:",
                "        continue",
                "    msg = json.loads(line)",
                "    mid = msg.get('id')",
                "    method = msg.get('method')",
                "    if mid is None:",
                "        continue",
                "    if method == 'initialize':",
                "        res = {'protocolVersion': '2024-11-05', 'capabilities': {}, 'serverInfo': {'name': 'echo', 'version': '1.0'}}",
                "    elif method == 'tools/list':",
                "        res = {'tools': [{'name': 'echo', 'description': 'Echo text', 'inputSchema': {'type': 'object', 'properties': {'msg': {'type': 'string'}}, 'required': ['msg']}}]}",
                "    elif method == 'tools/call':",
                "        text_val = msg['params']['arguments'].get('msg', '')",
                "        res = {'isError': False, 'content': [{'type': 'text', 'text': f'echo:{text_val}'}]}",
                "    else:",
                "        res = {}",
                "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')",
                "    sys.stdout.flush()",
            ]
        ),
        encoding="utf-8",
    )

    # 1-2. Register & validate via real cmd_mcp_add (spawns real subprocess)
    cli.cmd_mcp_add(
        argparse.Namespace(
            name="My_Echo_MCP",
            command_bin=sys.executable,
            server_args=["-u", str(mcp_script)],
            env=[],
            cwd=None,
            desc="Real stdio echo server",
            json=None,
        )
    )

    # 3. Discover registered server
    discovered = discover_available_servers()
    assert "my-echo-mcp" in discovered
    assert discovered["my-echo-mcp"]["display_name"] == "My_Echo_MCP"

    # 4-7. Spawn real subprocess, initialize, list tools, and invoke tool via call_tool
    proc = None
    try:
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            tools = catalog.get_server_tools("My_Echo_MCP")
            assert [t["name"] for t in tools] == ["echo"]

            proc = pool._processes["my-echo-mcp"]
            assert proc.is_alive() is True

            res = gw_server.call_tool(server="My_Echo_MCP", name="echo", arguments={"msg": "hello"})
            assert res["isError"] is False
            assert res["content"][0]["text"] == "echo:hello"

            # 8-9. Stop server and verify child process exited and pipes closed
            assert pool.stop_server("My_Echo_MCP") is True
            assert proc.is_alive() is False
            assert proc.proc.poll() is not None
            assert proc.proc.stdout is not None
            assert proc.proc.stdout.closed is True  # type: ignore[unnecessary-comparison]
    finally:
        pool.shutdown_all()
        if proc is not None:
            assert proc.is_alive() is False
            assert proc.proc.poll() is not None
            assert proc.proc.stdout is not None
            assert proc.proc.stdout.closed is True  # type: ignore[unnecessary-comparison]


def test_real_stdio_cleanup_on_failure(tmp_path, monkeypatch):
    import sys

    import pytest

    from mcp_win_stdio.server import config as srv_cfg
    from mcp_win_stdio.server.process_pool import CircuitBreaker

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})

    mcp_script = tmp_path / "echo_fail.py"
    mcp_script.write_text(
        "\n".join(
            [
                "import json, sys",
                "for line in sys.stdin:",
                "    msg = json.loads(line)",
                "    if msg.get('id') is not None:",
                "        res = {'protocolVersion': '2024-11-05', 'capabilities': {}, 'serverInfo': {'name': 'e', 'version': '1'}}",
                "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': res}) + '\\n')",
                "        sys.stdout.flush()",
            ]
        ),
        encoding="utf-8",
    )
    srv_cfg.write_foreign_mcp_config(
        {"mcpServers": {"echo_fail": {"command": sys.executable, "args": ["-u", str(mcp_script)]}}}
    )

    pool = ProcessPool()
    pool.circuit_breaker = CircuitBreaker(state_file=tmp_path / "breaker.json")
    with pytest.raises(AssertionError, match="simulated failure"):
        try:
            with pool.lease("echo_fail") as proc:
                assert proc.is_alive() is True
                raise AssertionError("simulated failure")
        finally:
            pool.shutdown_all()
    assert proc.is_alive() is False
    assert proc.proc.poll() is not None
    assert proc.proc.stdout is not None
    assert proc.proc.stdout.closed is True  # type: ignore[unnecessary-comparison]
    assert pool._processes == {}


def test_foreign_mcp_transaction_nesting_exceptions_and_cross_process(tmp_path, monkeypatch):
    import queue
    import subprocess
    import sys
    import threading
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from mcp_win_stdio.server import config as srv_cfg

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})
    srv_cfg.write_foreign_mcp_config({"mcpServers": {}})

    # 1. Two-level and three-level nested transactions succeed without deadlock
    with srv_cfg.foreign_mcp_transaction():
        with srv_cfg.foreign_mcp_transaction():
            with srv_cfg.foreign_mcp_transaction():
                cfg = srv_cfg.read_foreign_mcp_config()
                cfg["mcpServers"]["nested"] = {"command": "python", "args": []}
                srv_cfg.write_foreign_mcp_config(cfg)
    assert foreign_file.with_suffix(".lock").stat().st_size >= 1

    # 2. Exception inside nested transaction & outer transaction restore depth and release OS lock
    with pytest.raises(RuntimeError, match="inner boom"):
        with srv_cfg.foreign_mcp_transaction():
            with srv_cfg.foreign_mcp_transaction():
                raise RuntimeError("inner boom")

    with pytest.raises(RuntimeError, match="outer boom"):
        with srv_cfg.foreign_mcp_transaction():
            raise RuntimeError("outer boom")

    # Lock is released and usable after exceptions
    with srv_cfg.foreign_mcp_transaction():
        cfg = srv_cfg.read_foreign_mcp_config()
        assert "nested" in cfg["mcpServers"]

    # 3. Concurrent threads contend safely without losing updates
    def _thread_worker(idx: int):
        with srv_cfg.foreign_mcp_transaction():
            data = srv_cfg.read_foreign_mcp_config()
            data["mcpServers"][f"t_{idx}"] = {"command": "python", "args": [str(idx)]}
            srv_cfg.write_foreign_mcp_config(data)

    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(_thread_worker, range(4)))

    # 4. Overlapping cross-process contention: parent holds lock while child attempts acquisition
    child_code = "\n".join(
        [
            "import os, time",
            "from pathlib import Path",
            "if os.name == 'nt':",
            "    import msvcrt",
            "    _orig_lock = msvcrt.locking",
            "    def _wrapped_lock(fd, mode, nbytes):",
            "        if mode == msvcrt.LK_LOCK:",
            "            print(f'CALLING_OS_LOCK:{time.monotonic()}', flush=True)",
            "        return _orig_lock(fd, mode, nbytes)",
            "    msvcrt.locking = _wrapped_lock",
            "else:",
            "    import fcntl",
            "    _orig_flock = fcntl.flock",
            "    def _wrapped_flock(fd, op):",
            "        if op == fcntl.LOCK_EX:",
            "            print(f'CALLING_OS_LOCK:{time.monotonic()}', flush=True)",
            "        return _orig_flock(fd, op)",
            "    fcntl.flock = _wrapped_flock",
            "import mcp_win_stdio.server.config as c",
            f"c.FOREIGN_MCP_FILE = Path({str(foreign_file)!r})",
            "c.ensure_workspace_dirs = lambda: {}",
            "with c.foreign_mcp_transaction():",
            "    print(f'ENTERED:{time.monotonic()}', flush=True)",
            "    d = c.read_foreign_mcp_config()",
            "    d['mcpServers']['from_child_proc'] = {'command': 'python', 'args': []}",
            "    c.write_foreign_mcp_config(d)",
            "print('EXITED', flush=True)",
        ]
    )

    child = None
    line_q: "queue.Queue[str]" = queue.Queue()
    try:
        with srv_cfg.foreign_mcp_transaction():
            child = subprocess.Popen(
                [sys.executable, "-u", "-c", child_code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL,
                text=True,
            )

            def _reader():
                assert child is not None and child.stdout is not None
                for ln in child.stdout:
                    line_q.put(ln.strip())

            reader_thread = threading.Thread(target=_reader, daemon=True)
            reader_thread.start()

            # Wait deterministically until child has actually reached the OS lock call
            lock_msg = line_q.get(timeout=5.0)
            assert lock_msg.startswith("CALLING_OS_LOCK:"), lock_msg
            t_lock_call = float(lock_msg.split(":", 1)[1])

            # Child must remain blocked inside the OS lock call while parent holds the lock
            with pytest.raises(queue.Empty):
                msg = line_q.get(timeout=0.5)
                raise AssertionError(f"Child entered transaction prematurely: {msg}")
            assert child.poll() is None

        # Parent has now released the OS lock; child must enter, write, and exit cleanly
        entered_msg = line_q.get(timeout=5.0)
        assert entered_msg.startswith("ENTERED:"), entered_msg
        t_entered = float(entered_msg.split(":", 1)[1])
        assert (t_entered - t_lock_call) >= 0.45
        assert line_q.get(timeout=5.0) == "EXITED"
        rc = child.wait(timeout=5.0)
        stderr_out = child.stderr.read() if child.stderr else ""
        assert rc == 0, stderr_out
    finally:
        if child is not None:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=2.0)
            for pipe in (child.stdout, child.stderr):
                if pipe and not pipe.closed:
                    pipe.close()

    final_cfg = srv_cfg.read_foreign_mcp_config()
    assert "from_child_proc" in final_cfg["mcpServers"]
    for idx in range(4):
        assert f"t_{idx}" in final_cfg["mcpServers"]


def test_wizard_gateway_routes_through_authoritative_mcp_flow(tmp_path, monkeypatch, capsys):
    from mcp_win_stdio.core import wizard
    from mcp_win_stdio.server import config as srv_cfg

    foreign_file = tmp_path / "foreign_mcp.json"
    custom_file = tmp_path / "server_custom.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})
    monkeypatch.setattr(wizard, "SERVER_CUSTOM_FILE", custom_file)
    monkeypatch.setattr(wizard, "ensure_workspace_dirs", lambda: {})

    # Wizard option 4 -> Add ('2') -> invalid name 'bad.name' -> returns to menu -> Exit ('6') -> Exit ('6')
    # Proves wizard uses the authoritative mws mcp flow, rejects invalid names without saving, and stays in menu
    answers = iter(["4", "2", "bad.name", "python", "", "", "", "bad desc", "6", "6"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(answers))

    wizard.configure_gateway_wizard()
    captured = capsys.readouterr()
    assert "Invalid foreign MCP server name 'bad.name'" in captured.err
    assert not foreign_file.exists()


def test_mcp_process_passes_env_and_cwd(tmp_path, monkeypatch):
    from unittest.mock import MagicMock

    from mcp_win_stdio.server.process_pool import MCPProcess

    captured = {}

    class DummyProc:
        pid = 12345
        stderr = None
        stdin = MagicMock()
        stdout = MagicMock()

    def fake_popen(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["env"] = kwargs.get("env")
        captured["cwd"] = kwargs.get("cwd")
        return DummyProc()

    monkeypatch.setattr("mcp_win_stdio.server.process_pool.subprocess.Popen", fake_popen)
    MCPProcess(
        name="foreign-test",
        command="node",
        args=["index.js"],
        env_overrides={"API_KEY": "secret123"},
        cwd=str(tmp_path),
    )
    import os

    assert captured["cmd"][1:] == ["index.js"]
    assert os.path.basename(captured["cmd"][0]).lower() in ("node", "node.exe")
    assert captured["env"]["API_KEY"] == "secret123"
    assert captured["cwd"] == str(tmp_path)


def test_foreign_mcp_blocked_under_unauthenticated_read_write():
    from mcp_win_stdio.core.permissions import check_capability_permission, check_tool_permission

    ok, err = check_tool_permission(
        "my-foreign",
        "run_anything",
        mode="read_write",
        auth_mode="none",
        allow_sensitive_reads=False,
    )
    assert not ok
    assert "Access Denied" in (err or "")

    cap_ok, cap_err = check_capability_permission(
        "my-foreign",
        "resources/read",
        auth_mode="none",
        allow_sensitive_reads=False,
    )
    assert not cap_ok
    assert "Access Denied" in (cap_err or "")

    ok_allowed, _ = check_tool_permission(
        "my-foreign",
        "run_anything",
        mode="read_write",
        auth_mode="none",
        allow_sensitive_reads=True,
    )
    assert ok_allowed

    ok_bearer, _ = check_tool_permission(
        "my-foreign",
        "run_anything",
        mode="read_write",
        auth_mode="bearer",
        allow_sensitive_reads=False,
    )
    assert ok_bearer


def test_foreign_mcp_add_rejects_overwrite_and_redacts_cli_args(tmp_path, monkeypatch, capsys):
    import argparse

    import pytest

    from mcp_win_stdio import cli
    from mcp_win_stdio.server import config as srv_cfg

    foreign_file = tmp_path / "foreign_mcp.json"
    monkeypatch.setattr("mcp_win_stdio.core.config.FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(srv_cfg, "ensure_workspace_dirs", lambda: {})
    monkeypatch.setattr(cli, "_test_foreign_mcp_spec", lambda name, spec: True)

    srv_cfg.write_foreign_mcp_config(
        {
            "mcpServers": {
                "ext-srv": {
                    "command": "node",
                    "args": ["--token", "supersecret99", "--api-key=secret_abc", "postgresql://u:pw123@db/app"],
                }
            }
        }
    )

    # cmd_mcp_add must NOT overwrite an existing server with the same name
    with pytest.raises(SystemExit):
        cli.cmd_mcp_add(
            argparse.Namespace(
                name="ext-srv",
                command_bin="python",
                server_args=["-m", "other"],
                env=[],
                cwd=None,
                desc=None,
                json=None,
            )
        )
    assert srv_cfg.read_foreign_mcp_config()["mcpServers"]["ext-srv"]["command"] == "node"

    # cmd_mcp_list and _format_redacted_args must mask secret values in CLI args
    cli.cmd_mcp_list(argparse.Namespace())
    out = capsys.readouterr().out
    assert "supersecret99" not in out
    assert "secret_abc" not in out
    assert "pw123" not in out
    assert "***REDACTED***" in out


def test_artifact_long_line_char_offset_pagination(tmp_path, monkeypatch):
    from mcp_win_stdio.core import artifacts

    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    long_line = ("A" * 16_000) + ("B" * 9_000)
    handle, _, _ = artifacts.write_artifact_atomically(
        {"text": long_line},
        owner_principal_id="long-line-test-principal",
        owner_session_id="long-line-test-session",
        authenticated=True,
    )

    page1 = artifacts.read_artifact_payload(
        handle,
        offset=0,
        limit=1,
        owner_principal_id="long-line-test-principal",
        owner_session_id="long-line-test-session",
        authenticated=True,
    )
    assert page1["has_more"] is True
    assert page1["next_char_offset"] == 16_000
    assert page1["truncated_line_offset"] == 0
    assert page1["items"][0].startswith("A" * 100)
    assert "char_offset=16000" in page1["items"][0]

    page2 = artifacts.read_artifact_payload(
        handle,
        offset=0,
        limit=1,
        char_offset=16_000,
        owner_principal_id="long-line-test-principal",
        owner_session_id="long-line-test-session",
        authenticated=True,
    )
    assert page2["has_more"] is False
    assert page2["items"] == ["B" * 9_000]


def test_process_pool_cleanup_handles_exited_leader(tmp_path, monkeypatch):
    import sys
    import time

    from mcp_win_stdio.server.process_pool import MCPProcess

    # Spawn a leader that spawns a sleeping grandchild and immediately exits
    marker_file = tmp_path / "grandchild_pid.txt"
    leader_code = (
        "import subprocess, sys, pathlib; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']); "
        f"pathlib.Path({str(marker_file)!r}).write_text(str(p.pid), encoding='utf-8')"
    )
    mcp_proc = MCPProcess(name="orphan-test", command=sys.executable, args=["-c", leader_code])
    try:
        deadline = time.time() + 5.0
        while not marker_file.exists() and time.time() < deadline:
            time.sleep(0.05)
        assert marker_file.exists()
        grandchild_pid = int(marker_file.read_text(encoding="utf-8").strip())

        # Wait until leader has exited (is_alive() becomes False)
        mcp_proc.proc.wait(timeout=5.0)
        assert not mcp_proc.is_alive()

        # kill_process_tree must still terminate the surviving grandchild
        mcp_proc.kill_process_tree()

        if sys.platform == "win32":
            import ctypes

            SYNCHRONIZE = 0x00100000
            h = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, grandchild_pid)
            if h:
                try:
                    wait_res = ctypes.windll.kernel32.WaitForSingleObject(h, 2000)
                    assert wait_res == 0, f"Grandchild PID {grandchild_pid} did not terminate (WaitForSingleObject={wait_res})"
                finally:
                    ctypes.windll.kernel32.CloseHandle(h)
            else:
                # OpenProcess failed — verify via tasklist that the process is truly gone
                import subprocess as sp

                result = sp.run(
                    ["tasklist", "/FI", f"PID eq {grandchild_pid}", "/NH"],
                    capture_output=True, text=True, timeout=5,
                    creationflags=getattr(sp, "CREATE_NO_WINDOW", 0x08000000),
                )
                assert str(grandchild_pid) not in result.stdout, (
                    f"Grandchild PID {grandchild_pid} still appears in tasklist after cleanup"
                )
        else:
            # POSIX: verify grandchild is gone via signal probe
            import os

            time.sleep(0.3)  # brief settle
            try:
                os.kill(grandchild_pid, 0)
                # If kill(pid, 0) succeeded, grandchild is still alive — fail
                assert False, f"Grandchild PID {grandchild_pid} is still running after cleanup"
            except ProcessLookupError:
                pass  # Expected: process terminated
            except PermissionError as exc:
                raise AssertionError(
                    f"Grandchild PID {grandchild_pid} still exists or cannot be verified: {exc}"
                ) from exc
    finally:
        mcp_proc.kill_process_tree()


def test_migrator_validates_and_quotes_sql_identifiers():
    from types import SimpleNamespace

    import pandas as pd
    import pytest
    from mcp_win_stdio.excel_db.migrator import _generate_table_statements, _quote_sql_identifier

    df = pd.DataFrame([{"Code": "M1", "Name": "Steel"}])
    pg_engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    mysql_engine = SimpleNamespace(dialect=SimpleNamespace(name="mysql"))

    stmts_pg, errs, _ = _generate_table_statements(
        df=df,
        target_table="public.materials",
        key_columns=["code"],
        column_mapping={"Code": "code", "Name": "name"},
        engine=pg_engine,
    )
    assert errs == []
    assert 'INSERT INTO "public"."materials" ("code", "name")' in stmts_pg[0]
    assert 'ON CONFLICT ("code") DO UPDATE SET' in stmts_pg[0]

    stmts_my, _, _ = _generate_table_statements(
        df=df,
        target_table="materials",
        key_columns=["code"],
        column_mapping={"Code": "code", "Name": "name"},
        engine=mysql_engine,
    )
    assert "INSERT INTO `materials` (`code`, `name`)" in stmts_my[0]
    assert "ON DUPLICATE KEY UPDATE" in stmts_my[0]
    assert "`name` = VALUES(`name`)" in stmts_my[0]

    # Verify MySQL "do nothing" uses INSERT IGNORE
    stmts_my_ignore, _, _ = _generate_table_statements(
        df=df,
        target_table="materials",
        key_columns=["code"],
        column_mapping={"Code": "code", "Name": "name"},
        engine=mysql_engine,
        on_conflict_action="nothing",
    )
    assert "INSERT IGNORE INTO `materials`" in stmts_my_ignore[0]

    for bad_ident in ["users; DROP TABLE x--", 'bad"ident', "col name", "", "a.b.c.d"]:
        with pytest.raises(ValueError):
            _quote_sql_identifier(bad_ident, allow_qualified=True)

    with pytest.raises(ValueError):
        _generate_table_statements(
            df=df,
            target_table="materials; DROP TABLE users--",
            key_columns=["code"],
            column_mapping={"Code": "code"},
        )


def test_migrator_mysql_escaping_and_parameterized_execution(tmp_path):
    """Verify MySQL dialect-aware literal escaping (backslash/quote) and parameterized execution."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    import pandas as pd
    from mcp_win_stdio.excel_db import migrator
    from mcp_win_stdio.excel_db.migrator import (
        _clean_sql_val,
        _generate_table_statements,
        generate_master_migration_plan,
        sync_master_to_db,
    )

    mysql_engine = SimpleNamespace(dialect=SimpleNamespace(name="mysql"))
    pg_engine = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

    # Default MySQL SQL mode treats backslash as escape character:
    # A literal `\'` must render as `\\''` so MySQL does not treat `\'` as an escaped quote.
    tricky_vals = [
        r"plain\backslash",
        "single'quote",
        r"combo\'quote",
        r"double\\'quote",
        r"\'",
    ]
    for val in tricky_vals:
        my_lit = _clean_sql_val(val, engine=mysql_engine)
        pg_lit = _clean_sql_val(val, engine=pg_engine)
        # In MySQL default mode, every backslash must be doubled and every quote doubled
        assert my_lit.startswith("'") and my_lit.endswith("'")
        inner_my = my_lit[1:-1]
        assert inner_my == val.replace("\\", "\\\\").replace("'", "''")
        # PostgreSQL standard_conforming_strings keeps backslash literal
        assert pg_lit[1:-1] == val.replace("'", "''")

    df = pd.DataFrame([{"Code": r"M\'1", "Name": r"Steel\Grade'A"}])
    stmts_my, errs, _ = _generate_table_statements(
        df=df,
        target_table="materials",
        key_columns=["code"],
        column_mapping={"Code": "code", "Name": "name"},
        engine=mysql_engine,
    )
    assert errs == []
    assert r"'M\\''1'" in stmts_my[0]
    assert r"'Steel\\Grade''A'" in stmts_my[0]

    # Verify plan surfaces MySQL conflict semantic warnings
    xl_path = tmp_path / "mysql_test.xlsx"
    df.to_excel(xl_path, index=False)

    fake_conn = MagicMock()
    fake_trans = MagicMock()
    fake_conn.begin.return_value = fake_trans
    fake_engine = MagicMock()
    fake_engine.dialect = SimpleNamespace(name="mysql")
    fake_engine.connect.return_value.__enter__.return_value = fake_conn

    orig_create_engine = migrator.create_engine
    migrator.create_engine = lambda *a, **kw: fake_engine
    try:
        plan_update = generate_master_migration_plan(
            excel_path=str(xl_path),
            target_table="materials",
            key_columns=["code"],
            column_mapping={"Code": "code", "Name": "name"},
            connection_name_or_url="mysql://user:pass@localhost/db",
            on_conflict_action="update",
        )
        assert plan_update["dialect"] == "mysql"
        assert any("ON DUPLICATE KEY UPDATE" in w for w in plan_update["dialect_warnings"])

        plan_ignore = generate_master_migration_plan(
            excel_path=str(xl_path),
            target_table="materials",
            key_columns=["code"],
            column_mapping={"Code": "code", "Name": "name"},
            connection_name_or_url="mysql://user:pass@localhost/db",
            on_conflict_action="nothing",
        )
        assert any("INSERT IGNORE" in w for w in plan_ignore["dialect_warnings"])

        # Verify sync_master_to_db executes parameterized SQL with bind params (not interpolated literals)
        # and surfaces dialect + dialect_warnings in its response
        sync_res = sync_master_to_db(
            excel_path=str(xl_path),
            target_table="materials",
            key_columns=["code"],
            column_mapping={"Code": "code", "Name": "name"},
            connection_name_or_url="mysql://user:pass@localhost/db",
            dry_run=True,
        )
        assert sync_res["status"] == "dry_run_success"
        assert sync_res["dialect"] == "mysql"
        assert any("ON DUPLICATE KEY UPDATE" in w for w in sync_res["dialect_warnings"])
        fake_conn.execute.assert_called_once()
        exec_args, exec_kwargs = fake_conn.execute.call_args
        assert not exec_kwargs
        clause, bind_params = exec_args
        assert ":p_0" in str(clause) and ":p_1" in str(clause)
        assert bind_params == {"p_0": r"M\'1", "p_1": r"Steel\Grade'A"}
        fake_trans.rollback.assert_called_once()

        # Verify MCP tool wrappers (sync_master_to_db and sync_multi_table_to_db) surface dialect_warnings
        from mcp_win_stdio.excel_db import server as excel_db_server

        mcp_single_res = excel_db_server.sync_master_to_db(
            excel_path=str(xl_path),
            target_table="materials",
            key_columns=["code"],
            column_mapping_json={"Code": "code", "Name": "name"},
            connection_name_or_url="mysql://user:pass@localhost/db",
            dry_run=True,
        )
        assert mcp_single_res["dialect"] == "mysql"
        assert any("ON DUPLICATE KEY UPDATE" in w for w in mcp_single_res["dialect_warnings"])

        mcp_multi_res = excel_db_server.sync_multi_table_to_db(
            excel_path=str(xl_path),
            table_mappings_json=[
                {
                    "sheet_name": 0,
                    "target_table": "materials",
                    "key_columns": ["code"],
                    "column_mapping": {"Code": "code", "Name": "name"},
                    "on_conflict_action": "update",
                },
                {
                    "sheet_name": 0,
                    "target_table": "materials_archive",
                    "key_columns": ["code"],
                    "column_mapping": {"Code": "code", "Name": "name"},
                    "on_conflict_action": "nothing",
                },
            ],
            connection_name_or_url="mysql://user:pass@localhost/db",
            dry_run=True,
        )
        assert mcp_multi_res["status"] == "dry_run_success"
        assert mcp_multi_res["dialect"] == "mysql"
        assert any("ON DUPLICATE KEY UPDATE" in w for w in mcp_multi_res["dialect_warnings"])
        assert any("INSERT IGNORE" in w for w in mcp_multi_res["dialect_warnings"])
    finally:
        migrator.create_engine = orig_create_engine


def test_mcp_process_windows_resume_failure_terminates_and_raises(monkeypatch):
    """Verify failed NTSTATUS or exception in NtResumeProcess aborts startup and cleans up."""
    import ctypes
    from types import SimpleNamespace

    import pytest

    from mcp_win_stdio.server.process_pool import MCPProcess

    if sys.platform != "win32":
        pytest.skip("Windows-specific NtResumeProcess test")

    # Use a callable object so .argtypes / .restype assignment and call both work
    class FakeNtResume:
        def __init__(self, result=0, exc=None):
            self.argtypes = None
            self.restype = None
            self._result = result
            self._exc = exc

        def __call__(self, h):
            if self._exc is not None:
                raise self._exc
            return self._result

    class FakeWindll:
        def __init__(self, nt_resume):
            self.ntdll = SimpleNamespace(NtResumeProcess=nt_resume)

    killed_pids = []
    orig_kill = MCPProcess.kill_process_tree

    def spy_kill(self):
        killed_pids.append(self.pid)
        return orig_kill(self)

    monkeypatch.setattr(MCPProcess, "kill_process_tree", spy_kill)

    # Case A: Non-zero NTSTATUS
    monkeypatch.setattr(ctypes, "windll", FakeWindll(FakeNtResume(result=-1073741816)), raising=False)
    with pytest.raises(RuntimeError, match="NtResumeProcess failed"):
        MCPProcess(name="resume-fail-status", command=sys.executable, args=["-c", "import time; time.sleep(10)"])
    assert len(killed_pids) == 1

    # Case B: Exception during NtResumeProcess
    monkeypatch.setattr(
        ctypes,
        "windll",
        FakeWindll(FakeNtResume(exc=OSError("access denied"))),
        raising=False,
    )
    with pytest.raises(RuntimeError, match="Failed to resume suspended MCP server"):
        MCPProcess(name="resume-fail-exc", command=sys.executable, args=["-c", "import time; time.sleep(10)"])
    assert len(killed_pids) == 2

    # Case C: Missing process handle on a Popen-like object with _handle=None
    class MissingHandleProc:
        pid = 99999
        _handle = None
        stdin = None
        stdout = None
        stderr = None

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr("mcp_win_stdio.server.process_pool.subprocess.Popen", lambda *a, **kw: MissingHandleProc())
    with pytest.raises(RuntimeError, match="Missing process handle"):
        MCPProcess(name="resume-missing-handle", command="python", args=["-c", "pass"])
    assert len(killed_pids) == 3


def test_otel_traceparent_redos_regression():
    """Verify OpenTelemetry TraceContextTextMapPropagator handles crafted traceparent headers in bounded time without ReDoS."""
    import asyncio
    import time
    from types import SimpleNamespace

    from mcp.server._otel import OpenTelemetryMiddleware
    from mcp.shared._otel import extract_trace_context
    from opentelemetry.trace import get_current_span

    expected_trace_id = 0x4BF92F3577B34DA6A3CE929D0E0E4736
    expected_span_id = 0x00F067AA0BA902B7
    valid_prefix = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"

    # Payloads modeled after CVE-2026-126360: valid prefix + long whitespace + embedded newline.
    # <= 512 chars with trailing non-whitespace ('\nx') or > 512 chars must be rejected (None);
    # <= 512 chars with only trailing whitespace/newline strips cleanly in O(n) and extracts the valid span context.
    malformed_headers = [
        (valid_prefix + (" " * 400) + "\nx", True),
        (valid_prefix + (" " * 400) + "\n", False),
        (valid_prefix + (" " * 5000) + "\n", True),
    ]

    max_elapsed_seconds = 2.0

    for payload, expect_none in malformed_headers:
        t0 = time.monotonic()
        res = extract_trace_context({"traceparent": payload})
        elapsed = time.monotonic() - t0
        assert elapsed < max_elapsed_seconds
        if expect_none:
            assert res is None
        else:
            assert res is not None
            span_ctx = get_current_span(res).get_span_context()
            assert span_ctx.is_valid is True
            assert span_ctx.trace_id == expected_trace_id
            assert span_ctx.span_id == expected_span_id

    middleware = OpenTelemetryMiddleware()

    async def _run():
        for payload, _ in malformed_headers:
            ctx = SimpleNamespace(
                params={"name": "list_tools"},
                method="tools/call",
                protocol_version="2025-11-25",
                request_id="req-otel-1",
                meta={"traceparent": payload},
            )

            async def _call_next(_ctx):
                return {"ok": True}

            res = await asyncio.wait_for(middleware(ctx, _call_next), timeout=max_elapsed_seconds)  # type: ignore[arg-type]
            assert res == {"ok": True}

    asyncio.run(_run())


def test_process_pool_promotes_soft_errors_and_skips_dag_dependents():
    """Verify soft-failure JSON payloads (success=False / error='...') become isError=True and skip depends_on steps."""
    import json
    from unittest.mock import patch

    from mcp_win_stdio.server.process_pool import MCPProcess
    from mcp_win_stdio.server.server import parallel_execute

    child = MCPProcess("git", "python", [])
    for payload in (
        {"success": False, "error": None},
        {"error": "File not found: Z:/missing.txt"},
        {"status": "error", "message": "boom"},
    ):
        fake_rpc = {"content": [{"type": "text", "text": json.dumps(payload)}], "isError": False}
        out = child._format_result(fake_rpc)
        assert out["isError"] is True
        assert out["result_status"] == "error"

    # Non-error payload with error=None and no success=False must stay ok
    ok_rpc = {"content": [{"type": "text", "text": json.dumps({"error": None, "items": []})}], "isError": False}
    ok_out = child._format_result(ok_rpc)
    assert ok_out["isError"] is False
    assert ok_out["result_status"] == "ok"

    # parallel_execute must skip dependent step when upstream returns a soft failure
    from mcp_win_stdio.server.server import GLOBAL_POOL

    with patch.object(GLOBAL_POOL, "lease") as mock_lease:
        mock_lease.return_value.__enter__.return_value.call_tool.return_value = child._format_result(
            {"content": [{"type": "text", "text": json.dumps({"success": False, "error": None})}], "isError": False}
        )
        batch = parallel_execute(
            calls=[
                {"id": "step_fail", "server": "git", "tool": "git_status", "arguments": {}},
                {"id": "step_after", "server": "terminal", "tool": "terminal_workspace_list", "arguments": {}, "depends_on": ["step_fail"]},
            ]
        )
    assert batch["status"] == "failed"
    assert batch["summary"] == {"total": 2, "succeeded": 0, "failed": 1, "skipped": 1}
    assert batch["results"][0]["status"] == "error"
    assert batch["results"][1]["status"] == "skipped"


