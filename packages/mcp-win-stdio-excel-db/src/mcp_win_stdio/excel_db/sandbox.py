"""
OS-enforced sandboxed execution for excel-db Python transformation scripts (SEC-03).

Security guarantees:
- User-supplied python_script NEVER runs via in-process exec() and NEVER falls back to
  an unrestricted subprocess. If no real OS-enforced isolation backend is available,
  execution fails closed by raising SandboxUnavailableError.
- Supported OS-enforced backends (selected via MWS_EXCEL_DB_SANDBOX_BACKEND):
  1. "docker": Hardened non-root container with --network=none, --read-only rootfs,
     --cap-drop=ALL, --security-opt=no-new-privileges:true, --pids-limit, --memory,
     --cpus, --tmpfs /tmp, stripped environment, and only the single ephemeral job
     scratch directory mounted at /work. Never auto-pulls images.
  2. "appcontainer" (Windows): Zero-capability AppContainer profile (blocks network and
     host filesystem access outside explicitly granted ACLs) combined with a Win32 Job
     Object enforcing ActiveProcessLimit=1, ProcessMemoryLimit, JobMemoryLimit,
     PerProcessUserTimeLimit, KILL_ON_JOB_CLOSE, DIE_ON_UNHANDLED_EXCEPTION, and
     JOB_OBJECT_UILIMIT_ALL, plus a stripped environment block. Never silently modifies
     global system/Python ACLs; if launching fails (e.g. missing RX ACL), fails closed.
- Safe IPC: DataFrames are exchanged using CSV + JSON manifest files (never pickle).
  Host output ingestion strictly verifies path containment, rejects symlinks/reparse
  points, and enforces bounded table count and byte limits.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd

_MAX_OUTPUT_TABLES = 32
_MAX_OUTPUT_BYTES = 128 * 1024 * 1024  # 128 MiB
_MAX_MANIFEST_BYTES = 1 * 1024 * 1024  # 1 MiB
_DEFAULT_TIMEOUT_SECONDS = 30.0
_DEFAULT_MEMORY_LIMIT_MB = 512
_DEFAULT_PIDS_LIMIT = 64
_SAFE_NAME_RE = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_APPCONTAINER_NAME = "mws.excel_db.sandbox"


class SandboxError(RuntimeError):
    """Base error for sandboxed Python execution failures."""


class SandboxUnavailableError(SandboxError):
    """Raised when no OS-enforced isolation backend is available (fail-closed)."""


class SandboxTimeoutError(SandboxError):
    """Raised when a sandboxed transformation script exceeds its execution timeout."""


@dataclass(frozen=True)
class SandboxLimits:
    timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS
    memory_limit_mb: int = _DEFAULT_MEMORY_LIMIT_MB
    cpu_cores: float = 1.0
    pids_limit: int = _DEFAULT_PIDS_LIMIT
    max_output_tables: int = _MAX_OUTPUT_TABLES
    max_output_bytes: int = _MAX_OUTPUT_BYTES


# Standalone worker executed strictly inside the OS isolation boundary.
# Uses only stdlib + pandas/numpy/math/datetime and CSV/JSON IPC (never pickle).
_WORKER_SCRIPT = r'''
import datetime
import json
import math
import pathlib
import sys
import traceback

import numpy as np
import pandas as pd


def _main():
    work_dir = pathlib.Path(sys.argv[1]).resolve()
    spec_path = work_dir / "job_spec.json"
    out_manifest_path = work_dir / "output_manifest.json"
    out_dir = work_dir / "outputs"
    out_dir.mkdir(parents=True, exist_ok=True)

    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    script = spec["python_script"]
    targets = spec.get("targets", [])
    source_files = spec.get("sources", {})
    max_tables = int(spec.get("max_output_tables", 32))
    max_bytes = int(spec.get("max_output_bytes", 134217728))

    loaded_sources = {}
    for s_name, rel_csv in source_files.items():
        csv_path = (work_dir / rel_csv).resolve()
        if not csv_path.is_relative_to(work_dir) or not csv_path.is_file():
            raise ValueError(f"Invalid source file reference for '{s_name}'.")
        loaded_sources[s_name] = pd.read_csv(csv_path)

    exec_scope = {
        "pd": pd,
        "np": np,
        "datetime": datetime.datetime,
        "math": math,
        "sources": loaded_sources,
        **loaded_sources,
        "output_tables": {},
    }

    exec(compile(script, "<excel_db_sandbox>", "exec"), exec_scope)

    output_tables = exec_scope.get("output_tables")
    if not isinstance(output_tables, dict):
        output_tables = {}

    for tgt in targets:
        t_key = tgt.get("table_name_in_script")
        if t_key and t_key not in output_tables and t_key in exec_scope:
            val = exec_scope[t_key]
            if isinstance(val, pd.DataFrame):
                output_tables[t_key] = val

    entries = {}
    total_bytes = 0
    for idx, (t_name, df_val) in enumerate(output_tables.items()):
        if idx >= max_tables:
            raise ValueError(f"Output table count exceeds limit ({max_tables}).")
        if not isinstance(df_val, pd.DataFrame):
            continue
        file_name = f"table_{idx}.csv"
        out_csv = out_dir / file_name
        df_val.to_csv(out_csv, index=False)
        size = out_csv.stat().st_size
        total_bytes += size
        if total_bytes > max_bytes:
            raise ValueError(f"Output data size exceeds limit ({max_bytes} bytes).")
        entries[str(t_name)] = f"outputs/{file_name}"

    out_manifest_path.write_text(
        json.dumps({"status": "ok", "tables": entries}),
        encoding="utf-8",
    )


if __name__ == "__main__":
    try:
        _main()
    except Exception as exc:
        work_dir = pathlib.Path(sys.argv[1]).resolve()
        err_path = work_dir / "output_manifest.json"
        err_payload = {
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(limit=5),
        }
        try:
            err_path.write_text(json.dumps(err_payload), encoding="utf-8")
        except Exception:
            pass
        sys.exit(1)
'''


def _is_pipeline_enabled() -> bool:
    raw = os.environ.get("MWS_EXCEL_DB_ALLOW_PYTHON_PIPELINE", "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def _safe_filename(prefix: str, idx: int) -> str:
    return f"{prefix}_{idx}.csv"


def _is_symlink_or_reparse(path: Path) -> bool:
    """Detect symlinks and Windows junctions/reparse points."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool(file_attrs & reparse_flag)


