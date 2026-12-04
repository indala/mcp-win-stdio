"""
Windows NTFS DACL and Security Descriptor hardening helpers.
Provides explicit, protected DACL enforcement for hub metadata directories
and sensitive files using Win32 Security APIs (advapi32/kernel32) with SDDL.
"""

import json
import logging
import os
import re
import secrets
import stat
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Optional, Set, Union

logger = logging.getLogger(__name__)

# Constants for Windows Security
SE_FILE_OBJECT = 1
DACL_SECURITY_INFORMATION = 0x00000004
PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
SDDL_REVISION_1 = 1
TOKEN_QUERY = 0x0008

# Standard Well-Known SIDs allowed in strict allowlist
WELL_KNOWN_ALLOWED_TRUSTEES: Set[str] = {
    "SY",  # Local SYSTEM
    "S-1-5-18",
    "BA",  # Built-in Administrators
    "S-1-5-32-544",
    "LA",  # Local Administrator (RID 500)
    "OW",  # Owner Rights
    "S-1-3-4",
    "CO",  # Creator Owner
    "S-1-3-0",
}

# Broad / unprivileged Windows trustees that MUST NEVER be present in secure DACLs
FORBIDDEN_TRUSTEES: Set[str] = {
    "WD",  # Everyone / World (S-1-1-0)
    "BU",  # Built-in Users (S-1-5-32-545)
    "AU",  # Authenticated Users (S-1-5-11)
    "AN",  # Anonymous (S-1-5-7)
    "BG",  # Built-in Guests (S-1-5-32-546)
    "NU",  # Network (S-1-5-2)
    "S-1-1-0",
    "S-1-5-32-545",
    "S-1-5-11",
    "S-1-5-7",
    "S-1-5-32-546",
    "S-1-5-2",
}


class WindowsSecurityError(RuntimeError):
    """Raised when Windows access control or security descriptor operations fail."""


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32

    class _SID_AND_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD)]

    class _TOKEN_USER(ctypes.Structure):
        _fields_ = [("User", _SID_AND_ATTRIBUTES)]

    # Function signatures
    kernel32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    kernel32.OpenProcessToken.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    kernel32.LocalFree.restype = wintypes.HLOCAL

    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL

    advapi32.ConvertSidToStringSidW.argtypes = [
        wintypes.LPVOID,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL

    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL

    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.restype = wintypes.BOOL

    advapi32.GetSecurityDescriptorDacl.argtypes = [
        wintypes.LPVOID,
        ctypes.POINTER(wintypes.BOOL),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.BOOL),
    ]
    advapi32.GetSecurityDescriptorDacl.restype = wintypes.BOOL

    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
        wintypes.LPVOID,
    ]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD

    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
        ctypes.POINTER(wintypes.LPVOID),
    ]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD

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

    class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("dwFileAttributes", wintypes.DWORD),
            ("ftCreationTime", wintypes.FILETIME),
            ("ftLastAccessTime", wintypes.FILETIME),
            ("ftLastWriteTime", wintypes.FILETIME),
            ("dwVolumeSerialNumber", wintypes.DWORD),
            ("nFileSizeHigh", wintypes.DWORD),
            ("nFileSizeLow", wintypes.DWORD),
            ("nNumberOfLinks", wintypes.DWORD),
            ("nFileIndexHigh", wintypes.DWORD),
            ("nFileIndexLow", wintypes.DWORD),
        ]

    kernel32_le = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32_le.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    kernel32_le.CreateFileW.restype = wintypes.HANDLE

    kernel32_le.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION),
    ]
    kernel32_le.GetFileInformationByHandle.restype = wintypes.BOOL

    kernel32_le.GetFileType.argtypes = [wintypes.HANDLE]
    kernel32_le.GetFileType.restype = wintypes.DWORD

    kernel32_le.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32_le.CloseHandle.restype = wintypes.BOOL


