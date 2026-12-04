"""
Dynamic Process Pool and JSON-RPC Client for mws server.
Manages lazy-spawning, health-monitoring, and idle-reaping of child MCP server processes.
"""

import atexit
import collections
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp_win_stdio import __version__
from mcp_win_stdio.core.config import BREAKER_STATE_FILE
from mcp_win_stdio.core.hub.secrets import redact_sensitive_data

from .config import DEFAULT_IDLE_TIMEOUT_SECONDS, MAX_RESPONSE_CHARS, canonicalize_server_name
from .discovery import discover_available_servers


class MCPProcess:
    """Manages a single running MCP child server process over stdio."""

    _CAPABILITY_METHODS = {
        "resources/list",
        "resources/read",
        "resources/templates/list",
        "prompts/list",
        "prompts/get",
    }

    def __init__(
        self,
        name: str,
        command: str,
        args: List[str],
        env_overrides: Optional[Dict[str, str]] = None,
        cwd: Optional[str] = None,
    ):
        self.name = name
        self.command = command
        self.args = args
        self.cwd = cwd
        self.started_at = time.time()
        self.last_active_at = time.time()
        self.tools_called_count = 0
        self._request_id = 0
        self._lock = threading.Lock()

        # Start child process with unbuffered line-based stdio
        env = os.environ.copy()
        if env_overrides:
            for k, v in env_overrides.items():
                env[str(k)] = str(v)
        existing_pp = env.get("PYTHONPATH", "")
        extra_paths = [
            p
            for p in sys.path
            if ("packages" in p or "src" in p) and "site-packages" not in p and "dist-packages" not in p
        ]
        if extra_paths:
            combined = os.pathsep.join(extra_paths)
            env["PYTHONPATH"] = f"{combined}{os.pathsep}{existing_pp}" if existing_pp else combined

        creationflags = 0
        start_suspended = False
        if sys.platform == "win32":
            from mcp_win_stdio.core.hub.win32_job import CREATE_SUSPENDED

            creationflags = (
                subprocess.CREATE_NEW_PROCESS_GROUP
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
                | CREATE_SUSPENDED
            )
            start_suspended = True

        popen_kwargs: Dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "env": env,
            "cwd": self.cwd or None,
            "text": True,
            "bufsize": 1,
            "encoding": "utf-8",
            "creationflags": creationflags,
        }
        if sys.platform != "win32":
            popen_kwargs["start_new_session"] = True

        self.proc = subprocess.Popen(
            [self.command, *self.args],
            **popen_kwargs,
        )
        self.pid = self.proc.pid
        self._initialized = False
        self._job = None
        if sys.platform == "win32":
            try:
                from mcp_win_stdio.core.hub.win32_job import Win32JobObject

                job = Win32JobObject()
                if job.handle and job.assign_process(self.proc):
                    self._job = job
                else:
                    job.close()
            except Exception:
                self._job = None
            # Resume the suspended process regardless of job assignment success
            if start_suspended and hasattr(self.proc, "_handle"):
                resume_error: Optional[str] = None
                try:
                    import ctypes
                    from ctypes import wintypes

                    ntdll = ctypes.windll.ntdll
                    ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
                    ntdll.NtResumeProcess.restype = ctypes.c_long
                    h_proc = getattr(self.proc, "_handle", None)
                    if h_proc is None:
                        resume_error = (
                            f"Missing process handle for MCP server '{self.name}' (PID {self.pid}); "
                            "cannot resume suspended process."
                        )
                    else:
                        status = ntdll.NtResumeProcess(int(h_proc))
                        if status != 0:
                            resume_error = (
                                f"NtResumeProcess failed for MCP server '{self.name}' (PID {self.pid}) "
                                f"with NTSTATUS {status:#x}."
                            )
                except Exception as exc:
                    resume_error = (
                        f"Failed to resume suspended MCP server '{self.name}' (PID {self.pid}): {exc}"
                    )

                if resume_error is not None:
                    self.kill_process_tree()
                    raise RuntimeError(resume_error)

        # Continuously drain stderr into bounded ring buffer to prevent pipe deadlock
        self._stderr_buffer: collections.deque[str] = collections.deque(maxlen=100)
        self._stderr_lock = threading.Lock()
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr,
            name=f"mws-stderr-{self.name}-{self.pid}",
            daemon=True,
        )
        self._stderr_thread.start()

    def _drain_stderr(self) -> None:
        """Continuously drain child stderr pipe into a bounded, redacted ring buffer to prevent OS pipe deadlock."""
        max_entry_chars = 4096
        try:
            if self.proc.stderr:
                while True:
                    try:
                        line = self.proc.stderr.readline(65536)
                    except (ValueError, OSError):
                        break
                    if not line:
                        break
                    try:
                        redacted = redact_sensitive_data(line)
                    except Exception:
                        redacted = "[stderr redaction failed]\n"
                    if len(redacted) > max_entry_chars:
                        redacted = redacted[-max_entry_chars:]
                    with self._stderr_lock:
                        self._stderr_buffer.append(redacted)
        except Exception:
            pass

    def get_recent_stderr(self, max_chars: int = 500) -> str:
        """Return the most recent redacted stderr output from the ring buffer, truncated to max_chars."""
        with self._stderr_lock:
            combined = "".join(self._stderr_buffer).strip()
        redacted = redact_sensitive_data(combined)
        if len(redacted) > max_chars:
            return redacted[-max_chars:]
        return redacted

    def is_alive(self) -> bool:
        """Check if process is still running."""
        return self.proc.poll() is None

    def kill_process_tree(self) -> None:
        """
        Force-terminate the child process and its process tree (including surviving descendants
        when the direct child has already exited), reap the process handle, and close pipes/threads.
        Guarded against killing self, 0, or invalid PIDs.
        """
        valid_pid = bool(self.pid and self.pid > 0 and self.pid != os.getpid())
        if sys.platform == "win32":
            job = getattr(self, "_job", None)
            if job is not None:
                try:
                    job.terminate()
                except Exception:
                    pass
                try:
                    job.close()
                except Exception:
                    pass
                self._job = None
            if valid_pid and self.is_alive():
                interrupted: Optional[KeyboardInterrupt] = None
                try:
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(self.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        stdin=subprocess.DEVNULL,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
                        timeout=5.0,
                    )
                except KeyboardInterrupt as ki:
                    interrupted = ki
                except Exception:
                    pass
                if self.is_alive():
                    try:
                        self.proc.kill()
                    except Exception:
                        pass
                if interrupted is not None:
                    self._close_pipes_and_threads()
                    raise interrupted
        elif valid_pid:
            # With start_new_session=True, child PID is also the process group ID.
            # Kill the entire process group even if the direct child already exited.
            try:
                try:
                    pgid = os.getpgid(self.pid)
                except ProcessLookupError:
                    pgid = self.pid
                if pgid != os.getpgrp():
                    os.killpg(pgid, signal.SIGKILL)
                elif self.is_alive():
                    self.proc.kill()
            except Exception:
                if self.is_alive():
                    try:
                        self.proc.kill()
                    except Exception:
                        pass

        # Reap process handle without waiting indefinitely
        try:
            self.proc.wait(timeout=2.0)
        except KeyboardInterrupt:
            self._close_pipes_and_threads()
            raise
        except Exception:
            pass

        self._close_pipes_and_threads()

    def _close_pipes_and_threads(self) -> None:
        """Close open stdio pipes and join stderr reader thread without raising."""
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if pipe and not getattr(pipe, "closed", True):
                try:
                    pipe.close()
                except Exception:
                    pass

        if (
            getattr(self, "_stderr_thread", None) is not None
            and self._stderr_thread.is_alive()
            and threading.current_thread() is not self._stderr_thread
        ):
            try:
                self._stderr_thread.join(timeout=1.0)
            except KeyboardInterrupt:
                pass

    def _bytes_available(self) -> int:
        """Non-blocking inspection of pending bytes on child stdout pipe (Windows-safe)."""
        if sys.platform == "win32":
            try:
                import ctypes
                import msvcrt
                from ctypes import wintypes

                handle = msvcrt.get_osfhandle(self.proc.stdout.fileno())
                avail = wintypes.DWORD()
                success = ctypes.windll.kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(avail), None)
                return avail.value if success else 0
            except Exception:
                return 0
        return 1

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 60.0) -> Any:
        """Send a JSON-RPC request and wait for matching response."""
        should_kill = False
        kill_reason = None

        with self._lock:
            if not self.is_alive():
                raise RuntimeError(f"MCP server '{self.name}' (PID {self.pid}) is no longer running.")

            req_id = self._next_id()
            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            raw = json.dumps(payload) + "\n"
            try:
                self.proc.stdin.write(raw)
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                should_kill = True
                kill_reason = f"Failed writing to MCP server '{self.name}': {exc}"

            if not should_kill:
                # Read responses until we find the response matching req_id
                start_time = time.time()
                while time.time() - start_time < timeout:
                    if self._bytes_available() == 0:
                        if not self.is_alive():
                            stderr_out = self.get_recent_stderr(500)
                            raise RuntimeError(
                                f"MCP server '{self.name}' terminated unexpectedly. Stderr: {stderr_out}"
                            )
                        time.sleep(0.01)
                        continue

                    line = self.proc.stdout.readline()
                    if not line:
                        if not self.is_alive():
                            stderr_out = self.get_recent_stderr(500)
                            raise RuntimeError(
                                f"MCP server '{self.name}' terminated unexpectedly. Stderr: {stderr_out}"
                            )
                        time.sleep(0.01)
                        continue

                    line_str = line.strip()
                    if not line_str.startswith("{"):
                        continue

                    try:
                        msg = json.loads(line_str)
                    except json.JSONDecodeError:
                        continue

                    if msg.get("id") == req_id:
                        self.last_active_at = time.time()
                        if "error" in msg:
                            err = msg["error"]
                            raise RuntimeError(f"MCP Error from '{self.name}': {err.get('message', err)}")
                        return msg.get("result")

                # Reached timeout without matching response
                should_kill = True
                stderr_diag = self.get_recent_stderr(500)
                stderr_suffix = f" Stderr: {stderr_diag}" if stderr_diag else ""
                kill_reason = (
                    f"Timed out waiting for response from '{self.name}' on method '{method}' after {timeout}s.{stderr_suffix} "
                    "Child process tree terminated to prevent pipe desynchronization."
                )

        # On error or timeout: kill process tree OUTSIDE the lock!
        if should_kill:
            self.kill_process_tree()
            if "Timed out" in (kill_reason or ""):
                raise TimeoutError(kill_reason)
            raise RuntimeError(kill_reason)

    def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        """Send a JSON-RPC notification (no response expected)."""
        with self._lock:
            if not self.is_alive():
                return
            payload = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
            }
            try:
                self.proc.stdin.write(json.dumps(payload) + "\n")
                self.proc.stdin.flush()
            except Exception:
                pass

    def initialize(self) -> None:
        """Perform MCP protocol handshake."""
        if self._initialized:
            return
        init_params = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "mws", "version": __version__},
        }
        self.send_request("initialize", init_params, timeout=30.0)
        self.send_notification("notifications/initialized")
        self._initialized = True

    def list_tools(self) -> List[Dict[str, Any]]:
        """Query live tools list dynamically from child server."""
        self.initialize()
        result = self.send_request("tools/list", {})
        return result.get("tools", []) if isinstance(result, dict) else []

    def request_capability(
        self,
        method: str,
        params: Optional[Dict[str, Any]] = None,
        timeout: float = 60.0,
    ) -> Any:
        """Proxy a supported non-tool MCP capability request to the child server."""
        if method not in self._CAPABILITY_METHODS:
            raise ValueError(f"Unsupported MCP capability method '{method}'.")
        self.initialize()
        return self.send_request(method, params or {}, timeout=timeout)

    def call_tool(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
    ) -> Any:
        """Execute a tool dynamically on the child server."""
        self.initialize()
        call_params = {
            "name": tool_name,
            "arguments": arguments or {},
        }
        self.tools_called_count += 1
        effective_timeout = timeout if timeout is not None else 120.0
        result = self.send_request("tools/call", call_params, timeout=effective_timeout)
        return self._format_result(result)

    def _format_result(self, raw_result: Any) -> Any:
        """Format MCP tool call result safely, preserving full payloads for artifact spilling."""
        if not raw_result:
            return {"status": "ok", "content": []}

        is_error = raw_result.get("isError", False) if isinstance(raw_result, dict) else False
        content_list = raw_result.get("content", []) if isinstance(raw_result, dict) else []
        formatted_content = []

        for item in content_list:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                if len(text) > MAX_RESPONSE_CHARS:
                    if is_error:
                        # Error results are never spilled to artifacts, so cap oversized errors here.
                        truncated = (
                            text[:MAX_RESPONSE_CHARS]
                            + f"\n... [Truncated: {len(text) - MAX_RESPONSE_CHARS} characters omitted for context protection]"
                        )
                        formatted_content.append({"type": "text", "text": truncated})
                    else:
                        # Spill oversized successful payloads directly without double json.loads/dumps.
                        from mcp_win_stdio.core.artifacts import spill_raw_text_to_artifact

                        formatted_content.append({"type": "json", "data": spill_raw_text_to_artifact(text)})
                else:
                    try:
                        parsed = json.loads(text)
                        formatted_content.append({"type": "json", "data": parsed})
                    except Exception:
                        formatted_content.append(item)
            else:
                formatted_content.append(item)

        return {
            "isError": is_error,
            "content": formatted_content if formatted_content else content_list,
        }

    def terminate(self) -> None:
        """Gracefully shut down the child server process, its process tree, pipes, and threads."""
        with self._lock:
            self.kill_process_tree()


