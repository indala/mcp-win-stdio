"""Test-only persistent DPAPI key-store probe for Windows."""

from __future__ import annotations

import ctypes
import os
import secrets
import tempfile
from pathlib import Path

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

from tools.file_bridge_dpapi_probe import protect_current_user, unprotect_current_user
from tools.file_bridge_staging_security_probe import (
    FILE_ATTRIBUTE_DIRECTORY,
    FILE_ATTRIBUTE_REPARSE_POINT,
    FILE_FLAG_OPEN_REPARSE_POINT,
    FILE_READ_ATTRIBUTES,
    INVALID_HANDLE_VALUE,
    OPEN_EXISTING,
    READ_CONTROL,
    SYNCHRONIZE,
    attributes,
    current_user_sid,
    kernel32,
    verify_exact_dacl,
)

MAGIC = b"MWS-FILE-BRIDGE-KEY\x00\x01"
KEY_SIZE = 32
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_READ = 0x1
FILE_SHARE_WRITE = 0x2
CREATE_NEW = 1
FILE_ATTRIBUTE_NORMAL = 0x80

advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    ctypes.c_wchar_p,
    ctypes.c_ulong,
    ctypes.POINTER(ctypes.c_void_p),
    ctypes.POINTER(ctypes.c_ulong),
]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = ctypes.c_int
kernel32.WriteFile.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_ulong,
    ctypes.POINTER(ctypes.c_ulong),
    ctypes.c_void_p,
]
kernel32.WriteFile.restype = ctypes.c_int
kernel32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
kernel32.FlushFileBuffers.restype = ctypes.c_int
kernel32.GetFileSizeEx.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong)]
kernel32.GetFileSizeEx.restype = ctypes.c_int


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", ctypes.c_ulong),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", ctypes.c_int),
    ]


def _open_key_file(path: Path) -> int:
    handle = kernel32.CreateFileW(
        str(path),
        READ_CONTROL | FILE_READ_ATTRIBUTES | SYNCHRONIZE | GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        None,
        OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT,
        None,
    )
    if handle == INVALID_HANDLE_VALUE:
        raise ctypes.WinError(ctypes.get_last_error(), f"open key file {path}")
    return int(handle)


def _verify_key_file(path: Path) -> None:
    handle = _open_key_file(path)
    try:
        info = attributes(handle)
        if info.FileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY):
            raise ValueError("persistent key handle is a reparse point or directory")
        verify_exact_dacl(handle, directory=False, allow_owner_rights=True)
    finally:
        kernel32.CloseHandle(handle)


def _read_key_record(path: Path) -> bytes:
    """Read the verified record through the same no-follow handle used for ACL checks."""
    handle = _open_key_file(path)
    try:
        info = attributes(handle)
        if info.FileAttributes & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DIRECTORY):
            raise ValueError("persistent key handle is a reparse point or directory")
        verify_exact_dacl(handle, directory=False, allow_owner_rights=True)
        size = ctypes.c_longlong()
        if not kernel32.GetFileSizeEx(handle, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error(), "get persistent key record size")
        if size.value <= 0 or size.value > 65536:
            raise ValueError("persistent key record size is outside the accepted bound")
        buffer = ctypes.create_string_buffer(size.value)
        read = ctypes.c_ulong()
        if not kernel32.ReadFile(handle, buffer, size.value, ctypes.byref(read), None):
            raise ctypes.WinError(ctypes.get_last_error(), "read persistent key record")
        if read.value != size.value:
            raise OSError("persistent key record changed or was truncated during read")
        return buffer.raw[: read.value]
    finally:
        kernel32.CloseHandle(handle)


def _seal(key: bytes) -> bytes:
    if len(key) != KEY_SIZE:
        raise ValueError("key must be exactly 256 bits")
    return MAGIC + protect_current_user(key)


def _unseal(record: bytes) -> bytes:
    if not record.startswith(MAGIC):
        raise ValueError("key record has an unknown format/version")
    key = unprotect_current_user(record[len(MAGIC) :])
    if len(key) != KEY_SIZE:
        raise ValueError("unprotected key has an invalid length")
    return key


