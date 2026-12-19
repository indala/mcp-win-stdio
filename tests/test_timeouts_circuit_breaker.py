"""
Unit tests for Timeout Tree Kill and Child Server Circuit Breaker.
"""

import sys
import time
from unittest.mock import MagicMock, patch

import pytest

import mcp_win_stdio.server.process_pool as process_pool
from mcp_win_stdio.server.process_pool import (
    CIRCUIT_BREAKER,
    GLOBAL_POOL,
    CircuitBreaker,
    MCPProcess,
)


def _snapshot_file(path):
    return path.read_bytes() if path.exists() else None


def test_circuit_breaker_trip_and_cooldown(tmp_path, monkeypatch):
    """Verify circuit breaker opens after 3 infrastructure failures and respects cooldown without touching global state."""
    default_state_file = process_pool.BREAKER_STATE_FILE
    before_default = _snapshot_file(default_state_file)
    isolated_state_file = tmp_path / "circuit_breaker_trip.json"
    monkeypatch.setattr(process_pool, "BREAKER_STATE_FILE", isolated_state_file)

    cb = CircuitBreaker(failure_threshold=3, cooldown_seconds=0.5, state_file=isolated_state_file)

    # 1. Initial state: closed / available
    assert cb.check_availability("test_srv") is None

    # 2. Record 2 failures (threshold not reached yet)
    cb.record_infrastructure_failure("test_srv", "timeout")
    cb.record_infrastructure_failure("test_srv", "crash")
    assert cb.check_availability("test_srv") is None

    # 3. 3rd failure trips the breaker open
    cb.record_infrastructure_failure("test_srv", "process died")
    blocked = cb.check_availability("test_srv")
    assert blocked is not None
    assert "circuit breaker is OPEN" in blocked

    # 4. Wait out cooldown (0.5s) -> half-open probe permitted
    time.sleep(0.6)
    assert cb.check_availability("test_srv") is None

    # 5. Successful probe call resets the breaker to closed
    cb.record_success("test_srv")
    assert cb.check_availability("test_srv") is None
    assert "test_srv" not in cb.consecutive_failures
    assert isolated_state_file.exists()
    assert _snapshot_file(default_state_file) == before_default


def test_request_timeout_detaches_without_killing_process():
    """Verify a per-request timeout leaves the multiplexed child available."""
    proc = MCPProcess(name="fake_server", command=sys.executable, args=["-c", "import time; time.sleep(10)"])
    try:
        assert proc.is_alive()
        # Request with 0.3s timeout detaches only its waiter; process remains usable.
        with pytest.raises(TimeoutError) as exc_info:
            proc.send_request("tools/call", {}, timeout=0.3)

        assert "request was detached" in str(exc_info.value)
        assert proc.is_alive()
    finally:
        proc.terminate()


def test_explicit_process_termination_kills_grandchild_process(tmp_path):
    """Verify explicit process-tree termination cleanly terminates grandchildren."""
    import os

    pid_file = tmp_path / "grandchild.pid"
    child_code = f"""
import subprocess, sys, time
g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
with open(r'{pid_file}', 'w') as f:
    f.write(str(g.pid))
time.sleep(30)
"""
    proc = MCPProcess(name="tree_test", command=sys.executable, args=["-c", child_code])
    try:
        # Wait for grandchild PID to be written
        for _ in range(50):
            if pid_file.exists() and pid_file.stat().st_size > 0:
                break
            time.sleep(0.1)

        assert pid_file.exists(), "Grandchild PID file was not created"
        grandchild_pid = int(pid_file.read_text().strip())

        def pid_exists(pid: int) -> bool:
            if sys.platform == "win32":
                import ctypes

                kernel32 = ctypes.windll.kernel32
                handle = kernel32.OpenProcess(0x1000, False, pid)
                if not handle:
                    return False
                exit_code = ctypes.c_ulong()
                kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                kernel32.CloseHandle(handle)
                return exit_code.value == 259  # STILL_ACTIVE
            try:
                os.kill(pid, 0)
                return True
            except OSError:
                return False

        assert pid_exists(grandchild_pid), "Grandchild must be alive before explicit process-tree termination"

        # Explicitly terminate the process tree; request timeouts no longer kill peers.
        proc.kill_process_tree()
        time.sleep(0.6)
        assert not proc.is_alive(), "Child process must be dead"
        assert not pid_exists(grandchild_pid), "Grandchild process must be killed by tree kill"
    finally:
        proc.terminate()


