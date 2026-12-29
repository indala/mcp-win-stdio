"""Test-only Windows staging ownership and handle-relative cleanup probe."""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import tempfile
from ctypes import wintypes
from pathlib import Path

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

STAGING_NAME = ".mws-file-transfer-staging-v1"
MARKER_NAME = ".mws-owner"
MARKER_BYTES = b"MWS_FILE_BRIDGE_STAGING_V1" + bytes([10])
STAGE_RE = re.compile(r"^transfer-[0-9a-f]{32}[.]part$")
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

DELETE = 0x00010000
READ_CONTROL = 0x00020000
FILE_READ_ATTRIBUTES = 0x00000080
FILE_READ_DATA = 0x00000001
SYNCHRONIZE = 0x00100000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_OPEN = 1
FILE_OPEN_REPARSE_POINT = 0x00200000
FILE_DIRECTORY_FILE = 0x1
FILE_NON_DIRECTORY_FILE = 0x40
FILE_SYNCHRONOUS_IO_NONALERT = 0x20
OBJ_CASE_INSENSITIVE = 0x40
FILE_ATTRIBUTE_TAG_INFO_CLASS = 9
FILE_DISPOSITION_INFORMATION_CLASS = 13
STATUS_SUCCESS = 0
SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 0x1
DACL_SECURITY_INFORMATION = 0x4
SE_DACL_PROTECTED = 0x1000
ACL_SIZE_INFORMATION_CLASS = 2
ACCESS_ALLOWED_ACE_TYPE = 0
CONTAINER_INHERIT_ACE = 0x2
OBJECT_INHERIT_ACE = 0x1
FILE_ALL_ACCESS = 0x001F01FF
EXPECTED_SIDS = {"S-1-5-18", "S-1-5-32-544", "S-1-3-4"}  # SYSTEM and BUILTIN\\Administrators

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")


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


class ACL_SIZE_INFORMATION(ctypes.Structure):
    _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD), ("AclBytesFree", wintypes.DWORD)]


class ACE_HEADER(ctypes.Structure):
    _fields_ = [("AceType", wintypes.BYTE), ("AceFlags", wintypes.BYTE), ("AceSize", wintypes.WORD)]


kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
kernel32.LocalFree.restype = wintypes.HLOCAL
kernel32.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
advapi32.GetSecurityInfo.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.LPVOID),
]
advapi32.GetSecurityInfo.restype = wintypes.DWORD
advapi32.GetSecurityDescriptorControl.argtypes = [
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.WORD),
    ctypes.POINTER(wintypes.DWORD),
]
advapi32.GetSecurityDescriptorOwner.argtypes = [
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.BOOL),
]
advapi32.GetSecurityDescriptorDacl.argtypes = [
    wintypes.LPVOID,
    ctypes.POINTER(wintypes.BOOL),
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.BOOL),
]
advapi32.GetAclInformation.argtypes = [wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD]
advapi32.GetAce.argtypes = [wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID)]
advapi32.ConvertSidToStringSidW.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)]
advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
advapi32.EqualSid.argtypes = [wintypes.LPVOID, wintypes.LPVOID]
advapi32.EqualSid.restype = wintypes.BOOL
advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID)]
advapi32.ConvertStringSidToSidW.restype = wintypes.BOOL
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


def check(ok: object, label: str) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), label)


def nt_check(status: int, label: str) -> None:
    if status < 0:
        raise OSError(int(ntdll.RtlNtStatusToDosError(status)), f"{label}: NTSTATUS=0x{status & 0xFFFFFFFF:08X}")


def sid_string(sid: int) -> str:
    out = wintypes.LPWSTR()
    check(advapi32.ConvertSidToStringSidW(sid, ctypes.byref(out)), "ConvertSidToStringSidW")
    try:
        return out.value or ""
    finally:
        kernel32.LocalFree(out)


def current_user_sid() -> str:
    from mcp_win_stdio.core.hub.security import get_current_user_sid

    return get_current_user_sid()


