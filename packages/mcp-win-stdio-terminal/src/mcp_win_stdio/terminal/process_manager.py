"""
Persistent managed process lifecycle manager for Workspace Terminal MCP (Terminal V2).

Supports non-blocking start, incremental cursor-based stdout/stderr reads, stdin writes
(including empty line, EOF close, and Ctrl+C), status inspection, and process-tree termination.
Every process is owned by its originating session and uses an opaque ID (mws_proc_<hex>).
"""

from __future__ import annotations

import atexit
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast

from .executor import (
    SECRET_ENV_NAME_PATTERN,
    _decode_utf8_safe,
    _redact_text,
    _terminate_process_tree,
)
from .shells import ShellAdapter, resolve_executable

DEFAULT_MAX_BUFFER_BYTES = 512 * 1024  # 512 KiB per stream
MAX_PROCESSES_PER_SESSION = 8
MAX_GLOBAL_PROCESSES = 32
DEFAULT_IDLE_TTL_SECONDS = 900.0  # 15 minutes
DEFAULT_WAIT_TIMEOUT_SECONDS = 2.0
MAX_WAIT_TIMEOUT_SECONDS = 60.0

_PROMPT_HINT_RE = re.compile(
    r"(?i)(?:>>>|\.\.\.|enter\b|choice|password|passphrase|confirm|continue|select\b|proceed|\(y/n\)|\[y/n\]|[:?]\s*)$"
)

def _looks_like_prompt(text: str) -> bool:
    """Heuristic hint only; never proof that the process is blocked on stdin."""
    if not text:
        return False
    tail = text.rstrip("\r ").splitlines()
    if not tail:
        return False
    last_line = tail[-1].strip()
    if not last_line:
        return False
    return bool(_PROMPT_HINT_RE.search(last_line))

@dataclass
class _StreamBuffer:
    """Thread-safe bounded byte buffer with monotonic byte-offset cursors."""

    max_bytes: int = DEFAULT_MAX_BUFFER_BYTES
    data: bytearray = field(default_factory=bytearray)
    total_written: int = 0
    dropped_bytes: int = 0

    def append(self, chunk: bytes) -> None:
        if not chunk:
            return
        self.data.extend(chunk)
        self.total_written += len(chunk)
        overflow = len(self.data) - self.max_bytes
        if overflow > 0:
            del self.data[:overflow]
            self.dropped_bytes += overflow

    def read_from(self, cursor: int, max_bytes: int) -> Tuple[bytes, int, bool]:
        """Return (bytes, next_cursor, truncated_by_drop)."""
        start_abs = self.dropped_bytes
        effective_cursor = max(cursor, start_abs)
        dropped = cursor < start_abs
        rel_start = effective_cursor - start_abs
        if rel_start >= len(self.data):
            return b"", effective_cursor, dropped
        rel_end = min(len(self.data), rel_start + max_bytes)
        slice_bytes = bytes(self.data[rel_start:rel_end])
        return slice_bytes, start_abs + rel_end, dropped

@dataclass
class ManagedProcess:
    """Internal state record for a single persistent managed process."""

    process_id: str
    owner_session: str
    command: str
    args: List[str]
    backend: str
    shell: bool
    workspace: str
    proc: subprocess.Popen[bytes]
    job_obj: Any
    secret_values: List[str]
    created_at: float
    last_output_at: float
    last_access_at: float
    hard_timeout: Optional[float] = None
    idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS
    status: str = "running"  # running | exited | failed | terminated
    exit_code: Optional[int] = None
    finished_at: Optional[float] = None
    stdin_closed: bool = False
    stdout_buf: _StreamBuffer = field(default_factory=_StreamBuffer)
    stderr_buf: _StreamBuffer = field(default_factory=_StreamBuffer)
    cond: threading.Condition = field(default_factory=threading.Condition)
    threads: List[threading.Thread] = field(default_factory=list)

