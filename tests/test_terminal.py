"""
Comprehensive tests for mcp-win-stdio-terminal:
- Configuration & validation (shell, workspace, env, secret redaction)
- Command & multi-step execution (args boundaries, cwd, env, timeouts, large output, fail-fast, continue_on_error)
- Session isolation & concurrent shared child-process safety (local & tunnel transport identities)
- Security & permissions (read_only, ToolScopeFilter, --auth none, workspace boundaries, orphan cleanup)
"""

import concurrent.futures
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from mcp_win_stdio.terminal.server import terminal_configure, terminal_run

from mcp_win_stdio.core.audit import redact_secrets
from mcp_win_stdio.core.context import GLOBAL_CONTEXT
from mcp_win_stdio.core.discovery import BUILTIN_SERVERS, get_server_info
from mcp_win_stdio.core.permissions import (
    CURRENT_ALLOW_SENSITIVE_READS,
    CURRENT_AUTH_MODE,
    ToolScopeFilter,
    check_tool_permission,
)
from mcp_win_stdio.server.discovery import discover_available_servers
from mcp_win_stdio.server.server import (
    _resolve_session_id,
    call_tool,
    list_servers,
    manage_context,
    search_tools,
)


def _unwrap_mcp(res: dict) -> dict:
    if "status" in res:
        return res
    for item in res.get("content", []):
        if isinstance(item, dict) and item.get("type") == "json" and isinstance(item.get("data"), dict):
            return item["data"]
    return res


def _make_tunnel_ctx(session_id: str) -> SimpleNamespace:
    conn = SimpleNamespace(session_id=session_id, state={})
    sess = SimpleNamespace(_connection=conn)
    req_ctx = SimpleNamespace(session=sess)
    return SimpleNamespace(request_context=req_ctx)


class TestTerminalConfiguration:
    def test_configure_shell_workspace_and_env_redacts_secrets(self, tmp_path: Path):
        res = terminal_configure(
            type="cmd" if sys.platform == "win32" else "sh",
            workspace=str(tmp_path),
            env={"PYTHONUTF8": "1", "API_SECRET": "super-secret-value-123"},
        )
        assert res["status"] == "success"
        assert res["config"]["workspace"] == str(tmp_path.resolve())
        assert res["config"]["env_keys"] == ["API_SECRET", "PYTHONUTF8"]
        assert res["config"]["env_count"] == 2
        assert "super-secret-value-123" not in str(res)

    def test_configure_invalid_shell_rejected(self, tmp_path: Path):
        res = terminal_configure(type="nonexistent_shell_xyz", workspace=str(tmp_path))  # type: ignore[arg-type]
        assert res["isError"] is True
        assert res["status"] == "error"
        assert "Unsupported shell type" in res["error"]

    def test_configure_invalid_workspace_rejected_no_cwd_fallback(self, tmp_path: Path):
        missing = tmp_path / "does_not_exist"
        res = terminal_configure(workspace=str(missing))
        assert res["isError"] is True
        assert "does not exist" in res["error"]

        file_path = tmp_path / "a_file.txt"
        file_path.write_text("hi", encoding="utf-8")
        res2 = terminal_configure(workspace=str(file_path))
        assert res2["isError"] is True
        assert "not a directory" in res2["error"]

    def test_configure_clear(self):
        res = terminal_configure(clear=True)
        assert res["status"] == "success"
        assert res["cleared"] is True