def test_circuit_breaker_single_probe_concurrency(tmp_path, monkeypatch):
    """Verify that during half-open state, only exactly 1 concurrent probe is permitted without touching global state."""
    import concurrent.futures

    default_state_file = process_pool.BREAKER_STATE_FILE
    before_default = _snapshot_file(default_state_file)
    isolated_state_file = tmp_path / "circuit_breaker_probe.json"
    monkeypatch.setattr(process_pool, "BREAKER_STATE_FILE", isolated_state_file)

    cb = CircuitBreaker(failure_threshold=2, cooldown_seconds=0.3, state_file=isolated_state_file)
    cb.record_infrastructure_failure("srv1", "crash1")
    cb.record_infrastructure_failure("srv1", "crash2")
    assert cb.check_availability("srv1") is not None

    # Wait out cooldown to enter half-open
    time.sleep(0.4)

    results = []

    def probe_worker():
        return cb.check_availability("srv1")

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        futs = [executor.submit(probe_worker) for _ in range(5)]
        for f in futs:
            results.append(f.result())

    # Exactly one thread got None (permission to probe)
    none_count = sum(1 for r in results if r is None)
    blocked_count = sum(1 for r in results if r is not None and "probing recovery" in r)

    assert none_count == 1, f"Expected exactly 1 probe permit, got {none_count}"
    assert blocked_count == 4, f"Expected 4 blocked threads, got {blocked_count}"
    assert isolated_state_file.exists()
    assert "srv1" in isolated_state_file.read_text(encoding="utf-8")
    assert _snapshot_file(default_state_file) == before_default



def test_mcp_process_multiplexes_same_server_requests_with_out_of_order_responses():
    """Concurrent requests share one child process and are correlated by JSON-RPC ID."""
    import concurrent.futures
    import threading

    child_script = (
        "import json, sys\n"
        "pending = []\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        result = {'protocolVersion': '2024-11-05'}\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "    elif req.get('id') is not None:\n"
        "        pending.append(req)\n"
        "        if len(pending) == 2:\n"
        "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': 999999, 'result': {'unknown': True}}) + '\\n')\n"
        "            sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': pending[0]['id'], 'method': 'server/initiated', 'params': {}}) + '\\n')\n"
        "            for item in reversed(pending):\n"
        "                result = {'label': item['params']['label']}\n"
        "                response = {'jsonrpc': '2.0', 'id': item['id'], 'result': result}\n"
        "                sys.stdout.write(json.dumps(response) + '\\n')\n"
        "                if item is pending[0]:\n"
        "                    sys.stdout.write(json.dumps(response) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "            pending.clear()\n"
    )
    proc = MCPProcess("multiplex_reverse", sys.executable, ["-u", "-c", child_script])
    barrier = threading.Barrier(3)
    try:
        proc.initialize()

        def request(label):
            barrier.wait(timeout=2)
            return proc.send_request("work", {"label": label}, timeout=5)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(request, "first")
            second = executor.submit(request, "second")
            barrier.wait(timeout=2)
            assert first.result(timeout=6) == {"label": "first"}
            assert second.result(timeout=6) == {"label": "second"}
    finally:
        proc.terminate()


