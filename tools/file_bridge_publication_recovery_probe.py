"""Test-only NTFS publication and PUBLISHED crash-recovery probe."""

from __future__ import annotations

import ctypes
import hashlib
import hmac
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
import winreg
from ctypes import wintypes
from pathlib import Path
from typing import Any

if os.name != "nt":
    raise SystemExit("This probe requires Windows NTFS.")

from tools import file_bridge_ntfs_probe as ntfs
from tools.file_bridge_generation_anchor_probe import read_anchor, write_anchor

LEDGER = "publication-ledger.json"
LEDGER_NEXT = "ledger.json.next"
ANCHOR_NEXT_NAME = LEDGER_NEXT
STAGING = ".mws-file-transfer-staging-v1"
ANCHOR_REGISTRY_BASE = r"Software\MWS\FileBridge\GenerationAnchorProbe"
SCHEMA = 1
STAGE_RE = re.compile(r"^transfer-([0-9a-f]{32})\.part$")
CLEANUP_RE = re.compile(r"^cleanup-([0-9a-f]{32})\.link$")

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
FILE_READ_DATA = 0x0001
FILE_READ_ATTRIBUTES = 0x0080
DELETE = 0x00010000
SYNCHRONIZE = 0x00100000
FILE_OPEN = 1
FILE_DIRECTORY_FILE = 0x00000001
FILE_NON_DIRECTORY_FILE = 0x00000040
FILE_SYNCHRONOUS_IO_NONALERT = 0x00000020
FILE_OPEN_REPARSE_POINT = 0x00200000
FILE_DISPOSITION_INFORMATION_CLASS = 13
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
STATUS_SUCCESS = 0
STATUS_OBJECT_NAME_COLLISION = 0xC0000035


class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]


class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", FILETIME),
        ("ftLastAccessTime", FILETIME),
        ("ftLastWriteTime", FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]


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


class FILE_DISPOSITION_INFORMATION(ctypes.Structure):
    _fields_ = [("DeleteFile", wintypes.BOOLEAN)]


kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(BY_HANDLE_FILE_INFORMATION)]
kernel32.GetFileInformationByHandle.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [
    wintypes.HANDLE,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.LPVOID,
]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.SetFilePointerEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_longlong,
    ctypes.POINTER(ctypes.c_longlong),
    wintypes.DWORD,
]
kernel32.SetFilePointerEx.restype = wintypes.BOOL
kernel32.CreateHardLinkW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPVOID]
kernel32.CreateHardLinkW.restype = wintypes.BOOL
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


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def seal(payload: dict[str, Any], key: bytes) -> bytes:
    mac = hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()
    return canonical({"payload": payload, "hmac_sha256": mac}) + b"\n"


def verify(blob: bytes, key: bytes) -> dict[str, Any]:
    envelope = json.loads(blob)
    if not isinstance(envelope, dict) or set(envelope) != {"payload", "hmac_sha256"}:
        raise ValueError("publication ledger envelope is invalid")
    payload = envelope["payload"]
    if not isinstance(payload, dict) or not hmac.compare_digest(
        hmac.new(key, canonical(payload), hashlib.sha256).hexdigest(), str(envelope["hmac_sha256"])
    ):
        raise ValueError("publication ledger authentication failed")
    required = {
        "schema",
        "generation",
        "transfer_id",
        "stage_name",
        "cleanup_name",
        "destination_name",
        "size",
        "sha256",
        "volume_serial",
        "file_id",
        "state",
    }
    if set(payload) != required or payload["schema"] != SCHEMA:
        raise ValueError("publication ledger schema is invalid")
    if type(payload["generation"]) is not int or payload["generation"] < 1:
        raise ValueError("publication generation is invalid")
    transfer_id = payload["transfer_id"]
    if not isinstance(transfer_id, str) or not re.fullmatch(r"[0-9a-f]{32}", transfer_id):
        raise ValueError("publication transfer ID is invalid")
    if payload["stage_name"] != f"transfer-{transfer_id}.part":
        raise ValueError("publication stage name is invalid")
    if payload["cleanup_name"] != f"cleanup-{transfer_id}.link":
        raise ValueError("publication cleanup name is invalid")
    if payload["destination_name"] != f"published-{transfer_id}.bin":
        raise ValueError("publication destination name is invalid")
    if type(payload["size"]) is not int or payload["size"] < 0:
        raise ValueError("publication size is invalid")
    if not isinstance(payload["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", payload["sha256"]):
        raise ValueError("publication digest is invalid")
    for field in ("volume_serial", "file_id"):
        if type(payload[field]) is not int or payload[field] < 0:
            raise ValueError(f"publication {field} is invalid")
    if payload["state"] not in {"verified", "published"}:
        raise ValueError("publication state is invalid")
    return payload


def win_check(ok: Any, label: str) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error(), label)


