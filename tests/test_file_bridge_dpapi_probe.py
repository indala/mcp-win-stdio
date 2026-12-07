from __future__ import annotations

import os

import pytest

if os.name != "nt":
    pytest.skip("Windows DPAPI probe", allow_module_level=True)

from tools.file_bridge_dpapi_probe import run_probe


def test_dpapi_current_user_protection_contract():
    results = run_probe()
    assert len(results) == 3
    assert any("CurrentUser" in result for result in results)
    assert any("tampered" in result for result in results)
