"""Tests for the isolated MCP Files client-conformance fixture."""

from __future__ import annotations

import time

from tools.file_bridge_conformance_harness import (
    CLIENT_CAPS,
    CLIENT_INFO_META,
    EXTENSION,
    PROTOCOL_VERSION,
    PROTOCOL_VERSION_META,
    TOOL_NAME,
    FixtureState,
    run_self_test,
)


def _meta():
    return {
        PROTOCOL_VERSION_META: PROTOCOL_VERSION,
        CLIENT_INFO_META: {"name": "mws-conformance-tests", "version": "0.2.0"},
        CLIENT_CAPS: {"extensions": {EXTENSION: {"upload": {}}}},
    }


def _arguments():
    return {
        "file": {
            "id": "test-file",
            "name": "sample.txt",
            "mimeType": "text/plain",
            "size": 4,
        }
    }


def test_fixture_http_jsonrpc_upload_retry_and_replay(tmp_path):
    # Runs a real loopback HTTP round trip against the test-only fixture.
    run_self_test()


def test_upload_requires_client_capability(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    code, result = state.handle_call({"name": TOOL_NAME, "arguments": _arguments()})
    assert code == -32021
    assert result["data"]["requiredCapabilities"][EXTENSION] == {"upload": {}}


def test_retry_requires_uploaded_bytes_and_unchanged_arguments(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    code, required = state.handle_call({"name": TOOL_NAME, "arguments": _arguments(), "_meta": _meta()}, 10)
    assert code == 0
    request_state = required["requestState"]

    code, not_uploaded = state.handle_call(
        {
            "name": TOOL_NAME,
            "arguments": _arguments(),
            "requestState": request_state,
            "_meta": _meta(),
        },
        11,
    )
    assert code == 0 and not_uploaded["isError"] is True

    changed = _arguments()
    changed["file"]["name"] = "changed.txt"
    code, mismatch = state.handle_call(
        {
            "name": TOOL_NAME,
            "arguments": changed,
            "requestState": request_state,
            "_meta": _meta(),
        },
        12,
    )
    assert code == -32602
    assert mismatch["code"] == -32602


def test_tools_call_capabilities_must_match_tools_list(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    changed_meta = _meta()
    changed_meta[CLIENT_CAPS]["extensions"][EXTENSION]["revision"] = "unknown"  # type: ignore[index]
    code, result = state.handle_call({"name": TOOL_NAME, "arguments": _arguments(), "_meta": changed_meta}, 30)
    assert code == -32021
    assert "match tools/list" in result["message"]


def test_expired_request_state_is_rejected(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    _, required = state.handle_call({"name": TOOL_NAME, "arguments": _arguments(), "_meta": _meta()}, 20)
    upload = state.pending[required["requestState"]]
    upload.expires_at = time.time() - 1
    code, result = state.handle_call(
        {
            "name": TOOL_NAME,
            "arguments": _arguments(),
            "requestState": required["requestState"],
            "_meta": _meta(),
        },
        21,
    )
    assert code == -32602
    assert result["code"] == -32602


def test_digest_is_verified_before_retry_is_accepted(tmp_path):
    import base64
    import hashlib

    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    arguments = _arguments()
    arguments["file"]["digest"] = {  # type: ignore[assignment]
        "algorithm": "sha-256",
        "value": base64.urlsafe_b64encode(hashlib.sha256(b"good").digest()).decode().rstrip("="),
    }
    _, required = state.handle_call({"name": TOOL_NAME, "arguments": arguments, "_meta": _meta()}, 40)
    upload = state.pending[required["requestState"]]
    upload.body = b"evil"
    code, result = state.handle_call(
        {
            "name": TOOL_NAME,
            "arguments": arguments,
            "requestState": required["requestState"],
            "_meta": _meta(),
        },
        41,
    )
    assert code == 0 and result["isError"] is True
    assert upload.consumed is False


def test_inline_data_is_rejected_when_server_advertises_zero_inline_bytes(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    arguments = _arguments()
    arguments["file"]["data"] = "Z29vZA=="
    code, result = state.handle_call({"name": TOOL_NAME, "arguments": arguments, "_meta": _meta()}, 50)
    assert code == 0 and result["isError"] is True
    assert "maxInlineBytes=0" in result["content"][0]["text"]


def test_retry_requires_a_new_jsonrpc_id(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    _, required = state.handle_call({"name": TOOL_NAME, "arguments": _arguments(), "_meta": _meta()}, 60)
    code, result = state.handle_call(
        {
            "name": TOOL_NAME,
            "arguments": _arguments(),
            "requestState": required["requestState"],
            "_meta": _meta(),
        },
        60,
    )
    assert code == -32602
    assert "new JSON-RPC id" in result["message"]


def test_empty_file_never_receives_upload_target(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    arguments = _arguments()
    arguments["file"]["size"] = 0
    code, result = state.handle_call({"name": TOOL_NAME, "arguments": arguments, "_meta": _meta()}, 70)
    assert code == 0
    assert result["content"][0]["text"].startswith("Empty file accepted")
    assert state.pending == {}
    assert state.targets == {}


def test_file_metadata_rejects_nonempty_inline_data_at_zero_inline_limit(tmp_path):
    state = FixtureState("http://127.0.0.1:8765", tmp_path / "trace.jsonl")
    state.last_list_settings = {"upload": {}}
    arguments = _arguments()
    arguments["file"]["size"] = 0
    arguments["file"]["data"] = "aGVsbG8="
    code, result = state.handle_call({"name": TOOL_NAME, "arguments": arguments, "_meta": _meta()}, 71)
    assert code == 0 and result["isError"] is True
    assert state.pending == {}
