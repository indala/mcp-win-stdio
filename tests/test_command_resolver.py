"""Regression tests for shared Windows MCP command resolution."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from mcp_win_stdio.core.command_resolver import (
    format_command_not_found_error,
    is_windows_script_wrapper,
    resolve_command,
    resolve_executable,
)
from mcp_win_stdio.core.hub.models import ServerConfig
from mcp_win_stdio.core.hub.supervisor import ProcessSupervisor
from mcp_win_stdio.server.process_pool import MCPProcess


def test_resolve_empty_command_raises_value_error():
    with pytest.raises(ValueError, match="non-empty"):
        resolve_executable("   ")


def test_missing_command_strict_and_actionable_error():
    missing = "mws-definitely-nonexistent-cmd-987654"
    assert resolve_executable(missing) is None
    with pytest.raises(FileNotFoundError) as exc_info:
        resolve_command(missing, ["--flag"], strict=True)
    msg = str(exc_info.value)
    assert missing in msg
    assert "PATH" in msg

    with pytest.raises(FileNotFoundError) as pool_exc:
        MCPProcess("missing_test", missing, ["--flag"])
    assert missing in str(pool_exc.value)
    assert "PATH" in str(pool_exc.value)


def test_resolve_command_non_strict_preserves_command_for_mocks():
    missing = "mws-mock-only-command-12345"
    assert resolve_command(missing, ["-a", "b"], strict=False) == [missing, "-a", "b"]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only executable wrapper resolution")
def test_windows_resolves_npx_npm_node_and_uvx():
    if shutil.which("npx"):
        resolved_npx = resolve_executable("npx")
        assert resolved_npx is not None
        assert is_windows_script_wrapper(resolved_npx)
        proc = subprocess.run(
            resolve_command("npx", ["--version"]),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip()

    if shutil.which("npm"):
        resolved_npm = resolve_executable("npm")
        assert resolved_npm is not None
        assert is_windows_script_wrapper(resolved_npm)
        proc = subprocess.run(
            resolve_command("npm", ["--version"]),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip()

    if shutil.which("node"):
        resolved_node = resolve_executable("node")
        assert resolved_node is not None
        assert resolved_node.lower().endswith(".exe")
        assert not is_windows_script_wrapper(resolved_node)
        proc = subprocess.run(
            resolve_command("node", ["--version"]),
            capture_output=True,
            text=True,
            timeout=15,
            shell=False,
        )
        assert proc.returncode == 0
        assert proc.stdout.strip().startswith("v")

    if shutil.which("uvx"):
        resolved_uvx = resolve_executable("uvx")
        assert resolved_uvx is not None
        assert os.path.isfile(resolved_uvx)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only .cmd wrapper + spaces + Job Object test")
def test_windows_cmd_wrapper_with_spaces_prefers_cmd_over_shim_and_speaks_jsonrpc(tmp_path: Path):
    bin_dir = tmp_path / "dir with spaces"
    bin_dir.mkdir()

    # Create a tiny extensionless POSIX shim alongside a .cmd wrapper (mirrors nodejs/npx layout)
    (bin_dir / "fake-mcp").write_text("#!/bin/sh\necho shim\n", encoding="utf-8")

    # Python echo MCP server script that validates an argument with spaces and answers JSON-RPC initialize
    server_py = bin_dir / "echo_mcp.py"
    server_py.write_text(
        "import json, sys\n"
        "expected_arg = sys.argv[1]\n"
        "for line in sys.stdin:\n"
        "    line = line.strip()\n"
        "    if not line:\n"
        "        continue\n"
        "    req = json.loads(line)\n"
        "    resp = {'jsonrpc': '2.0', 'id': req['id'], 'result': {'echo_arg': expected_arg, 'method': req.get('method')}}\n"
        "    sys.stdout.write(json.dumps(resp) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )

    cmd_wrapper = bin_dir / "fake-mcp.cmd"
    cmd_wrapper.write_text(
        f'@echo off\r\n"{sys.executable}" -u "{server_py}" %*\r\n',
        encoding="utf-8",
    )

    env_override = {"PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", "")}
    resolved = resolve_executable("fake-mcp", env=env_override)
    assert resolved is not None
    assert resolved.lower().endswith(".cmd")

    # Verify extensionless path-with-dir also prefers .cmd over the POSIX shim
    resolved_by_path = resolve_executable(str(bin_dir / "fake-mcp"))
    assert resolved_by_path is not None
    assert resolved_by_path.lower().endswith(".cmd")

    # Launch through real MCPProcess (suspended start + Job Object + stdio JSON-RPC pipes)
    old_path = os.environ.get("PATH")
    try:
        os.environ["PATH"] = env_override["PATH"]
        mcp_proc = MCPProcess("fake_cmd_server", "fake-mcp", ["arg with spaces"])
        try:
            assert mcp_proc.resolved_command.lower().endswith(".cmd")
            assert mcp_proc.is_alive()
            resp = mcp_proc.send_request("initialize", {"protocolVersion": "2025-11-25"}, timeout=10.0)
            payload = resp.get("result", resp)
            assert payload["echo_arg"] == "arg with spaces"
            assert payload["method"] == "initialize"
        finally:
            mcp_proc.kill_process_tree()
        assert not mcp_proc.is_alive()
    finally:
        if old_path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = old_path


def test_hub_supervisor_uses_resolve_command_and_formats_missing_error(tmp_path: Path):
    registry = MagicMock()
    registry.get_server.return_value = ServerConfig(
        name="cmd_srv",
        command="npx",
        args=["-y", "@scope/example-mcp"],
        enabled=True,
    )
    supervisor = ProcessSupervisor(registry=registry, auto_start_monitor=False)

    fake_resolved = [r"C:\Program Files\nodejs\npx.CMD", "-y", "@scope/example-mcp"]
    with (
        patch("mcp_win_stdio.core.hub.supervisor.resolve_command", return_value=fake_resolved) as mock_resolve,
        patch("mcp_win_stdio.core.hub.supervisor.subprocess.Popen", side_effect=FileNotFoundError("no such file")) as mock_popen,
    ):
        with pytest.raises(FileNotFoundError) as exc_info:
            supervisor.start("cmd_srv")

    mock_resolve.assert_called_once()
    assert mock_popen.call_args.args[0] == fake_resolved
    assert "npx" in str(exc_info.value)
    assert "PATH" in str(exc_info.value)