def get_current_user_sid() -> str:
    """Retrieve string SID for the current process token on Windows."""
    if sys.platform != "win32":
        return "S-1-5-CURRENT-USER"

    token = wintypes.HANDLE()
    if not kernel32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        err = ctypes.GetLastError()
        raise WindowsSecurityError(f"OpenProcessToken failed with Win32 error code {err}")

    try:
        ret_len = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(ret_len))
        if ret_len.value == 0:
            err = ctypes.GetLastError()
            raise WindowsSecurityError(f"GetTokenInformation length query failed with error {err}")

        buf = ctypes.create_string_buffer(ret_len.value)
        if not advapi32.GetTokenInformation(token, 1, buf, ret_len.value, ctypes.byref(ret_len)):
            err = ctypes.GetLastError()
            raise WindowsSecurityError(f"GetTokenInformation failed with error {err}")

        token_user = ctypes.cast(buf, ctypes.POINTER(_TOKEN_USER)).contents
        p_str_sid = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(p_str_sid)):
            err = ctypes.GetLastError()
            raise WindowsSecurityError(f"ConvertSidToStringSidW failed with error {err}")

        try:
            sid_str = p_str_sid.value
            if not sid_str:
                raise WindowsSecurityError("ConvertSidToStringSidW returned an empty SID string")
            return sid_str
        finally:
            kernel32.LocalFree(p_str_sid)
    finally:
        kernel32.CloseHandle(token)


def get_sddl_string(path: Union[str, Path]) -> str:
    """Retrieve DACL SDDL string for a path on Windows."""
    if sys.platform != "win32":
        return ""

    path_str = str(path)
    p_sd_out = wintypes.LPVOID()
    p_dacl_out = wintypes.LPVOID()

    err = advapi32.GetNamedSecurityInfoW(
        path_str,
        SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(p_dacl_out),
        None,
        ctypes.byref(p_sd_out),
    )
    if err != 0:
        raise WindowsSecurityError(f"GetNamedSecurityInfoW failed for '{path_str}' with Win32 error {err}")

    try:
        p_out_sddl = wintypes.LPWSTR()
        ok = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            p_sd_out,
            SDDL_REVISION_1,
            DACL_SECURITY_INFORMATION,
            ctypes.byref(p_out_sddl),
            None,
        )
        if not ok:
            err_code = ctypes.GetLastError()
            raise WindowsSecurityError(
                f"ConvertSecurityDescriptorToStringSecurityDescriptorW failed with error {err_code}"
            )
        try:
            res = p_out_sddl.value or ""
            return res
        finally:
            kernel32.LocalFree(p_out_sddl)
    finally:
        kernel32.LocalFree(p_sd_out)


def _sddl_from_security_descriptor(p_sd_out: Any) -> str:
    """Convert an allocated Win32 security descriptor pointer to an SDDL string."""
    p_out_sddl = wintypes.LPWSTR()
    ok = advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
        p_sd_out,
        SDDL_REVISION_1,
        DACL_SECURITY_INFORMATION,
        ctypes.byref(p_out_sddl),
        None,
    )
    if not ok:
        err_code = ctypes.GetLastError()
        raise WindowsSecurityError(
            f"ConvertSecurityDescriptorToStringSecurityDescriptorW failed with error {err_code}"
        )
    try:
        return p_out_sddl.value or ""
    finally:
        kernel32.LocalFree(p_out_sddl)


def get_handle_sddl_string(handle: Any) -> str:
    """Retrieve the DACL SDDL string directly from an open Win32 file handle."""
    if sys.platform != "win32":
        return ""

    p_sd_out = wintypes.LPVOID()
    p_dacl_out = wintypes.LPVOID()
    err = advapi32.GetSecurityInfo(
        handle,
        SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION,
        None,
        None,
        ctypes.byref(p_dacl_out),
        None,
        ctypes.byref(p_sd_out),
    )
    if err != 0:
        raise WindowsSecurityError(f"GetSecurityInfo failed for handle with Win32 error {err}")
    try:
        return _sddl_from_security_descriptor(p_sd_out)
    finally:
        kernel32.LocalFree(p_sd_out)