def open_relative(parent: int, name: str, *, delete: bool = False) -> int:
    buffer = ctypes.create_unicode_buffer(name)
    us = UNICODE_STRING(len(name) * 2, (len(name) + 1) * 2, ctypes.cast(buffer, wintypes.LPWSTR))
    oa = OBJECT_ATTRIBUTES(ctypes.sizeof(OBJECT_ATTRIBUTES), parent, ctypes.pointer(us), 0x40, None, None)
    iosb = IO_STATUS_BLOCK()
    handle = wintypes.HANDLE()
    access = FILE_READ_DATA | FILE_READ_ATTRIBUTES | SYNCHRONIZE | (DELETE if delete else 0)
    # Share-read only prevents an existing or new writer/deleter racing the byte check.
    status = ntdll.NtCreateFile(
        ctypes.byref(handle),
        access,
        ctypes.byref(oa),
        ctypes.byref(iosb),
        None,
        0x80,
        0x1,
        FILE_OPEN,
        FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT | FILE_NON_DIRECTORY_FILE,
        None,
        0,
    )
    if status < 0:
        code = ntdll.RtlNtStatusToDosError(status)
        raise OSError(int(code), f"NtCreateFile({name}) failed: 0x{status & 0xFFFFFFFF:08X}")
    if handle.value is None:
        raise OSError(f"NtCreateFile({name}) returned a null handle")
    return handle.value


def identity_and_bytes(handle: int) -> tuple[int, int, int, str]:
    info = BY_HANDLE_FILE_INFORMATION()
    win_check(kernel32.GetFileInformationByHandle(handle, ctypes.byref(info)), "GetFileInformationByHandle")
    if info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError("reparse-point file rejected")
    size = (int(info.nFileSizeHigh) << 32) | int(info.nFileSizeLow)
    file_id = (int(info.nFileIndexHigh) << 32) | int(info.nFileIndexLow)
    win_check(kernel32.SetFilePointerEx(handle, 0, None, 0), "SetFilePointerEx")
    hasher = hashlib.sha256()
    total = 0
    while True:
        buf = ctypes.create_string_buffer(1024 * 64)
        count = wintypes.DWORD()
        win_check(kernel32.ReadFile(handle, buf, len(buf), ctypes.byref(count), None), "ReadFile")
        if count.value == 0:
            break
        chunk = ctypes.string_at(buf, count.value)
        total += len(chunk)
        hasher.update(chunk)
    if total != size:
        raise RuntimeError("opened file size changed while hashing")
    after = BY_HANDLE_FILE_INFORMATION()
    win_check(
        kernel32.GetFileInformationByHandle(handle, ctypes.byref(after)), "GetFileInformationByHandle(after read)"
    )
    after_size = (int(after.nFileSizeHigh) << 32) | int(after.nFileSizeLow)
    after_id = (int(after.nFileIndexHigh) << 32) | int(after.nFileIndexLow)
    if (after.dwVolumeSerialNumber, after_id, after_size) != (info.dwVolumeSerialNumber, file_id, size):
        raise RuntimeError("file identity or size changed while hashing")
    return int(info.dwVolumeSerialNumber), file_id, size, hasher.hexdigest()


def delete_open_handle(handle: int) -> None:
    info = FILE_DISPOSITION_INFORMATION(True)
    iosb = IO_STATUS_BLOCK()
    status = ntdll.NtSetInformationFile(
        handle, ctypes.byref(iosb), ctypes.byref(info), ctypes.sizeof(info), FILE_DISPOSITION_INFORMATION_CLASS
    )
    if status < 0:
        code = ntdll.RtlNtStatusToDosError(status)
        raise OSError(int(code), f"FileDispositionInformation failed: 0x{status & 0xFFFFFFFF:08X}")


def write_initial(root: Path, root_id: str, payload: dict[str, Any], key: bytes) -> None:
    blob = seal(payload, key)
    with (root / LEDGER).open("xb") as stream:
        stream.write(blob)
        stream.flush()
        os.fsync(stream.fileno())
    write_anchor(
        root_id, {"schema": 1, "generation": payload["generation"], "ledger_sha256": digest(blob), "pending": None}
    )


