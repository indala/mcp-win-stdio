# MWS File Bridge — Architecture and Security RFC

**Status:** A1 design draft complete; A2 modern-protocol fixture, Python MCP SDK client probe, NTFS primitives, staging ownership, authenticated-ledger, and publication/PUBLISHED crash-recovery probes passed locally; agent-host conformance, production key/anti-rollback integration, broader reparse coverage, filesystem matrix, and durability remain open; no production implementation authorized
**Owner:** MWS core / tunnel  
**Public agent-facing capability:** `transfer_file`  
**Placement:** Existing MWS gateway and MWS Tunnel; no separate MCP server

## 1. Objective

Move the actual bytes of an agent-accessible file into an explicitly authorized local workspace. A URL, pathname, or metadata-only response is not a successful transfer.

The same conceptual operation must support:
- Local agents that can reach the MWS process directly.
- Cloud agents that reach the user's MWS process through the already-authenticated MWS Tunnel.
- Arbitrary file formats; the bridge treats payloads as opaque bytes and does not parse them.

The transfer result must be suitable for immediate hand-off to Explorer.

## 2. Current MWS architecture findings

The repository already has the control-plane pieces this feature should reuse:

- `core/tunnel.py` starts the Streamable HTTP MCP app and installs `TunnelAuthMiddleware` around it.
- The middleware authenticates each non-health request, derives request-scoped permission/auth/scope ContextVars, and revokes the cloned `ToolScopeFilter` after response completion.
- `core/permissions.py` uses a fail-closed `SAFE_READ_TOOLS` allowlist. Tools not explicitly listed are mutating and blocked in read-only mode.
- `ToolScopeFilter` supports server and tool allow/deny rules, with deny taking precedence.
- `server/server.py` hosts the public gateway MCP tools and enforces tool scope and permission checks before dispatch.
- `core/hub/security.py` contains Windows DACL/security-descriptor helpers for protected MWS metadata. It already has reparse-point-aware file opening, symlink/junction ancestor checks, and an atomic metadata-write pattern. These are useful implementation precedents, but their current contracts are for protected metadata/lock files; do not reuse them as a transfer implementation without reviewing their file-handle, directory-race, and large-stream requirements.
- `core/artifacts.py` stores gateway artifacts; that storage is not a substitute for writing user files into authorized workspace roots.

The feature should therefore be implemented as a gateway capability backed by a tunnel transfer service, reusing the existing auth and permission model. It should not be added as an unrestricted Explorer write operation or a new child MCP server.

## 3. Naming and public surface

Expose one agent-facing MCP tool:

```text
transfer_file
```

The public tool is the stable abstraction. Transfer-session creation, streamed request-body ingestion, checksum verification, and finalization are service/protocol operations—not separate public MCP tools by default.

Do not expose `begin_file_transfer`, `write_file_chunk`, and `complete_file_transfer` as three additional MCP tools unless a later client-compatibility spike proves a single-tool interface cannot carry the required bytes. Avoid making every agent understand internal transport details.

### Contract requirements

The public contract must identify:
- A caller-provided filename (treated as untrusted display metadata).
- An explicitly selected destination root/workspace and relative destination path.
- The byte source/payload or a negotiated streaming upload session.
- Expected byte length and SHA-256 when known/provided.
- An explicit conflict policy; default is fail-if-exists.
- A structured receipt on success.

The leading interoperability option is the experimental MCP File Uploads and Downloads extension `io.modelcontextprotocol/files`. Its draft defines an `x-mcp-file` input annotation, bounded inline data, and an out-of-band `upload_required` response that gives the client a short-lived HTTP upload target and opaque `requestState`; the client uploads bytes and retries the original tool call. This matches the desired single-tool abstraction without pushing large file bytes through model context.

This extension is a draft, not a stable MCP baseline. Its advertised protocol revision is `2026-07-28`; clients must explicitly declare upload capability, servers must advertise support, and clients that do not support it cannot use the out-of-band flow. The draft also identifies chunked/resumable upload as future work, so MWS must not claim standard resumability. MWS can stream one HTTP request body to disk with bounded reads, but resumable multi-request chunks need a separately specified extension or later standard revision.

**MWS SDK feasibility spike (installed `mcp 2.3.0`):** the SDK does not implement the File Uploads extension itself (`io.modelcontextprotocol/files`, `upload_required`, `x-mcp-file`, and `maxInlineBytes` have no extension-specific implementation). However, it does provide enough generic primitives to implement the draft without replacing the SDK:

- `MCPServer(extensions=[...])` accepts a server `Extension` with capability `settings()`, contributed `ToolBinding`s, and `intercept_tool_call()`.
- Pydantic `Annotated[dict, Field(json_schema_extra={"x-mcp-file": ...})]` produces the required `x-mcp-file` property in the generated tool input schema. This was verified against the installed SDK's tool manager.
- `HandlerResult` accepts raw dictionaries, and the installed JSON-RPC response model serializes an unknown `resultType` dictionary unchanged.
- A custom Pydantic subclass of `InputRequiredResult` overriding `result_type` to `Literal["upload_required"]` is recognized by the SDK's `is_input_required()` guard. The built-in `RequestStateBoundary` seals its `requestState` while the serialized wire result retains `resultType: "upload_required"`. A runtime seal/unseal round-trip verified that the opaque state survives, is bound to `transfer_file` and its argument digest, and remains sealed on the wire.
- The SDK's `RequestStateBoundary` already binds request method, tool name, canonical argument digest, authenticated principal, server audience, and expiry. MWS still needs an atomic one-time transfer-consumption record and a transfer-session record; the SDK boundary alone does not confirm bytes or prevent the tool's side effect from running twice.