def _verify_sddl_string(sddl: str, target: Union[str, Path]) -> bool:
    """Verify an SDDL string enforces a protected DACL restricted to allowlisted trustees."""
    user_sid = get_current_user_sid()
    allowed_trustees: Set[str] = {
        user_sid.upper(),
        *WELL_KNOWN_ALLOWED_TRUSTEES,
    }

    dacl_header_match = re.search(r"D:([A-Z]*)", sddl)
    if not dacl_header_match or "P" not in dacl_header_match.group(1):
        raise WindowsSecurityError(f"DACL on '{target}' is not protected against inheritance (SDDL: {sddl})")

    aces = re.findall(r"\((.*?)\)", sddl)
    if not aces:
        raise WindowsSecurityError(f"DACL on '{target}' is empty or lacks ACEs (SDDL: {sddl})")

    has_user_access = False

    for ace in aces:
        parts = ace.split(";")
        if len(parts) >= 6:
            ace_type = parts[0].strip().upper()
            if ace_type != "A":
                raise WindowsSecurityError(f"DACL on '{target}' contains non-allow ACE type '{ace_type}' (SDDL: {sddl})")

            trustee = parts[5].strip().upper()
            if trustee in FORBIDDEN_TRUSTEES:
                raise WindowsSecurityError(
                    f"DACL on '{target}' contains forbidden broad trustee '{trustee}' (SDDL: {sddl})"
                )
            if trustee not in allowed_trustees:
                raise WindowsSecurityError(
                    f"DACL on '{target}' contains unauthorized trustee '{trustee}' outside allowlist (SDDL: {sddl})"
                )

            if trustee == user_sid.upper() or (trustee == "LA" and user_sid.endswith("-500")):
                has_user_access = True

    if not has_user_access:
        raise WindowsSecurityError(
            f"DACL on '{target}' does not grant access to current user SID '{user_sid}' (SDDL: {sddl})"
        )

    return True


def verify_security_descriptor(path: Union[str, Path], is_directory: bool = False) -> bool:
    """
    Verify that the target path has a protected, non-inherited DACL granting access
    exclusively to the current user, SYSTEM, and Administrators, with no permissive/broad ACEs.
    """
    path_obj = Path(path)
    if not path_obj.exists():
        raise WindowsSecurityError(f"Cannot verify non-existent path: {path}")

    if sys.platform != "win32":
        mode = path_obj.stat().st_mode
        # Ensure group and others have zero permissions (0o700 for dir, 0o600 for file)
        if mode & 0o077 != 0:
            raise WindowsSecurityError(
                f"Insecure POSIX permissions {oct(stat.S_IMODE(mode))} on {path}; expected 0700/0600"
            )
        return True

    sddl = get_sddl_string(path)
    return _verify_sddl_string(sddl, path)


def _apply_windows_dacl(path: Union[str, Path], sddl: str) -> None:
    """Compile SDDL and apply explicit protected DACL to a Windows path."""
    path_str = str(path)
    p_sd = wintypes.LPVOID()

    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, SDDL_REVISION_1, ctypes.byref(p_sd), None
    ):
        err = ctypes.GetLastError()
        raise WindowsSecurityError(
            f"ConvertStringSecurityDescriptorToSecurityDescriptorW failed for SDDL '{sddl}': error {err}"
        )

    try:
        dacl_present = wintypes.BOOL()
        p_dacl = wintypes.LPVOID()
        dacl_defaulted = wintypes.BOOL()

        if not advapi32.GetSecurityDescriptorDacl(
            p_sd,
            ctypes.byref(dacl_present),
            ctypes.byref(p_dacl),
            ctypes.byref(dacl_defaulted),
        ):
            err = ctypes.GetLastError()
            raise WindowsSecurityError(f"GetSecurityDescriptorDacl failed: error {err}")

        if not dacl_present.value:
            raise WindowsSecurityError("Generated security descriptor lacks a DACL")

        res = advapi32.SetNamedSecurityInfoW(
            path_str,
            SE_FILE_OBJECT,
            DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION,
            None,
            None,
            p_dacl,
            None,
        )
        if res != 0:
            raise WindowsSecurityError(f"SetNamedSecurityInfoW failed for '{path_str}' with Win32 error code {res}")
    finally:
        kernel32.LocalFree(p_sd)


