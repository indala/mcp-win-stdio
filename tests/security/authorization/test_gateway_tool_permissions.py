"""Fail-closed tool authorization and gateway workflow permission regression tests."""

import ast
import asyncio
from pathlib import Path
from unittest.mock import patch

from mcp_win_stdio.core.config import (
    CURRENT_PERMISSION_MODE,
    get_effective_mode,
    set_runtime_mode_override,
)
from mcp_win_stdio.core.permissions import (
    SAFE_READ_TOOLS,
    check_tool_permission,
    is_tool_mutating,
)
from mcp_win_stdio.core.workflows import run_workflow as core_run_workflow
from mcp_win_stdio.server.server import (
    call_tool,
    mcp,
)


def test_automated_264_tool_completeness_audit():
    """
    Automated check of all 285 registered tools across all 11 servers and the gateway
    against the SAFE_READ_TOOLS allowlist.
    Ensures every tool is accounted for and no new tool silently inherits read-only access.
    """
    tools_by_server = {}
    repo_root = Path(__file__).resolve().parents[3]

    for p in sorted(repo_root.glob("packages/*/src/**/server.py")):
        srv = p.parent.name
        tree = ast.parse(p.read_text(encoding="utf-8"))
        tools = []
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for d in n.decorator_list:
                    func = d.func if isinstance(d, ast.Call) else d
                    if getattr(func, "attr", "") == "tool":
                        tools.append(n.name)
        tools_by_server[srv] = sorted(tools)

    gw_p = repo_root / "src/mcp_win_stdio/server/server.py"
    gw_tree = ast.parse(gw_p.read_text(encoding="utf-8"))
    gw_tools = []
    for n in gw_tree.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for d in n.decorator_list:
                func = d.func if isinstance(d, ast.Call) else d
                if getattr(func, "attr", "") == "tool":
                    gw_tools.append(n.name)
    tools_by_server["gateway"] = sorted(gw_tools)

    total_runtime_tools = sum(len(t) for t in tools_by_server.values())
    assert total_runtime_tools == 285, f"Expected 285 tools, found {total_runtime_tools}"

    safe_count = 0
    mutating_count = 0

    for srv, tools in tools_by_server.items():
        for tool in tools:
            srv_norm = srv.replace("-", "_")
            if (srv_norm, tool) in SAFE_READ_TOOLS:
                safe_count += 1
                ok, err = check_tool_permission(srv, tool, mode="read_only")
                assert ok is True, f"Tool ({srv}, {tool}) is in SAFE_READ_TOOLS but permission denied!"
            else:
                mutating_count += 1
                ok, err = check_tool_permission(srv, tool, mode="read_only")
                assert ok is False, f"Tool ({srv}, {tool}) is mutating but was permitted in read_only mode!"
                assert err is not None
                assert "Permission Denied" in err

    assert safe_count == 137
    assert mutating_count == 148
    assert safe_count + mutating_count == 285


def test_unknown_and_unclassified_tools_fail_closed():
    """Verify any unknown or unclassified tool is strictly blocked in read_only mode."""
    # Completely made-up tool
    ok, err = check_tool_permission("explorer", "delete_all_system_files", mode="read_only")
    assert ok is False
    assert err is not None
    assert "Permission Denied" in err

    # New tool on existing server
    ok, err = check_tool_permission("db", "future_new_read_tool", mode="read_only")
    assert ok is False
    assert err is not None
    assert "Permission Denied" in err

    # New tool on unknown server
    ok, err = check_tool_permission("kubernetes", "get_pods", mode="read_only")
    assert ok is False
    assert err is not None
    assert "Permission Denied" in err


def test_same_tool_name_independently_classified():
    """
    Verify the same tool name on two different servers is classified independently.
    E.g., 'export_to_pdf' on word vs excel vs custom server.
    """
    # Both word and excel export_to_pdf write to disk and must be blocked
    ok_word, _ = check_tool_permission("word", "export_to_pdf", mode="read_only")
    ok_excel, _ = check_tool_permission("excel", "export_to_pdf", mode="read_only")
    assert ok_word is False
    assert ok_excel is False

    # If another server hypothetically had read_file: explorer's read_file is safe,
    # but an unapproved server's read_file is blocked
    ok_exp, _ = check_tool_permission("explorer", "read_file", mode="read_only")
    ok_other, _ = check_tool_permission("custom_server", "read_file", mode="read_only")
    assert ok_exp is True
    assert ok_other is False


def test_side_effect_conditional_tools_blocked():
    """Verify conditional tools with potential side effects are blocked in read_only mode."""
    # generate_master_migration_plan can write .sql files to disk
    ok, _ = check_tool_permission("excel_db", "generate_master_migration_plan", mode="read_only")
    assert ok is False

    # refresh_data_and_pivots calls wb.Save()
    ok, _ = check_tool_permission("excel", "refresh_data_and_pivots", mode="read_only")
    assert ok is False

    # dump_database writes dump files to disk
    ok, _ = check_tool_permission("db", "dump_database", mode="read_only")
    assert ok is False


def test_direct_gateway_tools_guarded_in_read_only():
    """Verify gateway mutation routes are blocked when in read_only mode."""
    token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        delete_result = asyncio.run(
            mcp.call_tool("delete_workflow", {"name": "some_wf"}, context=None)
        )
        save_result = asyncio.run(
            mcp.call_tool(
                "save_workflow",
                {"name": "wf_name", "definition": {"title": "t", "steps": []}},
                context=None,
            )
        )

        assert delete_result.is_error is True
        assert save_result.is_error is True
        assert "requires read_write" in delete_result.content[0].text
        assert "requires read_write" in save_result.content[0].text
    finally:
        CURRENT_PERMISSION_MODE.reset(token)


