"""Regression tests for SEC-01 (auth before introspection) and SEC-02 (scope-filtered resolution)."""

import asyncio
import json
from types import SimpleNamespace

from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE
from mcp_win_stdio.core.permissions import (
    CURRENT_SCOPE_FILTER,
    ToolScopeFilter,
)
from mcp_win_stdio.core.workflows import validate_workflow_preflight
from mcp_win_stdio.server import catalog
from mcp_win_stdio.server import server as gateway


def _transport_context(session_id: str):
    connection = SimpleNamespace(session_id=session_id, state={}, exit_stack=None)
    return SimpleNamespace(
        request_context=SimpleNamespace(
            session=SimpleNamespace(_connection=connection),
            request=None,
        )
    )


def _payload(result):
    if isinstance(result, dict):
        return result
    if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
        return result[1]
    if hasattr(result, "content") and result.content:
        text = getattr(result.content[0], "text", "")
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"isError": bool(getattr(result, "isError", True)), "error": text}
    if isinstance(result, list) and result:
        text = getattr(result[0], "text", "")
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"isError": True, "error": text}
    return result


def test_call_tool_authorizes_before_schema_introspection_and_pool_lease(monkeypatch):
    """SEC-01: unauthorized call_tool must never call catalog_describe_tool or lease a child process."""
    described = []
    leased = []

    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"db": {}, "git": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: (described.append((server, tool)), {"parameters": {"properties": {}}})[1],
    )
    monkeypatch.setattr(
        gateway,
        "GLOBAL_POOL",
        SimpleNamespace(
            lease=lambda server: leased.append(server) or (_ for _ in ()).throw(AssertionError("lease called"))
        ),
    )

    scope = ToolScopeFilter(allow_servers={"git"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    mode_tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        # Denied by scope
        res = asyncio.run(
            gateway.mcp.call_tool(
                "call_tool",
                {"server": "db", "name": "read_query", "arguments": {}},
                context=_transport_context("sec01-scope"),
            )
        )
        payload = _payload(res)
        assert payload.get("isError") is True
        assert "Scope Denied" in payload.get("error", "")

        # Denied by read_only permission mode on an allowed server
        res_mut = asyncio.run(
            gateway.mcp.call_tool(
                "call_tool",
                {"server": "git", "name": "git_commit", "arguments": {"message": "x"}},
                context=_transport_context("sec01-mode"),
            )
        )
        payload_mut = _payload(res_mut)
        assert payload_mut.get("isError") is True
        assert "Permission Denied" in payload_mut.get("error", "") or "read_only" in payload_mut.get("error", "")
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_tok)
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    assert described == []
    assert leased == []


def test_parallel_execute_authorizes_before_schema_introspection(monkeypatch):
    """SEC-01: unauthorized step in parallel_execute must fail before catalog_describe_tool."""
    described = []
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"db": {}, "git": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: (described.append((server, tool)), {"parameters": {"properties": {}}})[1],
    )

    scope = ToolScopeFilter(allow_servers={"git"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    mode_tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        res = asyncio.run(
            gateway.mcp.call_tool(
                "parallel_execute",
                {"calls": [{"id": "c1", "server": "db", "tool": "read_query", "arguments": {}}]},
                context=_transport_context("sec01-parallel"),
            )
        )
        payload = _payload(res)
        assert payload.get("status") == "error"
        assert "Scope Denied" in payload.get("error", "")

        # Allowed server, mutating tool in read_only mode: preserves per-call failure contract without introspection
        res_ro = asyncio.run(
            gateway.mcp.call_tool(
                "parallel_execute",
                {"calls": [{"id": "c2", "server": "git", "tool": "git_commit", "arguments": {"message": "x"}}]},
                context=_transport_context("sec01-parallel-ro"),
            )
        )
        payload_ro = _payload(res_ro)
        assert payload_ro.get("status") == "failed"
        assert "Permission Denied" in payload_ro["results"][0]["result"]["error"]
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_tok)
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    assert described == []


def test_describe_tool_blocks_dot_notation_and_server_name_outside_scope(monkeypatch):
    """SEC-02: describe_tool must block dot-notation and server-name recovery outside allow_servers."""
    catalog_calls = []
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"db": {}, "git": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda s, t: (catalog_calls.append((s, t)), {"name": t, "server": s, "parameters": {}})[1],
    )
    monkeypatch.setattr(
        gateway,
        "get_server_catalog",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("get_server_catalog called for disallowed server")),
    )

    scope = ToolScopeFilter(allow_servers={"git"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    mode_tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        # Dot-notation on disallowed server
        res_dot = asyncio.run(
            gateway.mcp.call_tool(
                "describe_tool",
                {"name": "db.read_query"},
                context=_transport_context("sec02-dot"),
            )
        )
        assert "Scope Denied" in str(_payload(res_dot))

        # Server name passed as tool name (Smart Recovery 1)
        res_srv = asyncio.run(
            gateway.mcp.call_tool(
                "describe_tool",
                {"name": "db"},
                context=_transport_context("sec02-srv"),
            )
        )
        assert "Scope Denied" in str(_payload(res_srv))

        # Allowed dot-notation under allow_tools succeeds
        scope_tools = ToolScopeFilter(allow_tools={"db.read_query"})
        scope_tok_ok = CURRENT_SCOPE_FILTER.set(scope_tools)
        try:
            res_ok = asyncio.run(
                gateway.mcp.call_tool(
                    "describe_tool",
                    {"name": "db.read_query"},
                    context=_transport_context("sec02-ok"),
                )
            )
            ok_payload = _payload(res_ok)
            assert ok_payload.get("server") == "db"
            assert ok_payload.get("name") == "read_query"
        finally:
            CURRENT_SCOPE_FILTER.reset(scope_tok_ok)
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_tok)
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    assert catalog_calls == [("db", "read_query")]


def test_catalog_helpers_enforce_active_scope_without_probing_disallowed_servers(monkeypatch):
    """SEC-02: find_servers_for_tool, describe_tool, and get_server_tools must honor CURRENT_SCOPE_FILTER."""
    probed = []
    monkeypatch.setattr(catalog, "discover_available_servers", lambda: {"db": {}, "excel": {}, "git": {}})

    fake_tools = {
        "db": [{"name": "read_query", "description": "db query", "parameters": {}}],
        "excel": [{"name": "read_query", "description": "excel query", "parameters": {}}],
        "git": [{"name": "git_status", "description": "status", "parameters": {}}],
    }

    def fake_introspect(srv):
        probed.append(srv)
        return fake_tools.get(srv, [])

    monkeypatch.setattr(catalog, "_introspect_in_process", fake_introspect)
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(catalog, "_save_disk_cache", lambda data: None)
    monkeypatch.setattr(catalog, "_IN_MEMORY_CACHE", {})

    scope = ToolScopeFilter(allow_tools={"db.read_query"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    try:
        # Must find only 'db', never probe 'excel' or 'git'
        assert catalog.find_servers_for_tool("read_query") == ["db"]
        assert probed == ["db"]

        # describe_tool on disallowed server/tool returns None without probing
        probed.clear()
        assert catalog.describe_tool("excel", "read_query") is None
        assert probed == []
        assert catalog.describe_tool("git", "git_status") is None
        assert probed == []
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    # Disallowed server in get_server_tools returns [] without probing
    scope_srv = ToolScopeFilter(allow_servers={"git"})
    scope_tok2 = CURRENT_SCOPE_FILTER.set(scope_srv)
    try:
        probed.clear()
        assert catalog.get_server_tools("db") == []
        assert probed == []
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_tok2)


def test_workflow_preflight_checks_scope_before_introspection():
    """SEC-01/SEC-02: validate_workflow_preflight must reject out-of-scope steps before calling catalog_describe_fn."""
    described = []
    definition = {
        "name": "wf_scope_test",
        "steps": [
            {"id": "s1", "server": "db", "tool": "read_query", "arguments": {}},
            {"id": "s2", "server": "git", "tool": "git_status", "arguments": {}},
        ],
    }

    scope = ToolScopeFilter(allow_servers={"git"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    try:
        errors = validate_workflow_preflight(
            definition,
            catalog_describe_fn=lambda s, t: (described.append((s, t)), {"parameters": {"properties": {}}})[1],
        )
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    assert any(e.get("type") == "scope_denied" and e.get("step_id") == "s1" for e in errors)
    assert described == [("git", "git_status")]


def test_list_servers_and_search_tools_enforce_allow_tools_scope(monkeypatch):
    """SEC-02: list_servers(include_tools=True) and search_tools(detail=True) must never leak disallowed tool names/schemas."""
    probed = []
    fake_tools = {
        "db": [
            {
                "name": "read_query",
                "description": "Allowed read query",
                "parameters": {"type": "object", "properties": {"sql": {"type": "string"}}},
            },
            {
                "name": "execute_query",
                "description": "SECRET_MUTATING_DB_TOOL",
                "parameters": {"type": "object", "properties": {"secret_exec_arg": {"type": "string"}}},
            },
        ],
        "git": [
            {
                "name": "git_status",
                "description": "SECRET_GIT_TOOL",
                "parameters": {"type": "object", "properties": {"secret_git_arg": {"type": "string"}}},
            },
        ],
    }

    monkeypatch.setattr(catalog, "discover_available_servers", lambda refresh=False: {
        "db": {"description": "DB server", "tools_count": 2},
        "git": {"description": "Git server", "tools_count": 1},
    })

    def fake_introspect(srv):
        probed.append(srv)
        return fake_tools.get(srv, [])

    monkeypatch.setattr(catalog, "_introspect_in_process", fake_introspect)
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(catalog, "_save_disk_cache", lambda data: None)
    monkeypatch.setattr(catalog, "_IN_MEMORY_CACHE", {})

    scope = ToolScopeFilter(allow_tools={"db.read_query"})
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    mode_tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        # 1. list_servers(include_tools=True)
        ls_res = asyncio.run(
            gateway.mcp.call_tool(
                "list_servers",
                {"include_tools": True, "include_signatures": True},
                context=_transport_context("sec02-list-servers"),
            )
        )
        ls_payload = _payload(ls_res)
        assert list(ls_payload["servers"].keys()) == ["db"]
        db_tools = ls_payload["servers"]["db"]["tools"]
        assert [t["name"] for t in db_tools] == ["read_query"]
        ls_text = json.dumps(ls_payload)
        assert "execute_query" not in ls_text
        assert "secret_exec_arg" not in ls_text
        assert "git_status" not in ls_text
        assert "secret_git_arg" not in ls_text
        assert probed == ["db"]

        # 2. search_tools(detail=True) with wildcard and targeted queries
        probed.clear()
        st_res = asyncio.run(
            gateway.mcp.call_tool(
                "search_tools",
                {"query": "*", "detail": True},
                context=_transport_context("sec02-search-tools"),
            )
        )
        st_payload = _payload(st_res)
        if isinstance(st_payload, dict) and "result" in st_payload:
            st_items = st_payload["result"]
        elif isinstance(st_payload, list):
            st_items = st_payload
        else:
            st_items = [st_payload]
        assert [item["name"] for item in st_items] == ["read_query"]
        st_text = json.dumps(st_items)
        assert "execute_query" not in st_text
        assert "SECRET_MUTATING_DB_TOOL" not in st_text
        assert "secret_exec_arg" not in st_text
        assert "git_status" not in st_text
        assert "secret_git_arg" not in st_text
        assert probed == []  # Served from cache populated above

        # 3. Direct get_server_tools() enforces tool-level scope without poisoning cache
        scoped_db = catalog.get_server_tools("db")
        assert [t["name"] for t in scoped_db] == ["read_query"]
        assert catalog.get_server_tools("git") == []
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_tok)
        CURRENT_SCOPE_FILTER.reset(scope_tok)

    # Unrestricted caller still sees full cached catalog (no cache poisoning)
    assert [t["name"] for t in catalog.get_server_tools("db")] == ["read_query", "execute_query"]


def test_parallel_execute_preserves_permission_denied_vs_unknown_tool(monkeypatch):
    """SEC-01: permission-denied errors in parallel_execute must remain Permission Denied, never unknown-tool/schema errors."""
    described = []
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"db": {}, "git": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: (described.append((server, tool)), {"parameters": {"type": "object", "properties": {}}})[1],
    )

    mode_tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        res = asyncio.run(
            gateway.mcp.call_tool(
                "parallel_execute",
                {
                    "calls": [
                        {"id": "mut_db", "server": "db", "tool": "execute_query", "arguments": {"query": "DELETE FROM t"}},
                        {"id": "dep_read", "server": "git", "tool": "git_status", "arguments": {}, "depends_on": ["mut_db"]},
                    ]
                },
                context=_transport_context("sec01-perm-preserved"),
            )
        )
        payload = _payload(res)
        assert payload["status"] == "partial" or payload["status"] == "failed"
        assert payload["results"][0]["status"] == "error"
        err_text = str(payload["results"][0]["result"].get("error", ""))
        assert "Permission Denied" in err_text
        assert "Unknown tool" not in err_text
        assert "schema" not in err_text.lower()
        assert payload["results"][1]["status"] == "skipped"
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_tok)

    # Only the authorized git.git_status step may be introspected; db.execute_query must never be introspected
    assert ("db", "execute_query") not in described


def test_get_server_catalog_never_exposes_unrestricted_tool_count_under_tool_scope(monkeypatch):
    """SEC-02: get_server_catalog must not leak static tools_count for uncached servers under allow_tools."""
    probed = []
    cached_db_tools = [
        {"name": "read_query", "description": "Read", "parameters": {}},
        {"name": "execute_query", "description": "Write", "parameters": {}},
    ]
    mem_cache = {"db": {"tools": list(cached_db_tools), "updated_at": 1.0}}

    monkeypatch.setattr(catalog, "discover_available_servers", lambda refresh=False: {
        "db": {"description": "DB server", "tools_count": 38},
        "excel": {"description": "Excel server", "tools_count": 45},
    })
    monkeypatch.setattr(
        catalog,
        "_introspect_in_process",
        lambda srv: (probed.append(srv), [])[1],
    )
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(catalog, "_save_disk_cache", lambda data: None)
    monkeypatch.setattr(catalog, "_IN_MEMORY_CACHE", mem_cache)

    # 1. Qualified allow_tools: cached 'db' gets filtered count (1); uncached 'excel' is omitted completely.
    tok = CURRENT_SCOPE_FILTER.set(ToolScopeFilter(allow_tools={"db.read_query"}))
    try:
        res_qual = catalog.get_server_catalog(include_tools=False)
        assert list(res_qual["servers"].keys()) == ["db"]
        assert res_qual["servers"]["db"]["tool_count"] == 1
        assert probed == []
    finally:
        CURRENT_SCOPE_FILTER.reset(tok)

    # 2. Unqualified allow_tools: cached 'db' gets filtered count (1); uncached 'excel' returns None (never 45).
    tok = CURRENT_SCOPE_FILTER.set(ToolScopeFilter(allow_tools={"read_query"}))
    try:
        res_unqual = catalog.get_server_catalog(include_tools=False)
        assert res_unqual["servers"]["db"]["tool_count"] == 1
        assert res_unqual["servers"]["excel"]["tool_count"] is None
        assert probed == []
    finally:
        CURRENT_SCOPE_FILTER.reset(tok)

    # 3. disallow_tools on uncached server also returns None (never static 45).
    tok = CURRENT_SCOPE_FILTER.set(ToolScopeFilter(disallow_tools={"excel.delete_sheet"}))
    try:
        res_disallow = catalog.get_server_catalog(include_tools=False)
        assert res_disallow["servers"]["db"]["tool_count"] == 2
        assert res_disallow["servers"]["excel"]["tool_count"] is None
        assert probed == []
    finally:
        CURRENT_SCOPE_FILTER.reset(tok)

    # 4. Unrestricted caller preserves static metadata count for uncached server and full cache contents.
    res_unrestricted = catalog.get_server_catalog(include_tools=False)
    assert res_unrestricted["servers"]["db"]["tool_count"] == 2
    assert res_unrestricted["servers"]["excel"]["tool_count"] == 45
    assert [t["name"] for t in mem_cache["db"]["tools"]] == ["read_query", "execute_query"]
    assert probed == []
