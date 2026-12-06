# MWS Agent and Workspace Capabilities Roadmap

**Status:** Parallel Execution Phases A-C implemented and CI-validated; File Bridge A1 design and A2 SDK/NTFS/crash-recovery prototypes progressed; client and production hardening gates remain open
**Scope:** MWS gateway, child-server orchestration, workspace transfer, and Explorer  
**Decision:** Treat these as three coordinated product capabilities, not isolated tools.

## Product objective

Reduce the time and manual work between an AI agent, MWS tools, and the user's actual project workspace. MWS should coordinate tool execution, move files safely into the workspace, and help agents understand project assets in their native formats.

## Goal 1 — Parallel and coordinated tool execution

### Status

**Complete:** Phases A-C implemented and CI-validated on `feature/agent-intelligence` (commit `f2f118b`).

### Required execution modes

1. **Multi-server / multi-tool:** execute independent tools across different child MCP servers concurrently.
2. **Single-server / multi-tool:** execute multiple independent tools on the same child server concurrently when that server explicitly supports safe concurrency.
3. **Dependent execution:** support ordered steps and data dependencies, where a later tool receives validated output from an earlier step. Independent branches should still execute concurrently.

### Expected behavior

- Accept a declarative set of calls or a dependency graph, with stable call IDs.
- Validate server/tool existence, schemas, permissions, and execution limits before dispatch.
- Enforce global and per-server concurrency limits; do not assume every child server is concurrency-safe.
- Preserve input ordering in the aggregate response while reporting actual execution status and duration per call.
- Return structured successes, partial results, errors, timeouts, and cancellation states without hiding failures.
- Produce a concise context-aware summary grounded only in returned tool results; retain raw result references for follow-up inspection.
- Support trace/correlation IDs and clear cancellation semantics.

### Acceptance criteria

- Independent calls across multiple servers overlap in execution.
- Same-server parallelism is configurable/declared safe rather than enabled by removing existing serialization globally.
- Dependency edges are honored; downstream calls do not start before required inputs exist.
- Partial failure does not discard successful results.
- Results are attributable to the originating call and are deterministic in presentation.
- Permission checks apply to every call, including nested/dependent calls.

## Goal 2 — Agent-to-workspace File Bridge

### Status

**Phase A / A2:** Architecture, threat model, SDK feasibility, and the test-only MCP Files conformance fixture are documented in `docs/roadmap/file-bridge-architecture-rfc.md`. The fixture implements loopback Streamable HTTP JSON-RPC discovery/list/call, `upload_required`, PUT, retry, expiry/replay, digest, capability and trace-redaction checks; 8 focused pytest cases pass. It is unauthenticated and does not establish real-client support. Antigravity remote Streamable HTTP configuration is documented via `serverUrl` and workspace `.agents/mcp_config.json`. The active 44.9.1 installation's embedded 2.38.0 language-server binary contains generic capability/discovery strings but no `io.modelcontextprotocol/files` or `upload_required`; an isolated workspace launch produced no protocol trace, so live negotiation remains unverified. Gemini CLI is not installed, and ChatGPT public custom-MCP docs do not document this extension. No real client is yet conformant. The global-only `file_transfer.allowed_roots` schema and conservative limits are specified. Test-only Windows NTFS probes validate handle-relative traversal, junction rejection, 100 hostile replacement attempts against each pinned root/nested component, DELETE ACL fail-closed behavior, flushed staging data, atomic publication, no-overwrite collision, simultaneous finalization, and explicit replace. The child-process recovery probe validates crash-released per-root locking, orphan identification, protected staging DACL inheritance control (`SE_DACL_PROTECTED`), exact `IO_REPARSE_TAG_MOUNT_POINT` detection/rejection, and conservative cleanup of exact direct-child regular files while preserving unrelated entries; combined focused validation is 10 passed with Ruff and `git diff --check`. This does not prove ownership: exact ACE/owner-SID verification and retained-handle cleanup remain mandatory before production deletion. Symlink creation remains unavailable on this host (WinError 1314); other reparse tags, actual volume mount points, power-loss/directory-metadata durability, filesystem matrix, and real-client recording remain open. The primary agent-facing tool is `transfer_file`; the feature belongs to the existing MWS gateway and Tunnel, not a separate MCP server.

### Problem

Cloud agents and browser-based generation tools may create images, videos, documents, and other assets outside the local project. Agents currently need to download files manually and copy them into the intended project directory.

### Required behavior

- Transfer actual file bytes into a designated local workspace; a URL alone is not a completed transfer.
- Support arbitrary file types, including generated images/videos, PDFs, DOCX, spreadsheets, source files, archives, and other assets.
- Local stdio agents need a loopback-only upload URL with `credentials: omit` (the MCP Files draft requires absolute URL targets for stdio); client/operator allowlist compatibility remains to be proven.
- Cloud Streamable HTTP agents can use a same-origin path target through the authenticated MWS Tunnel with `credentials: include`, subject to client capability verification.
- Require a configured global `root_id` plus a relative destination path; agent-settable workspace context is a convenience hint, never authorization. Reject path traversal and reparse-point escapes.
- Apply file-size limits, bounded streaming, integrity checks (e.g. SHA-256), safe temporary writes, and atomic finalization. Do not imply resumable multi-request chunks until the MCP extension standardizes them.
- Return a structured receipt: transfer ID, destination, filename, byte count, content type when known, checksum, and final status.
- Define overwrite/conflict behavior explicitly; never silently replace existing files.
- Avoid exposing local secrets or unrestricted filesystem access to remote agents.

