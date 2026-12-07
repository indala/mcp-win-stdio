"""Test-only HKCU generation-anchor and ledger crash-consistency probe.

HKCU is deliberately treated as an independent rollback detector, not a
security boundary against hostile code running as the same Windows user.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import uuid
import winreg
from pathlib import Path
from typing import Any

if os.name != "nt":
    raise SystemExit("This probe requires Windows.")

REGISTRY_BASE = r"Software\MWS\FileBridge\GenerationAnchorProbe"
SCHEMA = 1
LEDGER_NAME = "ledger.json"
NEXT_NAME = "ledger.json.next"


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_ledger(generation: int, marker: str) -> bytes:
    return canonical({"schema": SCHEMA, "generation": generation, "marker": marker}) + b"\n"


def parse_ledger(blob: bytes) -> dict[str, Any]:
    value = json.loads(blob)
    if (
        not isinstance(value, dict)
        or set(value) != {"schema", "generation", "marker"}
        or value["schema"] != SCHEMA
        or type(value["generation"]) is not int
        or value["generation"] < 1
        or not isinstance(value["marker"], str)
    ):
        raise ValueError("ledger schema or generation is invalid")
    return value


def _registry_path(root_id: str) -> str:
    if not root_id or any(ch not in "0123456789abcdef-" for ch in root_id):
        raise ValueError("invalid probe root ID")
    return REGISTRY_BASE + "\\" + root_id


def write_anchor(root_id: str, state: dict[str, Any]) -> None:
    path = _registry_path(root_id)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "state", 0, winreg.REG_BINARY, canonical(state))
        winreg.FlushKey(key)


def read_anchor(root_id: str) -> dict[str, Any]:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _registry_path(root_id), 0, winreg.KEY_QUERY_VALUE) as key:
        raw, kind = winreg.QueryValueEx(key, "state")
    if kind != winreg.REG_BINARY:
        raise ValueError("generation anchor has an unexpected registry type")
    state = json.loads(raw)
    if not isinstance(state, dict) or set(state) != {"schema", "generation", "ledger_sha256", "pending"}:
        raise ValueError("generation anchor shape is invalid")
    if state["schema"] != SCHEMA or type(state["generation"]) is not int or state["generation"] < 1:
        raise ValueError("generation anchor schema or generation is invalid")
    if not isinstance(state["ledger_sha256"], str) or len(state["ledger_sha256"]) != 64:
        raise ValueError("generation anchor digest is invalid")
    pending = state["pending"]
    if pending is not None:
        required = {"from_generation", "to_generation", "old_sha256", "new_sha256", "temp_name"}
        if not isinstance(pending, dict) or set(pending) != required:
            raise ValueError("generation anchor pending transition is invalid")
        if pending["from_generation"] != state["generation"] or pending["to_generation"] != state["generation"] + 1:
            raise ValueError("generation anchor pending generations are invalid")
        if pending["temp_name"] != NEXT_NAME:
            raise ValueError("generation anchor pending temp name is invalid")
    return state


def initialize(root: Path, root_id: str) -> None:
    blob = make_ledger(1, "initial")
    (root / LEDGER_NAME).write_bytes(blob)
    write_anchor(
        root_id,
        {
            "schema": SCHEMA,
            "generation": 1,
            "ledger_sha256": digest(blob),
            "pending": None,
        },
    )


def commit_next(root: Path, root_id: str, *, crash_at: str | None = None) -> None:
    anchor = read_anchor(root_id)
    if anchor["pending"] is not None:
        raise RuntimeError("cannot begin a new transition while recovery is pending")
    ledger_path = root / LEDGER_NAME
    current_blob = ledger_path.read_bytes()
    current = parse_ledger(current_blob)
    if current["generation"] != anchor["generation"] or digest(current_blob) != anchor["ledger_sha256"]:
        raise RuntimeError("ledger does not match independent generation anchor")

    next_blob = make_ledger(anchor["generation"] + 1, "next")
    temp_path = root / NEXT_NAME
    with temp_path.open("xb") as stream:
        stream.write(next_blob)
        stream.flush()
        os.fsync(stream.fileno())
    if crash_at == "after_temp_flush":
        os._exit(31)

    pending = {
        "from_generation": anchor["generation"],
        "to_generation": anchor["generation"] + 1,
        "old_sha256": anchor["ledger_sha256"],
        "new_sha256": digest(next_blob),
        "temp_name": NEXT_NAME,
    }
    anchor["pending"] = pending
    write_anchor(root_id, anchor)
    if crash_at == "after_pending_anchor":
        os._exit(32)

    os.replace(temp_path, ledger_path)
    if crash_at == "after_ledger_replace":
        os._exit(33)

    write_anchor(
        root_id,
        {
            "schema": SCHEMA,
            "generation": pending["to_generation"],
            "ledger_sha256": pending["new_sha256"],
            "pending": None,
        },
    )


def recover(root: Path, root_id: str) -> str:
    anchor = read_anchor(root_id)
    ledger_path = root / LEDGER_NAME
    ledger_blob = ledger_path.read_bytes()
    ledger_digest = digest(ledger_blob)
    ledger = parse_ledger(ledger_blob)
    pending = anchor["pending"]

    if pending is None:
        if ledger["generation"] != anchor["generation"] or ledger_digest != anchor["ledger_sha256"]:
            raise RuntimeError("ledger/anchor mismatch without a journaled transition")
        return "already consistent"

    temp_path = root / NEXT_NAME
    if ledger_digest == pending["new_sha256"]:
        if ledger["generation"] != pending["to_generation"]:
            raise RuntimeError("new ledger digest has an unexpected generation")
        write_anchor(
            root_id,
            {
                "schema": SCHEMA,
                "generation": pending["to_generation"],
                "ledger_sha256": pending["new_sha256"],
                "pending": None,
            },
        )
        return "completed anchor after ledger replacement"

    if ledger_digest == pending["old_sha256"]:
        if ledger["generation"] != pending["from_generation"]:
            raise RuntimeError("old ledger digest has an unexpected generation")
        if temp_path.exists():
            temp_blob = temp_path.read_bytes()
            if digest(temp_blob) != pending["new_sha256"]:
                raise RuntimeError("pending ledger candidate is ambiguous; preserving artifacts")
            next_ledger = parse_ledger(temp_blob)
            if next_ledger["generation"] != pending["to_generation"]:
                raise RuntimeError("pending ledger candidate generation is invalid")
            os.replace(temp_path, ledger_path)
            write_anchor(
                root_id,
                {
                    "schema": SCHEMA,
                    "generation": pending["to_generation"],
                    "ledger_sha256": pending["new_sha256"],
                    "pending": None,
                },
            )
            return "rolled forward verified pending ledger"
        # No replacement occurred and the old ledger is intact: abort transition.
        write_anchor(
            root_id,
            {
                "schema": SCHEMA,
                "generation": pending["from_generation"],
                "ledger_sha256": pending["old_sha256"],
                "pending": None,
            },
        )
        return "aborted transition with intact old ledger"

    raise RuntimeError("ledger matches neither side of pending transition; quarantine required")


def _child(root: Path, root_id: str, crash_at: str) -> int:
    commit_next(root, root_id, crash_at=crash_at)
    return 0


def run_probe() -> list[str]:
    results: list[str] = []
    crash_cases = [
        ("after_temp_flush", 31, "consistent old ledger after pre-journal crash"),
        ("after_pending_anchor", 32, "roll-forward after pending-anchor crash"),
        ("after_ledger_replace", 33, "anchor completion after ledger-replace crash"),
    ]
    anchor_ids: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-generation-anchor-") as temp:
        base = Path(temp)
        for crash_at, expected_exit, description in crash_cases:
            root = base / crash_at
            root.mkdir()
            root_id = uuid.uuid4().hex
            anchor_ids.append(root_id)
            initialize(root, root_id)
            child = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--child", str(root), root_id, crash_at],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
            )
            if child.returncode != expected_exit:
                raise AssertionError(
                    f"{crash_at}: expected exit {expected_exit}, got {child.returncode}: {child.stderr}"
                )
            outcome = recover(root, root_id)
            final_anchor = read_anchor(root_id)
            final_blob = (root / LEDGER_NAME).read_bytes()
            final_ledger = parse_ledger(final_blob)
            if final_ledger["generation"] != final_anchor["generation"]:
                raise AssertionError(f"{crash_at}: recovered ledger/anchor generations differ")
            if digest(final_blob) != final_anchor["ledger_sha256"] or final_anchor["pending"] is not None:
                raise AssertionError(f"{crash_at}: recovered anchor does not authenticate final ledger")
            if crash_at == "after_temp_flush":
                if outcome != "already consistent":
                    raise AssertionError(f"unexpected pre-journal recovery outcome: {outcome}")
                # A candidate created before the anchor journal is not ledger-bound;
                # recovery preserves it rather than guessing that it is safe to delete.
                if not (root / NEXT_NAME).is_file():
                    raise AssertionError("pre-journal candidate was unexpectedly deleted")
            if crash_at != "after_temp_flush" and final_ledger["generation"] != 2:
                raise AssertionError(f"{crash_at}: journaled transaction did not roll forward")
            results.append(description)

        # A correctly authenticated old ledger must not be accepted against a newer anchor.
        rollback_root = base / "rollback"
        rollback_root.mkdir()
        rollback_id = uuid.uuid4().hex
        anchor_ids.append(rollback_id)
        initialize(rollback_root, rollback_id)
        commit_next(rollback_root, rollback_id)
        old_blob = make_ledger(1, "initial")
        (rollback_root / LEDGER_NAME).write_bytes(old_blob)
        try:
            recover(rollback_root, rollback_id)
        except RuntimeError as exc:
            if "mismatch without a journaled" not in str(exc):
                raise
        else:
            raise AssertionError("old ledger was accepted against committed generation 2")
        results.append("ledger rollback against committed independent HKCU anchor is rejected")

        # If both old ledger and the journal remain but the pending file is damaged, preserve all data.
        ambiguous_root = base / "ambiguous"
        ambiguous_root.mkdir()
        ambiguous_id = uuid.uuid4().hex
        anchor_ids.append(ambiguous_id)
        initialize(ambiguous_root, ambiguous_id)
        child = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--child",
                str(ambiguous_root),
                ambiguous_id,
                "after_pending_anchor",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
        )
        if child.returncode != 32:
            raise AssertionError("could not create pending-anchor crash fixture")
        (ambiguous_root / NEXT_NAME).write_bytes(b"damaged candidate")
        before = (ambiguous_root / LEDGER_NAME).read_bytes()
        try:
            recover(ambiguous_root, ambiguous_id)
        except RuntimeError as exc:
            if "ambiguous" not in str(exc):
                raise
        else:
            raise AssertionError("damaged pending candidate was silently accepted")
        if (ambiguous_root / LEDGER_NAME).read_bytes() != before or not (ambiguous_root / NEXT_NAME).exists():
            raise AssertionError("ambiguous recovery modified or deleted evidence")
        results.append("ambiguous pending candidate fails closed and preserves ledger and candidate")

    # HKCU anchors are test fixtures; remove only the exact probe keys created here.
    for root_id in anchor_ids:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, _registry_path(root_id))
        except FileNotFoundError:
            pass
    return results


def main() -> None:
    if len(sys.argv) == 5 and sys.argv[1] == "--child":
        raise SystemExit(_child(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))
    for item in run_probe():
        print(f"PASS: {item}")


if __name__ == "__main__":
    main()