def _stage_job_inputs(
    work_dir: Path,
    loaded_sources: Dict[str, pd.DataFrame],
    python_script: str,
    targets: Sequence[Dict[str, Any]],
    limits: SandboxLimits,
) -> None:
    """Serialize input DataFrames and job metadata into the ephemeral job directory using CSV + JSON."""
    inputs_dir = work_dir / "inputs"
    inputs_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "outputs").mkdir(parents=True, exist_ok=True)

    source_map: Dict[str, str] = {}
    for idx, (s_name, df) in enumerate(loaded_sources.items()):
        rel = f"inputs/{_safe_filename('source', idx)}"
        df.to_csv(work_dir / rel, index=False)
        source_map[str(s_name)] = rel

    spec = {
        "python_script": python_script,
        "targets": list(targets),
        "sources": source_map,
        "max_output_tables": limits.max_output_tables,
        "max_output_bytes": limits.max_output_bytes,
    }
    (work_dir / "job_spec.json").write_text(json.dumps(spec), encoding="utf-8")
    (work_dir / "_worker.py").write_text(_WORKER_SCRIPT, encoding="utf-8")


def _read_job_outputs(work_dir: Path, limits: SandboxLimits) -> Dict[str, pd.DataFrame]:
    """Strictly validate and load output CSVs from the ephemeral job directory."""
    resolved_root = work_dir.resolve()
    manifest_path = work_dir / "output_manifest.json"
    if not manifest_path.exists() or _is_symlink_or_reparse(manifest_path):
        raise SandboxError("Sandboxed worker did not produce a valid output_manifest.json.")

    if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
        raise SandboxError("Sandboxed worker output manifest exceeds size limit.")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise SandboxError("Invalid output manifest structure from sandboxed worker.")

    if manifest.get("status") != "ok":
        err_msg = str(manifest.get("error") or "Unknown worker error")
        raise SandboxError(f"Error executing python_script in isolated sandbox: {err_msg}")

    tables_spec = manifest.get("tables")
    if not isinstance(tables_spec, dict):
        raise SandboxError("Invalid 'tables' mapping in sandbox output manifest.")
    if len(tables_spec) > limits.max_output_tables:
        raise SandboxError(f"Sandbox returned too many output tables ({len(tables_spec)} > {limits.max_output_tables}).")

    results: Dict[str, pd.DataFrame] = {}
    total_bytes = 0
    outputs_root = (resolved_root / "outputs").resolve()
    for t_name, rel_path in tables_spec.items():
        if not isinstance(t_name, str) or not isinstance(rel_path, str):
            raise SandboxError("Invalid table entry in sandbox output manifest.")
        if rel_path.startswith(("/", "\\")) or ".." in Path(rel_path).parts:
            raise SandboxError(f"Path traversal rejected in sandbox output manifest: {rel_path!r}")
        candidate = resolved_root / rel_path
        if _is_symlink_or_reparse(candidate):
            raise SandboxError(f"Symlink/reparse point rejected in sandbox output: {rel_path!r}")
        resolved_csv = candidate.resolve()
        if not resolved_csv.is_relative_to(outputs_root) or not resolved_csv.is_file():
            raise SandboxError(f"Sandbox output path escaped job output directory: {rel_path!r}")
        size = resolved_csv.stat().st_size
        total_bytes += size
        if total_bytes > limits.max_output_bytes:
            raise SandboxError(f"Sandbox output exceeds maximum byte limit ({limits.max_output_bytes}).")
        results[t_name] = pd.read_csv(resolved_csv)

    return results


