"""Crash-recovery staging prototype; test-only, never production code."""

from __future__ import annotations

import ctypes
import msvcrt
import os
import re
import subprocess
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

STAGING_NAME = ".mws-file-transfer-staging-v1"
LOCK_NAME = ".mws-file-transfer.lock"
MARKER_NAME = ".mws-owner"
MARKER_BYTES = b"MWS_FILE_BRIDGE_STAGING_V1\n"
STAGE_RE = re.compile(r"^transfer-[0-9a-f]{32}\.part$")
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
SE_DACL_PROTECTED = 0x1000
DACL_SECURITY_INFORMATION = 0x00000004

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
kernel32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
kernel32.GetFileAttributesW.restype = wintypes.DWORD
advapi32.GetFileSecurityW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetFileSecurityW.restype = wintypes.BOOL
advapi32.GetSecurityDescriptorControl.argtypes = [
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.WORD),
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetSecurityDescriptorControl.restype = wintypes.BOOL
kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]


class FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


def acquire_root_lock(root: Path):
    """Acquire the persistent per-root byte-range lock; process exit releases it."""
    lock_path = root / LOCK_NAME
    handle = lock_path.open("a+b")
    handle.seek(0)
    if lock_path.stat().st_size == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    try:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        return None
    return handle


def release_root_lock(handle) -> None:
    handle.seek(0)
    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    handle.close()


def is_reparse(path: Path) -> bool:
    attrs = kernel32.GetFileAttributesW(str(path))
    if attrs == 0xFFFFFFFF:
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)