class TestTerminalExecution:
    def test_execute_simple_command_and_preserve_arg_boundaries(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=["-c", "import os, sys; print(os.getcwd()); print(repr(sys.argv[1:]))", "hello world", "a;b|c"],
            workspace=str(tmp_path),
        )
        assert res["status"] == "success"
        assert res["success"] is True
        step = res["steps"][0]
        assert step["exit_code"] == 0
        lines = step["stdout"].strip().splitlines()
        assert Path(lines[0]).resolve() == tmp_path.resolve()
        assert lines[1] == "['hello world', 'a;b|c']"

    def test_execute_pytest_version(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=["-m", "pytest", "--version"],
            workspace=str(tmp_path),
        )
        assert res["success"] is True
        assert "pytest" in res["steps"][0]["stdout"].lower()

    def test_env_inheritance_and_overrides(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=["-c", "import os; print(os.environ.get('MWS_TEST_VAR'))"],
            workspace=str(tmp_path),
            env={"MWS_TEST_VAR": "custom_value_42"},
        )
        assert res["success"] is True
        assert res["steps"][0]["stdout"].strip() == "custom_value_42"

    def test_pwd_env_value_is_not_redacted_solely_by_name(self, tmp_path: Path):
        pwd_value = "ordinary-working-directory"
        res = terminal_run(
            command=sys.executable,
            args=[
                "-c",
                "import os, sys; print(os.environ['PWD']); print(os.environ['PWD'], file=sys.stderr)",
            ],
            workspace=str(tmp_path),
            env={"PWD": pwd_value},
        )

        assert res["success"] is True
        assert res["steps"][0]["stdout"].strip() == pwd_value
        assert res["steps"][0]["stderr"].strip() == pwd_value

    @pytest.mark.parametrize(
        ("env_name", "secret"),
        [
            ("PASSWORD", "root-password-value"),
            ("DB_PASSWORD", "database-password-value"),
            ("TOKEN", "access-token-value"),
            ("API_KEY", "api-key-value"),
        ],
    )
    def test_secret_env_values_are_redacted_from_stdout_and_stderr(self, tmp_path: Path, env_name: str, secret: str):
        res = terminal_run(
            command=sys.executable,
            args=[
                "-c",
                f"import os, sys; print(os.environ[{env_name!r}]); print(os.environ[{env_name!r}], file=sys.stderr)",
            ],
            workspace=str(tmp_path),
            env={env_name: secret},
        )

        assert res["success"] is True
        assert res["steps"][0]["stdout"].strip() == "******"
        assert res["steps"][0]["stderr"].strip() == "******"
        assert secret not in str(res)

    def test_configured_env_values_are_redacted_on_timeout(self, tmp_path: Path):
        secret = "terminal-timeout-secret-42"
        script = (
            "import os, sys, time; "
            "print(os.environ['API_SECRET']); "
            "print(os.environ['API_SECRET'], file=sys.stderr); "
            "sys.stdout.flush(); sys.stderr.flush(); time.sleep(10)"
        )
        res = terminal_run(
            command=sys.executable,
            args=["-c", script],
            workspace=str(tmp_path),
            env={"API_SECRET": secret},
            timeout_seconds=0.2,
        )

        assert res["success"] is False
        assert res["steps"][0]["timed_out"] is True
        assert res["steps"][0]["stdout"].strip() == "******"
        assert res["steps"][0]["stderr"].splitlines()[0] == "******"
        assert secret not in str(res)

    def test_missing_executable(self, tmp_path: Path):
        res = terminal_run(
            command="definitely_not_a_real_executable_xyz_123",
            workspace=str(tmp_path),
        )
        assert res["status"] == "error"
        assert res["success"] is False
        assert res["steps"][0]["exit_code"] is None
        assert "not found" in res["steps"][0]["stderr"].lower()

    def test_nonzero_exit_code(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=["-c", "import sys; sys.stderr.write('boom\\n'); sys.exit(3)"],
            workspace=str(tmp_path),
        )
        assert res["status"] == "error"
        assert res["success"] is False
        assert res["steps"][0]["exit_code"] == 3
        assert "boom" in res["steps"][0]["stderr"]

    def test_timeout_and_no_orphan_child_process(self, tmp_path: Path):
        pid_file = tmp_path / "child.pid"
        script = (
            "import subprocess, sys, time; "
            f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            f"open({str(pid_file)!r}, 'w').write(str(p.pid)); "
            "time.sleep(60)"
        )
        res = terminal_run(
            command=sys.executable,
            args=["-c", script],
            workspace=str(tmp_path),
            timeout_seconds=1.0,
        )
        assert res["success"] is False
        step = res["steps"][0]
        assert step.get("timed_out") is True
        assert step["exit_code"] is None

        if pid_file.exists():
            child_pid = int(pid_file.read_text(encoding="utf-8").strip())
            # Verify grandchild is no longer running
            if sys.platform == "win32":
                import ctypes

                handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, child_pid)
                if handle:
                    exit_code = ctypes.c_ulong()
                    ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                    ctypes.windll.kernel32.CloseHandle(handle)
                    assert exit_code.value != 259  # STILL_ACTIVE == 259

    def test_large_output_truncation(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=["-c", "print('X' * 20000)"],
            workspace=str(tmp_path),
            max_output_bytes=2048,
        )
        assert res["success"] is True
        step = res["steps"][0]
        assert step["truncated"] is True
        assert len(step["stdout"].encode("utf-8")) <= 2048

    def test_multistep_fail_fast_and_continue_on_error(self, tmp_path: Path):
        steps = [
            {"command": sys.executable, "args": ["-c", "print('step0')"]},
            {"command": sys.executable, "args": ["-c", "import sys; sys.exit(2)"]},
            {"command": sys.executable, "args": ["-c", "print('step2')"]},
        ]

        res_ff = terminal_run(steps=steps, workspace=str(tmp_path), continue_on_error=False)  # type: ignore[arg-type]
        assert res_ff["status"] == "error"
        assert res_ff["executed_steps"] == 2
        assert res_ff["failed_steps"] == 1
        assert res_ff["skipped_steps"] == 1
        assert res_ff["steps"][0]["success"] is True
        assert res_ff["steps"][1]["success"] is False
        assert res_ff["steps"][2]["skipped"] is True
        assert "step 1 failed" in res_ff["steps"][2]["skip_reason"]

        res_coe = terminal_run(steps=steps, workspace=str(tmp_path), continue_on_error=True)  # type: ignore[arg-type]
        assert res_coe["status"] == "error"
        assert res_coe["executed_steps"] == 3
        assert res_coe["failed_steps"] == 1
        assert res_coe["skipped_steps"] == 0
        assert res_coe["steps"][2]["success"] is True
        assert res_coe["steps"][2]["stdout"].strip() == "step2"


