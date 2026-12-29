"""
Bounded foreground command and multi-step execution engine for Workspace Terminal MCP.
Guarantees separate stdout/stderr capture, UTF-8 replacement decoding, output bounds,
timeout enforcement, and orphan-free process-tree termination.
"""

import os
import re
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Dict, List, Optional, Sequence, Tuple, cast

from .shells import (
    ShellAdapter,
    resolve_executable,
)

DEFAULT_TIMEOUT_SECONDS = 120.0
MAX_TIMEOUT_SECONDS = 600.0
DEFAULT_MAX_OUTPUT_BYTES = 65_536
MAX_ALLOWED_OUTPUT_BYTES = 1_048_576  # 1 MiB cap per stream
SECRET_ENV_NAME_PATTERN = re.compile(
    r"(?i)(?:^|[^a-z0-9])(?:password|passwd|secret|token|authkey|private[_-]?key|"
    r"api[_-]?key|credential|access[_-]?key|ssh[_-]?key)(?:$|[^a-z0-9])"
)


def _redact_text(text: str, extra_secrets: Sequence[str] = ()) -> str:
    """Redact known secrets and configured env values from diagnostic text."""
    out = text
    try:
        from mcp_win_stdio.core.audit import redact_secrets

        out = redact_secrets(out)
    except Exception:
        pass
    for secret in extra_secrets:
        if secret and secret in out:
            out = out.replace(secret, "******")
    return out


def _read_stream_bounded(stream: Any, max_bytes: int) -> Tuple[bytes, bool, int]:
    """Read a binary pipe stream up to max_bytes, draining excess and counting total bytes."""
    chunks: List[bytes] = []
    collected = 0
    total_bytes = 0
    truncated = False
    try:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                break
            total_bytes += len(chunk)
            if collected < max_bytes:
                remaining = max_bytes - collected
                if len(chunk) > remaining:
                    chunks.append(chunk[:remaining])
                    collected += remaining
                    truncated = True
                else:
                    chunks.append(chunk)
                    collected += len(chunk)
            else:
                truncated = True
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass
    return b"".join(chunks), truncated, total_bytes


def _decode_utf8_safe(data: bytes, truncated: bool) -> str:
    """Decode UTF-8 bytes without splitting a trailing multibyte sequence on truncation."""
    if not data:
        return ""
    if truncated:
        # Trim up to 3 trailing bytes if they form an incomplete UTF-8 sequence at the cut boundary.
        for trim in range(min(3, len(data))):
            candidate = data[: len(data) - trim] if trim else data
            try:
                return candidate.decode("utf-8")
            except UnicodeDecodeError as exc:
                if exc.start >= len(candidate) - 3 and exc.end == len(candidate):
                    continue
                break
    return data.decode("utf-8", errors="replace")


def _terminate_process_tree(proc: subprocess.Popen[Any], job_obj: Any = None) -> None:
    """Terminate a process and all of its descendants cleanly on Windows and POSIX."""
    if job_obj is not None:
        try:
            job_obj.terminate(exit_code=1)
        except Exception:
            pass

    if proc.poll() is not None:
        if job_obj is not None:
            try:
                job_obj.close()
            except Exception:
                pass
        return

    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except Exception:
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            pass

    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=5)
    except Exception:
        pass

    if job_obj is not None:
        try:
            job_obj.close()
        except Exception:
            pass


@dataclass
class StepSpec:
    """Normalized specification for a single terminal command step."""

    command: str
    args: List[str]
    shell: bool = False
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
    stdin: Optional[str] = None
    workspace: Optional[Path] = None
    env: Optional[Dict[str, str]] = None