This makes a server-side implementation technically feasible on the current SDK. It remains an MWS extension implementation, not built-in support from the SDK. The repository currently declares `mcp>=2.0.0`, which is broader than the verified API surface; implementation should raise the minimum to the exact tested SDK release (currently `mcp>=2.3.0`) rather than add runtime fallbacks. The current server defaults to ephemeral request-state keys; this is acceptable only while the tunnel remains single-process and in-flight transfers fail closed after restart. Multi-process deployment would require shared key material and a shared atomic consumption store.

**Office client inspection (2026-12-07):** On the current office Windows machine, the Antigravity 2.0 install registry reports `2.38.0`. Read-only scans of `resources/app.asar` and `resources/bin/language_server.exe` found no `io.modelcontextprotocol/files`, `upload_required`, or `maxInlineBytes` strings; the language-server binary contains generic `server/discover` (one occurrence) and `clientCapabilities` (six occurrences). The separate Antigravity IDE package reports `1.107.0`; two files under `resources/app/out/jetskiAgent` contain none of those extension identifiers or the generic discovery/capability strings. Gemini CLI is not installed (no `gemini` command and no global `@google/gemini-cli` package); Gemini Desktop `1.21.1` is installed but is not Gemini CLI and was not tested as an MCP client. ChatGPT is a cloud host and no live recording was available from this workspace. These are negative binary/installation observations, not proof that a future or dynamically loaded host cannot support the extension. Google's official Antigravity guide documents remote Streamable HTTP via `serverUrl` and workspace/global MCP configuration, but does not establish File Uploads extension support. No global MCP configuration was changed. Exact Antigravity, Gemini CLI, and ChatGPT host conformance remains unverified.

**Modernized conformance fixture (2026-12-07):** `tools/file_bridge_conformance_harness.py` is now strict to the stateless MCP `2026-07-28` wire protocol required by the File Uploads draft; it no longer uses the legacy `initialize`/`notifications/initialized` handshake. It validates per-request `_meta` protocol version and client capabilities, the `MCP-Protocol-Version`, `Mcp-Method`, and `Mcp-Name` HTTP headers, `server/discover`, response `resultType`/server identity/cache hints, extension-aware `tools/list`, and the `x-mcp-file` schema. It issues `upload_required` only to a client that declared upload, uses `maxInlineBytes: 0`, a loopback-only HTTP PUT target with `credentials: omit`, and verifies size, content type, optional SHA-256, exact unchanged arguments/settings on a fresh-ID retry, expiry, and one-time replay rejection. It returns HTTP 400 for missing request metadata, unsupported versions, header mismatch, and missing client capability. Trace output excludes upload URLs, requestState, and file bytes; uploaded bytes remain in memory. Zero-byte semantics are covered. The fixture is single-client and unauthenticated: it does not prove principal binding or MWS Tunnel authorization and is not a production receiver. Its loopback HTTP target is permitted only under the explicit test operator allowlist. Ten focused fixture tests pass; run `python tools/file_bridge_conformance_harness.py --self-test` for the wire/state-machine check.

**Official Python MCP SDK client probe (2026-12-07):** Added `tools/file_bridge_sdk_client_probe.py` and `tests/test_file_bridge_sdk_client_probe.py`. Using the installed official Python MCP SDK `mcp 2.3.0`, a real `ClientSession`/Streamable HTTP client negotiated `2026-07-28`, advertised `io.modelcontextprotocol/files.upload`, discovered the `x-mcp-file` tool, parsed `upload_required` through the SDK's `ResultClaim`, uploaded bytes to the loopback target without credentials or redirect following, retried with unchanged arguments and the opaque requestState, and observed one-time replay rejection. The probe has six assertions and its pytest test passes. The SDK's `ResultClaim` reserves typed `requestState`/`inputRequests` aliases, so the test validates requestState strictly and preserves it as a model extra; this is an SDK integration detail, not a wire-format change. **This is an SDK-level client pass, not an Antigravity/Gemini/ChatGPT agent-host pass.** The development extra and `requirements-dev.txt` now require `mcp>=2.3.0` for this modern-protocol client probe; the base runtime dependency remains unchanged until production implementation is approved.

**Host conformance procedure:** The recording fixture and SDK probe are now available, but exact host builds still require live tests. For each host, capture redacted JSON-RPC and HTTP traces and verify: (1) extension declaration on `tools/list` and every request in the logical call; (2) `x-mcp-file` schema acceptance; (3) recognition of `upload_required`; (4) correct method/headers/credentials and no redirects; (5) exact requestState and unchanged tool arguments on retry; (6) no file bytes or upload targets entering model context; and (7) rejection of repeated/expired requestState. Record exact product/version/build and transport. A generic MCP connection or tool listing is not a pass. The draft's loopback HTTP exception requires an explicit operator allowlist. The working-group overview dated 2026-11-10 still described the extension as experimental and noted that no reference implementation was yet available. Do not add a proprietary URL-download fallback to disguise missing support.

**Design direction:** implement `transfer_file` as the single public tool with a file-typed argument when the deployed MCP SDK and client support the extension. Use a small, explicitly bounded inline limit only if useful; large files use an authenticated short-lived upload target through MWS Tunnel. Bind `requestState` to the tool, all arguments, authenticated principal, destination root, transfer target, expiry, and one-time consumption record. Stage bytes locally, verify actual size and SHA-256, and finalize only when the retry confirms the transfer. Do not expose a separate public begin/chunk/complete tool family by default.