class TestGatewayAndTunnelIsolation:
    def test_concurrent_tunnel_sessions_isolated_across_shared_child_process(self, tmp_path: Path, monkeypatch):
        from mcp_win_stdio.server.process_pool import GLOBAL_POOL

        repo_src = str(Path(__file__).resolve().parents[1] / "src")
        monkeypatch.setenv("PYTHONPATH", repo_src)
        GLOBAL_POOL.circuit_breaker.record_success("terminal")
        ws_a = tmp_path / "project_a"
        ws_b = tmp_path / "project_b"
        ws_a.mkdir()
        ws_b.mkdir()

        ctx_a = _make_tunnel_ctx("tunnel-session-A")
        ctx_b = _make_tunnel_ctx("tunnel-session-B")

        try:
            with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
                cfg_a = call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"workspace": str(ws_a), "env": {"TENANT": "ALPHA", "SECRET_KEY": "alpha-secret"}},
                    ctx=ctx_a,
                )
                cfg_b = call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"workspace": str(ws_b), "env": {"TENANT": "BETA", "SECRET_KEY": "beta-secret"}},
                    ctx=ctx_b,
                )
                cfg_a_data = _unwrap_mcp(cfg_a)
                cfg_b_data = _unwrap_mcp(cfg_b)
                assert cfg_a_data.get("status") == "success", cfg_a
                assert cfg_b_data.get("status") == "success", cfg_b
                assert "alpha-secret" not in str(cfg_a)
                assert "beta-secret" not in str(cfg_b)

                # Snapshot redacts secrets
                snap_a = manage_context(action="get", type="terminal", ctx=ctx_a)
                assert snap_a["active"]["env"]["SECRET_KEY"] == "******"
                assert snap_a["active"]["workspace"] == str(ws_a.resolve())

                def _run_for(ctx):
                    return call_tool(
                        server="terminal",
                        name="terminal_run",
                        arguments={
                            "command": sys.executable,
                            "args": ["-c", "import os; print(os.getcwd()); print(os.environ.get('TENANT'))"],
                        },
                        ctx=ctx,
                    )

                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    fut_a = pool.submit(_run_for, ctx_a)
                    fut_b = pool.submit(_run_for, ctx_b)
                    out_a = _unwrap_mcp(fut_a.result(timeout=20))
                    out_b = _unwrap_mcp(fut_b.result(timeout=20))

                lines_a = out_a["steps"][0]["stdout"].strip().splitlines()
                lines_b = out_b["steps"][0]["stdout"].strip().splitlines()
                assert Path(lines_a[0]).resolve() == ws_a.resolve()
                assert lines_a[1] == "ALPHA"
                assert Path(lines_b[0]).resolve() == ws_b.resolve()
                assert lines_b[1] == "BETA"

                # Clearing A does not affect B
                clr_a = _unwrap_mcp(
                    call_tool(
                        server="terminal",
                        name="terminal_configure",
                        arguments={"clear": True},
                        ctx=ctx_a,
                    )
                )
                assert clr_a["cleared"] is True
                assert GLOBAL_CONTEXT.get("terminal", session_id="tunnel-session-A") is None
                assert GLOBAL_CONTEXT.get("terminal", session_id="tunnel-session-B") is not None
        finally:
            GLOBAL_CONTEXT.clear(session_id="tunnel-session-A")
            GLOBAL_CONTEXT.clear(session_id="tunnel-session-B")
            GLOBAL_POOL.stop_server("terminal")

    def test_missing_transport_identity_fails_closed(self):
        bad_ctx = SimpleNamespace(request_context=None, session=None)
        with pytest.raises(RuntimeError):
            _resolve_session_id(bad_ctx)


