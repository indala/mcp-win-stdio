"""Windows-only persistent DPAPI key-store contract tests."""

from __future__ import annotations

import os

import pytest

if os.name != "nt":
    pytest.skip("Windows DPAPI key-store probe", allow_module_level=True)

from tools.file_bridge_key_store_probe import run_probe


def test_persistent_dpapi_key_store_contract():
    results = run_probe()
    assert len(results) == 6
    assert any("create-new" in item for item in results)
    assert any("never silently replaced" in item for item in results)
    assert any("missing key fails closed" in item for item in results)
    assert any("corrupt key record fails closed" in item for item in results)
    assert any("atomic key replacement" in item for item in results)
    assert any("protected rather than plaintext" in item for item in results)
