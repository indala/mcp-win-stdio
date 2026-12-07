"""Windows-only exact staging ACL and handle-relative cleanup tests."""
from __future__ import annotations

import os

import pytest

if os.name == "nt":
    from tools.file_bridge_staging_security_probe import run_probe
else:
    run_probe = None


@pytest.mark.skipif(os.name != "nt", reason="requires Windows NTFS security descriptors and native handles")
def test_staging_owner_dacl_and_handle_relative_cleanup_contracts():
    results = run_probe()
    assert len(results) == 5
    assert any("owner SID and exact protected" in item for item in results)
    assert any("owner SID verifier rejects a mismatched" in item for item in results)
    assert any("retained root/staging handles" in item for item in results)
    assert any("handle-relative cleanup deletes verified regular files" in item for item in results)
    assert any("rejects unexpected trustee ACEs" in item for item in results)