def secure_directory(path: Union[str, Path]) -> None:
    """
    Apply a protected, explicit DACL to a directory.
    Grants access exclusively to Current User (full control, container/object inherit),
    SYSTEM (S-1-5-18), and Administrators (S-1-5-32-544).
    Disables inheritance from parent directories.
    """
    path_obj = Path(path)
    path_obj.mkdir(parents=True, exist_ok=True)

    if sys.platform == "win32":
        user_sid = get_current_user_sid()
        # D:P = Discretionary ACL, Protected (no inheritance)
        # (A;OICI;FA;;;{user_sid}) = Allow, Container/Object inherit, File All Access
        # (A;OICI;FA;;;SY) = Allow SYSTEM
        # (A;OICI;FA;;;BA) = Allow Built-in Administrators
        sddl = f"D:P(A;OICI;FA;;;{user_sid})(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
        _apply_windows_dacl(path_obj, sddl)
        verify_security_descriptor(path_obj, is_directory=True)
    else:
        path_obj.chmod(0o700)
        verify_security_descriptor(path_obj, is_directory=True)


def secure_file(path: Union[str, Path]) -> None:
    """
    Apply a protected, explicit DACL to an existing file.
    Grants access exclusively to Current User (FA), SYSTEM (FA), and Administrators (FA).
    Disables inheritance from parent directories.
    """
    path_obj = Path(path)
    if not path_obj.exists():
        raise WindowsSecurityError(f"Cannot secure non-existent file: {path}")

    if sys.platform == "win32":
        user_sid = get_current_user_sid()
        sddl = f"D:P(A;;FA;;;{user_sid})(A;;FA;;;SY)(A;;FA;;;BA)"
        _apply_windows_dacl(path_obj, sddl)
        verify_security_descriptor(path_obj, is_directory=False)
    else:
        path_obj.chmod(0o600)
        verify_security_descriptor(path_obj, is_directory=False)


def _is_windows_junction(path_obj: Path) -> bool:
    """Return True if path_obj is a Windows NTFS junction (supports Python 3.10+ and 3.12+)."""
    if hasattr(path_obj, "is_junction"):
        return path_obj.is_junction()
    if sys.platform != "win32":
        return False
    try:
        st = os.lstat(path_obj)
    except (OSError, ValueError):
        return False
    reparse_tag = getattr(st, "st_reparse_tag", 0)
    mount_point_tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    if reparse_tag == mount_point_tag:
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
    return bool((file_attrs & reparse_attr) and not stat.S_ISLNK(st.st_mode))


def _is_symlink_or_junction(path_obj: Path) -> bool:
    """Return True if path_obj is a symlink or (on Windows) an NTFS junction."""
    return bool(path_obj.is_symlink() or _is_windows_junction(path_obj))


def _reject_symlink_or_junction(path_obj: Path, label: str) -> None:
    """Raise WindowsSecurityError if path_obj is a symlink or NTFS junction."""
    if path_obj.is_symlink():
        raise WindowsSecurityError(f"{label} '{path_obj}' is a symlink; rejected")
    if _is_windows_junction(path_obj):
        raise WindowsSecurityError(f"{label} '{path_obj}' is a junction; rejected")


def _reject_symlink_or_junction_ancestors(path_obj: Path, label: str) -> None:
    """Reject path_obj and any intermediate ancestor directory that is a symlink or NTFS junction."""
    _reject_symlink_or_junction(path_obj, label)
    for ancestor in path_obj.parents:
        if ancestor == ancestor.parent:
            continue
        _reject_symlink_or_junction(ancestor, "Ancestor directory")