def commit_payload(
    root: Path,
    root_id: str,
    payload: dict[str, Any],
    key: bytes,
    *,
    crash_at: str | None = None,
) -> None:
    anchor = read_anchor(root_id)
    ledger_path = root / LEDGER
    old_blob = ledger_path.read_bytes()
    old_payload = verify(old_blob, key)
    if anchor["pending"] is not None or anchor["generation"] != old_payload["generation"]:
        raise RuntimeError("publication ledger anchor is not ready for transition")
    if digest(old_blob) != anchor["ledger_sha256"]:
        raise RuntimeError("publication ledger does not match generation anchor")
    payload["generation"] = anchor["generation"] + 1
    next_blob = seal(payload, key)
    next_path = root / LEDGER_NEXT
    with next_path.open("xb") as stream:
        stream.write(next_blob)
        stream.flush()
        os.fsync(stream.fileno())
    if crash_at == "after_temp_flush":
        os._exit(51)
    pending = {
        "from_generation": anchor["generation"],
        "to_generation": payload["generation"],
        "old_sha256": anchor["ledger_sha256"],
        "new_sha256": digest(next_blob),
        "temp_name": ANCHOR_NEXT_NAME,
    }
    write_anchor(
        root_id,
        {"schema": 1, "generation": anchor["generation"], "ledger_sha256": anchor["ledger_sha256"], "pending": pending},
    )
    if crash_at == "after_pending_anchor":
        os._exit(52)
    os.replace(next_path, ledger_path)
    if crash_at == "after_ledger_replace":
        os._exit(53)
    write_anchor(
        root_id, {"schema": 1, "generation": payload["generation"], "ledger_sha256": digest(next_blob), "pending": None}
    )


def recover_pending_ledger(root: Path, root_id: str, key: bytes) -> str:
    """Reconcile only a journaled exact old/new ledger transition; preserve unbound candidates."""
    anchor = read_anchor(root_id)
    ledger_path = root / LEDGER
    next_path = root / LEDGER_NEXT
    ledger_blob = ledger_path.read_bytes()
    ledger_digest = digest(ledger_blob)
    pending = anchor["pending"]
    if pending is None:
        if next_path.exists():
            raise RuntimeError("unbound ledger candidate exists without a pending anchor; preserving artifacts")
        if ledger_digest != anchor["ledger_sha256"]:
            raise RuntimeError("publication ledger is stale or mismatched against anchor without a pending transition")
        payload = verify(ledger_blob, key)
        if payload["generation"] != anchor["generation"]:
            raise RuntimeError("publication ledger generation mismatches anchor")
        return "already consistent"

    if ledger_digest == pending["new_sha256"]:
        payload = verify(ledger_blob, key)
        if payload["generation"] != pending["to_generation"]:
            raise RuntimeError("replaced publication ledger has an unexpected generation")
        write_anchor(
            root_id,
            {
                "schema": 1,
                "generation": pending["to_generation"],
                "ledger_sha256": pending["new_sha256"],
                "pending": None,
            },
        )
        return "finalized anchor after publication ledger replacement"

    if ledger_digest == pending["old_sha256"]:
        old_payload = verify(ledger_blob, key)
        if old_payload["generation"] != pending["from_generation"]:
            raise RuntimeError("old publication ledger has an unexpected generation")
        if not next_path.exists():
            write_anchor(
                root_id,
                {
                    "schema": 1,
                    "generation": pending["from_generation"],
                    "ledger_sha256": pending["old_sha256"],
                    "pending": None,
                },
            )
            return "aborted journaled transition with intact old ledger and no candidate"
        candidate = next_path.read_bytes()
        if digest(candidate) != pending["new_sha256"]:
            raise RuntimeError("pending publication candidate is ambiguous; preserving ledger and candidate")
        candidate_payload = verify(candidate, key)
        if candidate_payload["generation"] != pending["to_generation"]:
            raise RuntimeError("pending publication candidate generation is invalid")
        os.replace(next_path, ledger_path)
        write_anchor(
            root_id,
            {
                "schema": 1,
                "generation": pending["to_generation"],
                "ledger_sha256": pending["new_sha256"],
                "pending": None,
            },
        )
        return "rolled forward journaled publication candidate"

    raise RuntimeError("publication ledger matches neither side of pending transition; preserving evidence")