def verify_exact_dacl(
    handle: int,
    *,
    directory: bool,
    expected_owner_sid: str | None = None,
    allow_owner_rights: bool = False,
) -> None:
    """Require the expected owner SID and the exact full-control allow-ACE set."""
    owner = wintypes.LPVOID()
    dacl = wintypes.LPVOID()
    descriptor = wintypes.LPVOID()
    err = advapi32.GetSecurityInfo(
        handle,
        SE_FILE_OBJECT,
        OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
        ctypes.byref(owner),
        None,
        ctypes.byref(dacl),
        None,
        ctypes.byref(descriptor),
    )
    if err:
        raise OSError(err, "GetSecurityInfo(handle)")
    try:
        control = wintypes.WORD()
        revision = wintypes.DWORD()
        check(
            advapi32.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)),
            "GetSecurityDescriptorControl",
        )
        if not control.value & SE_DACL_PROTECTED:
            raise RuntimeError("security descriptor DACL is not protected")
        expected_owner = expected_owner_sid or current_user_sid()
        if owner.value is None:
            raise RuntimeError("staging owner SID is absent")
        if sid_string(owner.value) != expected_owner:
            raise RuntimeError("staging owner SID does not match the expected MWS owner")
        present = wintypes.BOOL()
        defaulted = wintypes.BOOL()
        check(
            advapi32.GetSecurityDescriptorDacl(
                descriptor, ctypes.byref(present), ctypes.byref(dacl), ctypes.byref(defaulted)
            ),
            "GetSecurityDescriptorDacl",
        )
        if not present.value or not dacl.value:
            raise RuntimeError("staging DACL is absent or null")
        info = ACL_SIZE_INFORMATION()
        check(
            advapi32.GetAclInformation(dacl, ctypes.byref(info), ctypes.sizeof(info), ACL_SIZE_INFORMATION_CLASS),
            "GetAclInformation",
        )
        expected_count = 4
        if info.AceCount != expected_count:
            raise RuntimeError(f"staging DACL ACE count mismatch: expected {expected_count}, found {info.AceCount}")
        expected = EXPECTED_SIDS | {current_user_sid()}
        actual: set[str] = set()
        expected_flags = (OBJECT_INHERIT_ACE | CONTAINER_INHERIT_ACE) if directory else 0
        for index in range(info.AceCount):
            ace_ptr = wintypes.LPVOID()
            check(advapi32.GetAce(dacl, index, ctypes.byref(ace_ptr)), "GetAce")
            if ace_ptr.value is None:
                raise RuntimeError("GetAce returned a null ACE pointer")
            header = ctypes.cast(ace_ptr, ctypes.POINTER(ACE_HEADER)).contents
            if header.AceType != ACCESS_ALLOWED_ACE_TYPE or header.AceFlags != expected_flags:
                raise RuntimeError("staging DACL contains an unexpected ACE type or inheritance flags")
            mask = ctypes.cast(ace_ptr.value + 4, ctypes.POINTER(wintypes.DWORD)).contents.value
            if mask != FILE_ALL_ACCESS:
                raise RuntimeError(f"staging DACL ACE has unexpected access mask 0x{mask:08X}")
            trustee = ctypes.cast(ace_ptr.value + 8, wintypes.LPVOID)
            if trustee.value is None:
                raise RuntimeError("staging DACL ACE contains a null trustee SID")
            actual.add(sid_string(trustee.value))
        if actual != expected:
            raise RuntimeError(f"staging DACL trustee set mismatch: {sorted(actual)!r}")
    finally:
        if descriptor.value:
            kernel32.LocalFree(descriptor)


