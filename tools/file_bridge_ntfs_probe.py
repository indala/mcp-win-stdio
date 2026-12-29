"""Adversarial Windows NTFS primitives probe; test-only, never production code."""

from __future__ import annotations

import ctypes
import os
import shutil
import struct
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from typing import Any

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")

GENERIC_WRITE = 0x40000000
DELETE = 0x00010000
FILE_READ_ATTRIBUTES = 0x00000080
SYNCHRONIZE = 0x00100000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_OPEN = 1
FILE_CREATE = 2
FILE_DIRECTORY_FILE = 0x00000001
FILE_NON_DIRECTORY_FILE = 0x00000040
FILE_SYNCHRONOUS_IO_NONALERT = 0x00000020
FILE_OPEN_REPARSE_POINT = 0x00200000
OBJ_CASE_INSENSITIVE = 0x40
FILE_RENAME_INFORMATION_CLASS = 10
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
STATUS_SUCCESS = 0
STATUS_OBJECT_NAME_COLLISION = 0xC0000035
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", wintypes.LPWSTR)]


class OBJECT_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Length", wintypes.ULONG),
        ("RootDirectory", wintypes.HANDLE),
        ("ObjectName", ctypes.POINTER(UNICODE_STRING)),
        ("Attributes", wintypes.ULONG),
        ("SecurityDescriptor", wintypes.LPVOID),
        ("SecurityQualityOfService", wintypes.LPVOID),
    ]


class IO_STATUS_BLOCK(ctypes.Structure):
    _fields_ = [("Status", ctypes.c_void_p), ("Information", ctypes.c_size_t)]


class FILE_ATTRIBUTE_TAG_INFO(ctypes.Structure):
    _fields_ = [("FileAttributes", wintypes.DWORD), ("ReparseTag", wintypes.DWORD)]


kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
kernel32.GetVolumeInformationW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPWSTR,
    wintypes.DWORD,
]
kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
kernel32.WriteFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPCVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
ntdll.NtCreateFile.restype = ctypes.c_long
ntdll.NtCreateFile.argtypes = [
    ctypes.POINTER(wintypes.HANDLE),
    wintypes.DWORD,
    ctypes.POINTER(OBJECT_ATTRIBUTES),
    ctypes.POINTER(IO_STATUS_BLOCK),
    ctypes.c_void_p,
    wintypes.ULONG,
    wintypes.ULONG,
    wintypes.ULONG,
    wintypes.ULONG,
    ctypes.c_void_p,
    wintypes.ULONG,
]
ntdll.NtSetInformationFile.restype = ctypes.c_long
ntdll.NtSetInformationFile.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(IO_STATUS_BLOCK),
    wintypes.LPVOID,
    wintypes.ULONG,
    ctypes.c_int,
]
ntdll.RtlNtStatusToDosError.restype = wintypes.ULONG
ntdll.RtlNtStatusToDosError.argtypes = [ctypes.c_long]


def check(ok: Any, what: str) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), what)


def nt_check(status: int, what: str) -> None:
    if status < 0:
        code = ntdll.RtlNtStatusToDosError(status)
        raise OSError(int(code), f"{what}: NTSTATUS=0x{status & 0xFFFFFFFF:08X}")


def nt_open_relative(root_handle: int, name: str, *, directory: bool, create: bool = False, write: bool = False) -> int:
    name_buffer = ctypes.create_unicode_buffer(name)
    unicode_name = UNICODE_STRING(len(name) * 2, (len(name) + 1) * 2, ctypes.cast(name_buffer, wintypes.LPWSTR))
    attrs = OBJECT_ATTRIBUTES(
        ctypes.sizeof(OBJECT_ATTRIBUTES), root_handle, ctypes.pointer(unicode_name), OBJ_CASE_INSENSITIVE, None, None
    )
    iosb = IO_STATUS_BLOCK()
    handle = wintypes.HANDLE()
    access = FILE_READ_ATTRIBUTES | DELETE | SYNCHRONIZE
    if write:
        access |= GENERIC_WRITE
    options = FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
    options |= FILE_DIRECTORY_FILE if directory else FILE_NON_DIRECTORY_FILE
    disposition = FILE_CREATE if create else FILE_OPEN
    status = ntdll.NtCreateFile(
        ctypes.byref(handle),
        access,
        ctypes.byref(attrs),
        ctypes.byref(iosb),
        None,
        0x80,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        disposition,
        options,
        None,
        0,
    )
    nt_check(status, f"NtCreateFile({name})")
    if handle.value is None:
        raise OSError(f"NtCreateFile({name}) returned a null handle")
    return handle.value


def attrs_for(handle: int) -> FILE_ATTRIBUTE_TAG_INFO:
    info = FILE_ATTRIBUTE_TAG_INFO()
    check(
        kernel32.GetFileInformationByHandleEx(
            handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ),
        "GetFileInformationByHandleEx(FileAttributeTagInfo)",
    )
    return info


def pin_directory(path: Path) -> int:
    handle = kernel32.CreateFileW(
        str(path),
        DELETE | FILE_READ_ATTRIBUTES,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error(), f"pin directory {path}")
    return int(handle)