def test_mcp_process_request_timeout_does_not_cancel_other_in_flight_requests():
    """A timed-out request is detached; late responses are discarded without harming peers."""
    import concurrent.futures
    import threading

    child_script = (
        "import json, sys, time\n"
        "pending = []\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    method = req.get('method')\n"
        "    if method == 'initialize':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "    elif method == 'work':\n"
        "        pending.append(req)\n"
        "        if len(pending) == 2:\n"
        "            time.sleep(0.6)\n"
        "            for item in reversed(pending):\n"
        "                result = {'label': item['params']['label']}\n"
        "                sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': item['id'], 'result': result}) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "            pending.clear()\n"
        "    elif method == 'ping':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'pong': True}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
    )
    proc = MCPProcess("multiplex_timeout", sys.executable, ["-u", "-c", child_script])
    barrier = threading.Barrier(3)
    try:
        proc.initialize()

        def request(label, timeout):
            barrier.wait(timeout=2)
            return proc.send_request("work", {"label": label}, timeout=timeout)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(request, "first", 0.3)
            second = executor.submit(request, "second", 5.0)
            barrier.wait(timeout=2)
            with pytest.raises(TimeoutError, match="request was detached"):
                first.result(timeout=3)
            assert second.result(timeout=6) == {"label": "second"}

        assert proc.is_alive()
        assert not proc._pending_requests
        assert not proc.has_pending_requests()
        assert proc.send_request("ping", {}, timeout=2) == {"pong": True}
    finally:
        proc.terminate()

def test_mcp_process_stdout_eof_fails_pending_request_without_waiting_for_timeout():
    """Unexpected child stdout closure wakes the pending caller immediately."""
    child_script = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "    elif req.get('id') is not None:\n"
        "        break\n"
    )
    proc = MCPProcess("multiplex_eof", sys.executable, ["-u", "-c", child_script])
    try:
        proc.initialize()
        started = time.monotonic()
        with pytest.raises(RuntimeError, match="closed stdout unexpectedly"):
            proc.send_request("exit", {}, timeout=10.0)
        assert time.monotonic() - started < 2.0
    finally:
        proc.terminate()


def test_mcp_process_stdout_eof_fails_all_pending_requests():
    """Unexpected child exit wakes every concurrent waiter, not just one request."""
    import concurrent.futures
    import threading

    child_script = (
        "import json, sys\n"
        "count = 0\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "    elif req.get('id') is not None:\n"
        "        count += 1\n"
        "        if count == 2:\n"
        "            break\n"
    )
    proc = MCPProcess("multiplex_eof_all", sys.executable, ["-u", "-c", child_script])
    barrier = threading.Barrier(3)
    try:
        proc.initialize()

        def request(label):
            barrier.wait(timeout=2)
            return proc.send_request("exit", {"label": label}, timeout=10)

        started = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(request, label) for label in ("one", "two")]
            barrier.wait(timeout=2)
            for future in futures:
                with pytest.raises(RuntimeError, match="closed stdout unexpectedly"):
                    future.result(timeout=3)
        assert time.monotonic() - started < 3.0
        for _ in range(20):
            if not proc.is_alive():
                break
            time.sleep(0.05)
        assert not proc.is_alive()
    finally:
        proc.terminate()


def test_mcp_process_high_level_tool_calls_remain_serialized_by_default():
    """Transport multiplexing must not silently enable unsafe same-server tool overlap."""
    import concurrent.futures
    import threading

    proc = object.__new__(MCPProcess)
    proc._operation_lock = threading.RLock()
    proc._pending_lock = threading.Lock()
    proc._initialized = True
    proc._detached_request_ids = set()
    proc.tools_called_count = 0
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def fake_send_request(method, params=None, timeout=60.0):
        nonlocal active, max_active
        assert method == "tools/call"
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.08)
        with state_lock:
            active -= 1
        return {"isError": False, "content": []}

    proc.send_request = fake_send_request
    barrier = threading.Barrier(3)

    def call_tool(name):
        barrier.wait(timeout=2)
        return proc.call_tool(name, {})

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(call_tool, "first_tool")
        second = executor.submit(call_tool, "second_tool")
        barrier.wait(timeout=2)
        assert first.result(timeout=3)["isError"] is False
        assert second.result(timeout=3)["isError"] is False

    assert max_active == 1
    assert proc.tools_called_count == 2


