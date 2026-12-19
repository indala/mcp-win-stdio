import asyncio
import json
import re

import pytest

from mcp_win_stdio.core import artifacts
from mcp_win_stdio.server.server import mcp


def _owner_args(principal="owner-principal", session="owner-session"):
    return {
        "owner_principal_id": principal,
        "owner_session_id": session,
        "authenticated": True,
    }


def test_artifact_ids_have_at_least_128_bits_entropy():
    handle = artifacts.generate_artifact_id()
    token = handle.rsplit("_", 1)[1]
    assert re.fullmatch(r"[a-f0-9]{32,64}", token)
    assert len(bytes.fromhex(token)) * 8 >= 128


def test_artifact_payload_and_owner_metadata_are_written_atomically(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    payload = {"rows": [{"secret": "owned"}]}

    handle, path, _ = artifacts.write_artifact_atomically(payload, **_owner_args())
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["_mws_artifact"] == {
        "version": 1,
        "principal_id": "owner-principal",
        "session_id": "owner-session",
        "authenticated": True,
    }
    assert stored["payload"] == payload

    with pytest.raises(FileExistsError):
        artifacts.write_artifact_atomically({"rows": []}, handle=handle, **_owner_args())
    assert json.loads(path.read_text(encoding="utf-8"))["payload"] == payload


def test_artifact_cross_session_and_cross_principal_reads_are_denied(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    handle, _, _ = artifacts.write_artifact_atomically({"value": "private"}, **_owner_args())

    wrong_session = artifacts.read_artifact_payload(
        handle,
        **_owner_args(session="different-session"),
    )
    wrong_principal = artifacts.read_artifact_payload(
        handle,
        **_owner_args(principal="different-principal"),
    )
    assert wrong_session["isError"] is True
    assert wrong_principal["isError"] is True
    assert "ownership" in wrong_session["error"].lower()
    assert "ownership" in wrong_principal["error"].lower()


def test_unauthenticated_and_legacy_artifacts_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    handle, _, _ = artifacts.write_artifact_atomically(
        {"value": "private"},
        owner_session_id="anonymous-session",
        authenticated=False,
    )
    unauthenticated = artifacts.read_artifact_payload(
        handle,
        owner_session_id="anonymous-session",
        authenticated=False,
    )
    assert unauthenticated["isError"] is True
    assert "authenticated principal" in unauthenticated["error"]

    legacy_handle = "art_20250101_deadbeef"
    (tmp_path / f"{legacy_handle}.json").write_text(
        json.dumps({"value": "legacy"}),
        encoding="utf-8",
    )
    legacy = artifacts.read_artifact_payload(legacy_handle, **_owner_args())
    assert legacy["isError"] is True
    assert "legacy artifact is unavailable" in legacy["error"].lower()


def test_raw_artifact_content_is_preserved_and_paginated(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    raw = json.dumps({"rows": [{"text": "first"}, {"text": "second"}]})
    stub = artifacts.spill_raw_text_to_artifact(raw, **_owner_args())
    page = artifacts.read_artifact_payload(stub["_artifact"]["handle"], **_owner_args())

    assert page["items"] == [{"text": "first"}, {"text": "second"}]
    assert json.loads(raw) == {"rows": page["items"]}


def test_read_artifact_mcp_route_checks_principal_ownership(tmp_path, monkeypatch):
    monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", tmp_path)
    handle, _, _ = artifacts.write_artifact_atomically(
        {"value": "private"},
        owner_principal_id="local:process",
        owner_session_id="local:stdio",
        authenticated=True,
    )

    owned_result = asyncio.run(mcp.call_tool("read_artifact", {"handle": handle}, context=None))
    owned_payload = json.loads(owned_result.content[0].text)
    assert owned_payload["data"] == {"value": "private"}

    from mcp_win_stdio.core.permissions import CURRENT_PRINCIPAL_ID

    principal_token = CURRENT_PRINCIPAL_ID.set("different-principal")
    try:
        foreign_result = asyncio.run(mcp.call_tool("read_artifact", {"handle": handle}, context=None))
    finally:
        CURRENT_PRINCIPAL_ID.reset(principal_token)
    foreign_payload = json.loads(foreign_result.content[0].text)
    assert foreign_payload["isError"] is True
    assert "ownership" in foreign_payload["error"].lower()