def create_stage(parent_handle: int, name: str, payload: bytes) -> int:
    handle = nt_open_relative(parent_handle, name, directory=False, create=True, write=True)
    written = wintypes.DWORD()
    buffer = ctypes.create_string_buffer(payload)
    check(kernel32.WriteFile(handle, buffer, len(payload), ctypes.byref(written), None), "WriteFile(stage)")
    if written.value != len(payload):
        raise RuntimeError("short write to staging file")
    check(kernel32.FlushFileBuffers(handle), "FlushFileBuffers(staging file)")
    return handle


def rename_relative(source_handle: int, parent_handle: int, destination_name: str, *, replace: bool = False) -> int:
    encoded = destination_name.encode("utf-16-le")
    size = 20 + len(encoded)
    storage = ctypes.create_string_buffer(size)
    struct.pack_into("<B", storage, 0, int(replace))
    struct.pack_into("<Q", storage, 8, parent_handle)
    struct.pack_into("<I", storage, 16, len(encoded))
    ctypes.memmove(ctypes.addressof(storage) + 20, encoded, len(encoded))
    iosb = IO_STATUS_BLOCK()
    status = ntdll.NtSetInformationFile(source_handle, ctypes.byref(iosb), storage, size, FILE_RENAME_INFORMATION_CLASS)
    return status & 0xFFFFFFFF


def require_rename_blocked(path: Path, destination: Path, label: str) -> None:
    try:
        os.rename(path, destination)
    except OSError as exc:
        if getattr(exc, "winerror", None) not in (5, 32, 33):
            raise AssertionError(f"{label}: unexpected rename error {exc!r}") from exc
    else:
        raise AssertionError(f"{label}: rename succeeded while directory handle was pinned")


def race_component_replacement(component: Path, outside_target: Path, *, attempts: int = 100) -> int:
    """Try to move a pinned directory out and replace it with a junction."""
    moved = component.with_name(component.name + "-attacker-moved")
    successes = 0
    errors: list[OSError] = []
    barrier = threading.Barrier(2)

    def attacker() -> None:
        nonlocal successes
        barrier.wait(timeout=5)
        for _ in range(attempts):
            try:
                os.rename(component, moved)
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 32, 33):
                    errors.append(exc)
                continue
            successes += 1
            try:
                subprocess.run(
                    ["cmd.exe", "/c", "mklink", "/J", str(component), str(outside_target)],
                    stdin=subprocess.DEVNULL,
                    check=True,
                    capture_output=True,
                    text=True,
                )
            except subprocess.CalledProcessError as exc:
                errors.append(OSError(f"attacker junction creation failed after moving pinned component: {exc}"))
            break

    thread = threading.Thread(target=attacker, name="mws-ntfs-component-swap", daemon=True)
    thread.start()
    barrier.wait(timeout=5)
    thread.join(timeout=10)
    if thread.is_alive():
        raise AssertionError("component replacement attacker did not terminate")
    if errors:
        raise AssertionError(f"component replacement attacker encountered unexpected errors: {errors!r}")
    return successes


def verify_ntfs(path: Path) -> str:
    volume_path = ctypes.create_unicode_buffer(32768)
    check(kernel32.GetVolumePathNameW(str(path), volume_path, len(volume_path)), "GetVolumePathNameW")
    fs_name = ctypes.create_unicode_buffer(64)
    serial = wintypes.DWORD()
    max_component = wintypes.DWORD()
    flags = wintypes.DWORD()
    check(
        kernel32.GetVolumeInformationW(
            volume_path.value,
            None,
            0,
            ctypes.byref(serial),
            ctypes.byref(max_component),
            ctypes.byref(flags),
            fs_name,
            len(fs_name),
        ),
        "GetVolumeInformationW",
    )
    if fs_name.value.upper() != "NTFS":
        raise RuntimeError(f"Probe requires local NTFS; found {fs_name.value!r} at {volume_path.value!r}")
    return fs_name.value


