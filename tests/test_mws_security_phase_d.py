import sys
import threading

import pytest

from mcp_win_stdio.server import process_pool as process_pool_module
from mcp_win_stdio.server.process_pool import MCPProcess, ProcessLifecycleState, ProcessPool

_CHILD_SCRIPT = (
    "import json, sys\n"
    "for line in sys.stdin:\n"
    "    request = json.loads(line)\n"
    "    if request.get('id') is not None:\n"
    "        result = {'protocolVersion': '2024-11-05'} if request.get('method') == 'initialize' else {}\n"
    "        print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)\n"
)


def _ready_process(name):
    proc = MCPProcess(name, sys.executable, ["-u", "-c", _CHILD_SCRIPT])
    proc.initialize()
    assert proc.lifecycle_state is ProcessLifecycleState.READY
    return proc


def _server_specs(*names):
    return {
        name: {"command": sys.executable, "args": ["-u", "-c", _CHILD_SCRIPT]}
        for name in names
    }


def test_reaper_cannot_terminate_a_leased_process():
    pool = ProcessPool()
    proc = _ready_process("leased")
    pool._processes["leased"] = proc
    proc.last_active_at -= 100
    try:
        with pool.lease("leased") as leased:
            assert leased is proc
            assert proc.active_leases == 1
            assert pool.reap_idle(max_idle_seconds=1) == []
            assert proc.lifecycle_state is ProcessLifecycleState.READY
            assert proc.is_alive()

        assert proc.active_leases == 0
        proc.last_active_at -= 100
        assert pool.reap_idle(max_idle_seconds=1) == ["leased"]
        assert proc.lifecycle_state is ProcessLifecycleState.CLOSED  # type: ignore[unnecessary-comparison]
    finally:
        pool.shutdown_all()


def test_reaper_race_with_process_acquisition_is_serialized(monkeypatch):
    pool = ProcessPool()
    old_proc = _ready_process("race")
    pool._processes["race"] = old_proc
    old_proc.last_active_at -= 100
    monkeypatch.setattr(process_pool_module, "discover_available_servers", lambda: _server_specs("race"))

    retirement_entered = threading.Event()
    allow_retirement = threading.Event()
    acquisition_entered = threading.Event()
    release_acquisition = threading.Event()
    original_retire = old_proc.try_retire_if_idle

    def gated_retirement(now, max_idle_seconds):
        retirement_entered.set()
        if not allow_retirement.wait(timeout=5):
            raise TimeoutError("test did not release retirement barrier")
        return original_retire(now, max_idle_seconds)

    old_proc.try_retire_if_idle = gated_retirement
    reaper_errors = []
    acquired_processes = []

    def reap():
        try:
            pool.reap_idle(max_idle_seconds=1)
        except Exception as exc:
            reaper_errors.append(exc)

    def acquire():
        with pool.lease("race") as proc:
            acquired_processes.append(proc)
            acquisition_entered.set()
            if not release_acquisition.wait(timeout=5):
                raise TimeoutError("test did not release acquisition barrier")

    reaper_thread = threading.Thread(target=reap)
    acquire_thread = threading.Thread(target=acquire)
    try:
        reaper_thread.start()
        assert retirement_entered.wait(timeout=5)
        acquire_thread.start()
        allow_retirement.set()
        assert acquisition_entered.wait(timeout=10)
        assert not reaper_errors
        assert old_proc.lifecycle_state is ProcessLifecycleState.CLOSED
        assert acquired_processes[0] is not old_proc
        assert acquired_processes[0].lifecycle_state is ProcessLifecycleState.READY
    finally:
        allow_retirement.set()
        release_acquisition.set()
        reaper_thread.join(timeout=10)
        if acquire_thread.ident is not None:
            acquire_thread.join(timeout=10)
        pool.shutdown_all()
    assert not reaper_thread.is_alive()
    assert not acquire_thread.is_alive()


def test_startup_of_one_server_does_not_block_another(monkeypatch):
    pool = ProcessPool()
    monkeypatch.setattr(
        process_pool_module,
        "discover_available_servers",
        lambda: _server_specs("slow", "fast"),
    )
    original_process_class = MCPProcess
    slow_entered = threading.Event()
    release_slow = threading.Event()
    fast_entered = threading.Event()

    def gated_process(**kwargs):
        if kwargs["name"] == "slow":
            slow_entered.set()
            if not release_slow.wait(timeout=5):
                raise TimeoutError("test did not release slow startup")
        elif kwargs["name"] == "fast":
            fast_entered.set()
        return original_process_class(**kwargs)

    monkeypatch.setattr(process_pool_module, "MCPProcess", gated_process)

    def acquire_and_release(name):
        with pool.lease(name):
            return name

    errors = []

    def capture_error(thread_target):
        try:
            thread_target()
        except Exception as exc:
            errors.append(exc)

    slow_thread = threading.Thread(
        target=capture_error,
        args=(lambda: acquire_and_release("slow"),),
    )
    fast_thread = threading.Thread(
        target=capture_error,
        args=(lambda: acquire_and_release("fast"),),
    )
    try:
        slow_thread.start()
        assert slow_entered.wait(timeout=5)
        fast_thread.start()
        fast_started_before_release = fast_entered.wait(timeout=5)
        release_slow.set()
        slow_thread.join(timeout=10)
        fast_thread.join(timeout=10)
        assert fast_started_before_release
        assert not errors
        assert not slow_thread.is_alive()
        assert not fast_thread.is_alive()
    finally:
        release_slow.set()
        pool.shutdown_all()


def test_shutdown_rejects_new_leases_until_active_processes_are_closed():
    pool = ProcessPool()
    proc = _ready_process("shutdown")
    pool._processes["shutdown"] = proc
    terminate_entered = threading.Event()
    release_termination = threading.Event()
    original_terminate = proc.terminate

    def gated_terminate():
        terminate_entered.set()
        if not release_termination.wait(timeout=5):
            raise TimeoutError("test did not release shutdown barrier")
        original_terminate()

    proc.terminate = gated_terminate
    shutdown_errors = []
    shutdown_thread = threading.Thread(
        target=lambda: _capture_shutdown(pool, shutdown_errors),
    )
    try:
        shutdown_thread.start()
        assert terminate_entered.wait(timeout=5)
        with pytest.raises(RuntimeError, match="shutting down"):
            with pool.lease("shutdown"):
                pytest.fail("shutdown allowed a new process lease")
    finally:
        release_termination.set()
        shutdown_thread.join(timeout=10)
    assert not shutdown_thread.is_alive()
    assert not shutdown_errors
    assert proc.lifecycle_state is ProcessLifecycleState.CLOSED  # type: ignore[unnecessary-comparison]


def test_shutdown_surfaces_child_termination_failures():
    pool = ProcessPool()
    proc = _ready_process("shutdown-failure")
    pool._processes["shutdown-failure"] = proc
    original_terminate = proc.terminate

    def fail_termination():
        raise OSError("termination failed")

    proc.terminate = fail_termination
    try:
        with pytest.raises(RuntimeError, match="shutdown-failure"):
            pool.shutdown_all()
    finally:
        proc.terminate = original_terminate
        proc.terminate()


def _capture_shutdown(pool, errors):
    try:
        pool.shutdown_all()
    except Exception as exc:
        errors.append(exc)