def create_key_file(path: Path, key: bytes) -> None:
    """Create with a protected DACL in the CreateFileW call; never overwrite."""
    payload = _seal(key)
    # Explicit owner avoids the elevated-runner default owner (Administrators).
    sddl = f"O:{current_user_sid()}D:P(A;;FA;;;{current_user_sid()})(A;;FA;;;SY)(A;;FA;;;BA)(A;;FA;;;OW)"
    security_descriptor = ctypes.c_void_p()
    descriptor_size = ctypes.c_ulong()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(security_descriptor), ctypes.byref(descriptor_size)
    ):
        raise ctypes.WinError(ctypes.get_last_error(), "build protected key-file security descriptor")
    handle = INVALID_HANDLE_VALUE
    try:
        security = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), security_descriptor, False)
        handle = kernel32.CreateFileW(
            str(path),
            GENERIC_WRITE | READ_CONTROL | FILE_READ_ATTRIBUTES | SYNCHRONIZE,
            0,
            ctypes.byref(security),
            CREATE_NEW,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )
        if handle == INVALID_HANDLE_VALUE:
            error = ctypes.get_last_error()
            if error in (80, 183):
                raise FileExistsError(error, "key file already exists", str(path))
            raise ctypes.WinError(error, f"create protected key file {path}")

        # Verify the exact protected owner/DACL before writing any key record bytes.
        verify_exact_dacl(int(handle), directory=False, allow_owner_rights=True)
        buffer = ctypes.create_string_buffer(payload)
        written = ctypes.c_ulong()
        if not kernel32.WriteFile(handle, buffer, len(payload), ctypes.byref(written), None):
            raise ctypes.WinError(ctypes.get_last_error(), "write protected key record")
        if written.value != len(payload):
            raise OSError("short write while persisting protected key record")
        if not kernel32.FlushFileBuffers(handle):
            raise ctypes.WinError(ctypes.get_last_error(), "flush protected key record")
    finally:
        if handle != INVALID_HANDLE_VALUE:
            kernel32.CloseHandle(handle)
        if security_descriptor.value:
            kernel32.LocalFree(security_descriptor)


def load_key_file(path: Path) -> bytes:
    if not path.exists():
        raise FileNotFoundError("persistent File Bridge key is missing; refusing regeneration")
    return _unseal(_read_key_record(path))


def rotate_key_file(path: Path, new_key: bytes) -> None:
    """Explicit atomic replacement; caller must have migrated authenticated state."""
    temporary = path.with_name(path.name + ".rotation-" + secrets.token_hex(16))
    create_key_file(temporary, new_key)
    # Validate the exact new record before the atomic same-directory replace.
    if load_key_file(temporary) != new_key:
        raise RuntimeError("new key record did not verify")
    os.replace(temporary, path)
    _verify_key_file(path)
    if load_key_file(path) != new_key:
        raise RuntimeError("rotated key record did not verify")


def run_probe() -> list[str]:
    results: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-key-store-") as directory:
        root = Path(directory)
        key_path = root / "file-bridge.key"
        key = os.urandom(KEY_SIZE)
        create_key_file(key_path, key)
        if load_key_file(key_path) != key:
            raise AssertionError("persistent DPAPI key round-trip failed")
        results.append("create-new DPAPI key record persists and round-trips")

        try:
            create_key_file(key_path, os.urandom(KEY_SIZE))
        except FileExistsError:
            pass
        else:
            raise AssertionError("existing key file was overwritten")
        results.append("existing key record is never silently replaced")

        missing = root / "missing.key"
        try:
            load_key_file(missing)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("missing key triggered implicit regeneration")
        results.append("missing key fails closed without regeneration")

        damaged_path = root / "corrupt.key"
        create_key_file(damaged_path, os.urandom(KEY_SIZE))
        damaged_path.write_bytes(b"not-a-valid-key-record")
        _verify_key_file(damaged_path)
        try:
            load_key_file(damaged_path)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupt key record was accepted")
        results.append("corrupt key record fails closed")

        rotated = os.urandom(KEY_SIZE)
        rotate_key_file(key_path, rotated)
        if load_key_file(key_path) != rotated:
            raise AssertionError("explicit key rotation failed")
        results.append("explicit atomic key replacement verifies")

        # DPAPI ciphertext must not contain the plaintext key.
        if key in key_path.read_bytes():
            raise AssertionError("plaintext key material appears in the key file")
        results.append("persistent key file contains protected rather than plaintext key bytes")
    return results


if __name__ == "__main__":
    for result in run_probe():
        print(f"PASS: {result}")