def load_consistent(root: Path, root_id: str, key: bytes) -> dict[str, Any]:
    recover_pending_ledger(root, root_id, key)
    anchor = read_anchor(root_id)
    blob = (root / LEDGER).read_bytes()
    payload = verify(blob, key)
    if payload["generation"] != anchor["generation"] or digest(blob) != anchor["ledger_sha256"]:
        raise RuntimeError("publication ledger is stale or mismatched against generation anchor")
    return payload


def recover(root: Path, root_id: str, key: bytes) -> str:
    payload = load_consistent(root, root_id, key)
    root_handle = ntfs.pin_directory(root)
    staging_handle = ntfs.nt_open_relative(root_handle, STAGING, directory=True)
    try:
        if ntfs.attrs_for(staging_handle).FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            raise RuntimeError("staging directory is a reparse point; preserving artifacts")
        if payload["state"] == "verified":
            try:
                destination_handle = open_relative(root_handle, payload["destination_name"])
            except OSError as exc:
                if exc.errno not in (2, 3):
                    raise
                destination_handle = None
            if destination_handle is None:
                stage_handle = open_relative(staging_handle, payload["stage_name"])
                try:
                    observed_stage = identity_and_bytes(stage_handle)
                    expected_stage = (payload["volume_serial"], payload["file_id"], payload["size"], payload["sha256"])
                    if observed_stage != expected_stage:
                        raise RuntimeError("VERIFIED staging file identity/content mismatch")
                finally:
                    kernel32.CloseHandle(stage_handle)
                return "verified stage remains unpublished"
            try:
                observed = identity_and_bytes(destination_handle)
                expected = (payload["volume_serial"], payload["file_id"], payload["size"], payload["sha256"])
                if observed != expected:
                    raise RuntimeError("destination identity or content differs from authenticated VERIFIED ledger")
            finally:
                kernel32.CloseHandle(destination_handle)
            published = dict(payload)
            published["state"] = "published"
            commit_payload(root, root_id, published, key)
            payload = load_consistent(root, root_id, key)
        if payload["state"] != "published":
            raise RuntimeError("unexpected publication state")
        destination_handle = open_relative(root_handle, payload["destination_name"])
        try:
            observed = identity_and_bytes(destination_handle)
            expected = (payload["volume_serial"], payload["file_id"], payload["size"], payload["sha256"])
            if observed != expected:
                raise RuntimeError("PUBLISHED destination identity/content mismatch")
        finally:
            kernel32.CloseHandle(destination_handle)

        # Delete only the exact authenticated artifact after its no-follow handle proves
        # the original volume, file ID, byte count, and digest. Unknown artifacts survive.
        try:
            cleanup_handle = open_relative(staging_handle, payload["cleanup_name"], delete=True)
        except OSError as exc:
            if exc.errno not in (2, 3):
                raise
            return "PUBLISHED destination verified; no ledger-bound cleanup artifact remains"
        try:
            observed = identity_and_bytes(cleanup_handle)
            expected = (payload["volume_serial"], payload["file_id"], payload["size"], payload["sha256"])
            if observed != expected:
                raise RuntimeError("ambiguous cleanup artifact identity; preserving it")
            delete_open_handle(cleanup_handle)
        finally:
            kernel32.CloseHandle(cleanup_handle)
        return "PUBLISHED destination verified; exact ledger-bound staging link removed"
    finally:
        kernel32.CloseHandle(staging_handle)
        kernel32.CloseHandle(root_handle)


def child_publish(root: Path, transfer_id: str, mode: str) -> int:
    root_handle = ntfs.pin_directory(root)
    staging_handle = ntfs.nt_open_relative(root_handle, STAGING, directory=True)
    source_handle = ntfs.nt_open_relative(staging_handle, f"transfer-{transfer_id}.part", directory=False)
    try:
        status = ntfs.rename_relative(source_handle, root_handle, f"published-{transfer_id}.bin", replace=False)
        if status == STATUS_OBJECT_NAME_COLLISION:
            return 44
        if status != STATUS_SUCCESS:
            ntfs.nt_check(ctypes.c_long(status).value, "handle-relative publication rename")
        if mode == "after_rename":
            os._exit(41)
        if mode == "after_published_record":
            key = bytes.fromhex(os.environ["MWS_PROBE_KEY"])
            root_id = os.environ["MWS_PROBE_ROOT_ID"]
            payload = load_consistent(root, root_id, key)
            payload["state"] = "published"
            commit_payload(root, root_id, payload, key)
            os._exit(42)
        if mode in {"after_temp_flush", "after_pending_anchor", "after_ledger_replace"}:
            key = bytes.fromhex(os.environ["MWS_PROBE_KEY"])
            root_id = os.environ["MWS_PROBE_ROOT_ID"]
            payload = load_consistent(root, root_id, key)
            payload["state"] = "published"
            commit_payload(root, root_id, payload, key, crash_at=mode)
        return 0
    finally:
        kernel32.CloseHandle(source_handle)
        kernel32.CloseHandle(staging_handle)
        kernel32.CloseHandle(root_handle)