**Client compatibility gate:** The official Python MCP SDK 2.3.0 client passes the test-only modern upload flow, but this does not prove support in an agent host. Current office Antigravity 2.0 (`2.38.0`) and Antigravity IDE (`1.107.0`) binary inspections found no File Uploads extension symbols; Gemini CLI is not installed; Gemini Desktop `1.21.1` is not a CLI test; and ChatGPT host behavior remains unverified. Treat Antigravity, Gemini CLI, and ChatGPT as **not yet proven compatible**. Run the recording procedure against exact host builds before enabling the extension. Do not silently switch to URL downloading or another unreviewed fallback.

## 4. Proposed architecture

### Control plane

1. Agent invokes `transfer_file` over local MCP or the authenticated MWS Tunnel.
2. Existing MWS authentication establishes the caller identity/auth mode and effective permission ceiling.
3. Gateway verifies that `transfer_file` is permitted by read/write mode and active tool scope.
4. Transfer service validates destination-root selection, relative path, expected size, conflict policy, quota, and expiry.
5. Service creates a random transfer ID and a cryptographically random, narrowly scoped upload capability. Persist only a verifier/hash of the capability where practical.
6. Agent receives the upload instructions/session descriptor. The capability is bound to exactly one transfer, destination, maximum byte count, expiry, and authenticated principal/session.

### Data plane

- **Cloud / Streamable HTTP client:** return a `path` upload target under the same authenticated MWS Tunnel origin, with `credentials: "include"`. The upload request is a separate HTTP request and must pass `TunnelAuthMiddleware` plus the one-transfer capability check.
- **Local stdio client:** the extension requires an absolute `url` target with `credentials: "omit"`; stdio has no MCP address for a relative `path` target. The candidate is a loopback-only receiver bound to `127.0.0.1` on an ephemeral port, with a short-lived per-transfer capability in the target. The extension permits HTTP loopback only under an operator allowlist. Verify client policy and local process reachability before adopting this route.
- Both paths terminate at the local MWS process. No third-party file-hosting service or URL-fetching by MWS is involved.
- The transfer endpoint accepts one bounded HTTP request body per file and streams it to a private staging file under the authorized destination root. Internal read/write buffers are bounded; this is not a multi-request chunk/resume protocol.
- The endpoint must never accept a caller-supplied arbitrary local path as an output location.

### Finalization

1. Verify that the complete request body was received and the actual byte count matches the declared size.
2. Compute SHA-256 over the staged bytes and compare with the expected digest when supplied.
3. Revalidate destination containment and reparse-point/symlink constraints immediately before finalization.
4. Flush/close the staging file and atomically publish it in the destination directory.
5. Enforce the explicit conflict policy; default is no overwrite.
6. Return a receipt only after finalization succeeds.

### Suggested internal modules

Names are provisional; preserve existing package conventions after reviewing dependency boundaries.

- `core/file_transfer/models.py`: validated request/session/receipt models.
- `core/file_transfer/policy.py`: root allowlist, quota, size, expiry, conflict policy.
- `core/file_transfer/store.py`: transfer-session metadata and lifecycle.
- `core/file_transfer/receiver.py`: bounded streamed request-body ingestion and finalization.
- `core/file_transfer/paths.py`: Windows-safe destination validation and reparse-point checks.
- Tunnel integration: mount the transfer data-plane routes alongside the existing MCP Streamable HTTP app, under the same authentication boundary, with a distinct per-transfer capability check.
- Gateway integration: register `transfer_file` as a mutating gateway tool that invokes the transfer service.

Avoid putting all transfer logic in the already-large `core/tunnel.py` or `server/server.py`.

## 5. Security model and threat boundaries

### Authentication and authorization

- Reuse the existing MWS Tunnel auth provider (OAuth/Bearer as configured) for session creation.
- The transfer endpoint must not be an unauthenticated public upload route.
- A per-transfer capability is an additional narrow authorization credential, not a replacement for tunnel authentication.
- Capability must be high entropy, short-lived, single-transfer, bound to a single destination and maximum byte count, and invalidated on completion/abort/expiry.
- Never log capability values, OAuth tokens, raw file bytes, or sensitive destination details.
- `transfer_file` is mutating: do not add it to `SAFE_READ_TOOLS`; read-only and unauthenticated `auth=none` modes must deny it. The existing permission check treats unknown/gateway mutators as unsafe, but add an explicit regression test for this tool and its tunnel route.
- The generic `gateway` scope namespace is intentionally always allowed by `ToolScopeFilter` for discovery/routing. Do not rely on `check_scope("gateway", "transfer_file")` to restrict this capability. Give File Bridge a dedicated virtual scope domain (for example, `file_transfer.transfer_file`) or an explicit equivalent policy hook, and apply it at session creation and on every upload request.
- Active scope and permission policy must be checked at session creation and rechecked on each data-plane request. The data-plane request must also match the session's authenticated principal and transfer capability. Do not assume a request-scoped ContextVar from the MCP request automatically survives into a later HTTP upload request.
- Enforce per-session, per-transfer, per-root, and global quotas. Limit concurrent transfers and expire abandoned sessions.

### Workspace and path containment

- Only administrator/user-configured roots may be destinations. V1 root allowlist belongs in the global MWS configuration (`~/.mcp-win-stdio/config.json`), not a project-local `.mws/config.json`; a workspace repository must not be able to expand its own write authority. A caller selects a configured `root_id` and supplies a relative path, never an absolute destination path.

