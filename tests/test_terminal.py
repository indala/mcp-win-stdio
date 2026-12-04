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
from mcp_win_stdio.core.context import GLOBAL_CONTEXT, SessionContext
from mcp_win_stdio.core.discovery import BUILTIN_SERVERS, get_server_info
from mcp_win_stdio.core.permissions import (
    CURRENT_ALLOW_SENSITIVE_READS,
    CURRENT_AUTH_MODE,
    CURRENT_SCOPE_FILTER,
    ToolScopeFilter,
    check_tool_permission,
)
from mcp_win_stdio.server.discovery import discover_available_servers
from mcp_win_stdio.server.server import (
    _resolve_session_id,
    call_server,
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
        res = terminal_configure(type="nonexistent_shell_xyz", workspace=str(tmp_path))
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

        res_ff = terminal_run(steps=steps, workspace=str(tmp_path), continue_on_error=False)
        assert res_ff["status"] == "error"
        assert res_ff["executed_steps"] == 2
        assert res_ff["failed_steps"] == 1
        assert res_ff["skipped_steps"] == 1
        assert res_ff["steps"][0]["success"] is True
        assert res_ff["steps"][1]["success"] is False
        assert res_ff["steps"][2]["skipped"] is True
        assert "step 1 failed" in res_ff["steps"][2]["skip_reason"]

        res_coe = terminal_run(steps=steps, workspace=str(tmp_path), continue_on_error=True)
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
                patch("mcp_win_stdio.server.server.GLOBAL_POOL.get_or_spawn") as get_or_spawn,
            ):
                result = call_tool(
                    server="terminal",
                    name="terminal_run",
                    arguments={"command": sys.executable, "args": ["-c", "print('should not run')"]},
                    ctx=_make_tunnel_ctx("unauth-terminal-test"),
                )
            assert result["isError"] is True
            assert "require authentication" in result["error"]
            get_or_spawn.assert_not_called()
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

        listed = list_servers(server="terminal")
        assert listed["servers"]["terminal"]["installed"] is True

        found = search_tools(query="terminal_run", server="terminal")
        assert any(t["tool"] == "terminal_run" for t in found)

        activated = call_server(server="terminal")
        assert activated["success"] is True
        tool_names = [t["name"] if isinstance(t, dict) else t for t in activated["tools"]]
        assert "terminal_configure" in tool_names
        assert "terminal_run" in tool_names

class TestPass1TerminalContextAndManageContext:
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
