"""Windows-only adversarial NTFS primitive regression probe."""
from __future__ import annotations

import os

import pytest

if os.name == "nt":
    from tools.file_bridge_ntfs_probe import run_probe
else:  # Keep non-Windows CI importable; NTFS semantics are Windows-specific.
    run_probe = None


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS and ntdll")
def test_ntfs_handle_relative_publication_and_race_contracts():
    results = run_probe()
    assert len(results) >= 7
    assert any("reparse point" in result for result in results)
    assert any("permission denial" in result for result in results)
    assert any("replacement attempts" in result for result in results)
    assert any("simultaneous" in result for result in results)
    assert any("explicit replace" in result for result in results)