def run_probe() -> list[str]:
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        raise RuntimeError("The FILE_RENAME_INFORMATION layout in this probe requires 64-bit Windows.")
    results: list[str] = []
    base = Path(tempfile.mkdtemp(prefix="mws-ntfs-adversarial-"))
    handles: list[int] = []
    try:
        fs = verify_ntfs(base)
        root = base / "root"
        root.mkdir()
        nested = root / "nested"
        nested.mkdir()
        target = base / "outside-target"
        target.mkdir()
        junction = root / "junction"
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(junction), str(target)],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        root_handle = pin_directory(root)
        handles.append(root_handle)
        nested_handle = nt_open_relative(root_handle, "nested", directory=True)
        handles.append(nested_handle)
        junction_handle = nt_open_relative(root_handle, "junction", directory=True)
        handles.append(junction_handle)
        if attrs_for(junction_handle).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT == 0:
            raise AssertionError("junction opened without reparse-point attribute")
        results.append("NTFS root-relative traversal opens normal directory components")
        results.append("junction component is identified as a reparse point before descending")

        require_rename_blocked(nested, root / "nested-moved", "nested-directory pin")
        require_rename_blocked(root, base / "root-moved", "root-directory pin")
        results.append("retained DELETE handles block concurrent rename of nested directory and root")

        nested_swap_count = race_component_replacement(nested, target)
        root_swap_count = race_component_replacement(root, target)
        if nested_swap_count or root_swap_count:
            raise AssertionError(
                f"attacker replaced a pinned path component (nested={nested_swap_count}, root={root_swap_count})"
            )
        if not nested.is_dir() or attrs_for(nested_handle).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise AssertionError("nested path component changed identity/type during replacement race")
        if not root.is_dir() or attrs_for(root_handle).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise AssertionError("configured root changed identity/type during replacement race")
        results.append("100 concurrent replacement attempts against both root and nested component were blocked")

        denied = root / "permission-denied"
        denied.mkdir()
        account = os.environ.get("USERNAME")
        if not account:
            raise RuntimeError("USERNAME is required for the isolated ACL-denial probe")
        subprocess.run(
            ["icacls.exe", str(denied), "/deny", f"{account}:(D)"],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            try:
                denied_handle = pin_directory(denied)
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (5, 65):
                    raise AssertionError(f"ACL denial returned unexpected error: {exc!r}") from exc
            else:
                kernel32.CloseHandle(denied_handle)
                raise AssertionError("directory pin unexpectedly succeeded despite explicit DELETE denial")
        finally:
            subprocess.run(
                ["icacls.exe", str(denied), "/remove:d", account],
                stdin=subprocess.DEVNULL,
                check=True,
                capture_output=True,
                text=True,
            )
        results.append("DELETE permission denial prevents directory pin; caller must fail closed")

        stage = create_stage(nested_handle, "stage-one.tmp", b"file-bridge-ntfs-probe")
        handles.append(stage)
        status = rename_relative(stage, nested_handle, "published.bin")
        if status != STATUS_SUCCESS:
            nt_check(ctypes.c_long(status).value, "publish stage-one")
        kernel32.CloseHandle(stage)
        handles.remove(stage)
        if (nested / "published.bin").read_bytes() != b"file-bridge-ntfs-probe":
            raise AssertionError("published file bytes differ")
        results.append("staging file data is flushed before atomic publication relative to retained destination handle")

        (nested / "occupied.bin").write_bytes(b"original")
        collision_stage = create_stage(nested_handle, "stage-collision.tmp", b"replacement")
        handles.append(collision_stage)
        status = rename_relative(collision_stage, nested_handle, "occupied.bin", replace=False)
        if status != STATUS_OBJECT_NAME_COLLISION:
            raise AssertionError(f"no-overwrite collision returned NTSTATUS 0x{status:08X}")
        if (nested / "occupied.bin").read_bytes() != b"original":
            raise AssertionError("existing destination was modified by no-overwrite collision")
        if not (nested / "stage-collision.tmp").exists():
            raise AssertionError("staging file disappeared after collision")
        results.append("no-overwrite publication rejects existing destination without changing either file")

        # Two independently staged files race concurrently for one final basename.
        first = create_stage(nested_handle, "race-a.tmp", b"A")
        second = create_stage(nested_handle, "race-b.tmp", b"B")
        handles.extend([first, second])
        barrier = threading.Barrier(2)

        def finalize(handle: int) -> int:
            barrier.wait(timeout=5)
            return rename_relative(handle, nested_handle, "race-final.bin")

        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(finalize, (first, second)))
        kernel32.CloseHandle(first)
        handles.remove(first)
        kernel32.CloseHandle(second)
        handles.remove(second)
        if statuses.count(STATUS_SUCCESS) != 1 or statuses.count(STATUS_OBJECT_NAME_COLLISION) != 1:
            raise AssertionError(f"concurrent destination collision was not exclusive: {statuses!r}")
        if (nested / "race-final.bin").read_bytes() not in (b"A", b"B"):
            raise AssertionError("race winner content is invalid")
        results.append("simultaneous no-overwrite finalizations yield exactly one winner")

        overwrite_stage = create_stage(nested_handle, "stage-overwrite.tmp", b"explicitly-authorized")
        handles.append(overwrite_stage)
        status = rename_relative(overwrite_stage, nested_handle, "occupied.bin", replace=True)
        if status != STATUS_SUCCESS:
            nt_check(ctypes.c_long(status).value, "explicit overwrite")
        kernel32.CloseHandle(overwrite_stage)
        handles.remove(overwrite_stage)
        if (nested / "occupied.bin").read_bytes() != b"explicitly-authorized":
            raise AssertionError("explicit overwrite did not replace destination")
        results.append("explicit replace flag overwrites only when caller opts in")

        return [f"filesystem={fs}", *results]
    finally:
        for handle in reversed(handles):
            kernel32.CloseHandle(handle)
        shutil.rmtree(base, ignore_errors=True)


def main() -> None:
    for result in run_probe():
        print(f"PASS: {result}")


if __name__ == "__main__":
    main()
