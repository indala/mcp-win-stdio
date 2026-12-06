from __future__ import annotations

from tools.file_bridge_authenticated_ledger_probe import run_probe


def test_authenticated_staging_ledger_contracts():
    results = run_probe()
    assert len(results) == 7
    assert any("HMAC-SHA256" in item for item in results)
    assert any("metadata tampering" in item for item in results)
    assert any("actual staged bytes" in item for item in results)
    assert any("key substitution" in item for item in results)
    assert any("path traversal" in item for item in results)
    assert any("atomic replacement" in item for item in results)
    assert any("trusted external generation" in item for item in results)
