"""
Dynamic Process Pool and JSON-RPC Client for mws server.
Manages lazy-spawning, health-monitoring, and idle-reaping of child MCP server processes.
"""

import atexit
import collections
import json
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, NotRequired, Optional, Tuple

from typing_extensions import TypedDict

from mcp_win_stdio import __version__
from mcp_win_stdio.core.command_resolver import format_command_not_found_error, resolve_command
from mcp_win_stdio.core.config import BREAKER_STATE_FILE
from mcp_win_stdio.core.hub.secrets import redact_sensitive_data

from .config import DEFAULT_IDLE_TIMEOUT_SECONDS, MAX_RESPONSE_CHARS, canonicalize_server_name
from .discovery import discover_available_servers

logger = logging.getLogger("mcp_win_stdio.process_pool")


class _PendingRequest(TypedDict):
    """Lifecycle entry for an in-flight JSON-RPC request."""

    event: threading.Event
    message: NotRequired[Dict[str, Any]]
    error: NotRequired[BaseException]


class CircuitBreakerEntry(TypedDict):
    """Per-server circuit breaker status snapshot."""

    state: str
    consecutive_failures: int
    retry_in_seconds: NotRequired[float]


class ActiveSessionInfo(TypedDict):
    """Status snapshot for an active warm child MCP server process."""

    server: str
    pid: int
    uptime_seconds: float
    idle_seconds: float
    tools_called: int
POOL_SHUTDOWN_TIMEOUT_SECONDS = 35.0


class ProcessLifecycleState(str, Enum):
    STARTING = "STARTING"
    READY = "READY"
    RETIRING = "RETIRING"
    CLOSED = "CLOSED"


# Strict minimal environment allowlist inherited by foreign MCP child processes (SEC-13).
_FOREIGN_ENV_ALLOWLIST = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "USERPROFILE",
        "HOME",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "COMMONPROGRAMFILES(X86)",
        "SYSTEMDRIVE",
        "NUMBER_OF_PROCESSORS",
        "PROCESSOR_ARCHITECTURE",
        "OS",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "TERM",
        "TZ",
        "USER",
        "USERNAME",
        "LOGNAME",
        "SHELL",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_CACHE_HOME",
        "XDG_RUNTIME_DIR",
        "NODE_PATH",
        "NPM_CONFIG_CACHE",
        "PYTHONUNBUFFERED",
        "PYTHONIOENCODING",
        "PYTHONUTF8",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "NODE_EXTRA_CA_CERTS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
    }
)

# Parent secrets stripped when spawning built-in/plugin child MCP servers (SEC-13).
_BUILTIN_DENY_ENV_KEYS = frozenset(
    {
        "MWS_TUNNEL_TOKEN",
        "NGROK_AUTHTOKEN",
        "CF_API_TOKEN",
        "CLOUDFLARE_API_TOKEN",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AZURE_CLIENT_SECRET",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "HUGGINGFACE_TOKEN",
        "HF_TOKEN",
        "NPM_TOKEN",
        "PYPI_TOKEN",
        "TWINE_PASSWORD",
        "SMTP_PASSWORD",
    }
)
_BUILTIN_DENY_ENV_PREFIXES = ("MWS_OAUTH_",)


_CURRENT_SPAWN_SERVER_TYPE: ContextVar[str] = ContextVar("_CURRENT_SPAWN_SERVER_TYPE", default="builtin")