**Global configuration contract (proposed v1):** File Bridge reads this section from `load_config()` only; it must never use `load_hierarchical_config()` for write-authority roots or limits. Workspace config may not add, remove, override, or broaden any value below. Initial schema:

```json
{
  "file_transfer": {
    "enabled": false,
    "allowed_roots": {
      "project_assets": {
        "path": "D:\\Projects\\assets",
        "max_file_size_bytes": 1073741824,
        "max_staging_bytes": 2147483648
      }
    },
    "limits": {
      "max_file_size_bytes": 1073741824,
      "max_active_transfers": 2,
      "max_staging_bytes": 2147483648,
      "idle_timeout_seconds": 120,
      "session_ttl_seconds": 900,
      "max_incomplete_upload_attempts": 2
    }
  }
}
```

`enabled` defaults to `false`. `allowed_roots` is a mapping of stable lowercase `root_id` values to existing absolute directory paths and optional stricter per-root limits. Root IDs must match `^[a-z][a-z0-9_-]{0,47}$`; duplicates, invalid paths, non-NTFS volumes, reparse-point roots, and overlapping/nested roots are rejected at configuration load/transfer start. Paths are canonicalized and retained as directory handles for the operation; strings are never used as the final containment check. The configuration workflow must write only the global file. Secrets are not stored in this section.

**Initial resource limits (configurable only globally):** 1 GiB maximum file size; 2 active transfers process-wide; 2 GiB total staging bytes; 120 seconds idle timeout; 15 minutes absolute session lifetime; at most 2 incomplete PUT attempts for a target. These are conservative initial ceilings for the prototype, not benchmark-derived guarantees. Enforce the strictest of global and per-root limits. No automatic retry of completed uploads, no resume/chunk protocol, and no overwrite by default. A future configuration command should display root IDs and limits without exposing capability tokens.