def _docker_image_available(docker_bin: str, image: str) -> bool:
    """Return True only if the requested image already exists locally (never auto-pulls)."""
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        return res.returncode == 0
    except Exception:
        return False


def _build_docker_command(
    docker_bin: str,
    container_name: str,
    image: str,
    work_dir: Path,
    limits: SandboxLimits,
) -> List[str]:
    """Build hardened Docker run command with zero network, read-only rootfs, and strict limits."""
    mem_flag = f"{max(64, int(limits.memory_limit_mb))}m"
    return [
        docker_bin,
        "run",
        "--rm",
        f"--name={container_name}",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges:true",
        f"--pids-limit={max(16, int(limits.pids_limit))}",
        f"--memory={mem_flag}",
        f"--memory-swap={mem_flag}",
        f"--cpus={max(0.1, float(limits.cpu_cores))}",
        "--user=65534:65534",
        "--tmpfs=/tmp:rw,noexec,nosuid,size=64m",
        "--env=PYTHONDONTWRITEBYTECODE=1",
        "--env=PYTHONNOUSERSITE=1",
        "--env=HOME=/tmp",
        "--workdir=/work",
        f"--mount=type=bind,source={str(work_dir.resolve())},target=/work,rw",
        image,
        "python",
        "-I",
        "/work/_worker.py",
        "/work",
    ]


