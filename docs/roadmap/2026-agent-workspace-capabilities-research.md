# MWS Agent and Workspace Capabilities — Research Notes

**Research date:** 2026-12-06
**Branch:** `feature/agent-intelligence`  
**Roadmap:** [2026-agent-workspace-capabilities.md](2026-agent-workspace-capabilities.md)  
**Status:** Phase A scheduler and transport baseline verified; implementation design still requires per-tool concurrency policy.

## Executive findings

1. MWS already has a dependency-aware DAG workflow engine with a four-worker pool, deterministic declaration-order traces, and partial failure tracking. It deliberately serializes calls to the same child server. Cross-server parallelism is therefore already possible in the DAG path; same-server parallelism is not.
2. There are two distinct transports. The default gateway in `server/server.py` dispatches through `GLOBAL_POOL` to `MCPProcess.send_request()`, which holds a process-wide lock across request write and response read; same-server requests are serialized at both workflow and transport layers. Separately, the Hub `ProcessSupervisor` path already has a persistent stdout reader and pending response queues keyed by JSON-RPC ID. Its server lock is released before waiting, so it supports overlapping requests, but it is not the default gateway transport. Do not conflate these implementations.
3. MWS's child process transport currently sends an `initialize` request pinned to protocol version `2024-11-05`. The repository depends on `mcp>=2.0.0`, while current MCP Python SDK v2 documentation describes the `2026-07-28` protocol revision. Protocol compatibility and capability negotiation must be audited before depending on newer MCP Tasks behavior.
4. The File Bridge does not appear to exist in the current `src/mcp_win_stdio/core` implementation. The current tunnel/auth system is a useful foundation, but file bytes should travel through a bounded streaming transfer endpoint, not be embedded as large base64 strings in MCP tool arguments.
5. Explorer is currently a text/code workspace inspector. Its `read_file` detects binary content and returns metadata instead of reading bytes. Its current package dependencies are `mcp`, `pathspec`, and `rapidfuzz`; there are no declared PDF/image/video/audio parsing dependencies. Universal Explorer therefore needs explicit format capabilities and bounded inspectors.

## Track 1 — Parallel execution research

### Current MWS implementation

- `src/mcp_win_stdio/core/workflows.py`, `_run_dag_workflow()`:
  - Uses `ThreadPoolExecutor(max_workers=4)`.
  - Schedules steps whose dependencies have completed.
  - Tracks completed, failed, skipped, and running steps.
  - Produces a declaration-order trace even when execution completes out of order.
  - Creates a per-server `RLock` and holds it around every child tool invocation, intentionally serializing same-server calls.
- `src/mcp_win_stdio/server/process_pool.py`, `MCPProcess.send_request()` (default gateway transport):
  - Holds `self._lock` across stdin write, stdout response read, and matching-ID wait. It serializes requests to one child process.
  - The workflow executor's per-server lock is an additional serialization layer.
- `src/mcp_win_stdio/core/hub/supervisor.py`, `ProcessSupervisor.call_tool()` (separate Hub transport):
  - Uses a persistent stdout reader and `ProcessInstance` pending-response queues keyed by JSON-RPC ID.
  - The server lock protects process lookup and request write; it is released before waiting on the response queue, permitting overlapping requests.
  - This is a useful in-repository design reference, but the default gateway currently uses `GLOBAL_POOL`, not this supervisor path.
- `src/mcp_win_stdio/server/server.py`:
  - `call_server()` and `call_tool()` perform server discovery, scope checks, permission checks, argument/context resolution, and child invocation.
  - A future parallel dispatcher must preserve these checks for every individual call; it must not authorize a batch as one broad operation.

### Recommended design direction

- Reuse the existing DAG scheduling concepts rather than create a second unrelated scheduler. Expose a concise parallel/batch interface for independent calls, and allow dependency edges for dependent calls.
- Keep the existing global cap as a starting point, but make global and per-server limits explicit configuration/policy values.
- For default-gateway same-process multiplexing, adapt the existing Hub pattern rather than inventing a second design:
  1. one dedicated stdout reader per child process;
  2. pending response queues keyed by JSON-RPC ID;
  3. a narrow stdin write lock, separate from response waiting;
  4. per-request timeout, error, and late-response handling;
  5. process termination that fails all pending requests deterministically.
