"""Windows-only NTFS publication and PUBLISHED crash-recovery tests."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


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