def execute_single_command(
    *,
    step_index: int,
    spec: StepSpec,
    adapter: ShellAdapter,
    workspace: Path,
    env_overrides: Dict[str, str],
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
) -> Dict[str, Any]:
    """Execute a single bounded foreground command and return structured step results."""
    timeout = max(0.1, min(float(spec.timeout_seconds), MAX_TIMEOUT_SECONDS))
    output_limit = max(1024, min(max_output_bytes, MAX_ALLOWED_OUTPUT_BYTES))

    effective_workspace = spec.workspace or workspace
    effective_env_overrides = dict(env_overrides)
    if spec.env:
        effective_env_overrides.update(spec.env)
    secret_values = [
        value for key, value in effective_env_overrides.items() if value and SECRET_ENV_NAME_PATTERN.search(key)
    ]
    start = time.perf_counter()

    try:
        if spec.shell:
            argv = adapter.build_shell_command(spec.command, spec.args)
        else:
            resolved_exe = resolve_executable(spec.command, effective_workspace, adapter.name)
            argv = adapter.build_direct_command(resolved_exe, spec.args)
    except (FileNotFoundError, ValueError, PermissionError) as exc:
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "index": step_index,
            "command": spec.command,
            "args": list(spec.args),
            "exit_code": None,
            "success": False,
            "stdout": "",
            "stderr": _redact_text(str(exc), secret_values),
            "duration_ms": duration_ms,
            "truncated": False,
            "skipped": False,
            "skip_reason": None,
            "error": _redact_text(str(exc), secret_values),
        }

    run_env = os.environ.copy()
    run_env.update(effective_env_overrides)

    popen_kwargs: Dict[str, Any] = {
        "cwd": str(effective_workspace),
        "env": run_env,
        "stdin": subprocess.PIPE if spec.stdin is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "shell": False,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200
        )
    else:
        popen_kwargs["start_new_session"] = True

    job_obj = None
    if sys.platform == "win32":
        try:
            from mcp_win_stdio.core.hub.win32_job import Win32JobObject

            candidate_job = Win32JobObject()
            if candidate_job.is_supported and candidate_job.handle is not None:
                job_obj = candidate_job
        except Exception:
            job_obj = None

    stdout_result: List[Tuple[bytes, bool, int]] = []
    stderr_result: List[Tuple[bytes, bool, int]] = []

    try:
        proc = subprocess.Popen(argv, **popen_kwargs)
    except OSError as exc:
        if job_obj is not None:
            try:
                job_obj.close()
            except Exception:
                pass
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        err_msg = _redact_text(f"Failed to launch '{spec.command}': {exc}", secret_values)
        return {
            "index": step_index,
            "command": spec.command,
            "args": list(spec.args),
            "exit_code": None,
            "success": False,
            "stdout": "",
            "stderr": err_msg,
            "duration_ms": duration_ms,
            "truncated": False,
            "skipped": False,
            "skip_reason": None,
            "error": err_msg,
        }

    if job_obj is not None:
        try:
            job_obj.assign_process(proc)
        except Exception:
            pass

    t_out = threading.Thread(
        target=lambda: stdout_result.append(_read_stream_bounded(proc.stdout, output_limit)),
        daemon=True,
    )
    t_err = threading.Thread(
        target=lambda: stderr_result.append(_read_stream_bounded(proc.stderr, output_limit)),
        daemon=True,
    )
    if spec.stdin is not None and proc.stdin is not None:
        def _feed_stdin() -> None:
            try:
                cast(IO[bytes], proc.stdin).write(spec.stdin.encode("utf-8"))
                proc.stdin.flush()
            except Exception:
                pass
            finally:
                try:
                    proc.stdin.close()
                except Exception:
                    pass

        threading.Thread(target=_feed_stdin, daemon=True).start()

    t_out.start()
    t_err.start()

    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        _terminate_process_tree(proc, job_obj=job_obj)
    finally:
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)
        if job_obj is not None:
            try:
                job_obj.close()
            except Exception:
                pass

    duration_ms = round((time.perf_counter() - start) * 1000, 2)

    out_bytes, out_trunc, out_total = stdout_result[0] if stdout_result else (b"", False, 0)
    err_bytes, err_trunc, err_total = stderr_result[0] if stderr_result else (b"", False, 0)

    stdout_text = _decode_utf8_safe(out_bytes, out_trunc)
    stderr_text = _decode_utf8_safe(err_bytes, err_trunc)
    stdout_text = _redact_text(stdout_text, secret_values)
    stderr_text = _redact_text(stderr_text, secret_values)

    truncation_parts: List[str] = []
    if out_trunc:
        truncation_parts.append(f"stdout {out_total} -> {len(out_bytes)} bytes")
    if err_trunc:
        truncation_parts.append(f"stderr {err_total} -> {len(err_bytes)} bytes")
    trunc_meta: Dict[str, Any] = {
        "truncated": out_trunc or err_trunc,
        "max_output_bytes": output_limit,
    }
    if out_trunc or err_trunc:
        trunc_meta["original_bytes"] = {"stdout": out_total, "stderr": err_total}
        trunc_meta["truncation_notice"] = (
            f"Output truncated at max_output_bytes={output_limit} ({', '.join(truncation_parts)})."
        )

    if timed_out:
        timeout_msg = f"Command timed out after {timeout:.1f}s and process tree was terminated."
        stderr_text = f"{stderr_text}\n{timeout_msg}".strip() if stderr_text else timeout_msg
        return {
            "index": step_index,
            "command": spec.command,
            "args": list(spec.args),
            "exit_code": None,
            "success": False,
            "stdout": stdout_text,
            "stderr": stderr_text,
            "duration_ms": duration_ms,
            **trunc_meta,
            "skipped": False,
            "skip_reason": None,
            "timed_out": True,
            "error": timeout_msg,
        }

    exit_code = proc.returncode
    return {
        "index": step_index,
        "command": spec.command,
        "args": list(spec.args),
        "exit_code": exit_code,
        "success": exit_code == 0,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "duration_ms": duration_ms,
        **trunc_meta,
        "skipped": False,
        "skip_reason": None,
    }


def execute_steps(
    *,
    steps: Sequence[StepSpec],
    adapter: ShellAdapter,
    workspace: Path,
    env_overrides: Dict[str, str],
    continue_on_error: bool = False,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
) -> Dict[str, Any]:
    """Execute one or more command steps sequentially with fail-fast or continue-on-error semantics."""
    results: List[Dict[str, Any]] = []
    failed_index: Optional[int] = None
    executed_count = 0
    failed_count = 0
    skipped_count = 0

    for idx, spec in enumerate(steps):
        if failed_index is not None and not continue_on_error:
            skipped_count += 1
            results.append(
                {
                    "index": idx,
                    "command": spec.command,
                    "args": list(spec.args),
                    "exit_code": None,
                    "success": False,
                    "stdout": "",
                    "stderr": "",
                    "duration_ms": 0.0,
                    "truncated": False,
                    "skipped": True,
                    "skip_reason": f"Skipped because step {failed_index} failed.",
                }
            )
            continue

        step_res = execute_single_command(
            step_index=idx,
            spec=spec,
            adapter=adapter,
            workspace=workspace,
            env_overrides=env_overrides,
            max_output_bytes=max_output_bytes,
        )
        executed_count += 1
        results.append(step_res)
        if not step_res["success"]:
            failed_count += 1
            if failed_index is None:
                failed_index = idx

    overall_success = failed_count == 0
    return {
        "status": "success" if overall_success else "error",
        "success": overall_success,
        "workspace": str(workspace),
        "shell_type": adapter.name,
        "total_steps": len(steps),
        "executed_steps": executed_count,
        "failed_steps": failed_count,
        "skipped_steps": skipped_count,
        "steps": results,
    }