### Acceptance criteria

- A generated file can be transferred byte-for-byte into a permitted project directory without a manual download/copy step.
- Local and cloud-agent paths have explicit authentication and authorization boundaries.
- Interrupted or invalid transfers do not leave a misleading completed file.
- Destination traversal, unauthorized roots, oversized payloads, and checksum mismatches are rejected.
- The transfer receipt can be passed to Explorer for subsequent inspection.

## Goal 3 — Universal, context-aware Explorer

### Required format coverage

- Text and source code: content, encoding, structure, symbols, and references.
- Images: preview, dimensions, format, metadata, and visual description/inspection where supported.
- PDFs: page count, extracted text, headings, tables, and page-aware references.
- Office documents: DOCX paragraphs/headings/tables; XLSX/CSV sheets, ranges, headers, and data structure.
- Video: container/codec metadata, duration, frame sampling, and visual inspection where supported.
- Audio: metadata, duration, transcription, and audio-content inspection where supported.
- Other files: reliable type detection, metadata, and an explicit list of available inspection capabilities.

### Context-aware behavior

- Discover files within an explicitly scoped workspace.
- Identify format and choose supported inspection capabilities.
- Relate assets to source-code references, imports, configuration, and other project files where evidence supports the relationship.
- Return structured summaries with exact paths, page/line/frame/time references where available.
- Distinguish observed facts from inferred relationships and unsupported/uninspected content.
- Avoid loading large binary files wholesale into the agent context; use bounded extraction, previews, metadata, and artifact references.

### Acceptance criteria

- One consistent discovery/inspection interface covers the supported formats.
- Unsupported formats are identified honestly; no fabricated content understanding.
- Large files are handled with bounded resource use.
- Cross-file relationships include traceable evidence and confidence/qualification.
- Explorer can inspect a file immediately after the File Bridge reports successful transfer.

## Shared architecture principles

- Workspace identity and allowed-root policy must be consistent across gateway, transfer, and Explorer operations.
- Preserve least privilege: each operation is authorized independently and scoped to the intended project.
- Use structured results with stable IDs, provenance, and explicit partial/error states.
- Keep raw evidence retrievable without flooding the model context.
- Avoid global concurrency assumptions; capabilities and limits must be explicit per child server/tool.
- Do not introduce silent fallbacks. Unsupported behavior should return a clear, actionable status.
- Keep transport-specific details behind MWS interfaces so local and cloud agents can use the same conceptual workflow.

## Recommended implementation sequence

1. **Parallel execution:** establish concurrency contracts, per-server safety declarations, structured aggregation, cancellation, and dependency support. **Complete; CI passed.**
2. **File Bridge:** secure local transfer first, then authenticated cloud-to-local relay; add integrity and workspace-boundary enforcement. **A1 design and A2 SDK/NTFS/crash-recovery, protected-DACL inheritance, and mount-point-tag rejection prototypes progressed; exact client conformance, owner-SID/ACE verification, retained-handle cleanup, and durability gates remain.**
3. **Universal Explorer:** introduce a format-capability registry and progressively add bounded inspectors; integrate transfer receipts and project relationship analysis.

## Research and design work required before implementation

- Inspect the existing workflow DAG engine, process-pool locks, child-server lifecycle, session context, and permission model before designing parallel dispatch. **Completed for Parallel Execution.**
- Compare MCP task/progress/cancellation semantics and safe concurrency patterns with the current MWS transport implementation. **Completed for Parallel Execution.**
- Review secure upload/streaming designs for cloud-to-local transfer, including authentication, replay protection, quotas, integrity, and network exposure. **File Bridge RFC drafted; SDK, NTFS adversarial primitives, and test-only process-termination staging recovery prototypes passed; real-client compatibility, protected staging DACL/ownership enforcement, reparse coverage, and power-loss durability remain.**
- Inventory existing Explorer tools and available parsing/media dependencies before defining the capability registry. **Pending Explorer phase.**
- Benchmark context size, latency, memory, and concurrency behavior; establish measurable acceptance tests. **Per-phase validation pending.**

## Explicitly unresolved decisions

- Actual ChatGPT/Gemini client conformance for `io.modelcontextprotocol/files`; server-side SDK primitives are available in MWS's installed `mcp 2.3.0`, but the file extension itself is not implemented by that SDK.
- Local stdio loopback receiver compatibility and whether it shares the same HTTP data-plane implementation as the tunnel receiver.
- Global `file_transfer.allowed_roots` schema, stable root IDs, configuration workflow, and agent-facing discovery of configured roots.
- Maximum file size, I/O buffer size, concurrency, quota, retention, and overwrite policy.
- Review native `NtSetInformationFile` API dependency and supported Windows versions; add adversarial Windows handle-relative path-race, root-movement, overwrite, crash-consistency, and durability tests. Initial filesystem support target is local NTFS only.
- Transfer-session persistence and restart recovery.
- Which media inspection/transcription operations are local dependencies versus optional external services.
- How much semantic/cross-file analysis belongs in Explorer versus the agent's reasoning layer.

## Scope boundary

This roadmap records product goals and architecture direction. It does not authorize implementation choices that weaken existing security controls, change global concurrency behavior, expose arbitrary local filesystem access, or add silent fallbacks. Research and design must precede code changes for each track.
