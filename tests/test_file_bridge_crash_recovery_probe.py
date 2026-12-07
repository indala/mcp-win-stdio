"""Windows-only crash-recovery and staging cleanup prototype tests."""
from __future__ import annotations

import os

import pytest

if os.name == "nt":
    from tools.file_bridge_crash_recovery_probe import run_probe
else:
    run_probe = None


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS and Windows byte-range locks")
def test_crash_recovery_cleans_only_recognized_staging_artifacts():
    results = run_probe()
    assert len(results) >= 4
    assert any("child-process exit" in item for item in results)
    assert any("exclusive per-root lock" in item for item in results)
    assert any("preserves unrelated" in item for item in results)