def reparse_tag(path: Path) -> int:
    """Open the final component itself and retrieve its exact reparse tag."""
    handle = kernel32.CreateFileW(str(path), 0x80, 0x7, None, 3, 0x02000000 | 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info = FILE_ATTRIBUTE_TAG_INFO()
        if not kernel32.GetFileInformationByHandleEx(
            handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        if not info.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("expected a reparse point")
        return int(info.ReparseTag)
    finally:
        kernel32.CloseHandle(handle)


def protect_staging_dacl(staging: Path) -> None:
    account = os.environ.get("USERDOMAIN", "") + "\\" + os.environ["USERNAME"]
    subprocess.run(
        [
            "icacls.exe",
            str(staging),
            "/inheritance:r",
            "/grant:r",
            f"{account}:(OI)(CI)F",
            "NT AUTHORITY\\SYSTEM:(OI)(CI)F",
            "BUILTIN\\Administrators:(OI)(CI)F",
        ],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
    )


def staging_dacl_is_protected(staging: Path) -> bool:
    needed = wintypes.DWORD()
    advapi32.GetFileSecurityW(str(staging), DACL_SECURITY_INFORMATION, None, 0, ctypes.byref(needed))
    if not needed.value:
        raise ctypes.WinError(ctypes.get_last_error())
    descriptor = ctypes.create_string_buffer(needed.value)
    if not advapi32.GetFileSecurityW(
        str(staging), DACL_SECURITY_INFORMATION, descriptor, needed.value, ctypes.byref(needed)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    control = wintypes.WORD()
    revision = wintypes.DWORD()
    if not advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(control.value & SE_DACL_PROTECTED)


def prepare_staging(root: Path) -> Path:
    staging = root / STAGING_NAME
    staging.mkdir()
    protect_staging_dacl(staging)
    if not staging_dacl_is_protected(staging):
        raise RuntimeError("staging DACL is not protected from parent inheritance")
    marker = staging / MARKER_NAME
    with marker.open("xb") as stream:
        stream.write(MARKER_BYTES)
        stream.flush()
        os.fsync(stream.fileno())
    return staging


def recover_staging(root: Path) -> list[str]:
    """Test-only cleanup: exact-name direct-child regular files under root lock."""
    lock = acquire_root_lock(root)
    if lock is None:
        raise RuntimeError("cannot recover while another MWS process owns the root")
    removed: list[str] = []
    try:
        staging = root / STAGING_NAME
        if not staging.exists() or is_reparse(staging) or not staging.is_dir():
            raise RuntimeError("staging directory missing, invalid, or reparse-backed")
        if not staging_dacl_is_protected(staging):
            raise RuntimeError("staging DACL is not protected")
        marker = staging / MARKER_NAME
        if is_reparse(marker) or not marker.is_file() or marker.read_bytes() != MARKER_BYTES:
            raise RuntimeError("staging ownership marker invalid")
        for entry in staging.iterdir():
            if entry.name == MARKER_NAME or not STAGE_RE.fullmatch(entry.name):
                continue
            if is_reparse(entry) or not entry.is_file():
                continue
            entry.unlink()
            removed.append(entry.name)
        return removed
    finally:
        release_root_lock(lock)


def _child(root: Path) -> int:
    lock = acquire_root_lock(root)
    if lock is None:
        return 23
    staging = root / STAGING_NAME
    name = f"transfer-{os.urandom(16).hex()}.part"
    with (staging / name).open("xb") as stream:
        stream.write(b"incomplete transfer bytes")
        stream.flush()
        os.fsync(stream.fileno())
    # Deliberately bypass Python cleanup: the OS must release the byte-range lock.
    os._exit(0)


def run_probe() -> list[str]:
    results: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-file-bridge-recovery-") as temp:
        root = Path(temp)
        staging = prepare_staging(root)
        results.append("staging DACL is protected from parent ACL inheritance")

        child = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--child", str(root)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        if child.returncode != 0:
            raise AssertionError(f"crash-child failed: {child.stdout} {child.stderr}")
        orphan_names = [p.name for p in staging.iterdir() if STAGE_RE.fullmatch(p.name)]
        if len(orphan_names) != 1:
            raise AssertionError(f"expected one orphan after child exit, found {orphan_names!r}")
        results.append("child-process exit releases the per-root lock and leaves a recoverable orphan")

        held = acquire_root_lock(root)
        if held is None:
            raise AssertionError("parent could not acquire released root lock")
        contender = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--child", str(root)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        release_root_lock(held)
        if contender.returncode != 23:
            raise AssertionError(f"second process was not excluded by root lock: {contender.returncode}")
        results.append("exclusive per-root lock prevents concurrent transfer/recovery processes")

        unrelated = staging / "notes.txt"
        unrelated.write_text("preserve me", encoding="utf-8")
        malformed = staging / "transfer-not-a-guid.part"
        malformed.write_text("preserve me too", encoding="utf-8")
        nested = staging / ("transfer-" + "a" * 32 + ".part")
        nested.mkdir()

        removed = recover_staging(root)
        if removed != orphan_names:
            raise AssertionError(f"recovery removed unexpected artifacts: {removed!r}")
        if not unrelated.exists() or not malformed.exists() or not nested.is_dir():
            raise AssertionError("recovery removed an unrelated or non-regular artifact")
        if [p for p in staging.iterdir() if STAGE_RE.fullmatch(p.name) and p.is_file()]:
            raise AssertionError("recognized orphan staging file remains after recovery")
        results.append("recovery removes only exact-name direct-child regular files and preserves unrelated entries")

        marker = staging / MARKER_NAME
        marker.write_bytes(b"not the MWS staging marker")
        try:
            try:
                recover_staging(root)
            except RuntimeError as exc:
                if "ownership marker invalid" not in str(exc):
                    raise
            else:
                raise AssertionError("recovery accepted an invalid staging ownership marker")
        finally:
            marker.write_bytes(MARKER_BYTES)
        results.append("recovery rejects an invalid staging ownership marker")

        subprocess.run(
            ["icacls.exe", str(staging), "/inheritance:e"],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            try:
                recover_staging(root)
            except RuntimeError as exc:
                if "DACL is not protected" not in str(exc):
                    raise
            else:
                raise AssertionError("recovery accepted a staging directory with inherited DACL")
        finally:
            protect_staging_dacl(staging)
        results.append("recovery refuses a staging directory after its DACL protection is removed")

        original_staging = root / "staging-original"
        outside = root / "outside-staging"
        outside.mkdir()
        (outside / MARKER_NAME).write_bytes(MARKER_BYTES)
        outside_stage = outside / ("transfer-" + "b" * 32 + ".part")
        outside_stage.write_bytes(b"must remain untouched")
        staging.rename(original_staging)
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(staging), str(outside)],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            tag = reparse_tag(staging)
            if tag != 0xA0000003:  # IO_REPARSE_TAG_MOUNT_POINT
                raise AssertionError(f"junction has unexpected reparse tag 0x{tag:08X}")
            try:
                recover_staging(root)
            except RuntimeError as exc:
                if "reparse-backed" not in str(exc):
                    raise
            else:
                raise AssertionError("recovery followed a junction substituted for the staging directory")
            if outside_stage.read_bytes() != b"must remain untouched":
                raise AssertionError("recovery modified a file through the staging junction")
        finally:
            os.rmdir(staging)
            original_staging.rename(staging)
        results.append("recovery rejects IO_REPARSE_TAG_MOUNT_POINT staging-directory substitution")
    return results


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        raise SystemExit(_child(Path(sys.argv[2])))
    for item in run_probe():
        print(f"PASS: {item}")


if __name__ == "__main__":
    main()
