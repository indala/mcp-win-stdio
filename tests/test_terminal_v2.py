"""Tests for Terminal V2 persistent process manager and terminal_run stdin/overrides."""

import sys
from pathlib import Path

from mcp_win_stdio.terminal.server import (
    terminal_read,
    terminal_run,
    terminal_start,
    terminal_status,
    terminal_stop,
    terminal_write,
)


def test_terminal_run_with_stdin(tmp_path: Path):
    res = terminal_run(
        command=sys.executable,
        args=["-c", "import sys; data = sys.stdin.read().strip(); print('ECHO:' + data)"],
        workspace=str(tmp_path),
        stdin="hello mws\n",
    )
    assert res["status"] == "success"
    assert "ECHO:hello mws" in res["steps"][0]["stdout"]

def test_terminal_run_per_step_workspace_and_env(tmp_path: Path):
    sub_a = tmp_path / "a"
    sub_b = tmp_path / "b"
    sub_a.mkdir()
    sub_b.mkdir()
    res = terminal_run(
        workspace=str(tmp_path),
        steps=[
            {
                "command": sys.executable,
                "args": ["-c", "import os; print(os.getcwd(), os.environ.get('MWS_STEP_VAR'))"],
                "workspace": str(sub_a),
                "env": {"MWS_STEP_VAR": "alpha"},
            },
            {
                "command": sys.executable,
                "args": ["-c", "import os; print(os.getcwd(), os.environ.get('MWS_STEP_VAR'))"],
                "workspace": str(sub_b),
                "env": {"MWS_STEP_VAR": "beta"},
            },
        ],
    )
    assert res["status"] == "success"
    assert str(sub_a) in res["steps"][0]["stdout"] and "alpha" in res["steps"][0]["stdout"]
    assert str(sub_b) in res["steps"][1]["stdout"] and "beta" in res["steps"][1]["stdout"]

def test_terminal_persistent_interactive_prompt_cycle(tmp_path: Path):
    script = (
        "print('Enter choice (1-6) [default: 1]:', flush=True)\n"
        "choice = input()\n"
        "print(f'SELECTED:{choice}', flush=True)\n"
    )
    start = terminal_start(
        command=sys.executable,
        args=["-c", script],
        workspace=str(tmp_path),
        wait_timeout=3.0,
        session_id="sess_a",
    )
    assert start["status"] == "running"
    pid = start["process_id"]
    assert pid.startswith("mws_proc_")
    assert "Enter choice" in start["stdout"]
    assert start["possible_prompt"] is True

    # Cross-session access must be rejected.
    denied = terminal_read(process_id=pid, session_id="sess_other", wait_timeout=0.1)
    assert denied.get("isError") is True

    # Write user choice and receive newly produced output immediately.
    wr = terminal_write(process_id=pid, input="2\n", session_id="sess_a", wait_timeout=3.0)
    assert "SELECTED:2" in wr["stdout"]
    assert wr["status"] == "exited"
    assert wr["exit_code"] == 0

    st = terminal_status(process_id=pid, session_id="sess_a")
    assert st["status"] == "exited"
    assert st["exit_code"] == 0

def test_terminal_stop_terminates_running_process(tmp_path: Path):
    start = terminal_start(
        command=sys.executable,
        args=["-c", "import time; print('started', flush=True); time.sleep(60)"],
        workspace=str(tmp_path),
        wait_timeout=2.0,
        session_id="sess_stop",
    )
    assert start["status"] == "running"
    pid = start["process_id"]

    stopped = terminal_stop(process_id=pid, session_id="sess_stop")
    assert stopped["stopped"] is True
    assert stopped["status"] == "terminated"

def test_terminal_pty_backend_reports_honest_error(tmp_path: Path):
    res = terminal_start(
        command=sys.executable,
        args=["-c", "print('hi')"],
        workspace=str(tmp_path),
        backend="pty",  # type: ignore[arg-type]
    )
    assert res.get("isError") is True
    assert "pipe" in res["error"].lower()

def test_terminal_python_repl_prompt_is_detected():
    from mcp_win_stdio.terminal.process_manager import _looks_like_prompt

    assert _looks_like_prompt(">>> ") is True
    assert _looks_like_prompt("... ") is True
    assert _looks_like_prompt("ordinary output") is False

def test_terminal_ctrl_c_reports_pipe_backend_limitation_on_windows(tmp_path: Path):
    if sys.platform != "win32":
        import pytest

        pytest.skip("Windows pipe-backend interrupt behavior is Windows-specific.")

    start = terminal_start(
        command=sys.executable,
        args=["-u", "-c", "import time; print('READY', flush=True); time.sleep(60)"],
        workspace=str(tmp_path),
        wait_timeout=2.0,
        session_id="sess_ctrl_c",
    )
    assert start["status"] == "running", start
    pid = start["process_id"]
    try:
        interrupted = terminal_write(
            process_id=pid,
            ctrl_c=True,
            wait_timeout=0.1,
            session_id="sess_ctrl_c",
        )
        assert interrupted.get("isError") is True
        assert interrupted.get("interrupt_delivered") is False
        assert "ConPTY" in interrupted["error"]
        assert interrupted["status"] == "running"
    finally:
        terminal_stop(process_id=pid, session_id="sess_ctrl_c")
