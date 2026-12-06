"""Test-only Windows DPAPI CurrentUser key-protection probe."""

from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

CRYPTPROTECT_UI_FORBIDDEN = 0x1
ERROR_INVALID_DATA = 13


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),
    wintypes.LPCWSTR,
    ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(DATA_BLOB),
]
crypt32.CryptProtectData.restype = wintypes.BOOL
crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(DATA_BLOB),
    ctypes.POINTER(wintypes.LPWSTR),
    ctypes.POINTER(DATA_BLOB),
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(DATA_BLOB),
]
crypt32.CryptUnprotectData.restype = wintypes.BOOL
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p


def _blob(data: bytes) -> tuple[DATA_BLOB, ctypes.Array]:
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def _bytes(blob: DATA_BLOB) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def protect_current_user(plaintext: bytes) -> bytes:
    source, source_buffer = _blob(plaintext)
    output = DATA_BLOB()
    if not crypt32.CryptProtectData(
        ctypes.byref(source),
        "MWS File Bridge test key",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(output),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return _bytes(output)
    finally:
        kernel32.LocalFree(output.pbData)


def unprotect_current_user(ciphertext: bytes) -> bytes:
    source, source_buffer = _blob(ciphertext)
    output = DATA_BLOB()
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(output)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return _bytes(output)
    finally:
        kernel32.LocalFree(output.pbData)


def run_probe() -> list[str]:
    key = os.urandom(32)
    encrypted = protect_current_user(key)
    if encrypted == key or not encrypted:
        raise AssertionError("DPAPI did not produce protected key material")
    if unprotect_current_user(encrypted) != key:
        raise AssertionError("CurrentUser DPAPI round-trip failed")
    results = ["DPAPI CurrentUser protects and restores a random 256-bit key"]

    damaged = bytearray(encrypted)
    damaged[len(damaged) // 2] ^= 0x40
    try:
        unprotect_current_user(bytes(damaged))
    except OSError:
        pass
    else:
        raise AssertionError("tampered DPAPI blob was accepted")
    results.append("tampered protected key blob is rejected")

    other_key = os.urandom(32)
    if unprotect_current_user(encrypted) != key or other_key == key:
        raise AssertionError("protected key material unexpectedly changed")
    results.append("protected key remains bound to its original plaintext")
    return results


if __name__ == "__main__":
    for result in run_probe():
        print(f"PASS: {result}")