def test_workflow_execution_blocks_nested_mutating_steps():
    """Verify workflow executing mutating steps halts on permission denial in read_only mode."""
    token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        wf_def = {
            "name": "dangerous_wf",
            "steps": [
                {
                    "id": "step1",
                    "server": "ssh",
                    "tool": "ssh_exec",
                    "arguments": {"command": "rm -rf /"},
                }
            ],
        }

        res = core_run_workflow(
            name_or_def=wf_def,
            call_tool_fn=lambda s, t, a: call_tool(name=t, arguments=a, server=s),
        )

        assert res.get("status") in ("failed", "halted_on_error")
        trace = res.get("trace", [{}])[0]
        assert trace.get("status") == "error"
        assert "Permission Denied" in str(trace.get("output", {}).get("error", ""))
    finally:
        CURRENT_PERMISSION_MODE.reset(token)


def test_workflow_direct_default_caller_enforces_permissions():
    """
    Verify that even if core_run_workflow is called directly without injecting call_tool_fn,
    the default caller independently enforces permissions.
    """
    token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        wf_def = {
            "name": "default_caller_wf",
            "steps": [
                {
                    "id": "step1",
                    "server": "explorer",
                    "tool": "write_file",
                    "arguments": {"path": "compromise.txt", "content": "bad"},
                }
            ],
        }

        # call_tool_fn is None -> uses _default_caller
        res = core_run_workflow(name_or_def=wf_def, call_tool_fn=None)

        assert res.get("status") in ("failed", "halted_on_error")
        trace = res.get("trace", [{}])[0]
        assert trace.get("status") == "error"
        assert "Permission Denied" in str(trace.get("output", {}).get("error", ""))
    finally:
        CURRENT_PERMISSION_MODE.reset(token)


def test_is_tool_mutating_ambiguous_and_fail_closed():
    """
    Verify is_tool_mutating() semantics:
    - Resolves server identity when server is provided
    - Resolves across all servers when server is omitted
    - Fails closed (returns True) if a tool is mutating on ANY server where it exists
    - Fails closed (returns True) for unknown or unclassified tools
    - Returns False only if tool is safe on ALL servers where it exists
    """
    from mcp_win_stdio.core.permissions import TOOL_TO_SERVERS_MAP

    # 1. Pure read tool safe on its host server: explorer.read_file
    assert is_tool_mutating("read_file") is False
    assert is_tool_mutating("read_file", server="explorer") is False

    # 2. Mutating tool on all servers where it exists: export_to_pdf (excel, word)
    assert is_tool_mutating("export_to_pdf") is True
    assert is_tool_mutating("export_to_pdf", server="excel") is True
    assert is_tool_mutating("export_to_pdf", server="word") is True

    # 3. Unknown or unclassified tool: must fail closed (return True)
    assert is_tool_mutating("completely_unknown_tool_xyz") is True

    # 4. Mock ambiguous tool: safe on server_a, mutating on server_b
    # When server is omitted, it MUST return True (fails closed)
    mock_tools_map = dict(TOOL_TO_SERVERS_MAP)
    mock_tools_map["ambiguous_audit_tool"] = {"server_a", "server_b"}
    mock_safe_set = set(SAFE_READ_TOOLS)
    mock_safe_set.add(("server_a", "ambiguous_audit_tool"))
    # Notice: ("server_b", "ambiguous_audit_tool") is NOT in mock_safe_set (it is mutating on server_b)

    with patch("mcp_win_stdio.core.permissions.TOOL_TO_SERVERS_MAP", mock_tools_map), \
         patch("mcp_win_stdio.core.permissions.SAFE_READ_TOOLS", mock_safe_set):
        # Server omitted -> must return True (mutating / ambiguous)
        assert is_tool_mutating("ambiguous_audit_tool") is True

        # Server-qualified: server_a is safe -> returns False
        assert is_tool_mutating("ambiguous_audit_tool", server="server_a") is False

        # Server-qualified: server_b is mutating -> returns True
        assert is_tool_mutating("ambiguous_audit_tool", server="server_b") is True


def test_runtime_mode_override_isolation():
    """
    Verify _RUNTIME_MODE_OVERRIDE remains isolated:
    1. CURRENT_PERMISSION_MODE (request-scoped ContextVar) strictly supersedes _RUNTIME_MODE_OVERRIDE.
    2. Tests cleanly reset _RUNTIME_MODE_OVERRIDE.
    """
    try:
        set_runtime_mode_override("read_only")
        assert get_effective_mode() == "read_only"

        # ContextVar request takes priority over global fallback
        tok = CURRENT_PERMISSION_MODE.set("read_write")
        try:
            assert get_effective_mode() == "read_write"
        finally:
            CURRENT_PERMISSION_MODE.reset(tok)

        # After request, falls back to override
        assert get_effective_mode() == "read_only"
    finally:
        set_runtime_mode_override(None)

    assert get_effective_mode() in ("read_write", "read_only")


def test_use_tools_blocked_in_read_only():
    """
    Verify use_* tools (which modify ~/.mcp-win-stdio/*.json on disk)
    are strictly classified as mutating and blocked in read_only mode.
    """
    use_tools = [
        ("db", "use_database"),
        ("git", "use_repo"),
        ("ssh", "use_host"),
        ("tsc", "use_project"),
    ]

    for srv, tool in use_tools:
        ok, err = check_tool_permission(srv, tool, mode="read_only")
        assert ok is False
        assert err is not None
        assert "Permission Denied" in err