- Keep the Hub implementation as a reference, but compare lifecycle, restart, output formatting, secret redaction, and shutdown semantics before sharing or porting code.
- Add explicit per-tool/per-server concurrency declarations. Unknown child servers and tools should remain serialized until their concurrency behavior is established. Do not infer safety solely from transport support.

### Preliminary first-party concurrency risk scan

This is a source-level risk scan, not an approval to enable parallel calls. All tools remain serialized by default until tool-specific tests and ownership contracts are complete.

| Child server | Shared state or resource observed | Initial concurrency concern |
|---|---|---|
| DB | Process-global connection/config registries and _ACTIVE_CONNECTION | Connection selection and registry mutation may race; audit connection ownership and transaction isolation |
| Git | Process-global _ACTIVE_REPO | Concurrent calls can observe a changing active repository; explicit repo arguments/session isolation need review |
| SSH | Shared Paramiko client pool plus PTY, SFTP, and tunnel registries with locks | Registry locks do not establish thread safety of shared SSH clients/channels |
| Excel | Per-workbook process-local RLock registry | Same-workbook operations are intentionally serialized; different-workbook operations need file/COM boundary review |
| Excel-DB | Per-call SQLAlchemy engines and in-memory SQLite workspaces observed | Likely less shared state, but concurrent DB writes and file outputs still need operation-specific review |
| Arch | Process-global architecture graph and scan cache | Concurrent scans or refreshes can mutate shared graph state |
| TSC | Background watcher registry and diagnostic cache protected by CACHE_LOCK | Watcher lifecycle and concurrent reads/updates need explicit contract |
| RAG | Persistent SQLite/vector-store and content-addressed cache | Store transaction, collection mutation, and indexing concurrency need audit |
| Word | Windows COM automation with per-call COM initialization | COM apartment/thread affinity and concurrent Word application instances need Windows-specific tests |
| Terminal | Session context is injected per call; server module documents no process-global terminal config | Shell/process and filesystem side effects remain tool-specific |
| Explorer | Filesystem inspection and mutation tools | Concurrent writes to the same path and read/write races need path-level policy |

The scan shows that a single server-level parallel_safe flag would be too coarse. Policy should be per tool or operation class, with resource keys where operations contend on a workbook, repository, database connection, file path, SSH session, or RAG collection.
- Preserve output order by input/declaration order, while reporting actual duration and status per call. Keep partial successes when other calls fail.
- Add trace IDs and structured result references; avoid repeating large payloads in the aggregate response.

### MCP protocol research

- The MCP Python SDK v2 migration notes state that synchronous server handlers execute in worker threads and may run concurrently up to the AnyIO worker-thread limit. This supports concurrency inside SDK-based child servers, but does not prove that every third-party server's tools or shared resources are thread-safe.
- MCP Tasks are an optional extension for long-running work. The extension defines task retrieval/update/cancellation and requires capability support. It is useful for future asynchronous batches, but should not be a prerequisite for the first synchronous parallel tool API.
- MCP progress notifications can provide per-request progress when supported by the client/server transport.
- MWS's current protocol-version pin must be reconciled with the SDK/protocol version before using newer extension features.

## Track 2 — File Bridge research

### Current MWS state

- No dedicated file-transfer implementation was found in `src/mcp_win_stdio/core` during the initial search.
- MWS already has tunnel authentication and remote MCP transport work. This can provide a starting point for authenticated cloud-to-local access, but the current MCP JSON-RPC request path is not a substitute for a file streaming protocol.

### Recommended design direction

- Use a dedicated authenticated HTTP transfer API routed through the MWS tunnel to the local receiver. Keep the public interface agent-agnostic.
- Local agents should use the local receiver directly; remote agents should use the authenticated tunnel route.
- Use streaming/chunked byte transfer with a transfer ID, explicit destination workspace ID, size quota, chunk sequencing, and final SHA-256 verification.
- Write to a temporary staging file under an allowed root and atomically finalize only after validation and checksum verification. A partial transfer must never look complete.
- Require explicit destination roots and reject traversal, Windows drive/UNC escapes, reparse-point/symlink escapes, alternate data stream syntax, and unauthorized overwrite attempts.
- Treat the supplied filename and Content-Type as untrusted. Validate file signatures where practical, cap sizes and decompressed sizes, and define a scanning policy for risky document/archive formats.
- Return a small transfer receipt with transfer ID, workspace-relative destination, byte count, detected media type, checksum, and final status. The receipt should be usable as Explorer input.

