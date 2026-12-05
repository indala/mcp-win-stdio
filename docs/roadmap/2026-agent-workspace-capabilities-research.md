# MWS Agent and Workspace Capabilities — Research Notes

**Research date:** 2026-12-05  
**Branch:** `feature/agent-intelligence`  
**Roadmap:** [2026-agent-workspace-capabilities.md](2026-agent-workspace-capabilities.md)  
**Status:** Initial repository and protocol research; implementation design still requires validation.

## Executive findings

1. MWS already has a dependency-aware DAG workflow engine with a four-worker pool, deterministic declaration-order traces, and partial failure tracking. It deliberately serializes calls to the same child server. Cross-server parallelism is therefore already possible in the DAG path; same-server parallelism is not.
2. The same-server serialization is enforced twice: `MCPProcess.send_request()` holds one process-wide lock across writing a JSON-RPC request and waiting for its matching response; `_run_dag_workflow()` also holds a per-server lock. Safe same-process concurrency requires a deliberate transport redesign, not simply removing the workflow lock.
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
- `src/mcp_win_stdio/server/process_pool.py`, `MCPProcess.send_request()`:
  - Holds `self._lock` while writing to child stdin and reading stdout until the matching JSON-RPC response ID arrives.
  - This makes request/response handling safe with the current single-reader design, but prevents multiple outstanding calls to one child process.
- `src/mcp_win_stdio/server/server.py`:
  - `call_server()` and `call_tool()` perform server discovery, scope checks, permission checks, argument/context resolution, and child invocation.
  - A future parallel dispatcher must preserve these checks for every individual call; it must not authorize a batch as one broad operation.

### Recommended design direction

- Reuse the existing DAG scheduling concepts rather than create a second unrelated scheduler. Expose a concise parallel/batch interface for independent calls, and allow dependency edges for dependent calls.
- Keep the existing global cap as a starting point, but make global and per-server limits explicit configuration/policy values.
- For same-process multiplexing, redesign `MCPProcess` around:
  1. a dedicated stdout reader that continuously parses JSON-RPC messages;
  2. a pending-request map keyed by JSON-RPC ID;
  3. a narrow write lock around stdin writes only;
  4. per-request completion/error/timeout handling;
  5. process termination that fails all pending requests deterministically.
- Add explicit per-tool/per-server concurrency declarations. Unknown child servers and tools should remain serialized until their concurrency behavior is established. Do not infer safety solely from transport support.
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