def _open_win32_regular_file_nofollow(
    path_obj: Path,
    desired_access: int,
    creation_disposition: int,
    label: str,
) -> Any:
    """
    Open a regular disk file on Windows without following symlinks/reparse points
    and without FILE_SHARE_DELETE, validating handle type and attributes.
    """
    share_rw = 0x1 | 0x2  # FILE_SHARE_READ | FILE_SHARE_WRITE (no FILE_SHARE_DELETE)
    flags = 0x00200000 | 0x80  # FILE_FLAG_OPEN_REPARSE_POINT | FILE_ATTRIBUTE_NORMAL
    invalid_handle = wintypes.HANDLE(-1).value

    handle = kernel32_le.CreateFileW(
        str(path_obj),
        desired_access,
        share_rw,
        None,
        creation_disposition,
        flags,
        None,
    )
    if handle == invalid_handle or handle is None:
        err = ctypes.get_last_error()
        if creation_disposition == 3 and err in (2, 3):  # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
            raise FileNotFoundError(err, os.strerror(err), str(path_obj))
        raise OSError(err, f"CreateFileW failed for '{path_obj}': error {err}")

    try:
        file_type = kernel32_le.GetFileType(handle)
        if file_type != 0x0001:  # FILE_TYPE_DISK
            raise WindowsSecurityError(
                f"{label} '{path_obj}' is not a regular disk file (type={file_type}); rejected"
            )
        info = _BY_HANDLE_FILE_INFORMATION()
        if not kernel32_le.GetFileInformationByHandle(handle, ctypes.byref(info)):
            err = ctypes.get_last_error()
            raise OSError(err, f"GetFileInformationByHandle failed for '{path_obj}': error {err}")
        if info.dwFileAttributes & 0x0400:  # FILE_ATTRIBUTE_REPARSE_POINT
            raise WindowsSecurityError(f"{label} '{path_obj}' is a symlink or reparse point; rejected")
        if info.dwFileAttributes & 0x0010:  # FILE_ATTRIBUTE_DIRECTORY
            raise WindowsSecurityError(f"{label} '{path_obj}' is a directory; rejected")
        return handle
    except Exception:
        kernel32_le.CloseHandle(handle)
        raise