def protect_acl(path: Path, *, directory: bool) -> None:
    account = os.environ["USERDOMAIN"] + chr(92) + os.environ["USERNAME"]
    flags = ["(OI)(CI)" if directory else ""]
    grants = [
        f"{account}:{flags[0]}F",
        f"*S-1-5-18:{flags[0]}F",
        f"*S-1-5-32-544:{flags[0]}F",
        f"*S-1-3-4:{flags[0]}F",
    ]
    # Elevated Windows runners can create objects with BUILTIN\\Administrators
    # as the default owner even when the DACL grants the interactive account.
    # Set the owner explicitly; ownership remains part of the security contract.
    subprocess.run(
        ["icacls.exe", str(path), "/setowner", account],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
    )
    subprocess.run(
        ["icacls.exe", str(path), "/inheritance:r", "/grant:r", *grants],
        stdin=subprocess.DEVNULL,
        check=True,
        capture_output=True,
        text=True,
    )


def open_directory(path: Path) -> int:
    handle = kernel32.CreateFileW(
        str(path),
        DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error(), f"open directory {path}")
    return int(handle)


def open_relative(parent: int, name: str, *, directory: bool, read: bool = False) -> int:
    buf = ctypes.create_unicode_buffer(name)
    us = UNICODE_STRING(len(name) * 2, len(name) * 2, ctypes.cast(buf, wintypes.LPWSTR))
    oa = OBJECT_ATTRIBUTES(
        ctypes.sizeof(OBJECT_ATTRIBUTES), parent, ctypes.pointer(us), OBJ_CASE_INSENSITIVE, None, None
    )
    iosb = IO_STATUS_BLOCK()
    handle = wintypes.HANDLE()
    access = DELETE | READ_CONTROL | FILE_READ_ATTRIBUTES | SYNCHRONIZE
    if read:
        access |= FILE_READ_DATA
    options = FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
    options |= FILE_DIRECTORY_FILE if directory else FILE_NON_DIRECTORY_FILE
    status = ntdll.NtCreateFile(
        ctypes.byref(handle),
        access,
        ctypes.byref(oa),
        ctypes.byref(iosb),
        None,
        0x80,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        FILE_OPEN,
        options,
        None,
        0,
    )
    nt_check(status, f"NtCreateFile(relative {name})")
    if handle.value is None:
        raise OSError(f"NtCreateFile(relative {name}) returned a null handle")
    return handle.value


def attributes(handle: int) -> FILE_ATTRIBUTE_TAG_INFO:
    info = FILE_ATTRIBUTE_TAG_INFO()
    check(
        kernel32.GetFileInformationByHandleEx(
            handle, FILE_ATTRIBUTE_TAG_INFO_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ),
        "GetFileInformationByHandleEx(FileAttributeTagInfo)",
    )
    return info


def read_all(handle: int, expected_length: int) -> bytes:
    buffer = ctypes.create_string_buffer(expected_length + 1)
    read = wintypes.DWORD()
    check(kernel32.ReadFile(handle, buffer, expected_length + 1, ctypes.byref(read), None), "ReadFile(marker)")
    return buffer.raw[: read.value]


def delete_by_handle(handle: int) -> None:
    disposition = ctypes.c_ubyte(1)
    iosb = IO_STATUS_BLOCK()
    status = ntdll.NtSetInformationFile(
        handle,
        ctypes.byref(iosb),
        ctypes.byref(disposition),
        ctypes.sizeof(disposition),
        FILE_DISPOSITION_INFORMATION_CLASS,
    )
    nt_check(status, "NtSetInformationFile(FileDispositionInformation)")