def _run_docker_backend(work_dir: Path, limits: SandboxLimits, image: str) -> None:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        raise SandboxUnavailableError("Docker CLI not found in PATH.")
    if not _docker_image_available(docker_bin, image):
        raise SandboxUnavailableError(
            f"Docker sandbox image '{image}' is not present locally (auto-pull is disabled). "
            f"Pull or build an image with pandas/numpy and set MWS_EXCEL_DB_SANDBOX_IMAGE."
        )

    container_name = f"mws_excel_db_{uuid.uuid4().hex[:12]}"
    cmd = _build_docker_command(docker_bin, container_name, image, work_dir, limits)
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=limits.timeout_seconds,
            env={"PATH": os.environ.get("PATH", ""), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")},
        )
    except subprocess.TimeoutExpired as exc:
        try:
            subprocess.run([docker_bin, "kill", container_name], capture_output=True, timeout=5.0)
        except Exception:
            pass
        try:
            subprocess.run([docker_bin, "rm", "-f", container_name], capture_output=True, timeout=5.0)
        except Exception:
            pass
        raise SandboxTimeoutError(
            f"Sandboxed python_script exceeded timeout ({limits.timeout_seconds}s) and container was terminated."
        ) from exc

    if proc.returncode != 0 and not (work_dir / "output_manifest.json").exists():
        stderr_snippet = (proc.stderr or "").strip()[:400]
        raise SandboxError(
            f"Docker sandbox exited with code {proc.returncode}: {stderr_snippet or 'no stderr output'}"
        )


def _create_hardened_win32_job(limits: SandboxLimits) -> Any:
    """Create a Win32 Job Object enforcing strict process, memory, CPU, and UI limits."""
    import ctypes
    from ctypes import wintypes

    JOB_OBJECT_LIMIT_WORKINGSET = 0x00000001
    JOB_OBJECT_LIMIT_PROCESS_TIME = 0x00000002
    JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
    JOB_OBJECT_LIMIT_PROCESS_MEMORY = 0x00000100
    JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
    JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x00000400
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    JobObjectBasicUIRestrictions = 4
    JobObjectExtendedLimitInformation = 9
    JOB_OBJECT_UILIMIT_ALL = 0x000000FF

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
        )]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryLimit", ctypes.c_size_t),
            ("PeakJobMemoryLimit", ctypes.c_size_t),
        ]

    class JOBOBJECT_BASIC_UI_RESTRICTIONS(ctypes.Structure):
        _fields_ = [("UIRestrictionsClass", wintypes.DWORD)]

    k32 = ctypes.windll.kernel32
    k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
    k32.SetInformationJobObject.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    handle = k32.CreateJobObjectW(None, None)
    if not handle:
        raise SandboxUnavailableError(f"CreateJobObjectW failed (err={ctypes.GetLastError()}).")

    mem_bytes = max(64, int(limits.memory_limit_mb)) * 1024 * 1024
    # PerProcessUserTimeLimit is in 100-nanosecond intervals.
    cpu_100ns = int(max(1.0, float(limits.timeout_seconds)) * 10_000_000)

    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION
        | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
        | JOB_OBJECT_LIMIT_PROCESS_MEMORY
        | JOB_OBJECT_LIMIT_JOB_MEMORY
        | JOB_OBJECT_LIMIT_PROCESS_TIME
    )
    info.BasicLimitInformation.ActiveProcessLimit = 1
    info.BasicLimitInformation.PerProcessUserTimeLimit = cpu_100ns
    info.ProcessMemoryLimit = mem_bytes
    info.JobMemoryLimit = mem_bytes

    ok = k32.SetInformationJobObject(
        handle, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info)
    )
    if not ok:
        err = ctypes.GetLastError()
        k32.CloseHandle(handle)
        raise SandboxUnavailableError(f"SetInformationJobObject(ExtendedLimit) failed (err={err}).")

    ui = JOBOBJECT_BASIC_UI_RESTRICTIONS()
    ui.UIRestrictionsClass = JOB_OBJECT_UILIMIT_ALL
    ok_ui = k32.SetInformationJobObject(
        handle, JobObjectBasicUIRestrictions, ctypes.byref(ui), ctypes.sizeof(ui)
    )
    if not ok_ui:
        err = ctypes.GetLastError()
        k32.CloseHandle(handle)
        raise SandboxUnavailableError(f"SetInformationJobObject(UIRestrictions) failed (err={err}).")

    return handle