class TestTerminalSecurityAndDiscovery:
    def test_readonly_blocks_terminal_tools(self):
        ok_run, err_run = check_tool_permission("terminal", "terminal_run", mode="read_only", auth_mode="bearer")
        ok_cfg, err_cfg = check_tool_permission("terminal", "terminal_configure", mode="read_only", auth_mode="bearer")
        assert ok_run is False
        assert "read_only" in (err_run or "")
        assert ok_cfg is False

    def test_unauthenticated_tunnel_blocks_terminal_tools(self):
        ok, err = check_tool_permission(
            "terminal", "terminal_run", mode="read_write", auth_mode="none", allow_sensitive_reads=False
        )
        assert ok is False
        assert "--auth none" in (err or "")

    def test_allow_sensitive_reads_does_not_authorize_terminal_tools(self):
        for tool in ("terminal_configure", "terminal_run"):
            ok, err = check_tool_permission(
                "terminal", tool, mode="read_write", auth_mode="none", allow_sensitive_reads=True
            )
            assert ok is False
            assert "require authentication" in (err or "")

    def test_unauthenticated_terminal_run_is_denied_before_child_spawn(self):
        auth_token = CURRENT_AUTH_MODE.set("none")
        sensitive_token = CURRENT_ALLOW_SENSITIVE_READS.set(True)
        try:
            with (
                patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"),
                patch("mcp_win_stdio.server.server.GLOBAL_POOL.lease") as lease,
            ):
                result = call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "print('should not run')"]},
                    ctx=_make_tunnel_ctx("unauth-terminal-test"),
                )
            assert result["isError"] is True
            assert "require authentication" in result["error"]
            lease.assert_not_called()
        finally:
            CURRENT_ALLOW_SENSITIVE_READS.reset(sensitive_token)
            CURRENT_AUTH_MODE.reset(auth_token)

    def test_scope_filter_enforced(self):
        sf = ToolScopeFilter(disallow_servers={"terminal"})
        ok, reason = sf.check_scope("terminal", "terminal_run")
        assert ok is False
        assert "Scope Denied" in (reason or "")

        sf_tool = ToolScopeFilter(disallow_tools={"terminal.terminal_run"})
        assert sf_tool.check_scope("terminal", "terminal_run")[0] is False
        assert sf_tool.check_scope("terminal", "terminal_configure")[0] is True

    def test_workspace_boundary_policy(self, tmp_path: Path, monkeypatch):
        allowed = tmp_path / "allowed_root"
        outside = tmp_path / "outside_root"
        allowed.mkdir()
        outside.mkdir()
        monkeypatch.setenv("MWS_TERMINAL_ALLOWED_ROOTS", str(allowed))

        res_bad = terminal_configure(workspace=str(outside))
        assert res_bad["isError"] is True
        assert "outside allowed workspace boundaries" in res_bad["error"]

        res_ok = terminal_configure(workspace=str(allowed))
        assert res_ok["status"] == "success"

    def test_audit_redact_secrets_masks_env_dict(self):
        redacted = redact_secrets({"command": "pytest", "env": {"TOKEN": "abc12345", "NORMAL": "val"}})
        assert redacted["env"] == {"TOKEN": "******", "NORMAL": "******"}

    def test_discovery_and_gateway_integration(self):
        assert "terminal" in BUILTIN_SERVERS
        info = get_server_info("terminal")
        assert info is not None
        assert info["is_installed"] is True

        srvs = discover_available_servers()
        assert "terminal" in srvs

        listed = list_servers(server="terminal", refresh=True)
        assert listed["servers"]["terminal"]["installed"] is True

        found = search_tools(query="terminal_run", server="terminal")
        assert any(t["tool"] == "terminal_run" for t in found)

        # Child tools are invoked directly; MWS starts the terminal server on demand.
        from mcp_win_stdio.server.process_pool import GLOBAL_POOL

        try:
            terminal_result = call_tool(server="terminal", name="terminal_workspace_list")
            assert terminal_result is not None
            assert terminal_result.get("isError") is not True
            assert "content" in terminal_result
        finally:
            # Tests must not leave a warm child process attached to the pytest process tree.
            GLOBAL_POOL.stop_server("terminal")