- MWS `GLOBAL_CONTEXT` workspace is an agent-settable, in-memory session convenience value, not an authorization boundary. It may suggest a default `root_id` only when its canonical directory identity exactly matches a globally configured root; it must never register or broaden an allowed root.
- Destination is a normalized relative path beneath the selected root. Reject drive changes, UNC paths, device paths, alternate data streams, traversal segments, reserved device names, trailing dot/space ambiguity, and invalid Windows path forms.
- Reject symlinks, junctions, mount points, and other reparse points in every destination path component.
- A simple string-prefix check or `Path.resolve()` alone is insufficient against Windows path aliasing and time-of-check/time-of-use races. Existing MWS `core/hub/security.py` helpers reject symlink/junction ancestors and can open a regular file with `FILE_FLAG_OPEN_REPARSE_POINT`, but their ancestor checks are path-based and do not by themselves close a hostile concurrent rename race.
- **Local Windows reparse-point probe:** a temporary NTFS junction opened as the final component with `FILE_FLAG_OPEN_REPARSE_POINT` returned `FILE_ATTRIBUTE_REPARSE_POINT` (`0x400`) as expected. Opening a normal child file through that junction with the same flag followed the intermediate junction and returned a non-reparse regular-file handle. Therefore, `FILE_FLAG_OPEN_REPARSE_POINT` on the final file alone does not protect ancestors; every path component must be opened and inspected independently.
- **Windows handle-relative traversal prototype (passed on local NTFS):** `NtCreateFile` successfully opened normal child directories relative to a retained `RootDirectory` handle. A junction component opened with `FILE_OPEN_REPARSE_POINT` returned a handle whose attributes included `FILE_ATTRIBUTE_REPARSE_POINT` (`0x400`), allowing MWS to reject it before descending. Open directory handles with `DELETE` access and a share mask that omits `FILE_SHARE_DELETE`; a local probe confirmed this blocks a concurrent `os.rename()` with sharing violation (WinError 32). A read-attributes-only directory handle did not block rename, so the DELETE access requirement matters. If MWS cannot obtain the required handle/access, fail closed rather than silently downgrade to path-based checks. **Additional adversarial movement probe (2026-12-06, temporary local NTFS directory):** retained `CreateFileW` directory handles opened with `DELETE` access and without `FILE_SHARE_DELETE` independently blocked renaming both a nested destination directory and the configured root itself (`WinError 32`). After closing each handle, the corresponding rename succeeded. This established the root/nested pinning primitive; the later dedicated adversarial probe below adds repeated concurrent replacement attempts while those handles remain retained.
- **Dedicated Windows NTFS adversarial probe (2026-12-06):** added test-only `tools/file_bridge_ntfs_probe.py` and Windows-gated `tests/test_file_bridge_ntfs_probe.py`. On the local NTFS volume it completed the retained-handle sequence and verified: root-relative normal-directory traversal; junction component is opened with `FILE_OPEN_REPARSE_POINT` and identified before descending; retained DELETE handles block renames of both nested directory and root; 100 concurrent replacement attempts against each pinned component are blocked; explicit ACL denial of DELETE prevents pinning (fail-closed); staging bytes are flushed with `FlushFileBuffers` before atomic rename relative to the retained destination-directory handle; no-overwrite collision preserves original destination bytes and leaves staging intact; two simultaneous finalizations for the same basename yield exactly one success and one `STATUS_OBJECT_NAME_COLLISION`; and `ReplaceIfExists=TRUE` overwrites only when explicitly requested. The probe uses temporary files/directories and removes them after each run. It is a primitive-level security test, not production code or proof of every attacker race.
- **Crash-recovery staging prototype (2026-12-06, test-only):** added `tools/file_bridge_crash_recovery_probe.py` and `tests/test_file_bridge_crash_recovery_probe.py`. The probe uses a dedicated reserved staging directory, a persistent per-root byte-range lock, a versioned ownership marker, and exact direct-child names `transfer-{128-bit-random-hex}.part`. A child process writes and flushes an incomplete stage file, then terminates via `os._exit(0)` without releasing its lock or running cleanup; the OS releases the lock, and a new process acquires it and recovers the orphan. A competing process is excluded while the lock is held. Recovery preserves unrelated filenames, malformed names, and directories, and refuses a reparse-backed staging directory or invalid marker. Focused validation: 10 tests passed across crash-recovery, NTFS, and MCP Files fixture tests; Ruff and `git diff --check` passed. **This is a lifecycle prototype, not production-safe cleanup proof:** marker contents and filename shape are not authentication. Production must create/verify a protected DACL on the reserved staging directory, bind it to retained root/staging handles, serialize all MWS processes per root with a crash-released OS lock, and only delete regular files proven to be MWS-owned. If ownership/ACL/handle identity is uncertain, preserve the artifact and fail closed. It must never sweep matching files from the user destination tree. The permanent lock file is not deleted during recovery. This process-termination test does not establish power-loss or parent-directory metadata durability.
- **Exact staging ownership/cleanup probe (2026-12-06, test-only):** added `tools/file_bridge_staging_security_probe.py` and Windows-gated `tests/test_file_bridge_staging_security_probe.py`. `GetSecurityInfo` reads the security descriptor from retained handles, verifies the owner SID equals the current MWS user, requires a protected DACL, and compares the exact allow-ACE set and masks (directory: current user, SYSTEM, Administrators, OWNER RIGHTS; file: current user, SYSTEM, Administrators). It rejects extra trustees, unexpected masks/flags, and wrong ACE counts. Cleanup retains configured-root and staging-directory handles, opens the staging directory and each candidate with `NtCreateFile` relative to those handles and `FILE_OPEN_REPARSE_POINT`, rejects reparse/directory candidates, verifies each candidate's owner and protected DACL, then marks the opened file for deletion using `NtSetInformationFile(FileDispositionInformation)` on that handle. Invalid-DACL and unrelated files are preserved. The probe also verifies the retained staging handle blocks directory rename. Direct probe passed five assertions; combined File Bridge focused pytest passed 11 tests and Ruff passed. **Limit:** this is a primitive prototype, not production ownership proof. Same-user code can create an artifact with the same owner/DACL/name; production must bind staging filenames to an authenticated transfer ledger (e.g. protected manifest/HMAC plus expected metadata), create ACLs atomically at file creation, retain handles for the full recovery operation, and serialize via the per-root OS lock. Same-user malicious code is outside what a same-user DACL can isolate.
- **Remaining Windows proof obligations:** test mount points and non-junction reparse tags; verify Windows versions and supported filesystem matrix; test quota/streaming interruptions and root ACL inheritance; implement atomic protected staging-file creation and authenticated transfer-ledger ownership proof. Same-user code can forge the tested owner/DACL/name combination, so the prototype does not establish MWS provenance. A symlink creation attempt on the current host returned `ERROR_PRIVILEGE_NOT_HELD` (1314), so symbolic-link reparse-tag testing remains unverified. Parent-directory metadata durability and power-loss behavior remain unproven. The v1 support boundary remains local NTFS only, and inability to acquire/pin a required handle must fail closed.
- The exact native API flags passed the basic local NTFS probes. The test volume was confirmed as NTFS. Initial v1 support should be restricted to validated local NTFS volumes; SMB/network shares, ReFS, exFAT, removable media, and other filesystems must fail closed until separately tested. Hostile root/nested component replacement and permission-denial primitives are now covered by the dedicated probe; this does not substitute for the remaining filesystem matrix and durability gates.
- Create staging files with exclusive creation and unpredictable names beneath the verified destination directory (or a protected staging directory on the same volume). Do not follow pre-existing links.
- Revalidate using retained handles immediately before finalization. Fail closed if safe handle-relative traversal cannot be performed.
- Do not allow a transfer to write into MWS configuration, credentials, tunnel state, logs, package installation directories, or other protected MWS metadata roots unless explicitly and separately authorized (default: never).

### Streaming, integrity, and resource exhaustion

- Stream to disk; never buffer a complete large file in memory.
- Define maximum file size, bounded I/O buffer size, concurrent transfers, idle timeout, and absolute session lifetime. Do not define a proprietary multi-request chunk protocol in this phase; resumable/chunked upload is future work in the MCP draft.
- Validate declared and actual byte counts; reject oversized, truncated, content-length-mismatched, and malformed bodies.
- Hash incrementally while writing and verify final SHA-256. A client-supplied checksum is an assertion to verify, not trusted metadata.
- Apply backpressure and bounded request-body reads. Never buffer the entire file in memory.
- Make upload-target retry semantics explicit: a failed/incomplete PUT may be retried only within the target lifetime and bounded retry policy; a completed target must not accept different bytes. Do not automatically retry writes on behalf of the client.
- Clean up partial files and expired metadata after abort, failure, timeout, or restart recovery. A partial file must never appear at the final destination.

### Atomic publication and overwrite semantics

