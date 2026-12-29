"""Exercise MCP Files upload flow with the official Python MCP SDK client; test-only."""

from __future__ import annotations

import asyncio
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from mcp import types
from mcp.client.extension import ClaimContext
from mcp.client.session import ClientSession, ResultClaim
from mcp.client.streamable_http import streamable_http_client
from pydantic import BaseModel, ConfigDict, Field, model_validator

from tools.file_bridge_conformance_harness import (
    EXTENSION,
    PROTOCOL_VERSION,
    TOOL_NAME,
    FixtureState,
    make_handler,
)


class UploadTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(alias="fileId")
    url: str
    method: Literal["PUT"]
    headers: dict[str, str]
    credentials: Literal["omit"]
    expires_at: str = Field(alias="expiresAt")


class UploadRequired(types.Result):
    """SDK claim model; requestState is preserved as a validated extra field."""

    model_config = ConfigDict(extra="allow")

    result_type: Literal["upload_required"] = Field(alias="resultType")
    uploads: list[UploadTarget]

    @model_validator(mode="before")
    @classmethod
    def validate_wire_shape(cls, value):
        if not isinstance(value, dict):
            raise ValueError("upload_required result must be an object")
        allowed = {"resultType", "uploads", "requestState", "_meta"}
        unexpected = set(value).difference(allowed)
        if unexpected:
            raise ValueError(f"unexpected upload_required fields: {sorted(unexpected)}")
        request_state = value.get("requestState")
        if not isinstance(request_state, str) or not request_state:
            raise ValueError("upload_required requestState must be a non-empty string")
        return value


def _put_without_redirects(url: str, headers: dict[str, str], body: bytes) -> int:
    class RejectRedirects(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    request = urllib.request.Request(url, data=body, headers=headers, method="PUT")
    opener = urllib.request.build_opener(RejectRedirects)
    try:
        with opener.open(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def run_probe() -> list[str]:
    """Run the SDK client through modern discovery, claim parsing, PUT, and retry."""
    return asyncio.run(_run_probe())


async def _run_probe() -> list[str]:
    results: list[str] = []
    with tempfile.TemporaryDirectory(prefix="mws-file-bridge-sdk-client-") as temp_dir:
        trace_path = Path(temp_dir) / "trace.jsonl"
        state = FixtureState("http://127.0.0.1:0", trace_path)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        state.base_url = f"http://127.0.0.1:{server.server_address[1]}"
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        file_bytes = b"hello"
        arguments = {
            "file": {
                "id": "sdk-client-probe-file",
                "name": "probe.txt",
                "mimeType": "text/plain",
                "size": len(file_bytes),
            }
        }

        async def resolve_upload(result: UploadRequired, context: ClaimContext) -> types.CallToolResult:
            request_state = (result.model_extra or {}).get("requestState")
            if not isinstance(request_state, str) or not request_state:
                raise AssertionError("SDK claim did not preserve requestState")
            if len(result.uploads) != 1:
                raise AssertionError("fixture must issue exactly one upload target")
            target = result.uploads[0]
            parsed = urlparse(target.url)
            if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise AssertionError("test client only permits the explicitly allowlisted loopback HTTP target")
            if target.credentials != "omit" or target.method != "PUT":
                raise AssertionError("upload target credentials/method violate the fixture contract")
            status = await asyncio.to_thread(_put_without_redirects, target.url, target.headers, file_bytes)
            if status != 204:
                raise AssertionError(f"loopback upload failed with HTTP {status}")
            return await context.session.call_tool(
                context.tool_name,
                arguments,
                request_state=request_state,
            )

        claim = ResultClaim(
            result_type="upload_required",
            model=UploadRequired,
            resolve=resolve_upload,
            protocol_versions=frozenset({PROTOCOL_VERSION}),
        )
        try:
            async with streamable_http_client(f"{state.base_url}/mcp") as (read_stream, write_stream):
                async with ClientSession(
                    read_stream,
                    write_stream,
                    client_info=types.Implementation(name="mws-file-bridge-sdk-probe", version="0.1.0"),
                    extensions={EXTENSION: {"upload": {}}},
                    result_claims={EXTENSION: [claim]},
                ) as session:
                    raw_discovery = await session.send_discover(PROTOCOL_VERSION)
                    discovery = types.DiscoverResult.model_validate(raw_discovery)
                    session.adopt(discovery)
                    if session.protocol_version != PROTOCOL_VERSION:
                        raise AssertionError("SDK did not adopt the modern protocol revision")
                    extensions = discovery.capabilities.extensions or {}
                    if EXTENSION not in extensions:
                        raise AssertionError("server discovery omitted the File Uploads extension")
                    results.append(
                        "official Python MCP SDK negotiated stateless 2026-07-28 and discovered File Uploads"
                    )

                    listing = await session.list_tools()
                    tool = next((item for item in listing.tools if item.name == TOOL_NAME), None)
                    if tool is None:
                        raise AssertionError("SDK did not discover the extension-gated file tool")
                    schema = tool.model_dump(by_alias=True)["inputSchema"]
                    file_schema = schema["properties"]["file"]
                    if file_schema["x-mcp-file"]["maxSize"] <= len(file_bytes):
                        raise AssertionError("SDK-visible x-mcp-file schema has an invalid maximum size")
                    results.append("SDK tools/list parsed the x-mcp-file schema and exposed the test tool")

                    claimed = await session.call_tool(TOOL_NAME, arguments, allow_claimed=True)
                    if not isinstance(claimed, UploadRequired):
                        raise AssertionError(f"SDK did not parse upload_required claim: {type(claimed).__name__}")
                    if "requestState" not in (claimed.model_extra or {}):
                        raise AssertionError("SDK claim model lost the opaque requestState")
                    results.append("SDK ResultClaim parsed upload_required and preserved opaque requestState")

                    completed = await claim.resolve(
                        claimed,
                        ClaimContext(session=session, tool_name=TOOL_NAME, read_timeout_seconds=None),
                    )
                    if not isinstance(completed, types.CallToolResult) or completed.is_error:
                        raise AssertionError("SDK resolver did not complete the original tool call")
                    if state.completed != 1:
                        raise AssertionError("fixture did not observe exactly one completed upload")
                    results.append("SDK resolver performed credential-omitting PUT and retried unchanged arguments")

                    request_state = (claimed.model_extra or {})["requestState"]
                    try:
                        await session.call_tool(TOOL_NAME, arguments, request_state=request_state)
                    except Exception as exc:
                        if getattr(exc, "code", None) != -32602:
                            raise
                    else:
                        raise AssertionError("SDK replayed a consumed requestState successfully")
                    results.append("SDK retry replay was rejected after atomic one-time consumption")

            trace = trace_path.read_text(encoding="utf-8")
            if "requestState" in trace or "http://127.0.0.1" in trace or file_bytes.decode() in trace:
                raise AssertionError("fixture trace leaked requestState, upload target, or file bytes")
            results.append("fixture trace contained no requestState, upload target URL, or file bytes")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
    return results


if __name__ == "__main__":
    for result in run_probe():
        print(f"PASS: {result}")