class TestTerminalWorkspaceAliases:
    def test_alias_crud_explicit_non_mutating_and_clear_preserves_aliases(self, tmp_path: Path):
        frontend = tmp_path / "frontend"
        backend = tmp_path / "backend"
        frontend.mkdir()
        backend.mkdir()
        marker_file = backend / "keep_me.txt"
        marker_file.write_text("keep", encoding="utf-8")

        ctx = _make_tunnel_ctx("alias-crud-session")
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            add_fe = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_workspace_add",
                    arguments={"alias": "frontend", "path": str(frontend), "select": True},
                    ctx=ctx,
                )
            )
            assert add_fe["status"] == "success"
            assert add_fe["selected"] is True

            add_be = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_workspace_add",
                    arguments={"alias": "backend", "path": str(backend)},
                    ctx=ctx,
                )
            )
            assert add_be["status"] == "success"
            assert add_be["selected"] is False

            # Active workspace executes in frontend without passing workspace
            run_active = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "import os; print(os.getcwd())"]},
                    ctx=ctx,
                )
            )
            assert Path(run_active["steps"][0]["stdout"].strip()).resolve() == frontend.resolve()

            # Explicit alias executes in backend WITHOUT mutating active workspace
            run_be = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={
                        "command": sys.executable,
                        "args": ["-c", "import os; print(os.getcwd())"],
                        "workspace": "backend",
                    },
                    ctx=ctx,
                )
            )
            assert Path(run_be["steps"][0]["stdout"].strip()).resolve() == backend.resolve()

            listed = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed["active_alias"] == "frontend"
            assert Path(listed["active_workspace"]).resolve() == frontend.resolve()
            assert set(listed["aliases"].keys()) == {"frontend", "backend"}

            # Subsequent call without workspace still uses frontend
            run_still_fe = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "import os; print(os.getcwd())"]},
                    ctx=ctx,
                )
            )
            assert Path(run_still_fe["steps"][0]["stdout"].strip()).resolve() == frontend.resolve()

            # terminal_configure(clear=True) clears active config but preserves aliases
            cleared = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_configure", arguments={"clear": True}, ctx=ctx)
            )
            assert cleared["cleared"] is True

            listed_after_clear = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed_after_clear["active_workspace"] is None
            assert listed_after_clear["active_alias"] is None
            assert set(listed_after_clear["aliases"].keys()) == {"frontend", "backend"}

            # Select backend alias explicitly
            sel_be = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_workspace_select",
                    arguments={"alias": "backend"},
                    ctx=ctx,
                )
            )
            assert sel_be["status"] == "success"
            assert Path(sel_be["workspace"]).resolve() == backend.resolve()

            # Remove backend alias: must NOT delete files on disk
            rem_be = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_workspace_remove",
                    arguments={"alias": "backend"},
                    ctx=ctx,
                )
            )
            assert rem_be["removed"] is True
            assert backend.exists() and marker_file.exists()

    def test_partial_terminal_configure_preserves_or_clears_active_alias(self, tmp_path: Path):
        frontend = tmp_path / "frontend"
        other = tmp_path / "other"
        frontend.mkdir()
        other.mkdir()
        ctx = _make_tunnel_ctx("alias-partial-cfg")

        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            call_tool(
                server="terminal",
                name="terminal_workspace_add",
                arguments={"alias": "frontend", "path": str(frontend), "select": True},
                ctx=ctx,
            )

            # Updating type without workspace must preserve active_alias
            cfg_res = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"type": "powershell"},
                    ctx=ctx,
                )
            )
            assert cfg_res["status"] == "success"
            listed = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed["active_alias"] == "frontend"
            assert Path(listed["active_workspace"]).resolve() == frontend.resolve()

            # Explicitly supplying a different workspace path must NOT retain previous active_alias
            _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"workspace": str(other)},
                    ctx=ctx,
                )
            )
            listed_other = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed_other["active_alias"] is None
            assert Path(listed_other["active_workspace"]).resolve() == other.resolve()

    def test_alias_session_isolation_and_process_restart_survival(self, tmp_path: Path):
        ws_a = tmp_path / "repo_a"
        ws_b = tmp_path / "repo_b"
        ws_a.mkdir()
        ws_b.mkdir()
        ctx_a = _make_tunnel_ctx("alias-iso-a")
        ctx_b = _make_tunnel_ctx("alias-iso-b")

        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            call_tool(
                server="terminal",
                name="terminal_workspace_add",
                arguments={"alias": "app", "path": str(ws_a), "select": True},
                ctx=ctx_a,
            )
            call_tool(
                server="terminal",
                name="terminal_workspace_add",
                arguments={"alias": "app", "path": str(ws_b), "select": True},
                ctx=ctx_b,
            )

            # Kill child terminal process to simulate restart/idle-reap
            from mcp_win_stdio.server.process_pool import GLOBAL_POOL

            GLOBAL_POOL.stop_server("terminal")

            res_a = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "import os; print(os.getcwd())"]},
                    ctx=ctx_a,
                )
            )
            res_b = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "import os; print(os.getcwd())"]},
                    ctx=ctx_b,
                )
            )
            assert Path(res_a["steps"][0]["stdout"].strip()).resolve() == ws_a.resolve()
            assert Path(res_b["steps"][0]["stdout"].strip()).resolve() == ws_b.resolve()

    def test_alias_security_unregistered_relative_allowed_roots_and_permissions(self, tmp_path: Path, monkeypatch):
        from mcp_win_stdio.terminal.server import terminal_workspace_add

        allowed = tmp_path / "allowed"
        outside = tmp_path / "outside"
        allowed.mkdir()
        outside.mkdir()
        monkeypatch.setenv("MWS_TERMINAL_ALLOWED_ROOTS", str(allowed))

        # Reject invalid alias names & paths outside allowed roots
        assert terminal_workspace_add(alias="../bad", path=str(allowed))["isError"] is True
        assert terminal_workspace_add(alias="bad/name", path=str(allowed))["isError"] is True
        res_out = terminal_workspace_add(alias="ext", path=str(outside))
        assert res_out["isError"] is True
        assert "outside allowed workspace boundaries" in res_out["error"]

        # Unregistered relative workspace name must be rejected (no CWD fallback)
        ctx = _make_tunnel_ctx("alias-sec-session")
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            res_unreg = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "print(1)"], "workspace": "unregistered_rel"},
                    ctx=ctx,
                )
            )
            assert res_unreg["isError"] is True
            assert "not a registered alias" in res_unreg["error"]

        # Read-only mode permits terminal_workspace_list but blocks add/remove/select
        assert check_tool_permission("terminal", "terminal_workspace_list", mode="read_only", auth_mode="bearer")[0] is True
        for mut_tool in ("terminal_workspace_add", "terminal_workspace_remove", "terminal_workspace_select"):
            assert check_tool_permission("terminal", mut_tool, mode="read_only", auth_mode="bearer")[0] is False
            assert check_tool_permission("terminal", mut_tool, mode="read_write", auth_mode="none")[0] is False

    def test_alias_symlink_or_junction_escape_blocked_at_execution(
        self, tmp_path: Path, monkeypatch, request: pytest.FixtureRequest
    ):
        allowed = tmp_path / "allowed"
        outside = tmp_path / "outside"
        allowed.mkdir()
        outside.mkdir()
        repo = allowed / "repo"
        repo.mkdir()
        monkeypatch.setenv("MWS_TERMINAL_ALLOWED_ROOTS", str(allowed))

        # The terminal MCP runs in a long-lived child process. Restart it after
        # changing the environment so this test's allowed-root policy is loaded
        # by the process that performs workspace validation.
        from mcp_win_stdio.server.process_pool import GLOBAL_POOL

        GLOBAL_POOL.stop_server("terminal")
        request.addfinalizer(lambda: GLOBAL_POOL.stop_server("terminal"))

        ctx = _make_tunnel_ctx("alias-link-session")
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            added = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_workspace_add",
                    arguments={"alias": "repo", "path": str(repo)},
                    ctx=ctx,
                )
            )
            assert added["status"] == "success"

            # Replace directory with symlink (or skip if OS privileges prevent symlink creation)
            repo.rmdir()
            try:
                os.symlink(str(outside), str(repo), target_is_directory=True)
            except OSError:
                pytest.skip("OS privilege does not allow directory symlink creation")

            res = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "print('escape')"], "workspace": "repo"},
                    ctx=ctx,
                )
            )
            assert res["isError"] is True
            assert "outside allowed workspace boundaries" in res["error"]


