"""Deterministic regression tests for ProcessPool shutdown race and workflow scope authorization."""

import asyncio
import json
import threading
import time
from types import SimpleNamespace

import pytest

from mcp_win_stdio.core import workflows as wf_mod
from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE
from mcp_win_stdio.core.gateway_authorization import authorize_gateway_tool
from mcp_win_stdio.core.permissions import (
    CURRENT_SCOPE_FILTER,
    CURRENT_SESSION_ID,
    ToolScopeFilter,
)
from mcp_win_stdio.server import process_pool as pp_mod
from mcp_win_stdio.server import server as gateway


def _transport_context(session_id: str):
    connection = SimpleNamespace(session_id=session_id, state={}, exit_stack=None)
    session = SimpleNamespace(_connection=connection)
    return SimpleNamespace(
        request_context=SimpleNamespace(session=session, request=None),
    )


def _wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.005)
    return False


def test_process_pool_rejects_queued_startup_waiter_across_shutdown(monkeypatch):
    """Exact reproduction of the audit race: waiter blocked on startup_lock while active_startups==0."""
    pool = pp_mod.ProcessPool()
    spawn_calls = []
    waiter_errors = []

    class FakeProc:
        def __init__(self, name, command, args, env_overrides=None, cwd=None):
            self.name = name
            spawn_calls.append(name)

        def initialize(self):
            pass

        def is_available(self):
            return True

        def try_acquire_lease(self):
            return True

        def release_lease(self):
            pass

        def mark_retiring(self, force=False):
            pass

        def terminate(self):
            pass

    monkeypatch.setattr(pp_mod, "MCPProcess", FakeProc)
    monkeypatch.setattr(
        pp_mod,
        "discover_available_servers",
        lambda: {"queued": {"command": "python", "args": []}},
    )

    # Pre-hold the per-server startup lock so the waiter blocks with _active_startups == 0.
    startup_lock = pool._startup_locks.setdefault("queued", threading.Lock())
    startup_lock.acquire()

    def waiter():
        try:
            pool._acquire_process_lease("queued")
        except Exception as exc:
            waiter_errors.append(exc)

    waiter_thread = threading.Thread(target=waiter, daemon=True)
    waiter_thread.start()

    assert _wait_until(lambda: pool._pending_acquisitions == 1)
    assert pool._active_startups == 0

    shutdown_done = threading.Event()

    def do_shutdown():
        pool.shutdown_all()
        shutdown_done.set()

    shutdown_thread = threading.Thread(target=do_shutdown, daemon=True)
    shutdown_thread.start()

    # Shutdown must wait for the queued waiter rather than returning early.
    assert _wait_until(lambda: pool._shutting_down is True)
    assert not shutdown_done.wait(timeout=0.05)

    # Release startup lock; the stale waiter must fail closed without spawning.
    startup_lock.release()
    waiter_thread.join(timeout=2.0)
    shutdown_thread.join(timeout=2.0)

    assert not waiter_thread.is_alive()
    assert shutdown_done.is_set()
    assert spawn_calls == []
    assert "queued" not in pool._processes
    assert len(waiter_errors) == 1
    assert isinstance(waiter_errors[0], RuntimeError)
    assert pool._pending_acquisitions == 0
    assert pool._active_startups == 0
    assert pool._shutting_down is False

    # A brand-new call in the next lifecycle generation succeeds cleanly.
    new_proc = pool._acquire_process_lease("queued")
    assert new_proc.name == "queued"
    assert spawn_calls == ["queued"]
    new_proc.release_lease()
    pool.shutdown_all()