def run_child(root: Path, root_id: str, transfer_id: str, key: bytes, mode: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")
    env["MWS_PROBE_KEY"] = key.hex()
    env["MWS_PROBE_ROOT_ID"] = root_id
    return subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), "--child", str(root), transfer_id, mode],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )


def fixture(root: Path, root_id: str, *, occupied: bool = False) -> tuple[dict[str, Any], bytes]:
    root.mkdir()
    staging = root / STAGING
    staging.mkdir()
    key = os.urandom(32)
    transfer_id = uuid.uuid4().hex
    stage_name = f"transfer-{transfer_id}.part"
    cleanup_name = f"cleanup-{transfer_id}.link"
    destination_name = f"published-{transfer_id}.bin"
    payload_bytes = b"MWS publication recovery fixture\x00" * 31
    root_handle = ntfs.pin_directory(root)
    staging_handle = ntfs.nt_open_relative(root_handle, STAGING, directory=True)
    stage_handle = ntfs.create_stage(staging_handle, stage_name, payload_bytes)
    kernel32.CloseHandle(stage_handle)
    try:
        read_handle = open_relative(staging_handle, stage_name)
        try:
            volume, file_id, size, sha = identity_and_bytes(read_handle)
        finally:
            kernel32.CloseHandle(read_handle)
    finally:
        kernel32.CloseHandle(staging_handle)
        kernel32.CloseHandle(root_handle)
    # A hard link models a ledger-bound staging cleanup artifact that can remain
    # after publication; both names refer to the same NTFS file ID.
    win_check(
        kernel32.CreateHardLinkW(str(staging / cleanup_name), str(staging / stage_name), None),
        "CreateHardLinkW(cleanup fixture)",
    )
    if occupied:
        (root / destination_name).write_bytes(b"pre-existing destination")
    payload = {
        "schema": SCHEMA,
        "generation": 1,
        "transfer_id": transfer_id,
        "stage_name": stage_name,
        "cleanup_name": cleanup_name,
        "destination_name": destination_name,
        "size": size,
        "sha256": sha,
        "volume_serial": volume,
        "file_id": file_id,
        "state": "verified",
    }
    write_initial(root, root_id, payload, key)
    return payload, key