class TestTerminalEnvTruncationAndRedaction:
    def test_environment_precedence_path_replace_clear_and_merge(self, tmp_path: Path):
        ctx = _make_tunnel_ctx("env-precedence-session")
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            # 1. Configure session env overrides
            _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"workspace": str(tmp_path), "env": {"MWS_TEST_A": "sess_a", "MWS_TEST_B": "sess_b"}},
                    ctx=ctx,
                )
            )
            # 2. Per-call env merges on top of session env, and inherited PATH is preserved
            res = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={
                        "command": sys.executable,
                        "args": [
                            "-c",
                            "import os; print(bool(os.environ.get('PATH')), os.environ.get('MWS_TEST_A'), os.environ.get('MWS_TEST_B'), os.environ.get('MWS_TEST_C'))",
                        ],
                        "env": {"MWS_TEST_B": "call_b", "MWS_TEST_C": "call_c"},
                    },
                    ctx=ctx,
                )
            )
            assert res["steps"][0]["stdout"].strip() == "True sess_a call_b call_c"

            # 3. terminal_configure(env={}) clears session overrides
            _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"workspace": str(tmp_path), "env": {}},
                    ctx=ctx,
                )
            )
            res_cleared = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={
                        "command": sys.executable,
                        "args": ["-c", "import os; print(os.environ.get('MWS_TEST_A'), os.environ.get('MWS_TEST_B'))"],
                    },
                    ctx=ctx,
                )
            )
            assert res_cleared["steps"][0]["stdout"].strip() == "None None"

    def test_secret_redaction_env_and_bearer_stdout(self, tmp_path: Path):
        res = terminal_run(
            command=sys.executable,
            args=[
                "-c",
                (
                    "import os; "
                    "print('API_KEY=' + os.environ['API_KEY']); "
                    "print('ACCESS_TOKEN=' + os.environ['ACCESS_TOKEN']); "
                    "print('PASSWORD=' + os.environ['PASSWORD']); "
                    "print('SECRET=' + os.environ['SECRET']); "
                    "print('CUSTOM_VAR=' + os.environ['CUSTOM_VAR']); "
                    "print('Authorization: Bearer tok_test_bearer_123456789')"
                ),
            ],
            workspace=str(tmp_path),
            env={
                "API_KEY": "val_api_key_999",
                "ACCESS_TOKEN": "val_acc_tok_999",
                "PASSWORD": "val_password_999",
                "SECRET": "val_secret_999",
                "CUSTOM_VAR": "ordinary_custom_value",
            },
        )
        out = res["steps"][0]["stdout"]
        for secret_val in ("val_api_key_999", "val_acc_tok_999", "val_password_999", "val_secret_999", "tok_test_bearer_123456789"):
            assert secret_val not in out
        assert "ordinary_custom_value" in out

    def test_output_truncation_normal_exact_oversized_and_unicode(self, tmp_path: Path):
        # 1. Normal output
        res_ok = terminal_run(
            command=sys.executable,
            args=["-c", "import sys; sys.stdout.write('hello')"],
            workspace=str(tmp_path),
            max_output_bytes=1024,
        )
        step_ok = res_ok["steps"][0]
        assert step_ok["truncated"] is False
        assert step_ok["max_output_bytes"] == 1024
        assert "truncation_notice" not in step_ok

        # 2. Exact-limit output (1024 bytes)
        res_exact = terminal_run(
            command=sys.executable,
            args=["-c", "import sys; sys.stdout.write('x' * 1024)"],
            workspace=str(tmp_path),
            max_output_bytes=1024,
        )
        step_exact = res_exact["steps"][0]
        assert step_exact["truncated"] is False
        assert len(step_exact["stdout"].encode("utf-8")) == 1024

        # 3. Oversized output with explicit metadata & multibyte UTF-8 boundary
        # Each 'é' is 2 bytes in UTF-8; 'a' + ('é' * 600) = 1201 bytes -> cut at 1024 splits an 'é' if naive
        res_over = terminal_run(
            command=sys.executable,
            args=["-c", "import sys; sys.stdout.buffer.write(b'a' + ('\\xc3\\xa9'.encode('latin1') * 600))"],
            workspace=str(tmp_path),
            max_output_bytes=1024,
        )
        step_over = res_over["steps"][0]
        assert step_over["truncated"] is True
        assert step_over["max_output_bytes"] == 1024
        assert step_over["original_bytes"]["stdout"] == 1201
        assert "truncation_notice" in step_over
        assert "1024" in step_over["truncation_notice"]
        assert len(step_over["stdout"].encode("utf-8")) <= 1024
        assert "\ufffd" not in step_over["stdout"]

    def test_stop_on_error_skips_remaining_steps(self, tmp_path: Path):
        res = terminal_run(
            steps=[
                {"command": sys.executable, "args": ["-c", "print('step0')"]},
                {"command": sys.executable, "args": ["-c", "import sys; sys.exit(2)"]},
                {"command": sys.executable, "args": ["-c", "print('should_not_run')"]},
            ],
            workspace=str(tmp_path),
            continue_on_error=False,
        )
        assert res["success"] is False
        assert res["steps"][0]["success"] is True
        assert res["steps"][1]["exit_code"] == 2
        assert res["steps"][2]["skipped"] is True
        assert "step 1 failed" in res["steps"][2]["skip_reason"]


