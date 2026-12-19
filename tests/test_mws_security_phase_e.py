import asyncio
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from types import SimpleNamespace

from mcp_win_stdio.core import artifacts
from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE
from mcp_win_stdio.core.context import GLOBAL_CONTEXT
from mcp_win_stdio.core.permissions import (
    CURRENT_AUTH_MODE,
    CURRENT_AUTHENTICATED,
    CURRENT_PRINCIPAL_ID,
    CURRENT_SCOPE_FILTER,
    CURRENT_SESSION_ID,
    ToolScopeFilter,
)
from mcp_win_stdio.server import server as gateway


def _transport_context(session_id, request=None):
    connection = SimpleNamespace(session_id=session_id, state={}, exit_stack=None)
    return SimpleNamespace(
        request_context=SimpleNamespace(
            session=SimpleNamespace(_connection=connection),
            request=request,
        )
    )


def _payload(result):
    return json.loads(result.content[0].text)


def test_parallel_execute_inherits_request_authorization_context(monkeypatch):
    from mcp_win_stdio.server.server import mcp

    scope = ToolScopeFilter(
        allow_tools={"db.read_query", "git.git_status"},
    )
    scope_token = CURRENT_SCOPE_FILTER.set(scope)
    mode_token = CURRENT_PERMISSION_MODE.set("read_only")
    calls = []

    class Process:
        def __init__(self, server):
            self.server = server

        def call_tool(self, tool, arguments, **kwargs):
            calls.append(
                (
                    self.server,
                    tool,
                    CURRENT_PERMISSION_MODE.get(),
                    CURRENT_PRINCIPAL_ID.get(),
                    CURRENT_SESSION_ID.get(),
                    CURRENT_SCOPE_FILTER.get() is scope,
                )
            )
            return {"isError": False, "result": self.server}

    from mcp_win_stdio.core.permissions import CURRENT_SESSION_ID

    processes = {"db": Process("db"), "git": Process("git")}
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {name: {} for name in processes})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: {"parameters": {"properties": {}}},
    )
    monkeypatch.setattr(
        gateway,
        "GLOBAL_POOL",
        SimpleNamespace(
            lease=lambda server: nullcontext(processes[server]),
            circuit_breaker=SimpleNamespace(
                record_success=lambda server: None,
                record_infrastructure_failure=lambda server, error: None,
            ),
        ),
    )

    try:
        result = asyncio.run(
            mcp.call_tool(
                "parallel_execute",
                {
                    "calls": [
                        {"id": "db_read", "server": "db", "tool": "read_query", "arguments": {}},
                        {"id": "git_status", "server": "git", "tool": "git_status", "arguments": {}},
                    ]
                },
                context=_transport_context("parallel-context-session"),
            )
        )
    finally:
        CURRENT_PERMISSION_MODE.reset(mode_token)
        CURRENT_SCOPE_FILTER.reset(scope_token)

    payload = _payload(result)
    assert payload["status"] == "success"
    assert len(calls) == 2
    assert all(
        call[2:] == ("read_only", "local:parallel-context-session", "parallel-context-session", True)
        for call in calls
    )


def test_parallel_execute_failed_dependency_never_dispatches_dependent_step(monkeypatch):
    from mcp_win_stdio.server.server import mcp

    invocations = []

    class Process:
        def __init__(self, server):
            self.server = server

        def call_tool(self, tool, arguments, **kwargs):
            invocations.append((self.server, tool))
            if arguments.get("fail"):
                return {"isError": True, "error": "planned failure"}
            return {"isError": False, "result": "ok"}

    processes = {"db": Process("db"), "git": Process("git")}
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {name: {} for name in processes})
    monkeypatch.setattr(
        gateway,
        "catalog_describe_tool",
        lambda server, tool: {"parameters": {"properties": {}}},
    )
    monkeypatch.setattr(
        gateway,
        "GLOBAL_POOL",
        SimpleNamespace(
            lease=lambda server: nullcontext(processes[server]),
            circuit_breaker=SimpleNamespace(
                record_success=lambda server: None,
                record_infrastructure_failure=lambda server, error: None,
            ),
        ),
    )

    result = asyncio.run(
        mcp.call_tool(
            "parallel_execute",
            {
                "calls": [
                    {
                        "id": "failed",
                        "server": "db",
                        "tool": "read_query",
                        "arguments": {"fail": True},
                    },
                    {
                        "id": "dependent",
                        "server": "git",
                        "tool": "git_status",
                        "arguments": {},
                        "depends_on": ["failed"],
                    },
                    {
                        "id": "independent",
                        "server": "git",
                        "tool": "git_status",
                        "arguments": {},
                    },
                ]
            },
            context=_transport_context("parallel-dependency-session"),
        )
    )
    payload = _payload(result)
    assert payload["results"][0]["status"] == "error"
    assert payload["results"][1]["status"] == "skipped"
    assert payload["results"][2]["status"] == "success"
    assert ("git", "git_status") in invocations
    assert invocations.count(("git", "git_status")) == 1