- Default conflict policy: `fail_if_exists`.
- Overwrite must be explicitly requested and authorized; no silent replacement.
- **Windows publication prototype (passed on local NTFS):** `NtSetInformationFile(FileRenameInformation)` with a retained destination-directory handle in `RootDirectory` successfully renamed a staged file using only a basename. With `ReplaceIfExists=FALSE`, an existing destination returned `STATUS_OBJECT_NAME_COLLISION` (`0xC0000035`); the staged source remained and the existing destination bytes were unchanged. `SetFileInformationByHandle` with both `FileRenameInfo` and `FileRenameInfoEx` returned `ERROR_INVALID_PARAMETER` (87) for the same non-null `RootDirectory` setup. The validated route therefore uses the native `NtSetInformationFile` export from `ntdll`, which is a lower-level API dependency and requires an explicit supported-Windows-version matrix and security review before production use.
- Keep source and destination on the same volume. Do not use `MOVEFILE_COPY_ALLOWED` or a copy/delete fallback. The dedicated probe now covers simultaneous no-overwrite collisions and explicit overwrite behavior, but process-crash recovery, parent-directory metadata durability, power-loss behavior, and broader filesystem/version stress remain unverified before claiming the complete production contract.
- Define behavior for destination locked by another process, antivirus/file-indexer interference, and crash recovery.
- **Publication/PUBLISHED crash-recovery probe (2026-12-07, test-only):** added `tools/file_bridge_publication_recovery_probe.py` and Windows-gated `tests/test_file_bridge_publication_recovery_probe.py`. The fixture writes an authenticated `VERIFIED` ledger entry containing the exact stage/destination basenames, NTFS volume serial, file ID, byte count, and SHA-256, with an independent HKCU generation-anchor digest. A child process performs the handle-relative `NtSetInformationFile(FileRenameInformation)` publication and exits immediately after rename. Recovery opens the destination relative to the retained root handle with `FILE_OPEN_REPARSE_POINT`, prevents concurrent write/delete sharing, hashes bytes through that same handle, and advances to `PUBLISHED` only when volume serial, file ID, size, and digest all match the authenticated ledger. A second child exits after the `PUBLISHED` ledger/anchor commit but before cleanup; recovery removes only the exact ledger-bound staging hard-link fixture after its no-follow handle matches the same identity/content tuple. Tests also reject a substituted cleanup artifact, corrupted destination bytes, no-overwrite collisions, stale authenticated ledger replay, and malformed digest metadata. Probe result: thirteen assertions; combined focused File Bridge suite: 16 passed; Ruff and formatting checks passed. The publication ledger journal is now exercised across three additional crash windows: an unbound candidate flushed before the pending anchor is preserved and blocks recovery; a pending-anchor crash rolls forward only the authenticated candidate; and a crash after ledger replacement finalizes the independent generation anchor. **Limitations:** the cleanup hard link is a synthetic artifact used to exercise exact identity-bound deletion, not a production staging layout. This is test-only ledger/anchor reconciliation, not a production key/anti-rollback implementation. It does not prove parent-directory metadata durability or sudden-power-loss behavior. Destination, staging-directory, and cleanup-name junction substitutions are rejected without touching external targets; symbolic-link and non-junction reparse tags and actual volume mount points remain open. This is test-only and does not authorize `transfer_file` implementation.
- A successful receipt is emitted only after the final file is closed and published. Follow the draft retry semantics strictly: after the client echoes `requestState`, an uncertain tool-call response must not trigger an automatic retry or a new logical call. Report an unknown outcome and require a newly approved call unless MWS can prove the original retry was not processed. A second `upload_required` response in the same logical call is a protocol failure; do not transfer again.

## 6. Transfer lifecycle and receipt

Proposed state machine:

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> RECEIVING
    RECEIVING --> VERIFYING
    VERIFYING --> FINALIZING
    FINALIZING --> COMPLETED
    CREATED --> ABORTED
    RECEIVING --> ABORTED
    VERIFYING --> ABORTED
    FINALIZING --> ABORTED
    ABORTED --> [*]
    COMPLETED --> [*]
    RECEIVING --> EXPIRED
    VERIFYING --> EXPIRED
    FINALIZING --> EXPIRED
    CREATED --> FAILED
    RECEIVING --> FAILED
    VERIFYING --> FAILED
    FINALIZING --> FAILED
    EXPIRED --> [*]
    FAILED --> [*]