class TestPass1TerminalContextAndManageContext:
    def test_partial_terminal_configure_preserves_active_alias_and_explicit_workspace_clears_it(self, tmp_path: Path):
        frontend = tmp_path / "frontend"
        other = tmp_path / "other"
        frontend.mkdir()
        other.mkdir()
        ctx = _make_tunnel_ctx("alias-preserve-session")

        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            call_tool(
                server="terminal",
                name="terminal_workspace_add",
                arguments={"alias": "frontend", "path": str(frontend), "select": True},
                ctx=ctx,
            )

            # Updating type without changing workspace preserves active_alias
            cfg_res = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_configure",
                    arguments={"type": "cmd"},
                    ctx=ctx,
                )
            )
            assert cfg_res["status"] == "success"
            assert cfg_res["config"]["type"] == "cmd"

            listed = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed["active_alias"] == "frontend"
            assert Path(listed["active_workspace"]).resolve() == frontend.resolve()

            # Explicit new workspace path clears stale active_alias
            call_tool(
                server="terminal",
                name="terminal_configure",
                arguments={"workspace": str(other)},
                ctx=ctx,
            )
            listed2 = _unwrap_mcp(
                call_tool(server="terminal", name="terminal_workspace_list", arguments={}, ctx=ctx)
            )
            assert listed2["active_alias"] is None
            assert Path(listed2["active_workspace"]).resolve() == other.resolve()

    def test_terminal_run_with_explicit_null_type_inherits_session_type(self, tmp_path: Path):
        ctx = _make_tunnel_ctx("null-type-inherit")
        with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
            call_tool(
                server="terminal",
                name="terminal_configure",
                arguments={"type": "cmd", "workspace": str(tmp_path)},
                ctx=ctx,
            )
            res = _unwrap_mcp(
                call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"type": None, "command": "echo", "args": ["ok"], "shell": True},
                    ctx=ctx,
                )
            )
            assert res["success"] is True
            assert res["shell_type"] == "cmd"

    def test_manage_context_docstring_lists_all_supported_types(self):
        from mcp_win_stdio.core.context import SUPPORTED_CONTEXT_TYPES

        doc = manage_context.__doc__ or ""
        for ctx_type in SUPPORTED_CONTEXT_TYPES:
            assert f"'{ctx_type}'" in doc
