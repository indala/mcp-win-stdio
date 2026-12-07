"""Windows-only HKCU generation-anchor crash-consistency tests."""

from __future__ import annotations

import os

import pytest

if os.name != "nt":
    pytest.skip("Windows registry generation-anchor probe", allow_module_level=True)

from tools.file_bridge_generation_anchor_probe import run_probe


def test_generation_anchor_crash_recovery_contract():
    results = run_probe()
    assert len(results) == 5
    assert any("pre-journal crash" in item for item in results)
    assert any("pending-anchor crash" in item for item in results)
    assert any("ledger-replace crash" in item for item in results)
    assert any("rollback" in item for item in results)
    assert any("ambiguous pending" in item for item in results)
