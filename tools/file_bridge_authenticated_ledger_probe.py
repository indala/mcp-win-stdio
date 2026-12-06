"""Test-only authenticated staging ledger protocol probe."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

SCHEMA = 1
NAME_RE = re.compile(r"^transfer-[0-9a-f]{32}[.]part$")


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def seal(payload: dict[str, Any], key: bytes) -> bytes:
    mac = hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()
    return canonical({"payload": payload, "hmac_sha256": mac}) + b"\n"


def verify(blob: bytes, key: bytes, *, expected_generation: int | None = None) -> dict[str, Any]:
    envelope = json.loads(blob)
    if set(envelope) != {"payload", "hmac_sha256"} or not isinstance(envelope["payload"], dict):
        raise ValueError("invalid ledger envelope")
    payload = envelope["payload"]
    expected = hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, envelope["hmac_sha256"]):
        raise ValueError("ledger authentication failed")
    if payload.get("schema") != SCHEMA:
        raise ValueError("unsupported ledger schema")
    if expected_generation is not None and payload.get("generation") != expected_generation:
        raise ValueError("ledger generation rollback or mismatch")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise ValueError("ledger entries are invalid")
    seen: set[str] = set()
    for item in entries:
        if not isinstance(item, dict) or set(item) != {"transfer_id", "stage_name", "size", "sha256", "state"}:
            raise ValueError("ledger entry shape is invalid")
        if not isinstance(item["transfer_id"], str) or not re.fullmatch(r"[0-9a-f]{32}", item["transfer_id"]):
            raise ValueError("transfer ID is invalid")
        if not isinstance(item["stage_name"], str) or not NAME_RE.fullmatch(item["stage_name"]):
            raise ValueError("stage filename is invalid")
        if item["stage_name"] in seen:
            raise ValueError("duplicate stage filename")
        seen.add(item["stage_name"])
        if type(item["size"]) is not int or item["size"] < 0:
            raise ValueError("stage size is invalid")
        if not isinstance(item["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", item["sha256"]):
            raise ValueError("stage digest is invalid")
        if item["state"] not in {"receiving", "verified", "published"}:
            raise ValueError("stage state is invalid")
    return payload


def atomic_write(path: Path, data: bytes) -> None:
    temp = path.with_name(path.name + ".new")
    with temp.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)


def make_entry(data: bytes, transfer_id: str) -> dict[str, Any]:
    return {
        "transfer_id": transfer_id,
        "stage_name": f"transfer-{transfer_id}.part",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "state": "verified",
    }


def verify_staged_file(path: Path, entry: dict[str, Any]) -> None:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            digest.update(chunk)
    if size != entry["size"]:
        raise ValueError("staged file size mismatch")
    if not hmac.compare_digest(digest.hexdigest(), entry["sha256"]):
        raise ValueError("staged file digest mismatch")


def run_probe() -> list[str]:
    results: list[str] = []
    key = os.urandom(32)
    with tempfile.TemporaryDirectory(prefix="mws-file-bridge-ledger-") as temp:
        ledger = Path(temp) / "staging-ledger.json"
        first = {"schema": SCHEMA, "generation": 1, "entries": [make_entry(b"first", "a" * 32)]}
        first_blob = seal(first, key)
        atomic_write(ledger, first_blob)
        assert verify(ledger.read_bytes(), key, expected_generation=1) == first
        results.append("canonical HMAC-SHA256 ledger authenticates exact transfer metadata")
        staged = Path(temp) / first["entries"][0]["stage_name"]
        staged.write_bytes(b"first")
        verify_staged_file(staged, first["entries"][0])
        staged.write_bytes(b"other")
        try:
            verify_staged_file(staged, first["entries"][0])
        except ValueError as exc:
            if "digest mismatch" not in str(exc):
                raise
        else:
            raise AssertionError("staged file with incorrect bytes passed digest verification")
        results.append("actual staged bytes are checked against ledger size and SHA-256")
        tampered = json.loads(first_blob)
        tampered["payload"]["entries"][0]["size"] += 1
        try:
            verify(canonical(tampered), key)
        except ValueError as exc:
            if "authentication failed" not in str(exc):
                raise
        else:
            raise AssertionError("modified ledger metadata passed authentication")
        results.append("metadata tampering is rejected")
        try:
            verify(first_blob, os.urandom(32))
        except ValueError as exc:
            if "authentication failed" not in str(exc):
                raise
        else:
            raise AssertionError("ledger verified with unrelated key")
        results.append("key substitution is rejected")
        unsafe = {"schema": SCHEMA, "generation": 2, "entries": [make_entry(b"x", "b" * 32)]}
        unsafe["entries"][0]["stage_name"] = "..\\outside.part"
        try:
            verify(seal(unsafe, key), key)
        except ValueError as exc:
            if "filename is invalid" not in str(exc):
                raise
        else:
            raise AssertionError("path traversal filename accepted")
        results.append("path traversal and malformed staging names are rejected")
        second = {"schema": SCHEMA, "generation": 2, "entries": [make_entry(b"second", "c" * 32)]}
        second_blob = seal(second, key)
        pending = ledger.with_name(ledger.name + ".new")
        pending.write_bytes(second_blob)
        assert verify(ledger.read_bytes(), key, expected_generation=1) == first
        pending.unlink()
        atomic_write(ledger, second_blob)
        assert verify(ledger.read_bytes(), key, expected_generation=2) == second
        results.append("atomic replacement preserves prior ledger before commit and publishes complete next generation")
        try:
            verify(first_blob, key, expected_generation=2)
        except ValueError as exc:
            if "rollback" not in str(exc):
                raise
        else:
            raise AssertionError("old authenticated ledger accepted against trusted generation 2")
        results.append("trusted external generation detects replay of an older valid ledger")
    return results


if __name__ == "__main__":
    for item in run_probe():
        print(f"PASS: {item}")
