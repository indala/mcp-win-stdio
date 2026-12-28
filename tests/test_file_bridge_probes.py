"""Consolidated file-bridge probe contract tests.

Preserves all nine original probe tests, their assertions, Windows skip markers,
and subprocess isolation for native handle publication/recovery checks.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tools.file_bridge_authenticated_ledger_probe import (
    run_probe as run_authenticated_ledger_probe,
)
from tools.file_bridge_sdk_client_probe import run_probe as run_sdk_client_probe

if os.name == "nt":
    from tools.file_bridge_crash_recovery_probe import (
        run_probe as run_crash_recovery_probe,
    )
    from tools.file_bridge_dpapi_probe import run_probe as run_dpapi_probe
    from tools.file_bridge_generation_anchor_probe import (
        run_probe as run_generation_anchor_probe,
    )
    from tools.file_bridge_key_store_probe import run_probe as run_key_store_probe
    from tools.file_bridge_ntfs_probe import run_probe as run_ntfs_probe
    from tools.file_bridge_staging_security_probe import (
        run_probe as run_staging_security_probe,
    )
else:  # Keep non-Windows CI importable; NTFS/DPAPI/HKCU semantics are Windows-specific.
    run_crash_recovery_probe = None
    run_dpapi_probe = None
    run_generation_anchor_probe = None
    run_key_store_probe = None
    run_ntfs_probe = None
    run_staging_security_probe = None


def test_authenticated_staging_ledger_contracts():
    results = run_authenticated_ledger_probe()
    assert len(results) == 7
    assert any("HMAC-SHA256" in item for item in results)
    assert any("metadata tampering" in item for item in results)
    assert any("actual staged bytes" in item for item in results)
    assert any("key substitution" in item for item in results)
    assert any("path traversal" in item for item in results)
    assert any("atomic replacement" in item for item in results)
    assert any("trusted external generation" in item for item in results)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS and Windows byte-range locks")
def test_crash_recovery_cleans_only_recognized_staging_artifacts():
    assert run_crash_recovery_probe is not None
    results = run_crash_recovery_probe()
    assert len(results) >= 4
    assert any("child-process exit" in item for item in results)
    assert any("exclusive per-root lock" in item for item in results)
    assert any("preserves unrelated" in item for item in results)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI probe")
def test_dpapi_current_user_protection_contract():
    assert run_dpapi_probe is not None
    results = run_dpapi_probe()
    assert len(results) == 3
    assert any("CurrentUser" in result for result in results)
    assert any("tampered" in result for result in results)


@pytest.mark.skipif(os.name != "nt", reason="Windows registry generation-anchor probe")
def test_generation_anchor_crash_recovery_contract():
    assert run_generation_anchor_probe is not None
    results = run_generation_anchor_probe()
    assert len(results) == 5
    assert any("pre-journal crash" in item for item in results)
    assert any("pending-anchor crash" in item for item in results)
    assert any("ledger-replace crash" in item for item in results)
    assert any("rollback" in item for item in results)
    assert any("ambiguous pending" in item for item in results)


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI key-store probe")
def test_persistent_dpapi_key_store_contract():
    assert run_key_store_probe is not None
    results = run_key_store_probe()
    assert len(results) == 6
    assert any("create-new" in item for item in results)
    assert any("never silently replaced" in item for item in results)
    assert any("missing key fails closed" in item for item in results)
    assert any("corrupt key record fails closed" in item for item in results)
    assert any("atomic key replacement" in item for item in results)
    assert any("protected rather than plaintext" in item for item in results)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS and ntdll")
def test_ntfs_handle_relative_publication_and_race_contracts():
    assert run_ntfs_probe is not None
    results = run_ntfs_probe()
    assert len(results) >= 7
    assert any("reparse point" in result for result in results)
    assert any("permission denial" in result for result in results)
    assert any("replacement attempts" in result for result in results)
    assert any("simultaneous" in result for result in results)
    assert any("explicit replace" in result for result in results)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS, ntdll, and HKCU generation anchors")
def test_publication_rename_and_published_crash_recovery():
    # Run native handle manipulation in an isolated process so its HANDLE lifecycle
    # cannot interact with pytest's capture handles or other Windows-specific probes.
    repo = Path(__file__).resolve().parents[1]
    env = dict(os.environ)
    env["PYTHONPATH"] = str(repo) + os.pathsep + env.get("PYTHONPATH", "")
    completed = subprocess.run(
        [sys.executable, str(repo / "tools" / "file_bridge_publication_recovery_probe.py")],
        cwd=repo,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    assert completed.returncode == 0


def test_official_python_mcp_sdk_client_upload_claim_round_trip():
    results = run_sdk_client_probe()
    assert len(results) == 6
    assert any("2026-07-28" in item for item in results)
    assert any("x-mcp-file" in item for item in results)
    assert any("requestState" in item for item in results)
    assert any("credential-omitting PUT" in item for item in results)
    assert any("atomic one-time consumption" in item for item in results)


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS security descriptors and native handles")
def test_staging_owner_dacl_and_handle_relative_cleanup_contracts():
    assert run_staging_security_probe is not None
    results = run_staging_security_probe()
    assert len(results) == 5
    assert any("owner SID and exact protected" in item for item in results)
    assert any("owner SID verifier rejects a mismatched" in item for item in results)
    assert any("retained root/staging handles" in item for item in results)
    assert any("handle-relative cleanup deletes verified regular files" in item for item in results)
    assert any("rejects unexpected trustee ACEs" in item for item in results)