def test_workflow_scope_policy_denies_global_and_implicit_delete_for_project_only_caller(
    tmp_path, monkeypatch
):
    proj_dir = tmp_path / "project"
    global_dir = tmp_path / "global_workflows"
    proj_dir.mkdir()
    global_dir.mkdir()
    monkeypatch.chdir(proj_dir)
    monkeypatch.setattr(wf_mod, "WORKFLOWS_DIR", global_dir)

    sample_def = {
        "title": "Sample WF",
        "steps": [{"id": "s1", "server": "db", "tool": "read_query", "arguments": {}}],
    }
    # Pre-seed an existing global workflow to verify it cannot be listed, run, or deleted.
    global_wf_file = global_dir / "global_secret.json"
    global_wf_file.write_text(json.dumps({**sample_def, "name": "global_secret"}), encoding="utf-8")

    # Project-only scoped read_write caller (no explicit global workflow grant).
    scope = ToolScopeFilter(allow_tools={"db.read_query"})
    mode_tok = CURRENT_PERMISSION_MODE.set("read_write")
    scope_tok = CURRENT_SCOPE_FILTER.set(scope)
    ctx = _transport_context("wf-scope-session")
    try:
        # 1. Project save is allowed.
        res_save_proj = asyncio.run(
            gateway.mcp.call_tool(
                "save_workflow",
                {"name": "proj_wf", "definition": dict(sample_def), "scope": "project"},
                ctx,
            )
        )
        assert res_save_proj.is_error is False
        assert (proj_dir / ".mws" / "workflows" / "proj_wf.json").exists()

        # 2. Global save is denied and creates no file.
        res_save_global = asyncio.run(
            gateway.mcp.call_tool(
                "save_workflow",
                {"name": "evil_global", "definition": dict(sample_def), "scope": "global"},
                ctx,
            )
        )
        assert res_save_global.is_error is True
        assert not (global_dir / "evil_global.json").exists()

        # 3. list_workflows(scope="global") is denied.
        res_list_global = asyncio.run(
            gateway.mcp.call_tool("list_workflows", {"scope": "global"}, ctx)
        )
        assert res_list_global.is_error is True

        # 4. list_workflows(scope="all") hides global workflows and shows only project ones.
        res_list_all = asyncio.run(
            gateway.mcp.call_tool("list_workflows", {"scope": "all"}, ctx)
        )
        assert res_list_all.is_error is False
        listed = json.loads(res_list_all.content[0].text)
        listed_names = [w["name"] for w in listed] if isinstance(listed, list) else [listed["name"]]
        assert "proj_wf" in listed_names
        assert "global_secret" not in listed_names

        # 5. delete_workflow with omitted scope, 'all', or 'global' is denied.
        for del_args in (
            {"name": "global_secret"},
            {"name": "global_secret", "scope": "all"},
            {"name": "global_secret", "scope": "global"},
        ):
            res_del = asyncio.run(gateway.mcp.call_tool("delete_workflow", del_args, ctx))
            assert res_del.is_error is True
            assert global_wf_file.exists()

        # 6. run_workflow on a global workflow is denied.
        res_run_global = asyncio.run(
            gateway.mcp.call_tool("run_workflow", {"name": "global_secret", "dry_run": True}, ctx)
        )
        run_payload = json.loads(res_run_global.content[0].text)
        assert res_run_global.is_error is True or run_payload.get("isError") is True

        # 7. Explicit project delete is allowed and removes only the project workflow.
        res_del_proj = asyncio.run(
            gateway.mcp.call_tool("delete_workflow", {"name": "proj_wf", "scope": "project"}, ctx)
        )
        assert res_del_proj.is_error is False
        assert not (proj_dir / ".mws" / "workflows" / "proj_wf.json").exists()
        assert global_wf_file.exists()
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_tok)
        CURRENT_PERMISSION_MODE.reset(mode_tok)


def test_workflow_explicit_disallow_and_explicit_global_grant(tmp_path, monkeypatch):
    proj_dir = tmp_path / "project"
    global_dir = tmp_path / "global_workflows"
    proj_dir.mkdir()
    global_dir.mkdir()
    monkeypatch.chdir(proj_dir)
    monkeypatch.setattr(wf_mod, "WORKFLOWS_DIR", global_dir)

    sample_def = {
        "title": "Global WF",
        "steps": [{"id": "s1", "server": "db", "tool": "read_query", "arguments": {}}],
    }

    # Explicit disallow on gateway mutation tools blocks them even in read_write mode.
    deny_scope = ToolScopeFilter(
        allow_tools={"db.read_query"},
        disallow_tools={"save_workflow", "delete_workflow"},
    )
    mode_tok = CURRENT_PERMISSION_MODE.set("read_write")
    scope_tok = CURRENT_SCOPE_FILTER.set(deny_scope)
    sess_tok = CURRENT_SESSION_ID.set("wf-deny-test")
    try:
        assert authorize_gateway_tool("save_workflow", {"scope": "project"})[0] is False
        assert authorize_gateway_tool("delete_workflow", {"scope": "project"})[0] is False
    finally:
        CURRENT_SESSION_ID.reset(sess_tok)
        CURRENT_SCOPE_FILTER.reset(scope_tok)
        CURRENT_PERMISSION_MODE.reset(mode_tok)

    # Explicit global grant allows global save/list/run(dry_run)/delete.
    global_scope = ToolScopeFilter(
        allow_tools={"db.read_query"},
        allow_workflow_scopes={"project", "global"},
    )
    mode_tok = CURRENT_PERMISSION_MODE.set("read_write")
    scope_tok = CURRENT_SCOPE_FILTER.set(global_scope)
    ctx = _transport_context("wf-global-grant-session")
    try:
        res_save = asyncio.run(
            gateway.mcp.call_tool(
                "save_workflow",
                {"name": "allowed_global", "definition": dict(sample_def), "scope": "global"},
                ctx,
            )
        )
        assert res_save.is_error is False
        assert (global_dir / "allowed_global.json").exists()

        res_list = asyncio.run(
            gateway.mcp.call_tool("list_workflows", {"scope": "global"}, ctx)
        )
        assert res_list.is_error is False
        assert "allowed_global" in res_list.content[0].text

        res_run = asyncio.run(
            gateway.mcp.call_tool("run_workflow", {"name": "allowed_global", "dry_run": True}, ctx)
        )
        assert res_run.is_error is False
        assert json.loads(res_run.content[0].text).get("isError") is not True

        res_del = asyncio.run(
            gateway.mcp.call_tool("delete_workflow", {"name": "allowed_global", "scope": "global"}, ctx)
        )
        assert res_del.is_error is False
        assert not (global_dir / "allowed_global.json").exists()
    finally:
        CURRENT_SCOPE_FILTER.reset(scope_tok)
        CURRENT_PERMISSION_MODE.reset(mode_tok)