def cleanup(root_path: Path) -> list[str]:
    """Handle-relative, fail-closed cleanup; path enumeration is only a name source."""
    root = open_directory(root_path)
    staging = None
    removed: list[str] = []
    try:
        if attributes(root).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("configured root is a reparse point")
        staging = open_relative(root, STAGING_NAME, directory=True)
        if attributes(staging).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("staging directory is a reparse point")
        verify_exact_dacl(staging, directory=True)
        marker = open_relative(staging, MARKER_NAME, directory=False, read=True)
        try:
            if attributes(marker).FileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY):
                raise RuntimeError("ownership marker is not a regular file")
            if read_all(marker, len(MARKER_BYTES)) != MARKER_BYTES:
                raise RuntimeError("staging ownership marker is invalid")
        finally:
            kernel32.CloseHandle(marker)
        # The retained staging handle pins directory identity. Every candidate is
        # reopened relative to that handle with OPEN_REPARSE_POINT before deletion.
        for entry in os.scandir(root_path / STAGING_NAME):
            if entry.name == MARKER_NAME or not STAGE_RE.fullmatch(entry.name):
                continue
            try:
                candidate = open_relative(staging, entry.name, directory=False)
            except OSError:
                continue
            try:
                info = attributes(candidate)
                if info.FileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY):
                    continue
                verify_exact_dacl(candidate, directory=False)
                delete_by_handle(candidate)
                removed.append(entry.name)
            except (OSError, RuntimeError):
                # Unknown ownership/security state: preserve, never guess.
                continue
            finally:
                kernel32.CloseHandle(candidate)
        return removed
    finally:
        if staging is not None:
            kernel32.CloseHandle(staging)
        kernel32.CloseHandle(root)


def run_probe() -> list[str]:
    results: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-file-bridge-staging-security-") as temp:
        root_path = Path(temp) / "root"
        root_path.mkdir()
        staging_path = root_path / STAGING_NAME
        staging_path.mkdir()
        protect_acl(staging_path, directory=True)
        root = open_directory(root_path)
        staging = None
        try:
            staging = open_relative(root, STAGING_NAME, directory=True)
            verify_exact_dacl(staging, directory=True)
            results.append(
                "staging owner SID and exact protected four-ACE directory DACL verified from retained handle"
            )
            try:
                verify_exact_dacl(staging, directory=True, expected_owner_sid="S-1-5-18")
            except RuntimeError as exc:
                if "owner SID" not in str(exc):
                    raise
            else:
                raise AssertionError("owner verifier accepted a deliberately incorrect SID")
            results.append("owner SID verifier rejects a mismatched expected owner")
            try:
                staging_path.rename(root_path / "staging-renamed")
            except OSError:
                pass
            else:
                raise AssertionError("staging directory rename succeeded while retained handle was open")
            results.append("retained root/staging handles prevent staging-directory replacement")
        finally:
            if staging is not None:
                kernel32.CloseHandle(staging)
            kernel32.CloseHandle(root)

        marker = staging_path / MARKER_NAME
        marker.write_bytes(MARKER_BYTES)
        valid_name = "transfer-" + "a" * 32 + ".part"
        valid_path = staging_path / valid_name
        valid_path.write_bytes(b"verified stage bytes")
        protect_acl(valid_path, directory=False)

        invalid_name = "transfer-" + "b" * 32 + ".part"
        invalid_path = staging_path / invalid_name
        invalid_path.write_bytes(b"untrusted stage bytes")
        # Deliberately leave this candidate with its inherited/unprotected DACL.
        unrelated = staging_path / "notes.txt"
        unrelated.write_text("preserve", encoding="utf-8")

        removed = cleanup(root_path)
        if removed != [valid_name]:
            raise AssertionError(f"cleanup removed wrong entries: {removed!r}")
        if valid_path.exists() or not invalid_path.exists() or not unrelated.exists():
            raise AssertionError("cleanup did not delete only the exact verified staging file")
        results.append(
            "handle-relative cleanup deletes verified regular files and preserves invalid-DACL/unrelated entries"
        )

        # An extra trustee ACE must invalidate the exact DACL, even with protected inheritance.
        subprocess.run(
            ["icacls.exe", str(staging_path), "/grant", "*S-1-1-0:(R)"],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        handle = open_directory(staging_path)
        try:
            try:
                verify_exact_dacl(handle, directory=True)
            except RuntimeError as exc:
                if "ACE count mismatch" not in str(exc):
                    raise
            else:
                raise AssertionError("exact DACL verifier accepted an unexpected Everyone ACE")
        finally:
            kernel32.CloseHandle(handle)
        results.append("exact DACL verifier rejects unexpected trustee ACEs")
    return results


if __name__ == "__main__":
    for item in run_probe():
        print(f"PASS: {item}")