def test_process_pool_does_not_reap_child_with_pending_request():
    """Idle reaping must not terminate a child while a multiplexed request is in flight."""
    import concurrent.futures

    from mcp_win_stdio.server.process_pool import ProcessPool

    child_script = (
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        result = {'protocolVersion': '2024-11-05'}\n"
        "    elif req.get('method') == 'slow':\n"
        "        time.sleep(0.5)\n"
        "        result = {'finished': True}\n"
        "    else:\n"
        "        result = {}\n"
        "    if req.get('id') is not None:\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}) + '\\n')\n"
        "        sys.stdout.flush()\n"
    )
    proc = MCPProcess("active_not_idle", sys.executable, ["-u", "-c", child_script])
    pool = ProcessPool()
    pool._processes["active_not_idle"] = proc
    try:
        proc.initialize()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(proc.send_request, "slow", {}, 5.0)
            for _ in range(50):
                if proc.has_pending_requests():
                    break
                time.sleep(0.01)
            assert proc.has_pending_requests()
            proc.last_active_at = time.time() - 100
            assert pool.reap_idle(max_idle_seconds=1) == []
            assert proc.is_alive()
            assert future.result(timeout=3) == {"finished": True}

        proc.last_active_at = time.time() - 100
        assert pool.reap_idle(max_idle_seconds=1) == ["active_not_idle"]
        assert not proc.is_alive()
    finally:
        pool.shutdown_all()


def test_mcp_process_malformed_stdout_fails_pending_request():
    """Malformed JSON-RPC stdout is treated as a broken child transport."""
    child_script = (
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "    elif req.get('id') is not None:\n"
        "        sys.stdout.write('{not-json}\\n')\n"
        "        sys.stdout.flush()\n"
    )
    proc = MCPProcess("multiplex_malformed", sys.executable, ["-u", "-c", child_script])
    try:
        proc.initialize()
        with pytest.raises(RuntimeError, match="malformed JSON on stdout"):
            proc.send_request("bad", {}, timeout=5)
        assert proc._closed.is_set()
    finally:
        proc.terminate()


def test_process_pool_does_not_reap_child_with_detached_timed_out_request():
    """A timed-out request remains tracked until its late response arrives."""
    from mcp_win_stdio.server.process_pool import ProcessPool

    child_script = (
        "import json, sys, time\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        result = {'protocolVersion': '2024-11-05'}\n"
        "    elif req.get('method') == 'slow':\n"
        "        time.sleep(0.6)\n"
        "        result = {'finished': True}\n"
        "    else:\n"
        "        result = {}\n"
        "    if req.get('id') is not None:\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}) + '\\n')\n"
        "        sys.stdout.flush()\n"
    )
    proc = MCPProcess("detached_not_idle", sys.executable, ["-u", "-c", child_script])
    pool = ProcessPool()
    pool._processes["detached_not_idle"] = proc
    try:
        proc.initialize()
        with pytest.raises(TimeoutError, match="request was detached"):
            proc.send_request("slow", {}, timeout=0.1)
        assert proc.has_pending_requests()
        proc.last_active_at = time.time() - 100
        assert pool.reap_idle(max_idle_seconds=1) == []
        assert proc.is_alive()

        for _ in range(50):
            if not proc.has_pending_requests():
                break
            time.sleep(0.02)
        assert not proc.has_pending_requests()
        proc.last_active_at = time.time() - 100
        assert pool.reap_idle(max_idle_seconds=1) == ["detached_not_idle"]
    finally:
        pool.shutdown_all()


def test_high_level_call_waits_for_timed_out_operation_late_response():
    """A timed-out side effect must not be overlapped by the next high-level tool call."""
    child_script = (
        "import json, sys, time\n"
        "tool_calls = 0\n"
        "for line in sys.stdin:\n"
        "    req = json.loads(line)\n"
        "    if req.get('method') == 'initialize':\n"
        "        result = {'protocolVersion': '2024-11-05'}\n"
        "    elif req.get('method') == 'tools/call':\n"
        "        tool_calls += 1\n"
        "        if tool_calls == 1:\n"
        "            time.sleep(0.6)\n"
        "        result = {'isError': False, 'content': [{'type': 'text', 'text': 'ok'}]}\n"
        "    else:\n"
        "        result = {}\n"
        "    if req.get('id') is not None:\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': result}) + '\\n')\n"
        "        sys.stdout.flush()\n"
    )
    proc = MCPProcess("no_overlap_after_timeout", sys.executable, ["-u", "-c", child_script])
    try:
        with pytest.raises(TimeoutError, match="request was detached"):
            proc.call_tool("first", {}, timeout=0.1)
        with pytest.raises(RuntimeError, match="Do not retry or overlap"):
            proc.call_tool("second", {})

        for _ in range(50):
            if not proc.has_pending_requests():
                break
            time.sleep(0.02)
        assert not proc.has_pending_requests()
        result = proc.call_tool("second", {})
        assert result["isError"] is False
    finally:
        proc.terminate()