```

A receipt should include:
- `transfer_id`
- `status`
- `root_id`
- destination-relative path (avoid exposing unnecessary absolute paths)
- final filename
- actual byte count
- SHA-256
- content type only when reliably known; do not infer it from the extension as a verified fact
- creation/completion timestamps
- conflict policy applied

Failure responses should include a stable error code and safe actionable detail, not local secrets or raw internal paths.

## 7. Tunnel integration constraints

The existing tunnel creates `mcp.streamable_http_app()` and installs `TunnelAuthMiddleware`. The data-plane route should be mounted into this same ASGI application (or a deliberately composed sibling ASGI app) so it shares the same listener and network exposure.

Important: `TunnelAuthMiddleware` currently establishes request-scoped ContextVars for the MCP HTTP request and revokes its cloned scope after response completion. The upload HTTP request is a separate request and cannot inherit the MCP call's in-memory ContextVar. The transfer session must therefore persist the authorized principal, permission decision, scope decision, root ID, and constraints in a protected server-side session record; each data-plane request validates its transfer capability against that record.

Do not exempt transfer routes from authentication, CORS/OPTIONS handling, host validation, or audit controls. CORS is not authentication. The transfer capability must not authorize any other MWS endpoint.

## 8. Audit events

Record structured lifecycle events:
- transfer created
- upload body accepted/rejected (aggregate or sampled; never log bytes/capabilities)
- checksum verified/mismatched
- finalization succeeded/failed
- transfer aborted/expired
- policy denial/quota rejection

Include correlation ID, transfer ID, authenticated principal/session reference, root ID, byte counts, and result code. Redact absolute paths where logs may be exposed remotely. Retain enough evidence to investigate abuse without storing file contents.

## 9. Open decisions / required spikes

Do not begin production implementation until these are resolved:

1. **Client conformance:** the official Python MCP SDK 2.3.0 client passes the test-only 2026-07-28 upload flow; exact ChatGPT and Gemini/Antigravity agent-host support remains unverified. Current office Antigravity 2.0 `2.38.0` and Antigravity IDE `1.107.0` scans found no File Uploads symbols; Gemini CLI is not installed; Gemini Desktop `1.21.1` is not a CLI test. Execute live recording tests against exact host builds before enabling the extension.
2. **Local stdio receiver:** prove loopback URL targets with `credentials: "omit"` work under each local client and operator policy; otherwise the standard extension cannot provide large-file transfer over stdio for that client.
3. **Windows path race/reparse prototype:** basic `NtCreateFile` `RootDirectory`-relative traversal passed; final-component reparse attributes are detected. The dedicated NTFS probe blocked 100 concurrent replacement attempts against both the pinned nested directory and configured root, and confirmed DELETE ACL denial fails closed. The publication recovery probe rejects destination, staging-directory, and cleanup-name junction substitutions with exact `IO_REPARSE_TAG_MOUNT_POINT` checks and untouched external sentinels. The office `E:` volume is NTFS. Symbolic-link creation failed with WinError 1314 even using `CreateSymbolicLinkW` flags 2 and 3. The publication probe now attempts a file symlink using the unprivileged flag and reports an explicit SKIP when the token lacks privilege; therefore `IO_REPARSE_TAG_SYMLINK` behavior remains untested on this host. Actual volume mount points, other reparse tags, and the filesystem/version matrix remain open.
4. **Windows publication prototype:** native `NtSetInformationFile(FileRenameInformation)` with directory `RootDirectory` passed a same-volume rename and no-overwrite collision probe; the Win32 `SetFileInformationByHandle` wrapper did not accept the same `RootDirectory` in this probe. The dedicated probe now covers simultaneous no-overwrite collision and explicit overwrite. Review the native API dependency and supported Windows versions; process-termination staging recovery is separately prototyped, but parent-directory metadata durability and power-loss behavior remain unverified.
5. **One-time retry ledger and crash recovery:** bind transfer ID to SDK-sealed `requestState`; atomically consume it before finalization/tool completion. The current tunnel is single-process, but local stdio and multiple MWS instances may still target the same configured root; a per-root OS lock is therefore required for transfer/recovery serialization. The test-only crash prototype confirms process-termination lock release and orphan recovery. The follow-up staging-security probe now verifies owner SID and exact protected DACLs from handles, retains root/staging handles, opens candidates relative to the retained staging handle with no-follow semantics, and deletes only candidates whose regular-file attributes and owner/DACL checks pass. It rejects unexpected trustees and preserves invalid-DACL/unrelated files. This is still not cryptographic proof that MWS created a file: same-user code can create an artifact with the same owner, DACL, and naming pattern. Production must atomically create staging ACLs and bind filenames to a protected transfer ledger/manifest (with authenticated integrity and expected metadata), retain handles throughout recovery, serialize all processes using the root lock, and preserve unknown artifacts. Process restart invalidates ephemeral request-state tokens. Multi-process tunnel deployment additionally requires shared keys and a shared atomic consumption store.
6. **Root configuration:** define the global `file_transfer.allowed_roots` schema, stable root IDs, user-facing configuration workflow, and how configured root IDs are surfaced to agents. Do not read write-authority roots from workspace-local config.
7. **Limits:** select configurable defaults for max file size, concurrent sessions, per-root quota, idle timeout, and state lifetime. The experimental extension does not standardize resumable chunks.
8. **Overwrite:** define exact user authorization and replacement semantics.
9. **Public endpoint shape:** choose versioned route names and method semantics; keep the route separate from `/mcp` while sharing the listener and auth boundary.

## 10. Phase plan

- **A1 — Design and threat model:** this RFC and the product roadmap.
- **A2 — Compatibility/security spikes:** server-side SDK feasibility, NTFS handle-relative traversal/pinning/publication, crash recovery, exact staging owner/DACL verification, and retained-handle cleanup prototypes passed locally. Exact ChatGPT/Gemini client conformance, authenticated proof of MWS staging provenance, other reparse tags, filesystem matrix, and power-loss/directory-metadata durability remain open. See docs/roadmap/file-bridge-staging-ownership-design.md for the key/ledger model and explicit same-user threat boundary.
- **B — Local receiver:** implement the local transfer path, policy enforcement, bounded streamed request-body ingestion, digest verification, safe staging, receipts, and focused security tests.
- **C — Tunnel relay:** mount the authenticated cloud data plane and bind transfer capabilities to the existing tunnel principal/scope.
- **D — Agent-facing contract and docs:** expose the stable `transfer_file` tool and document exact client workflows.
- **E — Hardening:** quotas, crash recovery, audit coverage, adversarial path tests, performance and large-file validation.

Each phase requires review before moving to the next. No silent fallbacks.

## 11. Non-goals

- URL-only downloads or asking the local MWS process to fetch an arbitrary remote URL.
- General-purpose remote filesystem access, directory browsing, or arbitrary shell execution.
- Treating an uploaded file as trusted based on its extension or MIME type.
- Reusing gateway artifact storage as the final workspace destination.
- Creating a separate MCP server solely for file transfer.

## 12. References

- MCP File Uploads and Downloads extension draft: https://github.com/modelcontextprotocol/experimental-ext-file-uploads/blob/main/specification/draft/file-uploads.md
- MCP working-group overview: https://blog.modelcontextprotocol.io/posts/exploring-file-uploads-and-downloads-in-mcp/
- MWS installed Python SDK server extension API: `mcp.server.extension` and `mcp.server.mcpserver` (verified in the connected Windows environment at `mcp 2.3.0`).
- Microsoft `CreateFileW` and `FILE_FLAG_OPEN_REPARSE_POINT`: https://learn.microsoft.com/en-us/windows/desktop/api/fileapi/nf-fileapi-createfilew
- Microsoft `NtCreateFile` directory-relative opens: https://learn.microsoft.com/en-us/windows/win32/api/winternl/nf-winternl-ntcreatefile
- Microsoft `FILE_RENAME_INFO` and directory-relative rename: https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_rename_info
- Microsoft `SetFileInformationByHandle`: https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-setfileinformationbyhandle
- `NtSetInformationFile` is used through the `ntdll` native API export in the local prototype; the supported Windows-version matrix and security review remain mandatory before production use.
- OpenAI custom MCP connection documentation: https://developers.openai.com/api/docs/guides/custom-mcp-server
- Gemini CLI MCP client source: https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/tools/mcp-client.ts


- **Authenticated staging-ledger protocol probe (2026-12-06, test-only):** added `tools/file_bridge_authenticated_ledger_probe.py` and `tests/test_file_bridge_authenticated_ledger_probe.py`. The prototype defines a canonical JSON envelope authenticated with HMAC-SHA256 and validates the exact entry schema, transfer ID, deterministic stage filename, nonnegative byte count, SHA-256 shape, and lifecycle state. Six checks passed: valid metadata round-trip; metadata tampering rejection; unrelated-key rejection; traversal/malformed filename rejection; atomic replacement behavior under a simulated pre-replace crash; and rejection of an older correctly authenticated ledger when the caller supplies a trusted expected generation. **Critical boundary:** HMAC does not protect against a malicious process running as the same Windows user if that process can access the key, and a valid old ledger is indistinguishable from current state without an independently trusted monotonic generation/anchor. The probe's ephemeral key and caller-supplied generation are test fixtures, not a production key-management or anti-rollback design. Production must specify key protection, atomic key/ledger creation, authenticated principal binding, trusted generation storage, transfer-to-file-handle identity binding, and crash consistency. The prototype's `os.replace` test does not prove parent-directory metadata durability or power-loss recovery; no production receiver is authorized by this result.


- **Persistent DPAPI key-store probe (2026-12-06, test-only):** added `tools/file_bridge_key_store_probe.py` and `tests/test_file_bridge_key_store_probe.py`. On the current Windows host it passed six checks: create-new persistent record and CurrentUser DPAPI round-trip; existing-file collision without overwrite; missing-key fail-closed behavior; corrupt-record rejection; explicit same-directory atomic key-file replacement; and no plaintext key bytes in the stored record. The exact key-file DACL verifier accepts the observed protected ACE set (current user, SYSTEM, Administrators, OWNER RIGHTS); the earlier staging-candidate verifier retains its narrower three-trustee contract unless explicitly asked to allow OWNER RIGHTS. Combined focused File Bridge validation: 14 passed; Ruff and `git diff --check` passed. **Follow-up hardening within the probe:** key files are now created with a protected SDDL DACL passed in `SECURITY_ATTRIBUTES` to `CreateFileW(CREATE_NEW)`, and the exact owner/ACE set is verified from the newly created handle before any record bytes are written. Reads verify attributes and ACL and consume bytes from the same retained no-follow handle, with a 64 KiB record bound. The six checks pass with this stricter path. **Still not production-ready:** this does not validate another-account isolation, DPAPI profile migration/backup, key-ID/version migration, ledger resealing, or the full crash matrix. Atomic file replacement remains only a filesystem primitive test, not the complete key-rotation protocol. Same-user hostile code remains outside the user-mode security boundary.

- **Independent generation-anchor crash probe (2026-12-06, test-only):** added `tools/file_bridge_generation_anchor_probe.py` and `tests/test_file_bridge_generation_anchor_probe.py`. A candidate HKCU anchor stores committed generation + ledger digest and an exact pending transition journal; the probe uses `RegFlushKey` and child-process hard exits to exercise crashes after candidate flush, after pending-anchor write, and after ledger replacement. Recovery passes five contracts: pre-journal state remains consistent and preserves its unbound candidate; a valid pending transition rolls forward; a replaced ledger finalizes the anchor; a stale ledger is rejected against the newer committed anchor; and a damaged pending candidate fails closed while preserving evidence. Windows-only test passes; Ruff passes. **Limitations:** this is ordering/reconciliation validation, not a production anchor. It does not verify registry ACLs, power-loss durability, backup/restore rollback, or multi-process compare-and-swap. HKCU remains mutable by the same user and is not a same-user or full-profile anti-rollback boundary. Production still needs restrictive anchor ACLs, per-root lock integration, and the broader crash matrix including publication rename/PUBLISHED reconciliation.