def _grant_appcontainer_dir_access(dir_path: Path, appcontainer_sid: Any) -> None:
    """Grant Modify/RX access ONLY on the single ephemeral job scratch directory."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.windll.advapi32
    k32 = ctypes.windll.kernel32

    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.SetEntriesInAclW.argtypes = [
        wintypes.ULONG, wintypes.LPVOID, wintypes.LPVOID, ctypes.POINTER(wintypes.LPVOID),
    ]
    advapi32.SetEntriesInAclW.restype = wintypes.DWORD
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    k32.LocalFree.argtypes = [wintypes.HLOCAL]
    k32.LocalFree.restype = wintypes.HLOCAL

    SE_FILE_OBJECT = 1
    DACL_SECURITY_INFORMATION = 0x00000004
    SET_ACCESS = 2
    SUB_CONTAINERS_AND_OBJECTS_INHERIT = 0x3
    NO_MULTIPLE_TRUSTEE = 0
    TRUSTEE_IS_SID = 0
    TRUSTEE_IS_UNKNOWN = 0
    FILE_GENERIC_ALL_RWX = 0x001301BF  # Modify (R+W+X+D) without ownership/DACL write

    class TRUSTEE_W(ctypes.Structure):
        _fields_ = [
            ("pMultipleTrustee", wintypes.LPVOID),
            ("MultipleTrusteeOperation", wintypes.DWORD),
            ("TrusteeForm", wintypes.DWORD),
            ("TrusteeType", wintypes.DWORD),
            ("ptstrName", wintypes.LPVOID),
        ]

    class EXPLICIT_ACCESS_W(ctypes.Structure):
        _fields_ = [
            ("grfAccessPermissions", wintypes.DWORD),
            ("grfAccessMode", wintypes.DWORD),
            ("grfInheritance", wintypes.DWORD),
            ("Trustee", TRUSTEE_W),
        ]

    old_dacl = wintypes.LPVOID()
    sec_desc = wintypes.LPVOID()
    rc = advapi32.GetNamedSecurityInfoW(
        str(dir_path),
        SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(old_dacl),
        None,
        ctypes.byref(sec_desc),
    )
    if rc != 0:
        raise SandboxUnavailableError(f"GetNamedSecurityInfoW failed for job scratch dir (err={rc}).")

    try:
        ea = EXPLICIT_ACCESS_W()
        ea.grfAccessPermissions = FILE_GENERIC_ALL_RWX
        ea.grfAccessMode = SET_ACCESS
        ea.grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT
        ea.Trustee.pMultipleTrustee = None
        ea.Trustee.MultipleTrusteeOperation = NO_MULTIPLE_TRUSTEE
        ea.Trustee.TrusteeForm = TRUSTEE_IS_SID
        ea.Trustee.TrusteeType = TRUSTEE_IS_UNKNOWN
        ea.Trustee.ptstrName = appcontainer_sid

        new_dacl = wintypes.LPVOID()
        rc = advapi32.SetEntriesInAclW(1, ctypes.byref(ea), old_dacl, ctypes.byref(new_dacl))
        if rc != 0:
            raise SandboxUnavailableError(f"SetEntriesInAclW failed for job scratch dir (err={rc}).")
        try:
            rc = advapi32.SetNamedSecurityInfoW(
                str(dir_path),
                SE_FILE_OBJECT,
                DACL_SECURITY_INFORMATION,
                None,
                None,
                new_dacl,
                None,
            )
            if rc != 0:
                raise SandboxUnavailableError(f"SetNamedSecurityInfoW failed for job scratch dir (err={rc}).")
        finally:
            if new_dacl:
                k32.LocalFree(new_dacl)
    finally:
        if sec_desc:
            k32.LocalFree(sec_desc)


def _run_appcontainer_backend(work_dir: Path, limits: SandboxLimits) -> None:
    """
    Launch Python worker inside a zero-capability Windows AppContainer bound to a hardened
    Win32 Job Object. Fails closed if the Python runtime is not readable by the AppContainer.
    """
    if sys.platform != "win32":
        raise SandboxUnavailableError("Windows AppContainer backend is only available on win32.")

    import ctypes
    from ctypes import wintypes

    userenv = ctypes.windll.userenv
    advapi32 = ctypes.windll.advapi32
    k32 = ctypes.windll.kernel32

    # Explicit 64-bit safe ctypes signatures for pointer/handle integrity.
    userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [
        wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID),
    ]
    userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    userenv.CreateAppContainerProfile.argtypes = [
        wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID),
    ]
    userenv.CreateAppContainerProfile.restype = ctypes.c_long
    advapi32.FreeSid.argtypes = [wintypes.LPVOID]
    advapi32.FreeSid.restype = wintypes.LPVOID
    k32.InitializeProcThreadAttributeList.argtypes = [
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
    ]
    k32.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    k32.UpdateProcThreadAttribute.argtypes = [
        wintypes.LPVOID, wintypes.DWORD, ctypes.c_size_t,
        wintypes.LPVOID, ctypes.c_size_t, wintypes.LPVOID, ctypes.POINTER(ctypes.c_size_t),
    ]
    k32.UpdateProcThreadAttribute.restype = wintypes.BOOL
    k32.DeleteProcThreadAttributeList.argtypes = [wintypes.LPVOID]
    k32.DeleteProcThreadAttributeList.restype = None
    k32.CreateProcessW.argtypes = [
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID,
        wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
        wintypes.LPVOID, wintypes.LPVOID,
    ]
    k32.CreateProcessW.restype = wintypes.BOOL
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.AssignProcessToJobObject.restype = wintypes.BOOL
    k32.ResumeThread.argtypes = [wintypes.HANDLE]
    k32.ResumeThread.restype = wintypes.DWORD
    k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.TerminateProcess.restype = wintypes.BOOL
    k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    k32.TerminateJobObject.restype = wintypes.BOOL
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.WaitForSingleObject.restype = wintypes.DWORD
    k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k32.GetExitCodeProcess.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
    EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    CREATE_SUSPENDED = 0x00000004
    CREATE_NO_WINDOW = 0x08000000
    CREATE_UNICODE_ENVIRONMENT = 0x00000400
    WAIT_TIMEOUT = 0x00000102

    class SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [
            ("AppContainerSid", wintypes.LPVOID),
            ("Capabilities", wintypes.LPVOID),
            ("CapabilityCount", wintypes.DWORD),
            ("Reserved", wintypes.DWORD),
        ]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("lpReserved", wintypes.LPWSTR),
            ("lpDesktop", wintypes.LPWSTR),
            ("lpTitle", wintypes.LPWSTR),
            ("dwX", wintypes.DWORD),
            ("dwY", wintypes.DWORD),
            ("dwXSize", wintypes.DWORD),
            ("dwYSize", wintypes.DWORD),
            ("dwXCountChars", wintypes.DWORD),
            ("dwYCountChars", wintypes.DWORD),
            ("dwFillAttribute", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("wShowWindow", wintypes.WORD),
            ("cbReserved2", wintypes.WORD),
            ("lpReserved2", ctypes.c_void_p),
            ("hStdInput", wintypes.HANDLE),
            ("hStdOutput", wintypes.HANDLE),
            ("hStdError", wintypes.HANDLE),
        ]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [
            ("StartupInfo", STARTUPINFOW),
            ("lpAttributeList", wintypes.LPVOID),
        ]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("hProcess", wintypes.HANDLE),
            ("hThread", wintypes.HANDLE),
            ("dwProcessId", wintypes.DWORD),
            ("dwThreadId", wintypes.DWORD),
        ]

    # Obtain or create zero-capability AppContainer SID.
    sid_ptr = wintypes.LPVOID()
    hr = userenv.DeriveAppContainerSidFromAppContainerName(_APPCONTAINER_NAME, ctypes.byref(sid_ptr))
    if hr != 0 or not sid_ptr:
        hr = userenv.CreateAppContainerProfile(
            _APPCONTAINER_NAME,
            "MWS Excel DB Sandbox",
            "Isolated zero-capability worker for excel-db transformations",
            None,
            0,
            ctypes.byref(sid_ptr),
        )
        if hr != 0 or not sid_ptr:
            raise SandboxUnavailableError(
                f"Failed to create/derive Windows AppContainer profile '{_APPCONTAINER_NAME}' (hr=0x{hr & 0xFFFFFFFF:08x})."
            )

    job_handle = None
    attr_buf = None
    attr_list_initialized = False
    proc_info = PROCESS_INFORMATION()

    try:
        _grant_appcontainer_dir_access(work_dir, sid_ptr)
        job_handle = _create_hardened_win32_job(limits)

        sec_caps = SECURITY_CAPABILITIES()
        sec_caps.AppContainerSid = sid_ptr
        sec_caps.Capabilities = None
        sec_caps.CapabilityCount = 0
        sec_caps.Reserved = 0

        attr_size = ctypes.c_size_t(0)
        k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(attr_size))
        attr_buf = ctypes.create_string_buffer(attr_size.value)
        if not k32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(attr_size)):
            raise SandboxUnavailableError(
                f"InitializeProcThreadAttributeList failed (err={ctypes.GetLastError()})."
            )
        attr_list_initialized = True

        if not k32.UpdateProcThreadAttribute(
            attr_buf,
            0,
            PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
            ctypes.byref(sec_caps),
            ctypes.sizeof(sec_caps),
            None,
            None,
        ):
            raise SandboxUnavailableError(
                f"UpdateProcThreadAttribute(SECURITY_CAPABILITIES) failed (err={ctypes.GetLastError()})."
            )

        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
        si.lpAttributeList = ctypes.cast(attr_buf, wintypes.LPVOID)

        # Stripped minimal environment (never leak parent secrets or DATABASE_URL).
        min_env = {
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", r"C:\Windows"),
            "TEMP": str(work_dir),
            "TMP": str(work_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONNOUSERSITE": "1",
        }
        env_block = "\0".join(f"{k}={v}" for k, v in sorted(min_env.items())) + "\0\0"
        env_buf = ctypes.create_unicode_buffer(env_block)

        cmd_line = subprocess.list2cmdline([
            sys.executable,
            "-I",
            str(work_dir / "_worker.py"),
            str(work_dir),
        ])
        cmd_buf = ctypes.create_unicode_buffer(cmd_line)

        creation_flags = (
            EXTENDED_STARTUPINFO_PRESENT
            | CREATE_SUSPENDED
            | CREATE_NO_WINDOW
            | CREATE_UNICODE_ENVIRONMENT
        )
        ok = k32.CreateProcessW(
            None,
            cmd_buf,
            None,
            None,
            False,
            creation_flags,
            env_buf,
            str(work_dir),
            ctypes.byref(si),
            ctypes.byref(proc_info),
        )
        if not ok:
            err = ctypes.GetLastError()
            raise SandboxUnavailableError(
                f"Windows AppContainer failed to launch Python worker (err={err}). "
                f"If err=5 (Access Denied), grant Read & Execute ACL on your Python runtime/venv to "
                f"AppContainer '{_APPCONTAINER_NAME}', or configure MWS_EXCEL_DB_SANDBOX_IMAGE with a "
                f"local Docker image containing pandas/numpy. Refusing to fall back to in-process exec()."
            )

        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        if not k32.AssignProcessToJobObject(job_handle, proc_info.hProcess):
            err = ctypes.GetLastError()
            k32.TerminateProcess(proc_info.hProcess, 1)
            raise SandboxUnavailableError(f"AssignProcessToJobObject failed for AppContainer worker (err={err}).")

        if k32.ResumeThread(proc_info.hThread) == 0xFFFFFFFF:
            err = ctypes.GetLastError()
            k32.TerminateJobObject(job_handle, 1)
            raise SandboxUnavailableError(f"ResumeThread failed for AppContainer worker (err={err}).")

        wait_ms = int(max(1.0, float(limits.timeout_seconds)) * 1000)
        wait_res = k32.WaitForSingleObject(proc_info.hProcess, wait_ms)
        if wait_res == WAIT_TIMEOUT:
            k32.TerminateJobObject(job_handle, 1)
            k32.WaitForSingleObject(proc_info.hProcess, 3000)
            raise SandboxTimeoutError(
                f"Sandboxed python_script exceeded timeout ({limits.timeout_seconds}s) and worker job was terminated."
            )

        exit_code = wintypes.DWORD(1)
        k32.GetExitCodeProcess(proc_info.hProcess, ctypes.byref(exit_code))
        if exit_code.value != 0 and not (work_dir / "output_manifest.json").exists():
            raise SandboxError(
                f"AppContainer Python worker exited with code {exit_code.value} without producing output manifest."
            )
    finally:
        if proc_info.hThread:
            k32.CloseHandle(proc_info.hThread)
        if proc_info.hProcess:
            k32.CloseHandle(proc_info.hProcess)
        if attr_list_initialized and attr_buf is not None:
            k32.DeleteProcThreadAttributeList(attr_buf)
        if job_handle:
            k32.CloseHandle(job_handle)
        if sid_ptr:
            advapi32.FreeSid(sid_ptr)


def run_sandboxed_python_transform(
    loaded_sources: Dict[str, pd.DataFrame],
    python_script: str,
    targets: Sequence[Dict[str, Any]],
    limits: Optional[SandboxLimits] = None,
) -> Dict[str, pd.DataFrame]:
    """
    Execute user-supplied python_script inside an OS-enforced isolation boundary.

    Fails closed (raises SandboxUnavailableError) if disabled or if no real OS isolation
    backend is available. Never falls back to in-process exec().
    """
    if not _is_pipeline_enabled():
        raise SandboxUnavailableError(
            "py_template_pipeline Python execution is disabled (MWS_EXCEL_DB_ALLOW_PYTHON_PIPELINE=0)."
        )

    if not isinstance(python_script, str):
        raise ValueError("python_script must be a string.")

    eff_limits = limits or SandboxLimits()
    backend_pref = os.environ.get("MWS_EXCEL_DB_SANDBOX_BACKEND", "auto").strip().lower()
    docker_image = os.environ.get("MWS_EXCEL_DB_SANDBOX_IMAGE", "python:3.12-slim").strip()

    if backend_pref not in ("auto", "docker", "appcontainer"):
        raise SandboxUnavailableError(
            f"Unsupported MWS_EXCEL_DB_SANDBOX_BACKEND '{backend_pref}'. Expected 'auto', 'docker', or 'appcontainer'."
        )

    work_dir = Path(tempfile.mkdtemp(prefix="mws_excel_db_job_")).resolve()
    try:
        _stage_job_inputs(work_dir, loaded_sources, python_script, targets, eff_limits)

        errors: List[str] = []
        executed = False

        if backend_pref in ("auto", "docker"):
            try:
                _run_docker_backend(work_dir, eff_limits, docker_image)
                executed = True
            except SandboxUnavailableError as exc:
                errors.append(f"docker: {exc}")
                if backend_pref == "docker":
                    raise

        if not executed and backend_pref in ("auto", "appcontainer"):
            try:
                _run_appcontainer_backend(work_dir, eff_limits)
                executed = True
            except SandboxUnavailableError as exc:
                errors.append(f"appcontainer: {exc}")
                if backend_pref == "appcontainer":
                    raise

        if not executed:
            raise SandboxUnavailableError(
                "No OS-enforced Python isolation backend is available; refusing to run python_script in-process. "
                + " | ".join(errors)
            )

        return _read_job_outputs(work_dir, eff_limits)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