### Security baseline from OWASP

OWASP's File Upload Cheat Sheet recommends authorization, file-size limits, server-generated or carefully validated filenames, content-type/signature validation, storage outside web roots, malware scanning where available, and defenses against archive/decompression abuse. For MWS, workspace allowlisting and Windows path/reparse-point protections are especially important because the receiver writes directly into a user's local project tree.

## Track 3 — Universal Explorer research

### Current Explorer state

- Package: `packages/mcp-win-stdio-explorer`.
- Current server exposes 16 tools for directory navigation, search, text reading, code outlines, file metadata, workspace summaries, duplicate detection, and guarded text authoring.
- `read_file()` calls `_is_binary_file()` and, for binary files, returns path, byte size, guessed MIME type, and a message that content reading was skipped.
- Current package dependencies are `mcp-win-stdio`, `mcp`, `pathspec`, and `rapidfuzz`; no dedicated PDF/image/video/audio libraries are declared.

### Recommended design direction

- Introduce a file capability registry with explicit operations such as `identify`, `metadata`, `extract_text`, `preview`, `sample_frames`, `transcribe`, and `inspect_structure`.
- Keep file identification separate from content extraction. File extension and MIME guesses are hints, not proof of content.
- Start with high-value, deterministic local formats: PDF text/metadata, DOCX structure, XLSX/CSV structure, and image metadata/preview. Add media frame sampling and audio transcription as separate capabilities with explicit runtime dependencies and resource limits.
- For video, use FFmpeg/ffprobe for common metadata/frame extraction; consider PyAV only when direct packet/frame access is needed. PyAV documentation itself recommends FFmpeg CLI when it solves the task more simply.
- Keep expensive OCR, transcription, and visual reasoning as explicit capabilities. Do not silently upload private project assets to external services.
- Return bounded structured output with source locations (page, sheet/cell, line, frame/time) and raw artifact handles for large content.
- Add project relationship analysis as a separate layer: correlate asset paths with source-code references and configuration, but label inferred relationships and include evidence.

## Research sources

1. MCP Python SDK — Running a server and transport choices: https://py.sdk.modelcontextprotocol.io/run/
2. MCP Python SDK — Middleware and concurrency caps: https://py.sdk.modelcontextprotocol.io/advanced/middleware/
3. MCP Python SDK — v1 to v2 migration, synchronous handler threading/concurrency: https://py.sdk.modelcontextprotocol.io/migration/
4. MCP Python SDK — What's new in v2 and protocol changes: https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/whats-new.md
5. MCP specification — 2026-07-28 overview and extensions: https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2026-07-28/index.mdx
6. MCP Tasks extension — task lifecycle, polling, progress, and cancellation: https://github.com/modelcontextprotocol/ext-tasks/blob/main/specification/2026-07-28/tasks.md
7. MCP progress utilities: https://github.com/modelcontextprotocol/modelcontextprotocol/blob/main/docs/specification/2025-11-25/basic/utilities/progress.mdx
8. Python `concurrent.futures` — executor behavior and cancellation limits: https://docs.python.org/3/library/concurrent.futures.html
9. OWASP File Upload Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html
10. PyAV documentation: https://pyav.org/docs/stable/
11. pypdf project documentation: https://pypi.org/project/pypdf/

## Immediate next engineering tasks

1. Write a parallel-execution RFC after confirming JSON-RPC reader/writer lifecycle, server lock ownership, permissions ContextVar propagation, and child-server concurrency contracts.
2. Write a File Bridge threat model and protocol RFC covering local vs tunnel transfer, authentication binding, chunk state, quotas, path policy, integrity, and atomic completion.
3. Write an Explorer capability matrix with format coverage, dependencies, operations, output limits, and test fixtures.
4. Reconcile MWS's `2024-11-05` child initialization version with the installed MCP SDK v2 protocol before adopting Tasks or other newer protocol extensions.
5. Run CI on the feature branch; the current CI workflow only triggers automatically on pushes/PRs targeting `main`, so a manual `workflow_dispatch` was requested for this branch.

## Non-goals for this research phase

- Do not remove per-server locks globally.
- Do not expose arbitrary filesystem paths to cloud agents.
- Do not treat URL-only delivery as a successful file transfer.
- Do not add all media-processing dependencies to the base Explorer install.
- Do not claim semantic understanding for formats that have not been explicitly inspected.