class ProcessManager:
    """Thread-safe registry for persistent interactive and background processes."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._processes: Dict[str, ManagedProcess] = {}
        self._shutting_down = False
        atexit.register(self.shutdown_all)

    def _cleanup_expired_locked(self, now: float) -> None:
        expired_ids: List[str] = []
        for pid, mp in self._processes.items():
            if mp.status == "running" and mp.hard_timeout is not None:
                if (now - mp.created_at) >= mp.hard_timeout:
                    self._stop_managed_process(mp, status="terminated")
            if mp.status != "running" and (now - (mp.finished_at or mp.last_access_at)) >= mp.idle_ttl_seconds:
                expired_ids.append(pid)
            elif mp.status == "running" and (now - mp.last_access_at) >= mp.idle_ttl_seconds:
                self._stop_managed_process(mp, status="terminated")
                expired_ids.append(pid)
        for pid in expired_ids:
            self._processes.pop(pid, None)

    def _get_owned(self, process_id: str, owner_session: str) -> ManagedProcess:
        with self._lock:
            self._cleanup_expired_locked(time.monotonic())
            mp = self._processes.get(process_id)
            if mp is None:
                raise KeyError(f"Unknown or expired process_id '{process_id}'.")
            if mp.owner_session != owner_session:
                raise PermissionError(f"Process '{process_id}' is not owned by this session.")
            mp.last_access_at = time.monotonic()
            return mp

    def _pump_stream(self, mp: ManagedProcess, stream: Any, target: _StreamBuffer) -> None:
        try:
            while True:
                chunk = stream.read(4096)
                if not chunk:
                    break
                with mp.cond:
                    target.append(chunk)
                    mp.last_output_at = time.monotonic()
                    mp.cond.notify_all()
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass
            with mp.cond:
                mp.cond.notify_all()

    def _watch_exit(self, mp: ManagedProcess) -> None:
        try:
            rc = mp.proc.wait()
        except Exception:
            rc = None
        with mp.cond:
            if mp.status == "running":
                mp.exit_code = rc
                mp.status = "exited" if rc == 0 else "failed"
                mp.finished_at = time.monotonic()
            mp.cond.notify_all()

    def _stop_managed_process(self, mp: ManagedProcess, status: str = "terminated") -> None:
        with mp.cond:
            if mp.status == "running":
                mp.status = status
                mp.finished_at = time.monotonic()
            if not mp.stdin_closed and mp.proc.stdin is not None:
                try:
                    mp.proc.stdin.close()
                except Exception:
                    pass
                mp.stdin_closed = True
        _terminate_process_tree(mp.proc, mp.job_obj)
        with mp.cond:
            mp.exit_code = mp.proc.poll()
            if mp.finished_at is None:
                mp.finished_at = time.monotonic()
            mp.cond.notify_all()

    def _snapshot(
        self,
        mp: ManagedProcess,
        stdout_cursor: int,
        stderr_cursor: int,
        max_bytes: int,
        reason: str,
    ) -> Dict[str, Any]:
        with mp.cond:
            now = time.monotonic()
            out_bytes, next_out, out_dropped = mp.stdout_buf.read_from(stdout_cursor, max_bytes)
            err_bytes, next_err, err_dropped = mp.stderr_buf.read_from(stderr_cursor, max_bytes)
            idle_ms = round(max(0.0, (now - mp.last_output_at) * 1000.0), 1)
            status = mp.status
            exit_code = mp.exit_code
            pid = mp.process_id
            backend = mp.backend
            stdin_closed = mp.stdin_closed

        stdout_text = _redact_text(_decode_utf8_safe(out_bytes, False), mp.secret_values)
        stderr_text = _redact_text(_decode_utf8_safe(err_bytes, False), mp.secret_values)
        combined_for_hint = stdout_text or stderr_text
        possible_prompt = status == "running" and _looks_like_prompt(combined_for_hint)

        return {
            "status": status,
            "process_id": pid,
            "backend": backend,
            "reason": reason,
            "possible_prompt": possible_prompt,
            "output_idle_ms": idle_ms,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "output": stdout_text + (f"\n{stderr_text}" if stderr_text else ""),
            "cursor": next_out,
            "stdout_cursor": next_out,
            "stderr_cursor": next_err,
            "output_dropped": out_dropped or err_dropped,
            "stdin_closed": stdin_closed,
            "exit_code": exit_code,
        }

    def _wait_for_output_or_exit(
        self,
        mp: ManagedProcess,
        stdout_cursor: int,
        stderr_cursor: int,
        wait_timeout: float,
        output_idle_seconds: float,
    ) -> str:
        deadline = time.monotonic() + max(0.0, min(wait_timeout, MAX_WAIT_TIMEOUT_SECONDS))
        seen_new_output = False
        with mp.cond:
            while True:
                if mp.status != "running":
                    return mp.status
                has_new = (
                    mp.stdout_buf.total_written > stdout_cursor
                    or mp.stderr_buf.total_written > stderr_cursor
                )
                if has_new:
                    seen_new_output = True
                now = time.monotonic()
                if seen_new_output and (now - mp.last_output_at) >= output_idle_seconds:
                    return "output_idle"
                remaining = deadline - now
                if remaining <= 0:
                    return "output_idle" if seen_new_output else "wait_timeout"
                wait_slice = min(remaining, max(0.05, output_idle_seconds))
                mp.cond.wait(timeout=wait_slice)

    def start(
        self,
        *,
        command: str,
        args: List[str],
        adapter: ShellAdapter,
        workspace: Path,
        env_overrides: Dict[str, str],
        owner_session: str = "default",
        shell: bool = False,
        backend: str = "pipe",
        wait_timeout: float = DEFAULT_WAIT_TIMEOUT_SECONDS,
        output_idle_seconds: float = 0.25,
        hard_timeout: Optional[float] = None,
        idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS,
        max_buffer_bytes: int = DEFAULT_MAX_BUFFER_BYTES,
    ) -> Dict[str, Any]:
        eff_backend = (backend or "pipe").strip().lower()
        if eff_backend not in ("pipe", "pty"):
            return {"isError": True, "status": "error", "error": f"Invalid backend '{backend}'. Use 'pipe' or 'pty'."}
        if eff_backend == "pty":
            return {
                "isError": True,
                "status": "error",
                "error": (
                    "PTY/ConPTY backend is not available in this build. "
                    "Start the process with backend='pipe' for stdin/stdout/stderr interaction."
                ),
            }

        with self._lock:
            now = time.monotonic()
            self._cleanup_expired_locked(now)
            if self._shutting_down:
                return {"isError": True, "status": "error", "error": "Process manager is shutting down."}
            session_active = sum(
                1 for p in self._processes.values() if p.owner_session == owner_session and p.status == "running"
            )
            global_active = sum(1 for p in self._processes.values() if p.status == "running")
            if session_active >= MAX_PROCESSES_PER_SESSION:
                return {
                    "isError": True,
                    "status": "error",
                    "error": f"Session process limit reached ({MAX_PROCESSES_PER_SESSION}). Stop an existing process first.",
                }
            if global_active >= MAX_GLOBAL_PROCESSES:
                return {
                    "isError": True,
                    "status": "error",
                    "error": f"Global process limit reached ({MAX_GLOBAL_PROCESSES}).",
                }

        secret_values = [v for k, v in env_overrides.items() if v and SECRET_ENV_NAME_PATTERN.search(k)]
        try:
            if shell:
                argv = adapter.build_shell_command(command, args)
            else:
                resolved_exe = resolve_executable(command, workspace, adapter.name)
                argv = adapter.build_direct_command(resolved_exe, args)
        except (FileNotFoundError, ValueError, PermissionError) as exc:
            return {"isError": True, "status": "error", "error": _redact_text(str(exc), secret_values)}

        run_env = os.environ.copy()
        run_env.update(env_overrides)
        # Ensure Python child processes flush prompts immediately over pipes.
        run_env.setdefault("PYTHONUNBUFFERED", "1")

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(workspace),
            "env": run_env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "bufsize": 0,
        }
        job_obj = None
        if sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            try:
                from mcp_win_stdio.core.hub.win32_job import Win32JobObject

                candidate_job = Win32JobObject()
                if candidate_job.is_supported and candidate_job.handle is not None:
                    job_obj = candidate_job
            except Exception:
                job_obj = None
        else:
            popen_kwargs["start_new_session"] = True

        try:
            proc = cast(subprocess.Popen[bytes], subprocess.Popen(argv, **popen_kwargs))
        except OSError as exc:
            if job_obj is not None:
                try:
                    job_obj.close()
                except Exception:
                    pass
            return {"isError": True, "status": "error", "error": _redact_text(str(exc), secret_values)}

        if job_obj is not None:
            try:
                job_obj.assign_process(proc)
            except Exception:
                pass

        pid = f"mws_proc_{secrets.token_hex(6)}"
        now = time.monotonic()
        mp = ManagedProcess(
            process_id=pid,
            owner_session=owner_session,
            command=command,
            args=list(args),
            backend=eff_backend,
            shell=shell,
            workspace=str(workspace),
            proc=proc,
            job_obj=job_obj,
            secret_values=secret_values,
            created_at=now,
            last_output_at=now,
            last_access_at=now,
            hard_timeout=float(hard_timeout) if hard_timeout is not None else None,
            idle_ttl_seconds=float(idle_ttl_seconds),
            stdout_buf=_StreamBuffer(max_bytes=max_buffer_bytes),
            stderr_buf=_StreamBuffer(max_bytes=max_buffer_bytes),
        )

        t_out = threading.Thread(target=self._pump_stream, args=(mp, proc.stdout, mp.stdout_buf), daemon=True)
        t_err = threading.Thread(target=self._pump_stream, args=(mp, proc.stderr, mp.stderr_buf), daemon=True)
        t_wait = threading.Thread(target=self._watch_exit, args=(mp,), daemon=True)
        mp.threads = [t_out, t_err, t_wait]
        t_out.start()
        t_err.start()
        t_wait.start()

        with self._lock:
            self._processes[pid] = mp

        reason = self._wait_for_output_or_exit(mp, 0, 0, wait_timeout, output_idle_seconds)
        return self._snapshot(mp, 0, 0, max_buffer_bytes, reason)

    def read(
        self,
        *,
        process_id: str,
        owner_session: str = "default",
        stdout_cursor: int = 0,
        stderr_cursor: int = 0,
        wait_timeout: float = DEFAULT_WAIT_TIMEOUT_SECONDS,
        output_idle_seconds: float = 0.2,
        max_bytes: int = 65_536,
    ) -> Dict[str, Any]:
        try:
            mp = self._get_owned(process_id, owner_session)
        except (KeyError, PermissionError) as exc:
            return {"isError": True, "status": "error", "error": str(exc)}
        reason = self._wait_for_output_or_exit(mp, stdout_cursor, stderr_cursor, wait_timeout, output_idle_seconds)
        return self._snapshot(mp, stdout_cursor, stderr_cursor, max_bytes, reason)

    def write(
        self,
        *,
        process_id: str,
        owner_session: str = "default",
        input_text: str = "",
        eof: bool = False,
        ctrl_c: bool = False,
        wait_timeout: float = DEFAULT_WAIT_TIMEOUT_SECONDS,
        output_idle_seconds: float = 0.2,
        max_bytes: int = 65_536,
    ) -> Dict[str, Any]:
        try:
            mp = self._get_owned(process_id, owner_session)
        except (KeyError, PermissionError) as exc:
            return {"isError": True, "status": "error", "error": str(exc)}

        with mp.cond:
            pre_out = mp.stdout_buf.total_written
            pre_err = mp.stderr_buf.total_written
            if mp.status != "running":
                return {
                    **self._snapshot(mp, pre_out, pre_err, max_bytes, mp.status),
                    "written": False,
                    "error": f"Process is already {mp.status}.",
                }

        if ctrl_c:
            if sys.platform == "win32":
                return {
                    **self._snapshot(mp, pre_out, pre_err, max_bytes, "interrupt_unavailable"),
                    "isError": True,
                    "written": False,
                    "interrupt_delivered": False,
                    "error": (
                        "Ctrl+C cannot be delivered reliably to a Windows pipe-backed process. "
                        "The pipe backend has no console input; use terminal_stop to terminate it. "
                        "Console-interrupt support requires a ConPTY/console backend."
                    ),
                }
            try:
                getpgid = getattr(os, "getpgid")
                killpg = getattr(os, "killpg")
                killpg(getpgid(mp.proc.pid), signal.SIGINT)
            except Exception as exc:
                return {
                    **self._snapshot(mp, pre_out, pre_err, max_bytes, "interrupt_failed"),
                    "isError": True,
                    "written": False,
                    "interrupt_delivered": False,
                    "error": f"Failed to deliver Ctrl+C to process: {exc}",
                }
        elif input_text:
            if mp.stdin_closed or mp.proc.stdin is None:
                return {"isError": True, "status": "error", "error": "Process stdin is already closed."}
            try:
                mp.proc.stdin.write(input_text.encode("utf-8"))
                mp.proc.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                return {"isError": True, "status": "error", "error": f"Failed to write to stdin: {exc}"}

        if eof and not mp.stdin_closed and mp.proc.stdin is not None:
            try:
                mp.proc.stdin.close()
            except Exception:
                pass
            with mp.cond:
                mp.stdin_closed = True

        reason = self._wait_for_output_or_exit(mp, pre_out, pre_err, wait_timeout, output_idle_seconds)
        snap = self._snapshot(mp, pre_out, pre_err, max_bytes, reason)
        snap["written"] = bool(input_text or ctrl_c or eof)
        if ctrl_c:
            snap["interrupt_delivered"] = True
        return snap

    def status(
        self,
        *,
        process_id: str,
        owner_session: str = "default",
    ) -> Dict[str, Any]:
        try:
            mp = self._get_owned(process_id, owner_session)
        except (KeyError, PermissionError) as exc:
            return {"isError": True, "status": "error", "error": str(exc)}
        with mp.cond:
            now = time.monotonic()
            return {
                "process_id": mp.process_id,
                "status": mp.status,
                "backend": mp.backend,
                "command": mp.command,
                "args": list(mp.args),
                "workspace": mp.workspace,
                "exit_code": mp.exit_code,
                "stdin_closed": mp.stdin_closed,
                "uptime_seconds": round(max(0.0, now - mp.created_at), 2),
                "output_idle_ms": round(max(0.0, (now - mp.last_output_at) * 1000.0), 1),
                "stdout_cursor": mp.stdout_buf.total_written,
                "stderr_cursor": mp.stderr_buf.total_written,
            }

    def stop(
        self,
        *,
        process_id: str,
        owner_session: str = "default",
    ) -> Dict[str, Any]:
        try:
            mp = self._get_owned(process_id, owner_session)
        except (KeyError, PermissionError) as exc:
            return {"isError": True, "status": "error", "error": str(exc)}
        self._stop_managed_process(mp, status="terminated")
        return {
            "process_id": mp.process_id,
            "status": mp.status,
            "exit_code": mp.exit_code,
            "stopped": True,
        }

    def shutdown_all(self) -> None:
        with self._lock:
            self._shutting_down = True
            procs = list(self._processes.values())
            self._processes.clear()
        for mp in procs:
            if mp.status == "running":
                self._stop_managed_process(mp, status="terminated")

PROCESS_MANAGER = ProcessManager()