def test_mcp_process_allows_reviewed_calls_to_use_multiplexed_transport():
    """Gateway policy locks, not the transport-wide lock, govern reviewed overlap."""
    import concurrent.futures
    import threading

    proc = object.__new__(MCPProcess)
    proc._operation_lock = threading.RLock()
    proc._pending_lock = threading.Lock()
    proc._initialized = True
    proc._detached_request_ids = set()
    proc.tools_called_count = 0
    state_lock = threading.Lock()
    active = 0
    max_active = 0

    def fake_send_request(method, params=None, timeout=60.0):
        nonlocal active, max_active
        assert method == "tools/call"
        with state_lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.08)
        with state_lock:
            active -= 1
        return {"isError": False, "content": []}

    proc.send_request = fake_send_request
    barrier = threading.Barrier(3)

    def call_tool(name):
        barrier.wait(timeout=2)
        return proc.call_tool(name, {}, serialize=False)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        first = executor.submit(call_tool, "first_tool")
        second = executor.submit(call_tool, "second_tool")
        barrier.wait(timeout=2)
        assert first.result(timeout=3)["isError"] is False
        assert second.result(timeout=3)["isError"] is False

    assert max_active == 2
    assert proc.tools_called_count == 2


@pytest.fixture
def artifact_request_context():
    from mcp_win_stdio.core.permissions import (
        CURRENT_AUTHENTICATED,
        CURRENT_PRINCIPAL_ID,
        CURRENT_SESSION_ID,
    )

    principal_token = CURRENT_PRINCIPAL_ID.set("format-artifact-principal")
    session_token = CURRENT_SESSION_ID.set("format-artifact-session")
    authenticated_token = CURRENT_AUTHENTICATED.set(True)
    yield
    CURRENT_AUTHENTICATED.reset(authenticated_token)
    CURRENT_SESSION_ID.reset(session_token)
    CURRENT_PRINCIPAL_ID.reset(principal_token)


def test_format_result_distinguishes_malformed_empty_and_structured_content(artifact_request_context):
    """Result formatting must separate malformed responses, empty output, and structuredContent."""
    from mcp_win_stdio.server.process_pool import MCPProcess

    proc = MCPProcess("git", "python", [])

    none_res = proc._format_result(None)
    assert none_res["isError"] is True
    assert none_res["result_status"] == "malformed_response"

    str_res = proc._format_result("not-a-dict")
    assert str_res["isError"] is True
    assert str_res["result_status"] == "malformed_response"

    empty_dict = proc._format_result({})
    assert empty_dict["isError"] is False
    assert empty_dict["result_status"] == "empty_output"
    assert empty_dict["content"] == []

    empty_content = proc._format_result({"isError": False, "content": []})
    assert empty_content["isError"] is False
    assert empty_content["result_status"] == "empty_output"

    structured = proc._format_result({
        "isError": False,
        "content": [],
        "structuredContent": {"branch": "main", "dirty": False},
    })
    assert structured["isError"] is False
    assert structured["result_status"] == "ok"
    assert structured["content"] == [{"type": "json", "data": {"branch": "main", "dirty": False}}]

    large_structured = proc._format_result({
        "isError": False,
        "content": [],
        "structuredContent": {"items": ["x" * 200 for _ in range(700)]},
    })
    assert large_structured["isError"] is False
    assert large_structured["result_status"] == "ok"
    assert large_structured["content"][0]["data"]["_artifact"]["status"] == "spilled_to_artifact"