def test_cross_session_concurrent_context_capability_and_artifact_isolation(
    monkeypatch,
    tmp_path,
):
    from mcp_win_stdio.server.server import mcp

    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    session_ids = [f"phase-e-session-{index}" for index in range(12)]
    servers = {session_id: ("db" if index % 2 == 0 else "git") for index, session_id in enumerate(session_ids)}
    uris = {session_id: f"private://{session_id}" for session_id in session_ids}
    handles = {}

    for session_id in session_ids:
        principal_id = f"local:{session_id}"
        handles[session_id], _, _ = artifacts.write_artifact_atomically(
            {"owner": session_id},
            owner_principal_id=principal_id,
            owner_session_id=session_id,
            authenticated=True,
        )

    capability_reads = []

    class Process:
        def __init__(self, server):
            self.server = server

        def request_capability(self, method, params):
            capability_reads.append(
                (
                    self.server,
                    params["uri"],
                    CURRENT_PRINCIPAL_ID.get(),
                    CURRENT_SESSION_ID.get(),
                )
            )
            return {"contents": [{"uri": params["uri"], "text": CURRENT_SESSION_ID.get()}]}

    processes = {server: Process(server) for server in set(servers.values())}
    monkeypatch.setattr(gateway, "discover_available_servers", lambda: {name: {} for name in processes})
    monkeypatch.setattr(
        gateway,
        "GLOBAL_POOL",
        SimpleNamespace(
            lease=lambda server: nullcontext(processes[server]),
            circuit_breaker=SimpleNamespace(
                record_success=lambda server: None,
                record_infrastructure_failure=lambda server, error: None,
            ),
        ),
    )

    start = threading.Barrier(len(session_ids))

    def exercise(session_id):
        server = servers[session_id]
        uri = uris[session_id]
        principal_id = f"local:{session_id}"
        scope = ToolScopeFilter(
            allow_capabilities={f"{server}.resources/read:{uri}"},
        )
        scope_token = CURRENT_SCOPE_FILTER.set(scope)
        mode_token = CURRENT_PERMISSION_MODE.set("read_write")
        start.wait(timeout=10)
        try:
            context = _transport_context(session_id)
            asyncio.run(
                mcp.call_tool(
                    "manage_context",
                    {"action": "set", "type": "workspace", "value": f"/workspace/{session_id}"},
                    context,
                )
            )
            context_result = asyncio.run(
                mcp.call_tool(
                    "manage_context",
                    {"action": "get", "type": "workspace"},
                    context,
                )
            )
            capability_result = asyncio.run(
                mcp.call_tool(
                    "read_server_resource",
                    {"server": server, "uri": uri},
                    context,
                )
            )
            artifact_result = asyncio.run(
                mcp.call_tool(
                    "read_artifact",
                    {"handle": handles[session_id]},
                    context,
                )
            )
            foreign_result = asyncio.run(
                mcp.call_tool(
                    "read_artifact",
                    {"handle": handles[session_ids[(int(session_id.rsplit("-", 1)[1]) + 1) % len(session_ids)]]},
                    context,
                )
            )
            return {
                "session_id": session_id,
                "principal_id": principal_id,
                "context": _payload(context_result)["active"],
                "capability": _payload(capability_result),
                "artifact": _payload(artifact_result),
                "foreign_artifact": _payload(foreign_result),
            }
        finally:
            CURRENT_PERMISSION_MODE.reset(mode_token)
            CURRENT_SCOPE_FILTER.reset(scope_token)

    with ThreadPoolExecutor(max_workers=len(session_ids)) as executor:
        results = list(executor.map(exercise, session_ids))

    assert len(capability_reads) == len(session_ids)
    for result in results:
        sid = result["session_id"]
        assert result["context"] == f"/workspace/{sid}"
        assert result["capability"]["contents"][0]["text"] == sid
        assert result["artifact"]["data"] == {"owner": sid}
        assert result["foreign_artifact"]["isError"] is True
        assert "ownership" in result["foreign_artifact"]["error"].lower()
    assert all(
        session in session_ids
        and uri == uris[session]
        and principal == f"local:{session}"
        for _, uri, principal, session in capability_reads
    )


def test_unauthenticated_tunnel_cannot_create_engineering_report(monkeypatch, tmp_path):
    from mcp_win_stdio.server.server import mcp

    writes = []
    monkeypatch.setattr(
        gateway,
        "build_engineering_report",
        lambda **kwargs: writes.append(kwargs) or {"status": "created"},
    )
    mode_token = CURRENT_PERMISSION_MODE.set("read_only")
    auth_mode_token = CURRENT_AUTH_MODE.set("none")
    principal_token = CURRENT_PRINCIPAL_ID.set(None)
    authenticated_token = CURRENT_AUTHENTICATED.set(False)
    try:
        result = asyncio.run(
            mcp.call_tool(
                "create_engineering_report",
                {"task": "unauthenticated write test", "project_path": str(tmp_path)},
                _transport_context("phase-e-anonymous", request=object()),
            )
        )
    finally:
        CURRENT_AUTHENTICATED.reset(authenticated_token)
        CURRENT_PRINCIPAL_ID.reset(principal_token)
        CURRENT_AUTH_MODE.reset(auth_mode_token)
        CURRENT_PERMISSION_MODE.reset(mode_token)

    assert result.is_error is True
    assert writes == []
    assert GLOBAL_CONTEXT.get_session("phase-e-anonymous").get("workspace") is None