class CircuitBreaker:
    """
    Child server circuit breaker.
    Trips open after consecutive infrastructure failures (crashes, timeouts, broken pipes).
    Does NOT count normal tool errors (e.g. invalid SQL syntax or bad args).
    Cooldown: 30 seconds before allowing a single probe attempt.
    """

    def __init__(
        self,
        failure_threshold: int = 3,
        cooldown_seconds: float = 30.0,
        state_file: Optional[Path] = None,
    ):
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._state_file: Optional[Path] = Path(state_file) if state_file is not None else None
        self.consecutive_failures: Dict[str, int] = {}
        self.opened_at: Dict[str, float] = {}
        self.probing: Dict[str, bool] = {}
        self._lock = threading.RLock()
        self._load_persisted_state()

    def _get_state_file(self) -> Path:
        return self._state_file if self._state_file is not None else BREAKER_STATE_FILE

    def _load_persisted_state(self) -> None:
        """Load breaker state persisted by server process."""
        state_file = self._get_state_file()
        if state_file.exists():
            try:
                data = json.loads(state_file.read_text(encoding="utf-8"))
                self.consecutive_failures = data.get("failures", {})
                self.opened_at = data.get("opened_at", {})
            except Exception:
                pass

    def _persist_state(self) -> None:
        """Persist breaker state atomically for CLI (e.g. mws doctor) inspection."""
        state_file = self._get_state_file()
        try:
            state_file.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "failures": self.consecutive_failures,
                "opened_at": self.opened_at,
                "updated_at": time.time(),
            }
            tmp = state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            tmp.replace(state_file)
        except Exception:
            pass

    def check_availability(self, server: str) -> Optional[str]:
        """
        Check if server is blocked by open circuit breaker. Returns error message if blocked.
        Guarantees that when transitioning to half-open, exactly ONE thread is granted the probe.
        """
        srv = server.lower().strip()
        with self._lock:
            opened = self.opened_at.get(srv)
            if opened:
                elapsed = time.time() - opened
                if elapsed < self.cooldown_seconds:
                    remaining = int(self.cooldown_seconds - elapsed)
                    return f"Server '{srv}' circuit breaker is OPEN due to repeated process crashes/timeouts. Retry in {remaining}s."
                else:
                    # Cooldown elapsed -> half-open transition
                    if self.probing.get(srv, False):
                        return f"Server '{srv}' is currently probing recovery. Please wait a moment."
                    # Lock probe to this caller
                    self.probing[srv] = True
                    return None
            return None

    def record_success(self, server: str) -> None:
        """Reset failure counter and close circuit breaker."""
        srv = server.lower().strip()
        with self._lock:
            self.consecutive_failures.pop(srv, None)
            self.opened_at.pop(srv, None)
            self.probing.pop(srv, None)
            self._persist_state()

    def record_infrastructure_failure(self, server: str, error_msg: str) -> None:
        """Record a crash, timeout, or pipe failure. Trip breaker if threshold reached."""
        srv = server.lower().strip()
        with self._lock:
            self.probing.pop(srv, None)
            cnt = self.consecutive_failures.get(srv, 0) + 1
            self.consecutive_failures[srv] = cnt
            if cnt >= self.failure_threshold:
                self.opened_at[srv] = time.time()
            self._persist_state()

    def get_status(self) -> Dict[str, Any]:
        """Inspect circuit breaker state for all servers."""
        with self._lock:
            now = time.time()
            res = {}
            for srv, opened in list(self.opened_at.items()):
                remaining = max(0.0, round(self.cooldown_seconds - (now - opened), 1))
                if remaining > 0:
                    res[srv] = {
                        "state": "open",
                        "consecutive_failures": self.consecutive_failures.get(srv, self.failure_threshold),
                        "retry_in_seconds": remaining,
                    }
                else:
                    res[srv] = {"state": "half_open", "consecutive_failures": self.consecutive_failures.get(srv, 0)}
            return res


