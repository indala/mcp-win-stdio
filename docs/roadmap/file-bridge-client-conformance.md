# File Bridge client conformance evidence

Date: 2026-12-07  
Status: protocol-fixture and Python SDK client pass; agent-host compatibility remains unproven.

## Protocol baseline

The MCP File Uploads and Downloads extension remains a **draft** under `io.modelcontextprotocol/files`, targeting protocol revision `2026-07-28` and later. The working group has described the work as experimental and noted that a reference implementation was not yet available in its 2026-11-10 update. Do not treat generic MCP connectivity, a tool listing, or the local fixture self-test as proof that a host supports this extension.

The conformance fixture now targets the modern stateless `2026-07-28` wire protocol, not the legacy `initialize` handshake. It checks:

- `server/discover` and the server's File Uploads capability advertisement.
- Required per-request `_meta` protocol version and client capabilities.
- `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` HTTP header agreement.
- `resultType` and response `_meta` server identity, plus cache hints on discovery/list results.
- Extension declaration on `tools/list`, initial `tools/call`, and retry with unchanged settings.
- `x-mcp-file`, `maxSize`, `maxInlineBytes: 0`, `upload_required`, and opaque `requestState`.
- Loopback-only HTTP target under an explicit test operator allowlist, `credentials: omit`, bounded PUT body, exact size/content type, SHA-256 verification, and one-time retry consumption.
- HTTP 400 handling for missing request metadata, unsupported versions, header mismatch, and missing client capability.
- Redacted traces: no file bytes, upload target URL, or `requestState`.

The fixture is intentionally unauthenticated and stores uploaded bytes only in memory. It does not test MWS Tunnel principal binding, production storage, real local filesystem publication, or production authorization. Never send sensitive files to it.

## Office-machine evidence matrix

| Client / runtime | Installed build | Evidence | Status |
|---|---|---|---|
| Antigravity 2.0 | Windows install registry reports `2.38.0` | `resources/app.asar` and `resources/bin/language_server.exe` inspected. No `io.modelcontextprotocol/files`, `upload_required`, or `maxInlineBytes` strings. The language-server binary contains generic `server/discover` (1 occurrence) and `clientCapabilities` (6 occurrences). | Not proven; no File Uploads implementation evidence |
| Antigravity IDE | `resources/app/package.json` reports `1.107.0` | Two files under `resources/app/out/jetskiAgent` inspected; no File Uploads identifiers or generic discovery/capability strings. | Not proven |
| Gemini CLI | Not installed; no `gemini` command and no global `@google/gemini-cli` package | No runtime available for a live handshake. | Not tested |
| Gemini Desktop | `1.21.1` | Desktop application is installed, but it is not Gemini CLI and was not used as an MCP client in this test. | Not tested |
| ChatGPT custom MCP host | Cloud host; not available as a local executable in this workspace | Public custom-MCP connection documentation does not establish support for `io.modelcontextprotocol/files`. | Not proven |
| Official Python MCP SDK client | `mcp 2.3.0`, Python 3.14 | `tools/file_bridge_sdk_client_probe.py` negotiated `2026-07-28`, discovered `x-mcp-file`, parsed `upload_required` using `ResultClaim`, performed loopback PUT, retried with unchanged arguments and opaque state, and observed replay rejection. Six assertions passed. | SDK-level pass only; not an agent-host pass |

The SDK's generic `ResultClaim` API reserves typed aliases `requestState` and `inputRequests`. The test claim therefore validates the wire `requestState` in a strict model validator and preserves it as a model extra. This is an SDK integration detail, not a proposed wire-format change.

The Antigravity binary inspection is negative evidence only. It does not prove the feature is impossible in a future or dynamically loaded client build. No production/global MCP configuration was changed for this inspection. A successful SDK-level probe does not make Antigravity, Gemini CLI, or ChatGPT supported.

## Reproduction

Run from the repository root after installing development dependencies (`mcp>=2.3.0` is required for the SDK ResultClaim API):

```powershell
python -m tools.file_bridge_conformance_harness --self-test
python -m tools.file_bridge_sdk_client_probe
python -m pytest tests/test_file_bridge_conformance_harness.py tests/test_file_bridge_sdk_client_probe.py -q
```

For a host test, start the fixture on loopback and configure only a disposable workspace/client profile. The fixture's `http://127.0.0.1` upload target is allowed solely for this explicit local test; a conforming client may require an operator allowlist. Record the exact product version/build, transport, redacted raw JSON-RPC and HTTP trace, and each assertion. Do not modify a user's global MCP configuration to run this test.

## Windows security evidence from this office machine

- The configured checkout volume `E:` reports NTFS; the NTFS-specific probes run on that local volume.
- Junctions (`IO_REPARSE_TAG_MOUNT_POINT`, `0xA0000003`) were created and rejected when substituted at destination, staging-directory, and cleanup-name locations; external sentinel targets remained unchanged.
- Creating a symbolic link with both `CreateSymbolicLinkW` flags `2` and `3` failed with `ERROR_PRIVILEGE_NOT_HELD` / WinError `1314`. The publication probe now attempts an `IO_REPARSE_TAG_SYMLINK` destination test when the token permits it and emits an explicit `SKIP` on WinError `1314`; therefore the symlink-tag path remains untested on this account.
- Actual mounted-volume mount points, non-mount-point reparse tags, SMB/ReFS/exFAT/removable volumes, and the supported Windows-version matrix remain untested.
- `FlushFileBuffers` plus same-volume atomic rename does not establish parent-directory metadata durability or sudden-power-loss safety. Do not promise that guarantee.

## Gate decision

The test fixture and Python SDK client path are now demonstrated. Exact Antigravity, Gemini CLI, and ChatGPT host support is still unproven, and Windows reparse/filesystem/durability gates remain open. Keep production `transfer_file` implementation disabled until those gates and the authenticated staging/key/anti-rollback design are reviewed. Do not add proprietary URL-download fallbacks to disguise missing extension support.

## References

- MCP File Uploads and Downloads draft: https://github.com/modelcontextprotocol/experimental-ext-file-uploads/blob/main/specification/draft/file-uploads.md
- MCP working-group overview (2026-11-10): https://blog.modelcontextprotocol.io/posts/exploring-file-uploads-and-downloads-in-mcp/
- MCP 2026-07-28 Streamable HTTP requirements: https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
- Antigravity MCP configuration: https://antigravity.google/docs/mcp
- Gemini CLI MCP integration: https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md
