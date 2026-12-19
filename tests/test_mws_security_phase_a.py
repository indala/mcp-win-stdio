"""Failing route-level baselines for MWS authorization gaps before Phase B."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE
from mcp_win_stdio.core.context import GLOBAL_CONTEXT
from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER, ToolScopeFilter
from mcp_win_stdio.server import server as gateway


def _transport_context(session_id):
    connection = SimpleNamespace(session_id=session_id, state={}, exit_stack=None)
    session = SimpleNamespace(_connection=connection)
    return SimpleNamespace(
        request_context=SimpleNamespace(session=session, request=None),
    )


def test_gateway_route_inventory_matches_registered_tools():
    registered = {tool.name for tool in asyncio.run(gateway.mcp.list_tools())}

    assert set(gateway.GATEWAY_TOOL_POLICIES) == registered
    assert registered == {
        "call_tool",
        "create_engineering_report",
        "delete_workflow",
        "describe_tool",
        "get_server_prompt",
        "list_server_prompts",
        "list_server_resource_templates",
        "list_server_resources",
        "list_servers",
        "list_workflows",
        "manage_context",
        "parallel_execute",
        "plan_engineering_task",
        "read_artifact",
        "read_server_resource",
        "run_workflow",
        "save_workflow",
        "search_tools",
    }


def test_create_engineering_report_route_denies_read_only_before_writing(monkeypatch, tmp_path):
    writes = []
    monkeypatch.setattr(
        gateway,
        "build_engineering_report",
        lambda **kwargs: writes.append(kwargs) or {"status": "created"},
    )
    mode_token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        result = asyncio.run(
            gateway.mcp.call_tool(
                "create_engineering_report",
                {
                    "task": "read-only authorization test",
                    "project_path": str(tmp_path),
                },
                _transport_context("phase-a-report-session"),
            )
        )
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_token)

    assert result.is_error is True
    assert writes == []


def test_manage_context_mutations_require_read_write():
    session_id = "phase-a-read-only-context-session"
    session = GLOBAL_CONTEXT.get_session(session_id)
    mode_token = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        result = asyncio.run(
            gateway.mcp.call_tool(
                "manage_context",
                {"action": "set", "type": "workspace", "value": "C:\\private"},
                _transport_context(session_id),
            )
        )
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_token)

    assert result.is_error is True
    assert session.get("workspace") is None


def test_resource_route_fails_closed_without_capability_grant(monkeypatch):
    scope = ToolScopeFilter(allow_tools={"db.read_query"})
    scope_token = CURRENT_SCOPE_FILTER.set(scope)
    lease = MagicMock()
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"db": {}})
    monkeypatch.setattr(gateway.GLOBAL_POOL, "lease", lease)
    try:
        result = asyncio.run(
            gateway.mcp.call_tool(
                "read_server_resource",
                {"server": "db", "uri": "db://private/schema"},
                _transport_context("phase-a-capability-session"),
            )
        )
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_token)

    assert result.is_error is True
    lease.assert_not_called()


def test_terminal_workspace_select_authorizes_nested_configure(monkeypatch, tmp_path):
    alias = "phase-a-authorization-test"
    session = GLOBAL_CONTEXT.get_session("default")
    previous_terminal = session.get("terminal")
    session.set_terminal_alias(alias, str(tmp_path))

    scope = ToolScopeFilter(
        allow_tools={"terminal_workspace_select"},
        disallow_tools={"terminal_configure"},
    )
    scope_token = CURRENT_SCOPE_FILTER.set(scope)
    mode_token = CURRENT_PERMISSION_MODE.set("read_write")
    process = MagicMock()
    process.call_tool.side_effect = [
        {
            "isError": False,
            "content": [{"type": "json", "data": {"status": "success", "alias": alias}}],
        },
        {
            "isError": False,
            "content": [
                {
                    "type": "json",
                    "data": {
                        "status": "success",
                        "config": {"workspace": str(tmp_path)},
                    },
                }
            ],
        },
    ]
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {"terminal": {}})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: {"parameters": {"properties": {}}},
    )
    lease = MagicMock()
    lease.return_value.__enter__.return_value = process
    monkeypatch.setattr(gateway.GLOBAL_POOL, "lease", lease)

    try:
        result = asyncio.run(
            gateway.mcp.call_tool(
                "call_tool",
                {
                    "server": "terminal",
                    "name": "terminal_workspace_select",
                    "arguments": {"alias": alias},
                },
                _transport_context("phase-a-terminal-session"),
            )
        )
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_token)
        CURRENT_SCOPE_FILTER.reset(scope_token)
        session.remove_terminal_alias(alias)
        if previous_terminal is None:
            session.clear("terminal")
        else:
            session.set("terminal", previous_terminal)

    result_payload = json.loads(result.content[0].text)
    assert result_payload["isError"] is True
    assert [call.args[0] for call in process.call_tool.call_args_list] == [
        "terminal_workspace_select"
    ]