CIRCUIT_BREAKER = CircuitBreaker()


class ProcessPool:
    """Singleton-style pool of active child MCP processes."""

    def __init__(self):
        self._processes: Dict[str, MCPProcess] = {}
        self._pool_lock = threading.Lock()
        self.circuit_breaker = CIRCUIT_BREAKER
        self._reaper_thread: Optional[threading.Thread] = None
        self._reaper_stop_event = threading.Event()
        atexit.register(self._atexit_shutdown)

    def start_background_reaper(self, check_interval_seconds: float = 60.0) -> None:
        """Start a background daemon thread that periodically reaps idle processes and prunes artifacts."""
        with self._pool_lock:
            if self._reaper_thread and self._reaper_thread.is_alive():
                return
            self._reaper_stop_event.clear()

            def _reap_loop():
                while not self._reaper_stop_event.wait(timeout=check_interval_seconds):
                    try:
                        self.reap_idle()
                    except Exception:
                        pass

            self._reaper_thread = threading.Thread(
                target=_reap_loop,
                name="mws-process-pool-reaper",
                daemon=True,
            )
            self._reaper_thread.start()

    def stop_background_reaper(self) -> None:
        """Stop the background reaper thread."""
        self._reaper_stop_event.set()
        thread = self._reaper_thread
        if thread and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=1.0)
            self._reaper_thread = None

    def get_or_spawn(self, server_name: str) -> MCPProcess:
        """Get an existing warm MCP process or spawn a new one on demand."""
        norm_name = canonicalize_server_name(server_name)
        if not norm_name:
            raise ValueError(f"Invalid empty server name: {server_name!r}")

        # Check circuit breaker before attempting to spawn
        blocked_msg = self.circuit_breaker.check_availability(norm_name)
        if blocked_msg:
            raise ConnectionError(blocked_msg)

        try:
            with self._pool_lock:
                existing = self._processes.get(norm_name)
                if existing and existing.is_alive():
                    return existing

                if existing:
                    try:
                        existing.terminate()
                    except Exception:
                        pass
                    self._processes.pop(norm_name, None)

                available = discover_available_servers()
                srv_spec = available.get(norm_name)
                if not srv_spec:
                    raise ValueError(
                        f"Unknown MCP server '{norm_name}'. Available servers: {', '.join(sorted(available.keys()))}"
                    )

                proc: Optional[MCPProcess] = None
                try:
                    proc = MCPProcess(
                        name=norm_name,
                        command=srv_spec["command"],
                        args=srv_spec["args"],
                        env_overrides=srv_spec.get("env"),
                        cwd=srv_spec.get("cwd"),
                    )
                    proc.initialize()
                    self._processes[norm_name] = proc
                    self.circuit_breaker.record_success(norm_name)
                    return proc
                except Exception as e:
                    if proc is not None:
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                    self.circuit_breaker.record_infrastructure_failure(norm_name, str(e))
                    raise
        except Exception:
            with self.circuit_breaker._lock:
                self.circuit_breaker.probing.pop(norm_name, None)
            raise

    def stop_server(self, server_name: str) -> bool:
        """Stop a specific active child MCP server."""
        norm_name = canonicalize_server_name(server_name)
        if not norm_name:
            raise ValueError(f"Invalid empty server name: {server_name!r}")
        with self._pool_lock:
            proc = self._processes.pop(norm_name, None)
            if proc:
                proc.terminate()
                return True
            return False

    def reap_idle(self, max_idle_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS) -> List[str]:
        """Terminate processes that have been idle longer than max_idle_seconds."""
        from mcp_win_stdio.core.artifacts import maybe_prune_expired_artifacts

        now = time.time()
        reaped = []
        with self._pool_lock:
            for name, proc in list(self._processes.items()):
                if now - proc.last_active_at > max_idle_seconds:
                    proc.terminate()
                    self._processes.pop(name, None)
                    reaped.append(name)
        maybe_prune_expired_artifacts()
        return reaped

    def get_active_sessions(self) -> List[Dict[str, Any]]:
        """Return status information for all active warm child processes."""
        sessions = []
        with self._pool_lock:
            now = time.time()
            for name, proc in list(self._processes.items()):
                if proc.is_alive():
                    uptime = max(0.0, now - proc.started_at)
                    idle = max(0.0, now - proc.last_active_at)
                    sessions.append({
                        "server": name,
                        "pid": proc.pid,
                        "uptime_seconds": round(uptime, 1),
                        "idle_seconds": round(idle, 1),
                        "tools_called": proc.tools_called_count,
                    })
                else:
                    self._processes.pop(name, None)
        return sessions

    def _atexit_shutdown(self) -> None:
        """Atexit cleanup hook that completes process termination even if a second Ctrl+C arrives."""
        try:
            self.shutdown_all()
        except KeyboardInterrupt:
            pass

    def shutdown_all(self) -> None:
        """Terminate all active children idempotently, preserving KeyboardInterrupt after cleanup."""
        self.stop_background_reaper()
        with self._pool_lock:
            procs = list(self._processes.values())
            self._processes.clear()

        interrupted: Optional[KeyboardInterrupt] = None
        for proc in procs:
            try:
                proc.terminate()
            except KeyboardInterrupt as ki:
                if interrupted is None:
                    interrupted = ki
            except Exception:
                pass
        if interrupted is not None:
            raise interrupted


GLOBAL_POOL = ProcessPool()