def _open_lock_file_nofollow(path_obj: Path):
    """
    Open a regular lock file without following symlinks or reparse points.

    On Windows, opens with FILE_FLAG_OPEN_REPARSE_POINT and without FILE_SHARE_DELETE,
    validating that the opened handle is a regular disk file and not a reparse point.
    On POSIX, requires os.O_NOFOLLOW and mode 0o600, failing closed if unavailable.
    """
    if sys.platform == "win32":
        import msvcrt

        generic_rw = 0x80000000 | 0x40000000  # GENERIC_READ | GENERIC_WRITE
        handle = _open_win32_regular_file_nofollow(path_obj, generic_rw, 4, "Lock file")
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
        except Exception:
            kernel32_le.CloseHandle(handle)
            raise
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise WindowsSecurityError(f"Lock file '{path_obj}' is not a regular file; rejected")
        except Exception:
            os.close(fd)
            raise
        return os.fdopen(fd, "a+b")

    if not hasattr(os, "O_NOFOLLOW"):
        raise WindowsSecurityError("Platform lacks os.O_NOFOLLOW required for safe no-follow lock file open.")
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    fd = os.open(str(path_obj), flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise WindowsSecurityError(f"Lock file '{path_obj}' is not a regular file; rejected")
    except Exception:
        os.close(fd)
        raise
    return os.fdopen(fd, "a+b")


def read_secure_text_file(path: Union[str, Path]) -> str:
    """
    Safely read a sensitive UTF-8 text file without following symlinks/junctions
    and verifying security permissions on the opened file handle itself.
    """
    target_path = Path(os.path.abspath(path))
    _reject_symlink_or_junction_ancestors(target_path, "Target path")

    if sys.platform == "win32":
        import msvcrt

        generic_read = 0x80000000  # GENERIC_READ (includes READ_CONTROL)
        handle = _open_win32_regular_file_nofollow(target_path, generic_read, 3, "Target path")
        try:
            sddl = get_handle_sddl_string(handle)
            _verify_sddl_string(sddl, target_path)
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            kernel32_le.CloseHandle(handle)
            raise
        with os.fdopen(fd, "r", encoding="utf-8") as f:
            return f.read()

    if not hasattr(os, "O_NOFOLLOW"):
        raise WindowsSecurityError("Platform lacks os.O_NOFOLLOW required for safe no-follow file open.")
    fd = os.open(str(target_path), os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise WindowsSecurityError(f"Target path '{target_path}' is not a regular file; rejected")
        if st.st_mode & 0o077 != 0:
            raise WindowsSecurityError(
                f"Insecure POSIX permissions {oct(stat.S_IMODE(st.st_mode))} on {target_path}; expected 0600"
            )
    except Exception:
        os.close(fd)
        raise
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        return f.read()


def write_secure_json_file(path: Union[str, Path], data: Dict[str, Any]) -> None:
    """
    Safely and atomically write sensitive JSON metadata to disk:
      1. Ensure parent directory exists and is secured with protected DACL.
      2. Create an empty temporary file.
      3. Apply protected DACL to the empty temporary file BEFORE writing sensitive secrets.
      4. Write the JSON payload.
      5. Re-verify/enforce protected DACL on the temporary file.
      6. Atomically replace the target file.
      7. Re-enforce and verify the protected DACL on the destination file.
      8. Clean up temp file safely on any error without destroying live instance metadata.
    """
    target_path = Path(os.path.abspath(path))
    parent_dir = target_path.parent

    # Prevent symlink/junction redirection attacks before resolving or securing
    _reject_symlink_or_junction_ancestors(target_path, "Target path")

    secure_directory(parent_dir)

    # Unpredictable random temporary file name
    rand_suffix = secrets.token_hex(16)
    tmp_path = parent_dir / f".tmp.{target_path.name}.{os.getpid()}.{rand_suffix}.tmp"

    try:
        # Step 3: Create empty file with exclusive creation semantics (O_CREAT | O_EXCL)
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        if sys.platform == "win32":
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
        else:
            if not hasattr(os, "O_NOFOLLOW"):
                raise WindowsSecurityError("Platform lacks os.O_NOFOLLOW required for safe temp file creation.")
            flags |= os.O_NOFOLLOW

        fd = os.open(str(tmp_path), flags, 0o600)
        os.close(fd)

        # Step 4: Secure permissions before secrets enter the file
        secure_file(tmp_path)

        # Step 5: Write payload
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())

        # Step 6: Enforce DACL again after write
        secure_file(tmp_path)

        # Before replace, re-verify target and ancestor directories are not symlinks/junctions
        _reject_symlink_or_junction_ancestors(target_path, "Target path")

        # Step 7: Atomic replacement
        tmp_path.replace(target_path)

        # Step 8: Re-secure and verify final target
        secure_file(target_path)
        verify_security_descriptor(target_path, is_directory=False)
    except Exception:
        # Step 9: Clean up tmp file on failure; do NOT delete target_path!
        try:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        raise


@contextmanager
def interprocess_file_lock(lock_path: Union[str, Path], timeout: float = 10.0):
    """
    Acquire an exclusive cross-process filesystem lock.
    Uses Win32/msvcrt byte locking on Windows, and fcntl.flock on POSIX.
    Blocks up to timeout seconds. Raises TimeoutError if lock cannot be acquired.
    Kernel automatically releases lock if process crashes or is killed.
    """
    path_obj = Path(os.path.abspath(lock_path))
    parent_dir = path_obj.parent
    _reject_symlink_or_junction_ancestors(path_obj, "Lock file")
    parent_dir.mkdir(parents=True, exist_ok=True)

    if sys.platform == "win32":
        try:
            secure_directory(parent_dir)
        except Exception:
            pass

    deadline = time.time() + max(0.1, timeout)
    f = None

    try:
        f = _open_lock_file_nofollow(path_obj)
        _reject_symlink_or_junction(path_obj, "Lock file")
        fd = f.fileno()

        locked = False
        while time.time() < deadline:
            if sys.platform == "win32":
                import msvcrt

                try:
                    f.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    locked = True
                    break
                except (OSError, IOError):
                    time.sleep(0.05)
            else:
                import fcntl

                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except (OSError, IOError):
                    time.sleep(0.05)

        if not locked:
            raise TimeoutError(f"Timed out after {timeout:.1f}s acquiring lockfile '{path_obj}'")

        try:
            # Serialize lock-file hardening and first-byte initialization. On
            # Windows, concurrent DACL updates / writes before acquiring the
            # byte-range lock can race when several processes initialize a new
            # empty lock file at once.
            _reject_symlink_or_junction(path_obj, "Lock file")
            if sys.platform == "win32":
                try:
                    secure_file(path_obj)
                except Exception:
                    pass

            # Windows byte-range locks can cover byte 0 even while the file is
            # empty. Initialize it only after owning the lock.
            f.seek(0, os.SEEK_END)
            if f.tell() == 0:
                f.write(b"\x00")
                f.flush()

            yield
        finally:
            if sys.platform == "win32":
                import msvcrt

                try:
                    f.seek(0)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                except Exception:
                    pass
            else:
                import fcntl

                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except Exception:
                    pass
    finally:
        if f is not None:
            try:
                f.close()
            except Exception:
                pass
