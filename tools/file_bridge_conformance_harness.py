"""Local MCP Files upload conformance fixture (test-only; never use for real files)."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

EXTENSION = "io.modelcontextprotocol/files"
CLIENT_CAPS = "io.modelcontextprotocol/clientCapabilities"
TOOL_NAME = "conformance_upload"
MAX_BYTES = 32 * 1024 * 1024


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class PendingUpload:
    state: str
    target: str
    file_id: str
    arguments: dict[str, Any]
    expected_size: int
    mime_type: str
    created_at: float
    expires_at: float
    initial_request_id: Any
    client_extension_settings: dict[str, Any]
    body: bytes | None = None
    consumed: bool = False


class FixtureState:
    def __init__(self, base_url: str, trace_path: Path):
        self.base_url = base_url.rstrip("/")
        self.trace_path = trace_path
        self.lock = threading.RLock()
        self.pending: dict[str, PendingUpload] = {}
        self.targets: dict[str, PendingUpload] = {}
        self.events: list[dict[str, Any]] = []
        self.completed = 0
        self.last_list_settings: dict[str, Any] | None = None

    def record(self, event: str, **fields: Any) -> None:
        # Never record upload URLs, requestState, file bytes, or caller headers.
        item = {"time": round(time.time(), 3), "event": event, **fields}
        with self.lock:
            self.events.append(item)
            self.trace_path.parent.mkdir(parents=True, exist_ok=True)
            with self.trace_path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(item, sort_keys=True) + "\n")

    @staticmethod
    def extension_declared(meta: Any, setting: str = "upload") -> bool:
        if not isinstance(meta, dict):
            return False
        capabilities = meta.get(CLIENT_CAPS)
        if not isinstance(capabilities, dict):
            return False
        extensions = capabilities.get("extensions")
        if not isinstance(extensions, dict):
            return False
        extension = extensions.get(EXTENSION)
        return isinstance(extension, dict) and setting in extension

    def new_upload(
        self, arguments: dict[str, Any], request_id: Any, client_extension_settings: dict[str, Any]
    ) -> tuple[PendingUpload, dict[str, Any]]:
        file_info = arguments.get("file")
        if not isinstance(file_info, dict):
            raise ValueError("file argument must be an object")
        file_id = file_info.get("id")
        size = file_info.get("size")
        mime_type = file_info.get("mimeType")
        if not isinstance(file_id, str) or not file_id or len(file_id) > 128:
            raise ValueError("file.id must be a non-empty string of at most 128 characters")
        if not isinstance(size, int) or isinstance(size, bool) or size < 0 or size > MAX_BYTES:
            raise ValueError(f"file.size must be between 0 and {MAX_BYTES}")
        if mime_type not in {"application/octet-stream", "text/plain"}:
            raise ValueError("file.mimeType is not accepted by this fixture")
        if size == 0:
            raise ValueError("zero-byte files do not receive upload targets")
        if "data" in file_info:
            raise ValueError("inline data is disabled by this fixture (maxInlineBytes=0)")
        state = secrets.token_urlsafe(32)
        target = secrets.token_urlsafe(24)
        upload = PendingUpload(
            state=state,
            target=target,
            file_id=file_id,
            arguments=json.loads(canonical(arguments)),
            expected_size=size,
            mime_type=mime_type,
            created_at=time.time(),
            expires_at=time.time() + 600,
            initial_request_id=request_id,
            client_extension_settings=json.loads(canonical(client_extension_settings)),
        )
        with self.lock:
            self.pending[state] = upload
            self.targets[target] = upload
        result = {
            "resultType": "upload_required",
            "uploads": [
                {
                    "fileId": file_id,
                    "url": f"{self.base_url}/upload/{target}",
                    "method": "PUT",
                    "headers": {"Content-Type": mime_type},
                    "credentials": "omit",
                    "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(upload.expires_at)),
                }
            ],
            "requestState": state,
        }
        return upload, result

    def handle_call(self, params: dict[str, Any], request_id: Any = None) -> tuple[int, dict[str, Any]]:
        name = params.get("name")
        arguments = params.get("arguments")
        request_state = params.get("requestState")
        if name != TOOL_NAME or not isinstance(arguments, dict):
            return -32602, {"code": -32602, "message": "Invalid tool call"}

        if request_state is None:
            if not self.extension_declared(params.get("_meta")):
                self.record("tools_call_rejected", reason="upload_capability_not_declared")
                return -32021, {
                    "code": -32021,
                    "message": "Missing required client capability",
                    "data": {"requiredCapabilities": {EXTENSION: {"upload": {}}}},
                }
            client_extensions = (params.get("_meta") or {}).get(CLIENT_CAPS, {}).get("extensions", {})
            client_settings = client_extensions.get(EXTENSION, {})
            if self.last_list_settings is None or canonical(client_settings) != canonical(self.last_list_settings):
                self.record("tools_call_rejected", reason="capability_metadata_differs_from_tools_list")
                return -32021, {
                    "code": -32021,
                    "message": "Client capability settings must match tools/list",
                    "data": {"requiredCapabilities": {EXTENSION: {"upload": {}}}},
                }
            try:
                client_settings = client_extensions.get(EXTENSION, {})
                file_info = arguments.get("file", {})
                if isinstance(file_info, dict) and file_info.get("size") == 0:
                    self.completed += 1
                    return 0, {"content": [{"type": "text", "text": "Empty file accepted; no upload target issued."}]}
                if isinstance(file_info, dict) and "data" in file_info:
                    raise ValueError("inline data is disabled by this fixture (maxInlineBytes=0)")
                upload, result = self.new_upload(arguments, request_id, client_settings)
            except (ValueError, TypeError, KeyError) as exc:
                self.record("tools_call_rejected", reason="invalid_file_metadata")
                return 0, {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
            self.record(
                "upload_required_issued",
                tool=name,
                file_id=upload.file_id,
                declared_size=upload.expected_size,
                arguments_sha256=sha256(canonical(arguments).encode()),
            )
            return 0, result

        if not isinstance(request_state, str):
            return -32602, {"code": -32602, "message": "Invalid requestState"}
        with self.lock:
            upload = self.pending.get(request_state)
            if upload is None or upload.consumed or time.time() > upload.expires_at:
                self.record("retry_rejected", reason="unknown_consumed_or_expired_request_state")
                return -32602, {"code": -32602, "message": "Invalid or consumed requestState"}
            if request_id == upload.initial_request_id:
                self.record("retry_rejected", reason="jsonrpc_id_reused")
                return -32602, {"code": -32602, "message": "Retry must use a new JSON-RPC id"}
            if canonical(arguments) != canonical(upload.arguments):
                self.record("retry_rejected", reason="arguments_changed")
                return -32602, {"code": -32602, "message": "Arguments differ from original call"}
            client_extensions = (params.get("_meta") or {}).get(CLIENT_CAPS, {}).get("extensions", {})
            client_settings = client_extensions.get(EXTENSION, {})
            if canonical(client_settings) != canonical(upload.client_extension_settings):
                self.record("retry_rejected", reason="capability_metadata_changed")
                return -32602, {"code": -32602, "message": "Client capability metadata changed"}
            if upload.body is None:
                self.record("retry_rejected", reason="bytes_not_received")
                return 0, {"isError": True, "content": [{"type": "text", "text": "Upload bytes have not arrived."}]}
            if len(upload.body) != upload.expected_size:
                return 0, {"isError": True, "content": [{"type": "text", "text": "Uploaded size mismatch."}]}
            digest = upload.arguments["file"].get("digest")
            if digest is not None:
                expected_digest = base64.urlsafe_b64encode(hashlib.sha256(upload.body).digest()).decode().rstrip("=")
                if digest != {"algorithm": "sha-256", "value": expected_digest}:
                    return 0, {"isError": True, "content": [{"type": "text", "text": "Uploaded digest mismatch."}]}
            upload.consumed = True  # Atomic one-time consume before tool side effect.
            self.completed += 1
            self.record(
                "retry_completed",
                tool=name,
                file_id=upload.file_id,
                actual_size=len(upload.body),
                sha256=sha256(upload.body),
                arguments_sha256=sha256(canonical(arguments).encode()),
            )
            return 0, {
                "content": [
                    {
                        "type": "text",
                        "text": f"Upload confirmed: {len(upload.body)} bytes, SHA-256 {sha256(upload.body)}.",
                    }
                ]
            }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: FixtureState

    def log_message(self, _format: str, *_args: Any) -> None:
        return

    def _send(self, status: int, body: bytes = b"", content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_POST(self) -> None:
        if self.path != "/mcp":
            self._send(404, b"not found", "text/plain")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1024 * 1024:
                self._send(413, b"invalid MCP request size", "text/plain")
                return
            message = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError):
            self._send(400, b"invalid JSON", "text/plain")
            return
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            self._send(400, b"invalid JSON-RPC", "text/plain")
            return
        method = message.get("method")
        request_id = message.get("id")
        params = message.get("params") or {}
        if method == "notifications/initialized":
            self._send(202, b"", "text/plain")
            return
        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion", "2025-11-25"),
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mws-file-bridge-conformance-fixture", "version": "0.1.0"},
            }
            self._reply(request_id, result)
            return
        if method == "server/discover":
            result = {
                "capabilities": {
                    "tools": {},
                    "extensions": {EXTENSION: {"upload": {}, "maxInlineBytes": 0}},
                }
            }
            self._reply(request_id, result)
            return
        if method == "tools/list":
            declared = self.state.extension_declared(params.get("_meta"))
            client_extensions = (params.get("_meta") or {}).get(CLIENT_CAPS, {}).get("extensions", {})
            self.state.last_list_settings = (
                json.loads(canonical(client_extensions.get(EXTENSION, {}))) if declared else {}
            )
            self.state.record("tools_list", upload_capability_declared=declared)
            tools = []
            if declared:
                tools.append(
                    {
                        "name": TOOL_NAME,
                        "description": "Test-only MCP Files out-of-band upload conformance tool.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "file": {
                                    "type": "object",
                                    "x-mcp-file": {"accept": ["application/octet-stream", "text/plain"], "maxSize": MAX_BYTES},
                                    "properties": {
                                        "id": {"type": "string", "minLength": 1, "maxLength": 128},
                                        "name": {"type": "string"},
                                        "mimeType": {"type": "string"},
                                        "size": {"type": "integer", "minimum": 0},
                                        "digest": {
                                            "type": "object",
                                            "properties": {
                                                "algorithm": {"const": "sha-256"},
                                                "value": {"type": "string"},
                                            },
                                            "required": ["algorithm", "value"],
                                        },
                                        "data": {"type": "string"},
                                    },
                                    "required": ["id", "mimeType", "size"],
                                }
                            },
                            "required": ["file"],
                        },
                    }
                )
            self._reply(request_id, {"tools": tools})
            return
        if method == "tools/call":
            self.state.record(
                "tools_call_received",
                jsonrpc_id=request_id,
                upload_capability_declared=self.state.extension_declared(params.get("_meta")),
                request_state_present=isinstance(params.get("requestState"), str),
                arguments_sha256=sha256(canonical(params.get("arguments", {})).encode()),
            )
            code, result = self.state.handle_call(params, request_id)
            if code:
                self._error(request_id, code, result.get("message", "MCP error"), result.get("data"))
            else:
                self._reply(request_id, result)
            return
        self._error(request_id, -32601, "Method not found")

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/upload/"):
            self._send(404, b"not found", "text/plain")
            return
        token = parsed.path.removeprefix("/upload/")
        with self.state.lock:
            upload = self.state.targets.get(token)
            if upload is None or upload.body is not None or upload.consumed or time.time() > upload.expires_at:
                self.state.record("upload_rejected", reason="unknown_reused_or_expired_target")
                self._send(403, b"invalid upload target", "text/plain")
                return
            if self.headers.get("Content-Type") != upload.mime_type:
                self.state.record("upload_rejected", reason="content_type_mismatch")
                self._send(415, b"content type mismatch", "text/plain")
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
            except ValueError:
                length = -1
            if length != upload.expected_size or length > MAX_BYTES:
                self.state.record("upload_rejected", reason="content_length_mismatch")
                self._send(413, b"content length mismatch", "text/plain")
                return
            body = self.rfile.read(length)
            if len(body) != length:
                self.state.record("upload_rejected", reason="short_body")
                self._send(400, b"short body", "text/plain")
                return
            upload.body = body
        self.state.record("upload_received", file_id=upload.file_id, actual_size=len(body), sha256=sha256(body))
        self._send(204, b"", "text/plain")

    def _reply(self, request_id: Any, result: dict[str, Any]) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "result": result}).encode()
        self._send(200, body)

    def _error(self, request_id: Any, code: int, message: str, data: Any = None) -> None:
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data
        body = json.dumps({"jsonrpc": "2.0", "id": request_id, "error": error}).encode()
        self._send(200, body)


def make_handler(state: FixtureState) -> type[Handler]:
    return type("BoundConformanceHandler", (Handler,), {"state": state})


def run_self_test() -> None:
    """Exercise the HTTP/JSON-RPC fixture; this is not a host compatibility test."""
    import tempfile
    import urllib.request

    with tempfile.TemporaryDirectory(prefix="mws-file-conformance-") as temp_dir:
        trace_path = Path(temp_dir) / "trace.jsonl"
        placeholder = FixtureState("http://127.0.0.1:0", trace_path)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(placeholder))
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        placeholder.base_url = base_url
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()

        def post(message: dict[str, Any]) -> dict[str, Any]:
            request = urllib.request.Request(
                f"{base_url}/mcp",
                data=json.dumps(message).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())

        meta = {CLIENT_CAPS: {"extensions": {EXTENSION: {"upload": {}}}}}
        arguments = {
            "file": {
                "id": "self-test-file",
                "name": "probe.txt",
                "mimeType": "text/plain",
                "size": 5,
            }
        }
        try:
            init = post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}})
            assert init["result"]["capabilities"]["tools"] == {}
            discovery = post({"jsonrpc": "2.0", "id": 2, "method": "server/discover", "params": {"_meta": meta}})
            assert EXTENSION in discovery["result"]["capabilities"]["extensions"]
            listing = post({"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {"_meta": meta}})
            schema = listing["result"]["tools"][0]["inputSchema"]["properties"]["file"]
            assert schema["x-mcp-file"]["maxSize"] == MAX_BYTES

            first = post({
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": TOOL_NAME, "arguments": arguments, "_meta": meta},
            })
            upload_result = first["result"]
            assert upload_result["resultType"] == "upload_required"
            assert len(upload_result["uploads"]) == 1
            target = upload_result["uploads"][0]
            assert target["credentials"] == "omit" and target["method"] == "PUT"
            assert urlparse(target["url"]).hostname in {"127.0.0.1", "localhost"}

            put_request = urllib.request.Request(
                target["url"], data=b"hello", headers=target["headers"], method="PUT"
            )
            with urllib.request.urlopen(put_request, timeout=5) as response:
                assert response.status == 204

            retry = post({
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {
                    "name": TOOL_NAME,
                    "arguments": arguments,
                    "requestState": upload_result["requestState"],
                    "_meta": meta,
                },
            })
            assert retry["result"]["content"][0]["type"] == "text"
            replay = post({
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {
                    "name": TOOL_NAME,
                    "arguments": arguments,
                    "requestState": upload_result["requestState"],
                    "_meta": meta,
                },
            })
            assert replay["error"]["code"] == -32602

            missing_capability = post({
                "jsonrpc": "2.0", "id": 7, "method": "tools/call",
                "params": {"name": TOOL_NAME, "arguments": arguments},
            })
            assert missing_capability["error"]["code"] == -32021
            trace = trace_path.read_text(encoding="utf-8")
            assert upload_result["requestState"] not in trace
            assert target["url"] not in trace
            assert "hello" not in trace
            print("Fixture HTTP/JSON-RPC self-test passed:")
            print("  initialize + server/discover + extension-aware tools/list")
            print("  upload_required + loopback PUT + unchanged-argument retry")
            print("  one-time requestState replay rejection + missing-capability rejection")
            print("  trace redaction (no target URL, requestState, or file bytes)")
            print("This does not test a real MCP client or prove host compatibility.")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Loopback only; remote binding is refused")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--trace", type=Path, default=Path(".task-summaries/file-bridge-client-trace.jsonl"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        run_self_test()
        return
    if args.host not in {"127.0.0.1", "::1", "localhost"}:
        parser.error("The conformance fixture binds to loopback only.")
    placeholder = FixtureState(f"http://{args.host}:{args.port}", args.trace)
    server = ThreadingHTTPServer((args.host, args.port), make_handler(placeholder))
    base_url = f"http://{args.host}:{server.server_address[1]}"
    placeholder.base_url = base_url
    state = placeholder
    print(f"MCP conformance fixture: {base_url}/mcp")
    print("Upload target: loopback HTTP; operator allowlist is required by the draft.")
    print(f"Redacted trace: {args.trace.resolve()}")
    print("Test-only: uploads remain in memory; do not send sensitive or production files.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopping conformance fixture...")
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()