def run_probe() -> list[str]:
    results: list[str] = []
    anchor_ids: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-publication-recovery-") as temp:
        base = Path(temp)
        # Rename completed, process died before PUBLISHED ledger/anchor update.
        root = base / "after-rename"
        root_id = uuid.uuid4().hex
        anchor_ids.append(root_id)
        entry, key = fixture(root, root_id)
        child = run_child(root, root_id, entry["transfer_id"], key, "after_rename")
        if child.returncode != 41:
            raise AssertionError(f"after-rename crash fixture failed: {child.returncode} {child.stderr}")
        if load_consistent(root, root_id, key)["state"] != "verified":
            raise AssertionError("pre-publication crash did not retain VERIFIED ledger")
        outcome = recover(root, root_id, key)
        published = load_consistent(root, root_id, key)
        if published["state"] != "published" or "removed" not in outcome:
            raise AssertionError("recovery did not verify destination and finalize PUBLISHED state")
        if (root / STAGING / entry["cleanup_name"]).exists():
            raise AssertionError("exact ledger-bound staging link was not removed")
        results.append(
            "post-rename crash recovers only after destination file ID, volume, size, and SHA-256 match VERIFIED ledger"
        )

        # PUBLISHED record is durable, but process dies before cleanup.
        root2 = base / "after-published-record"
        root_id2 = uuid.uuid4().hex
        anchor_ids.append(root_id2)
        entry2, key2 = fixture(root2, root_id2)
        child2 = run_child(root2, root_id2, entry2["transfer_id"], key2, "after_published_record")
        if child2.returncode != 42:
            raise AssertionError(f"after-PUBLISHED crash fixture failed: {child2.returncode} {child2.stderr}")
        if load_consistent(root2, root_id2, key2)["state"] != "published":
            raise AssertionError("PUBLISHED ledger was not committed before simulated crash")
        (root2 / "unrelated.keep").write_bytes(b"preserve me")
        outcome2 = recover(root2, root_id2, key2)
        if "removed" not in outcome2 or (root2 / "unrelated.keep").read_bytes() != b"preserve me":
            raise AssertionError("cleanup did not remove only the authenticated artifact")
        results.append(
            "crash after PUBLISHED record cleans the exact authenticated staging link and preserves unrelated files"
        )

        # A substituted artifact with the expected name but a different file ID is ambiguous.
        root3 = base / "ambiguous-cleanup"
        root_id3 = uuid.uuid4().hex
        anchor_ids.append(root_id3)
        entry3, key3 = fixture(root3, root_id3)
        child3 = run_child(root3, root_id3, entry3["transfer_id"], key3, "after_published_record")
        if child3.returncode != 42:
            raise AssertionError("could not create PUBLISHED cleanup fixture")
        cleanup = root3 / STAGING / entry3["cleanup_name"]
        cleanup.unlink()
        cleanup.write_bytes(b"substituted artifact")
        try:
            recover(root3, root_id3, key3)
        except RuntimeError as exc:
            if "ambiguous cleanup" not in str(exc):
                raise
        else:
            raise AssertionError("substituted cleanup artifact was accepted")
        if cleanup.read_bytes() != b"substituted artifact":
            raise AssertionError("ambiguous cleanup artifact was modified")
        results.append(
            "substituted cleanup artifact with mismatched file identity is preserved and recovery fails closed"
        )

        # Destination bytes changed after rename: file identity alone is insufficient.
        root4 = base / "corrupt-destination"
        root_id4 = uuid.uuid4().hex
        anchor_ids.append(root_id4)
        entry4, key4 = fixture(root4, root_id4)
        child4 = run_child(root4, root_id4, entry4["transfer_id"], key4, "after_rename")
        if child4.returncode != 41:
            raise AssertionError("could not create corrupt-destination fixture")
        (root4 / entry4["destination_name"]).write_bytes(b"corrupted")
        try:
            recover(root4, root_id4, key4)
        except RuntimeError as exc:
            if "destination identity or content" not in str(exc):
                raise
        else:
            raise AssertionError("corrupted destination was published")
        results.append("destination content corruption is rejected even when the path exists")

        # No-overwrite collision must leave both the original destination and source intact.
        root5 = base / "collision"
        root_id5 = uuid.uuid4().hex
        anchor_ids.append(root_id5)
        entry5, key5 = fixture(root5, root_id5, occupied=True)
        child5 = run_child(root5, root_id5, entry5["transfer_id"], key5, "after_rename")
        if child5.returncode != 44:
            raise AssertionError(f"destination collision was not rejected: {child5.returncode}")
        if (root5 / entry5["destination_name"]).read_bytes() != b"pre-existing destination":
            raise AssertionError("destination collision modified existing bytes")
        if not (root5 / STAGING / entry5["stage_name"]).exists():
            raise AssertionError("destination collision removed the staged source")
        results.append("no-overwrite collision preserves existing destination and staged source")

        # Stale authenticated ledger must still fail against independent anchor.
        root6 = base / "stale-ledger"
        root_id6 = uuid.uuid4().hex
        anchor_ids.append(root_id6)
        entry6, key6 = fixture(root6, root_id6)
        old_blob = (root6 / LEDGER).read_bytes()
        newer = dict(entry6)
        newer["state"] = "published"
        commit_payload(root6, root_id6, newer, key6)
        (root6 / LEDGER).write_bytes(old_blob)
        try:
            load_consistent(root6, root_id6, key6)
        except RuntimeError as exc:
            if "stale or mismatched" not in str(exc):
                raise
        else:
            raise AssertionError("stale but correctly authenticated ledger passed anchor check")
        results.append("stale authenticated ledger is rejected against independent generation anchor")

        # Crash after the pending anchor is durable but before replacing the ledger.
        root7 = base / "pending-anchor-crash"
        root_id7 = uuid.uuid4().hex
        anchor_ids.append(root_id7)
        entry7, key7 = fixture(root7, root_id7)
        child7 = run_child(root7, root_id7, entry7["transfer_id"], key7, "after_pending_anchor")
        if child7.returncode != 52:
            raise AssertionError(f"pending-anchor crash fixture failed: {child7.returncode} {child7.stderr}")
        recover(root7, root_id7, key7)
        if load_consistent(root7, root_id7, key7)["state"] != "published":
            raise AssertionError("pending-anchor recovery did not roll forward PUBLISHED candidate")
        results.append("pending-anchor crash rolls forward the authenticated PUBLISHED candidate")

        # Crash after ledger replacement but before committing the new anchor.
        root8 = base / "ledger-replace-crash"
        root_id8 = uuid.uuid4().hex
        anchor_ids.append(root_id8)
        entry8, key8 = fixture(root8, root_id8)
        child8 = run_child(root8, root_id8, entry8["transfer_id"], key8, "after_ledger_replace")
        if child8.returncode != 53:
            raise AssertionError(f"ledger-replace crash fixture failed: {child8.returncode} {child8.stderr}")
        recover(root8, root_id8, key8)
        if load_consistent(root8, root_id8, key8)["state"] != "published":
            raise AssertionError("ledger-replace recovery did not finalize PUBLISHED anchor")
        results.append("ledger-replace crash finalizes the independent generation anchor")

        # A candidate flushed before the pending journal is unbound and must be preserved.
        root9 = base / "pre-journal-crash"
        root_id9 = uuid.uuid4().hex
        anchor_ids.append(root_id9)
        entry9, key9 = fixture(root9, root_id9)
        child9 = run_child(root9, root_id9, entry9["transfer_id"], key9, "after_temp_flush")
        if child9.returncode != 51:
            raise AssertionError(f"pre-journal crash fixture failed: {child9.returncode} {child9.stderr}")
        try:
            load_consistent(root9, root_id9, key9)
        except RuntimeError as exc:
            if "unbound ledger candidate" not in str(exc):
                raise
        else:
            raise AssertionError("pre-journal candidate was silently accepted")
        if not (root9 / LEDGER_NEXT).is_file() or verify((root9 / LEDGER).read_bytes(), key9)["state"] != "verified":
            raise AssertionError("unbound candidate evidence was not preserved")
        results.append("pre-journal candidate remains preserved and blocks ambiguous publication recovery")

        bad_digest = dict(entry6)
        bad_digest["sha256"] = "not-a-sha256-digest"
        try:
            verify(seal(bad_digest, key6), key6)
        except ValueError as exc:
            if "digest is invalid" not in str(exc):
                raise
        else:
            raise AssertionError("malformed authenticated digest was accepted")
        results.append("malformed digest is rejected even when the ledger HMAC is valid")

        # Destination junction substitution must fail closed without following it.
        root10 = base / "destination-reparse"
        root_id10 = uuid.uuid4().hex
        anchor_ids.append(root_id10)
        entry10, key10 = fixture(root10, root_id10)
        child10 = run_child(root10, root_id10, entry10["transfer_id"], key10, "after_rename")
        if child10.returncode != 41:
            raise AssertionError("could not create destination-reparse fixture")
        destination10 = root10 / entry10["destination_name"]
        destination10.unlink()
        outside10 = base / "outside-destination"
        outside10.mkdir()
        sentinel10 = outside10 / "sentinel.txt"
        sentinel10.write_bytes(b"external destination data must remain untouched")
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(destination10), str(outside10)],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            recover(root10, root_id10, key10)
        except OSError:
            pass
        except RuntimeError as exc:
            if "reparse" not in str(exc).lower():
                raise
        else:
            raise AssertionError("destination junction was accepted")
        if sentinel10.read_bytes() != b"external destination data must remain untouched":
            raise AssertionError("destination junction recovery touched external data")
        results.append("destination junction is rejected without following it or touching its external target")

        # A reparse-backed staging directory is rejected before traversing any child.
        root11 = base / "staging-directory-reparse"
        root_id11 = uuid.uuid4().hex
        anchor_ids.append(root_id11)
        entry11, key11 = fixture(root11, root_id11)
        child11 = run_child(root11, root_id11, entry11["transfer_id"], key11, "after_published_record")
        if child11.returncode != 42:
            raise AssertionError("could not create staging-directory-reparse fixture")
        staging11 = root11 / STAGING
        staging11.rename(root11 / (STAGING + "-original"))
        outside11 = base / "outside-staging-directory"
        outside11.mkdir()
        sentinel11 = outside11 / "sentinel.txt"
        sentinel11.write_bytes(b"external staging data must remain untouched")
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(staging11), str(outside11)],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            recover(root11, root_id11, key11)
        except RuntimeError as exc:
            if "reparse point" not in str(exc):
                raise
        else:
            raise AssertionError("staging-directory junction was accepted")
        if sentinel11.read_bytes() != b"external staging data must remain untouched":
            raise AssertionError("staging-directory junction recovery touched external data")
        results.append("substituted staging-directory junction is rejected before traversal")

        # A cleanup-name junction is not mistaken for a missing staging artifact.
        root12 = base / "cleanup-reparse"
        root_id12 = uuid.uuid4().hex
        anchor_ids.append(root_id12)
        entry12, key12 = fixture(root12, root_id12)
        child12 = run_child(root12, root_id12, entry12["transfer_id"], key12, "after_published_record")
        if child12.returncode != 42:
            raise AssertionError("could not create cleanup-reparse fixture")
        cleanup12 = root12 / STAGING / entry12["cleanup_name"]
        cleanup12.unlink()
        outside12 = base / "outside-cleanup"
        outside12.mkdir()
        sentinel12 = outside12 / "sentinel.txt"
        sentinel12.write_bytes(b"external cleanup data must remain untouched")
        subprocess.run(
            ["cmd.exe", "/c", "mklink", "/J", str(cleanup12), str(outside12)],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            text=True,
        )
        try:
            recover(root12, root_id12, key12)
        except OSError:
            pass
        else:
            raise AssertionError("cleanup-name junction was treated as a missing artifact")
        if sentinel12.read_bytes() != b"external cleanup data must remain untouched":
            raise AssertionError("cleanup-name junction recovery touched external data")
        results.append("cleanup-name junction is rejected and its external target remains untouched")

        # Exercise the symbolic-link reparse tag whenever the current token permits it.
        root13 = base / "destination-symlink"
        root_id13 = uuid.uuid4().hex
        anchor_ids.append(root_id13)
        entry13, key13 = fixture(root13, root_id13)
        child13 = run_child(root13, root_id13, entry13["transfer_id"], key13, "after_rename")
        if child13.returncode != 41:
            raise AssertionError("could not create destination-symlink fixture")
        destination13 = root13 / entry13["destination_name"]
        destination13.unlink()
        outside13 = base / "outside-symlink-target.bin"
        outside13.write_bytes(b"external symbolic-link target must remain untouched")
        create_symbolic_link = ctypes.WinDLL("kernel32", use_last_error=True).CreateSymbolicLinkW
        create_symbolic_link.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
        create_symbolic_link.restype = wintypes.BOOLEAN
        ctypes.set_last_error(0)
        created = create_symbolic_link(str(destination13), str(outside13), 0x2)
        if not created:
            error = ctypes.get_last_error()
            if error not in {87, 1314}:
                raise ctypes.WinError(error)
            results.append(f"SKIP: symbolic-link tag unavailable for this token (WinError {error})")
        else:
            root_handle13 = ntfs.pin_directory(root13)
            try:
                link_handle13 = ntfs.nt_open_relative(root_handle13, destination13.name, directory=False)
                try:
                    link_info13 = ntfs.attrs_for(link_handle13)
                    if not link_info13.FileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
                        raise AssertionError("created symbolic link lacks the reparse-point attribute")
                    if link_info13.ReparseTag != 0xA000000C:  # IO_REPARSE_TAG_SYMLINK
                        raise AssertionError(f"symbolic link has unexpected tag 0x{link_info13.ReparseTag:08X}")
                finally:
                    kernel32.CloseHandle(link_handle13)
            finally:
                kernel32.CloseHandle(root_handle13)
            try:
                recover(root13, root_id13, key13)
            except (OSError, RuntimeError):
                pass
            else:
                raise AssertionError("destination symbolic link was accepted during recovery")
            if outside13.read_bytes() != b"external symbolic-link target must remain untouched":
                raise AssertionError("symbolic-link recovery touched its external target")
            results.append("IO_REPARSE_TAG_SYMLINK is rejected without following or modifying its target")

    # Remove only the exact HKCU probe keys created by this invocation.
    for anchor_id in anchor_ids:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, ANCHOR_REGISTRY_BASE + "\\" + anchor_id)
        except FileNotFoundError:
            pass
    return results


def main() -> None:
    if len(sys.argv) == 5 and sys.argv[1] == "--child":
        raise SystemExit(child_publish(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    for result in run_probe():
        if result.startswith("SKIP:"):
            print(result)
        else:
            print(f"PASS: {result}")


if __name__ == "__main__":
    main()
