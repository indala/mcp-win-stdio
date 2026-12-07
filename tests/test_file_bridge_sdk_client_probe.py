"""Official Python MCP SDK client conformance probe tests."""

from __future__ import annotations

from tools.file_bridge_sdk_client_probe import run_probe


def test_official_python_mcp_sdk_client_upload_claim_round_trip():
    results = run_probe()
    assert len(results) == 6
    assert any("2026-07-28" in item for item in results)
    assert any("x-mcp-file" in item for item in results)
    assert any("requestState" in item for item in results)
    assert any("credential-omitting PUT" in item for item in results)
    assert any("atomic one-time consumption" in item for item in results)