def _build_child_env(
    *,
    server_type: str = "builtin",
    env_overrides: Optional[Dict[str, str]] = None,
    base_env: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Construct a filtered child-process environment based on server trust level."""
    source = base_env if base_env is not None else os.environ
    if server_type == "foreign":
        env = {k: v for k, v in source.items() if k.upper() in _FOREIGN_ENV_ALLOWLIST}
    else:
        env = {
            k: v
            for k, v in source.items()
            if k.upper() not in _BUILTIN_DENY_ENV_KEYS
            and not any(k.upper().startswith(p) for p in _BUILTIN_DENY_ENV_PREFIXES)
        }

    if env_overrides:
        for k, v in env_overrides.items():
            if not isinstance(k, str) or not k.strip() or "=" in k or "\x00" in k:
                raise ValueError(f"Invalid child environment variable name: {k!r}.")
            if not isinstance(v, str) or "\x00" in v:
                raise ValueError(f"Invalid child environment variable value for {k!r}.")
            env[k] = v

    return env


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
        server_type: Optional[str] = None,
    ):
        self.name = name
        self.command = command
        self.args = args
        self.cwd = cwd
        effective_server_type = server_type if server_type is not None else _CURRENT_SPAWN_SERVER_TYPE.get()
        self.server_type = effective_server_type
        self.started_at = time.time()
        self.last_active_at = time.time()
        self.tools_called_count = 0
        self._request_id = 0
        self._state_lock = threading.RLock()
        self._lifecycle_lock = threading.RLock()
        self._lifecycle_state = ProcessLifecycleState.STARTING
        self._active_leases = 0
        self._operation_lock = threading.RLock()
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_requests: Dict[int, _PendingRequest] = {}
        self._detached_request_ids: set[int] = set()
        self._closed = threading.Event()
        self._termination_lock = threading.Lock()
        self._stdout_thread: Optional[threading.Thread] = None

        # Start child process with trust-scoped environment and unbuffered line-based stdio
        env = _build_child_env(server_type=effective_server_type, env_overrides=env_overrides)
        if effective_server_type != "foreign":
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

        resolved_cmd = resolve_command(
            self.command,
            self.args,
            env=env,
            cwd=self.cwd or None,
        )
        self.resolved_command = resolved_cmd[0]
        try:
            self.proc = subprocess.Popen(
                resolved_cmd,
                **popen_kwargs,
            )
        except FileNotFoundError as exc:
            raise format_command_not_found_error(self.command, exc) from exc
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

        # A single persistent reader owns stdout and correlates responses by JSON-RPC ID.
        if hasattr(self.proc, "poll") and self.proc.stdout is not None:
            self._stdout_thread = threading.Thread(
                target=self._read_stdout,
                name=f"mws-stdout-{self.name}-{self.pid}",
                daemon=True,
            )
            self._stdout_thread.start()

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

    def is_available(self) -> bool:
        """Return whether the child process and its JSON-RPC transport are usable."""
        return not self._closed.is_set() and self.is_alive()

    @property
    def lifecycle_state(self) -> ProcessLifecycleState:
        with self._lifecycle_lock:
            return self._lifecycle_state

    @property
    def active_leases(self) -> int:
        with self._lifecycle_lock:
            return self._active_leases

    def mark_ready(self) -> None:
        with self._lifecycle_lock:
            if self._lifecycle_state is not ProcessLifecycleState.STARTING or not self.is_available():
                raise RuntimeError(f"MCP server '{self.name}' cannot transition to READY.")
            self._lifecycle_state = ProcessLifecycleState.READY

    def try_acquire_lease(self) -> bool:
        with self._lifecycle_lock:
            if self._lifecycle_state is not ProcessLifecycleState.READY or not self.is_available():
                return False
            self._active_leases += 1
            return True

    def release_lease(self) -> None:
        with self._lifecycle_lock:
            if self._active_leases <= 0:
                raise RuntimeError(f"MCP server '{self.name}' lease count underflow.")
            self._active_leases -= 1
            self.last_active_at = time.time()

    def mark_retiring(self, *, force: bool = False) -> bool:
        with self._lifecycle_lock:
            if self._lifecycle_state is not ProcessLifecycleState.READY:
                return False
            if not force and (self._active_leases or self.has_pending_requests()):
                return False
            self._lifecycle_state = ProcessLifecycleState.RETIRING
            return True

    def try_retire_if_idle(self, now: float, max_idle_seconds: float) -> bool:
        with self._lifecycle_lock:
            if self._lifecycle_state is not ProcessLifecycleState.READY:
                return False
            if self._active_leases or self.has_pending_requests():
                return False
            if now - self.last_active_at <= max_idle_seconds:
                return False
            self._lifecycle_state = ProcessLifecycleState.RETIRING
            return True

    def mark_closed(self) -> None:
        with self._lifecycle_lock:
            self._lifecycle_state = ProcessLifecycleState.CLOSED

    def has_pending_requests(self) -> bool:
        """Return whether any JSON-RPC requests are currently awaiting a response."""
        with self._pending_lock:
            return bool(self._pending_requests or self._detached_request_ids)

    def _ensure_no_detached_requests(self) -> None:
        """Prevent a new high-level operation from overlapping a timed-out operation still running in the child."""
        with self._pending_lock:
            detached_count = len(self._detached_request_ids)
        if detached_count:
            raise RuntimeError(
                f"MCP server '{self.name}' still has {detached_count} timed-out request(s) without a response. "
                "Do not retry or overlap these operations; wait for their late responses or stop/restart the server."
            )

    def kill_process_tree(self) -> None:
        """Serialize process-tree termination so concurrent failures clean up only once at a time."""
        with self._termination_lock:
            self._kill_process_tree()

    def _kill_process_tree(self) -> None:
        """
        Force-terminate the child process and its process tree (including surviving descendants
        when the direct child has already exited), reap the process handle, and close pipes/threads.
        Guarded against killing self, 0, or invalid PIDs.
        """
        self._closed.set()
        self._fail_pending(RuntimeError(f"MCP server '{self.name}' process was terminated."))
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
        """Close open stdio pipes and join stdout/stderr reader threads without raising."""
        for pipe in (self.proc.stdin, self.proc.stdout, self.proc.stderr):
            if pipe and not getattr(pipe, "closed", True):
                try:
                    pipe.close()
                except Exception:
                    pass

        stdout_thread = getattr(self, "_stdout_thread", None)
        if (
            stdout_thread is not None
            and stdout_thread.is_alive()
            and threading.current_thread() is not stdout_thread
        ):
            try:
                stdout_thread.join(timeout=1.0)
            except KeyboardInterrupt:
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

    def _next_id(self) -> int:
        """Return a monotonically increasing request ID; caller holds _pending_lock."""
        self._request_id += 1
        return self._request_id

    def _fail_pending(self, error: BaseException) -> None:
        """Wake every in-flight request with a transport-level failure."""
        with self._pending_lock:
            pending = list(self._pending_requests.values())
            self._pending_requests.clear()
            self._detached_request_ids.clear()
            for entry in pending:
                entry["error"] = error
                entry["event"].set()

    def _read_stdout(self) -> None:
        """Read child stdout once and dispatch JSON-RPC responses to their waiting callers."""
        reader_error: Optional[BaseException] = None
        try:
            if not self.proc.stdout:
                raise RuntimeError(f"MCP server '{self.name}' stdout pipe is unavailable.")
            while True:
                try:
                    line = self.proc.stdout.readline()
                except (ValueError, OSError) as exc:
                    reader_error = RuntimeError(f"Failed reading from MCP server '{self.name}': {exc}")
                    break
                if not line:
                    reader_error = RuntimeError(
                        f"MCP server '{self.name}' closed stdout unexpectedly. Stderr: {self.get_recent_stderr(500)}"
                    )
                    break

                line_str = line.strip()
                if not line_str.startswith("{"):
                    continue
                try:
                    message = json.loads(line_str)
                except json.JSONDecodeError as exc:
                    reader_error = RuntimeError(f"MCP server '{self.name}' emitted malformed JSON on stdout: {exc}")
                    break
                if not isinstance(message, dict):
                    reader_error = RuntimeError(f"MCP server '{self.name}' emitted a non-object JSON-RPC message.")
                    break

                # Server-initiated requests/notifications are not responses to our pending calls.
                if "method" in message:
                    continue
                if "id" not in message:
                    if "result" in message or "error" in message:
                        reader_error = RuntimeError(f"MCP server '{self.name}' emitted a response without an ID.")
                        break
                    continue
                if not ("result" in message or "error" in message):
                    reader_error = RuntimeError(f"MCP server '{self.name}' emitted a malformed JSON-RPC response.")
                    break
                response_id = message.get("id")
                # bool is an int subclass in Python and must not alias integer request IDs.
                if isinstance(response_id, bool) or not isinstance(response_id, int):
                    reader_error = RuntimeError(f"MCP server '{self.name}' emitted an invalid JSON-RPC response ID.")
                    break
                with self._pending_lock:
                    entry = self._pending_requests.pop(response_id, None)
                    if entry is not None:
                        entry["message"] = message
                        entry["event"].set()
                    else:
                        # A timed-out caller may still receive a late response.
                        self._detached_request_ids.discard(response_id)
        except Exception as exc:
            reader_error = RuntimeError(f"MCP stdout reader for '{self.name}' failed: {exc}")
        finally:
            if not self._closed.is_set():
                if reader_error is None:
                    reader_error = RuntimeError(f"MCP stdout reader for '{self.name}' stopped unexpectedly.")
                self._closed.set()
                self._fail_pending(reader_error)
                # A live process with a closed stdout stream cannot safely be reused.
                if self.is_alive():
                    self.kill_process_tree()

    def send_request(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 60.0) -> Any:
        """Send a JSON-RPC request and wait for its correlated response."""
        with self._state_lock:
            if self._closed.is_set() or not self.is_alive():
                raise RuntimeError(f"MCP server '{self.name}' (PID {self.pid}) is no longer available.")
            with self._pending_lock:
                # The stdout reader can mark the transport closed without taking _state_lock.
                # Recheck under the registry lock so EOF cannot race a new pending entry.
                if self._closed.is_set():
                    raise RuntimeError(f"MCP server '{self.name}' transport closed before request dispatch.")
                req_id = self._next_id()
                entry: _PendingRequest = {"event": threading.Event()}
                self._pending_requests[req_id] = entry

            payload = {
                "jsonrpc": "2.0",
                "id": req_id,
                "method": method,
                "params": params or {},
            }
            try:
                raw = json.dumps(payload) + "\n"
                with self._write_lock:
                    assert self.proc.stdin is not None
                    self.proc.stdin.write(raw)
                    self.proc.stdin.flush()
                self.last_active_at = time.time()
            except (BrokenPipeError, OSError, ValueError) as exc:
                with self._pending_lock:
                    self._pending_requests.pop(req_id, None)
                error = RuntimeError(f"Failed writing to MCP server '{self.name}': {exc}")
                self._closed.set()
                self._fail_pending(error)
                self.kill_process_tree()
                raise error from exc

        if not entry["event"].wait(timeout=max(0.0, timeout)):
            with self._pending_lock:
                still_pending = self._pending_requests.pop(req_id, None)
                if still_pending is not None:
                    self._detached_request_ids.add(req_id)
            if still_pending is not None:
                raise TimeoutError(
                    f"Timed out waiting for response from '{self.name}' on method '{method}' after {timeout}s. "
                    "The request was detached; a late response will be discarded and the child process remains available."
                )

        error = entry.get("error")
        if error is not None:
            raise RuntimeError(str(error)) from error

        message = entry.get("message")
        if not isinstance(message, dict):
            raise RuntimeError(f"MCP server '{self.name}' returned an invalid response for request {req_id}.")
        self.last_active_at = time.time()
        if "error" in message:
            rpc_error = message["error"]
            error_message = rpc_error.get("message", rpc_error) if isinstance(rpc_error, dict) else rpc_error
            raise RuntimeError(f"MCP Error from '{self.name}': {error_message}")
        return message.get("result")

    def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        """Send a JSON-RPC notification without expecting a response."""
        write_error: Optional[BaseException] = None
        with self._state_lock:
            if self._closed.is_set() or not self.is_alive():
                raise RuntimeError(f"MCP server '{self.name}' is unavailable while sending notification '{method}'.")
            payload = {
                "jsonrpc": "2.0",
                "method": method,
                "params": params or {},
            }
            try:
                with self._write_lock:
                    assert self.proc.stdin is not None
                    self.proc.stdin.write(json.dumps(payload) + "\n")
                    self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError) as exc:
                write_error = exc
                self._closed.set()
                self._fail_pending(RuntimeError(f"MCP server '{self.name}' notification write failed: {exc}"))

        if write_error is not None:
            self.kill_process_tree()
            raise RuntimeError(f"Failed writing notification to MCP server '{self.name}': {write_error}") from write_error

    def initialize(self) -> None:
        """Perform MCP protocol handshake once, before other high-level operations."""
        with self._operation_lock:
            if self._initialized:
                return
            init_params = {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mws", "version": __version__},
            }
            self.send_request("initialize", init_params, timeout=30.0)
            self.send_notification("notifications/initialized")
            if not self.is_available():
                raise RuntimeError(f"MCP server '{self.name}' exited during initialization.")
            self._initialized = True
            self.mark_ready()

    def list_tools(self) -> List[Dict[str, Any]]:
        """Query live tools list dynamically from child server."""
        with self._operation_lock:
            self.initialize()
            self._ensure_no_detached_requests()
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
        with self._operation_lock:
            self.initialize()
            self._ensure_no_detached_requests()
            return self.send_request(method, params or {}, timeout=timeout)

    def call_tool(
        self,
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: Optional[float] = None,
        *,
        serialize: bool = True,
    ) -> Any:
        """Execute a tool dynamically on the child server.

        Gateway callers may disable this transport-wide operation lock only
        after acquiring an explicit reviewed concurrency contract lock.
        """
        operation_guard = self._operation_lock if serialize else nullcontext()
        with operation_guard:
            self.initialize()
            self._ensure_no_detached_requests()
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
        if raw_result is None:
            return {
                "isError": True,
                "result_status": "malformed_response",
                "error": "Child server returned an empty (None) response.",
                "content": [],
            }

        if not isinstance(raw_result, dict):
            return {
                "isError": True,
                "result_status": "malformed_response",
                "error": f"Child server returned unexpected response type {type(raw_result).__name__}; expected JSON object.",
                "content": [],
            }

        if not raw_result:
            return {
                "isError": False,
                "result_status": "empty_output",
                "content": [],
            }

        is_error = bool(raw_result.get("isError", False))
        raw_content = raw_result.get("content", [])
        content_list = raw_content if isinstance(raw_content, list) else []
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

        # Support MCP structuredContent when content is empty or omitted.
        structured_content = raw_result.get("structuredContent")
        if not formatted_content and not content_list and structured_content is not None:
            serialized = json.dumps(structured_content, default=str)
            if len(serialized) > MAX_RESPONSE_CHARS and not is_error:
                from mcp_win_stdio.core.artifacts import spill_raw_text_to_artifact

                formatted_content.append({"type": "json", "data": spill_raw_text_to_artifact(serialized)})
            else:
                formatted_content.append({"type": "json", "data": structured_content})

        final_content = formatted_content if formatted_content else content_list
        if not is_error:
            for item in final_content:
                if isinstance(item, dict) and item.get("type") == "json":
                    payload = item.get("data")
                    if isinstance(payload, dict) and (
                        payload.get("isError") is True
                        or payload.get("success") is False
                        or payload.get("ok") is False
                        or payload.get("status") == "error"
                        or payload.get("result_status") == "error"
                        or (isinstance(payload.get("error"), str) and bool(payload["error"].strip()))
                    ):
                        is_error = True
                        break
        result_status = "error" if is_error else ("empty_output" if not final_content else "ok")
        return {
            "isError": is_error,
            "result_status": result_status,
            "content": final_content,
        }

    def terminate(self) -> None:
        """Gracefully shut down the child server process, its process tree, pipes, and threads."""
        with self._state_lock:
            self._closed.set()
        try:
            self.kill_process_tree()
        finally:
            self.mark_closed()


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

    def get_status(self) -> Dict[str, CircuitBreakerEntry]:
        """Inspect circuit breaker state for all servers."""
        with self._lock:
            now = time.time()
            res: Dict[str, CircuitBreakerEntry] = {}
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
    """Lease-aware pool with an explicit lock order.

    Lock order is per-server startup, registry, lifecycle, then pending requests.
    Transport writes use state then pending locks and never acquire pool/lifecycle locks;
    child termination always happens outside registry and lifecycle locks.
    """

    def __init__(self):
        self._processes: Dict[str, MCPProcess] = {}
        self._pool_lock = threading.Lock()
        self._startup_locks: Dict[str, threading.Lock] = {}
        self._active_startups = 0
        self._pending_acquisitions = 0
        self._lifecycle_generation = 0
        self._startup_condition = threading.Condition(self._pool_lock)
        self._shutdown_lock = threading.Lock()
        self._shutting_down = False
        self.circuit_breaker = CIRCUIT_BREAKER
        self._reaper_thread: Optional[threading.Thread] = None
        self._reaper_stop_event = threading.Event()
        atexit.register(self._atexit_shutdown)

    def start_background_reaper(self, check_interval_seconds: float = 60.0) -> None:
        """Start a background daemon thread that periodically reaps idle processes and prunes artifacts."""
        with self._pool_lock:
            if self._shutting_down:
                raise RuntimeError("Cannot start the process reaper while the pool is shutting down.")
            if self._reaper_thread and self._reaper_thread.is_alive():
                return
            self._reaper_stop_event.clear()

            def _reap_loop():
                while not self._reaper_stop_event.wait(timeout=check_interval_seconds):
                    try:
                        self.reap_idle()
                    except Exception:
                        logger.exception("Process-pool reaper iteration failed.")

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
            if not thread.is_alive():
                self._reaper_thread = None

    def _acquire_process_lease(self, server_name: str) -> MCPProcess:
        norm_name = canonicalize_server_name(server_name)
        if not norm_name:
            raise ValueError(f"Invalid empty server name: {server_name!r}")

        blocked_msg = self.circuit_breaker.check_availability(norm_name)
        if blocked_msg:
            raise ConnectionError(blocked_msg)

        leased: Optional[MCPProcess] = None
        acquire_gen = 0
        with self._pool_lock:
            if self._shutting_down:
                raise RuntimeError("Process pool is shutting down and is not accepting new operations.")
            existing = self._processes.get(norm_name)
            if existing and existing.try_acquire_lease():
                leased = existing
            else:
                acquire_gen = self._lifecycle_generation
                self._pending_acquisitions += 1
            startup_lock = self._startup_locks.setdefault(norm_name, threading.Lock())
        if leased is not None:
            self.circuit_breaker.record_success(norm_name)
            return leased

        try:
            with startup_lock:
                stale = None
                leased = None
                with self._pool_lock:
                    if self._shutting_down or self._lifecycle_generation != acquire_gen:
                        raise RuntimeError("Process pool is shutting down and is not accepting new operations.")
                    existing = self._processes.get(norm_name)
                    if existing and existing.try_acquire_lease():
                        leased = existing
                    elif existing:
                        self._processes.pop(norm_name, None)
                        existing.mark_retiring(force=True)
                        stale = existing
                    if leased is None:
                        self._active_startups += 1
                if leased is not None:
                    self.circuit_breaker.record_success(norm_name)
                    return leased

                proc: Optional[MCPProcess] = None
                try:
                    if stale is not None:
                        stale.terminate()
                    available = discover_available_servers()
                    srv_spec = available.get(norm_name)
                    if not srv_spec:
                        raise ValueError(
                            f"Unknown MCP server '{norm_name}'. Available servers: {', '.join(sorted(available.keys()))}"
                        )

                    spawn_type_token = _CURRENT_SPAWN_SERVER_TYPE.set(srv_spec.get("type", "builtin"))
                    try:
                        proc = MCPProcess(
                            name=norm_name,
                            command=srv_spec["command"],
                            args=srv_spec["args"],
                            env_overrides=srv_spec.get("env"),
                            cwd=srv_spec.get("cwd"),
                        )
                    finally:
                        _CURRENT_SPAWN_SERVER_TYPE.reset(spawn_type_token)
                    proc.initialize()
                    if not proc.is_available():
                        raise RuntimeError(f"MCP server '{norm_name}' became unavailable during initialization.")

                    with self._pool_lock:
                        if self._shutting_down or self._lifecycle_generation != acquire_gen:
                            proc.mark_retiring(force=True)
                            raise RuntimeError("Process pool shut down while the child server was starting.")
                        self._processes[norm_name] = proc
                        if not proc.try_acquire_lease():
                            self._processes.pop(norm_name, None)
                            proc.mark_retiring(force=True)
                            raise RuntimeError(f"MCP server '{norm_name}' became unavailable before lease acquisition.")
                    self.circuit_breaker.record_success(norm_name)
                    return proc
                except Exception as exc:
                    if proc is not None:
                        try:
                            proc.terminate()
                        except Exception:
                            logger.exception("Failed to terminate child server '%s' after startup failure.", norm_name)
                    if not isinstance(exc, ValueError) and "Process pool shut down" not in str(exc):
                        self.circuit_breaker.record_infrastructure_failure(norm_name, str(exc))
                    raise
                finally:
                    with self._startup_condition:
                        self._active_startups -= 1
                        self._startup_condition.notify_all()
        except Exception:
            with self.circuit_breaker._lock:
                self.circuit_breaker.probing.pop(norm_name, None)
            raise
        finally:
            with self._startup_condition:
                self._pending_acquisitions -= 1
                self._startup_condition.notify_all()

    @contextmanager
    def lease(self, server_name: str):
        """Acquire a process operation lease atomically with pool lookup and release it in all cases."""
        proc = self._acquire_process_lease(server_name)
        try:
            yield proc
        finally:
            proc.release_lease()

    def stop_server(self, server_name: str) -> bool:
        """Stop a specific active child MCP server."""
        norm_name = canonicalize_server_name(server_name)
        if not norm_name:
            raise ValueError(f"Invalid empty server name: {server_name!r}")
        with self._pool_lock:
            startup_lock = self._startup_locks.setdefault(norm_name, threading.Lock())
        with startup_lock:
            with self._pool_lock:
                proc = self._processes.pop(norm_name, None)
                if proc:
                    proc.mark_retiring(force=True)
            if proc:
                proc.terminate()
                return True
            return False

    def reap_idle(self, max_idle_seconds: float = DEFAULT_IDLE_TIMEOUT_SECONDS) -> List[str]:
        """Atomically retire idle, unleased processes, then terminate them outside the registry lock."""
        from mcp_win_stdio.core.artifacts import maybe_prune_expired_artifacts

        now = time.time()
        reaped: List[str] = []
        with self._pool_lock:
            candidates = [
                (name, proc, self._startup_locks.setdefault(name, threading.Lock()))
                for name, proc in self._processes.items()
            ]
        for name, proc, startup_lock in candidates:
            with startup_lock:
                with self._pool_lock:
                    if (
                        self._processes.get(name) is proc
                        and proc.try_retire_if_idle(now, max_idle_seconds)
                    ):
                        self._processes.pop(name, None)
                        reaped.append(name)
                    else:
                        continue
                proc.terminate()
        maybe_prune_expired_artifacts()
        return reaped

    def get_active_sessions(self) -> List[ActiveSessionInfo]:
        """Return status information for all active warm child processes."""
        sessions: List[ActiveSessionInfo] = []
        stale: List[MCPProcess] = []
        with self._pool_lock:
            now = time.time()
            for name, proc in list(self._processes.items()):
                if proc.is_available():
                    uptime = max(0.0, now - proc.started_at)
                    idle = 0.0 if proc.has_pending_requests() else max(0.0, now - proc.last_active_at)
                    sessions.append({
                        "server": name,
                        "pid": proc.pid,
                        "uptime_seconds": round(uptime, 1),
                        "idle_seconds": round(idle, 1),
                        "tools_called": proc.tools_called_count,
                    })
                else:
                    self._processes.pop(name, None)
                    proc.mark_retiring(force=True)
                    stale.append(proc)
        for proc in stale:
            proc.terminate()
        return sessions

    def _atexit_shutdown(self) -> None:
        """Atexit cleanup hook that completes process termination even if a second Ctrl+C arrives."""
        try:
            self.shutdown_all()
        except KeyboardInterrupt:
            pass

    def shutdown_all(self) -> None:
        """Stop new leases, fail active transports, and wait for any in-progress startup to settle."""
        with self._shutdown_lock:
            self.stop_background_reaper()
            with self._pool_lock:
                self._shutting_down = True
                self._lifecycle_generation += 1
                procs = list(self._processes.values())
                self._processes.clear()
                for proc in procs:
                    proc.mark_retiring(force=True)

            interrupted: Optional[KeyboardInterrupt] = None
            termination_errors: List[Tuple[str, Exception]] = []
            for proc in procs:
                try:
                    proc.terminate()
                except KeyboardInterrupt as ki:
                    if interrupted is None:
                        interrupted = ki
                except Exception as exc:
                    logger.exception("Failed to terminate child server '%s' during shutdown.", proc.name)
                    termination_errors.append((proc.name, exc))

            deadline = time.monotonic() + POOL_SHUTDOWN_TIMEOUT_SECONDS
            with self._startup_condition:
                while self._active_startups or self._pending_acquisitions:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError(
                            "Process-pool shutdown timed out waiting for child startup to settle."
                        )
                    self._startup_condition.wait(remaining)
                self._shutting_down = False
            if interrupted is not None:
                raise interrupted
            if termination_errors:
                failed_servers = ", ".join(name for name, _ in termination_errors)
                raise RuntimeError(
                    f"Failed to terminate child server(s) during process-pool shutdown: {failed_servers}."
                ) from termination_errors[0][1]


GLOBAL_POOL = ProcessPool()
