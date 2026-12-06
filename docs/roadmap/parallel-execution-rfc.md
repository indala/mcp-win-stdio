# RFC: MWS Parallel Tool Execution

**Status:** Phases A-B complete; Phase C transport multiplexing implementation underway
**Date:** 2026-12-06
**Parent goal:** [Agent and Workspace Capabilities Roadmap](2026-agent-workspace-capabilities.md)  
**Research:** [Research Notes](2026-agent-workspace-capabilities-research.md)

## 1. Problem

Agents often need several independent pieces of evidence from different MWS child servers, or several independent operations from one server. Calling tools one at a time adds round trips and makes the agent manually coordinate results. MWS already has a DAG workflow engine, but it is a saved-workflow interface and deliberately serializes calls to the same child server.

The target is one gateway invocation that executes a declared set of calls concurrently where safe and returns one structured, context-aware result.

## 2. Current behavior and constraints

- `core/workflows.py::_run_dag_workflow` uses `ThreadPoolExecutor(max_workers=4)` and dependency-aware scheduling.
- It holds a per-server `RLock` around each child call, so two calls to the same server are serialized.
- `server/process_pool.py::MCPProcess.send_request` holds one process lock across stdin write and stdout response reading. It is a single outstanding-request design.
- Removing only the workflow lock would not enable same-server concurrency; the process lock would still serialize calls.
- Removing both locks without replacing response correlation would risk concurrent stdout reads and mismatched JSON-RPC responses.
- A separate Hub ProcessSupervisor transport already has a persistent stdout reader and request-ID response queues, but the default gateway dispatches through GLOBAL_POOL/MCPProcess. Treat the Hub code as an implementation reference, not as proof that the default gateway is multiplexed.
- Gateway call paths enforce server/tool scope and permission checks, argument normalization, and session-context injection. A batch must preserve these per call.

## 3. Proposed interface

Introduce the ephemeral gateway operation `parallel_execute`, accepting a bounded list of calls (v1 maximum: 32). Each call has:

- `id`: unique stable ID within the batch.
- `server`: explicit child server name.
- `tool`: explicit child tool name.
- `arguments`: JSON object.
- `depends_on`: optional list of call IDs that must succeed first.

The v1 API does not depend on a saved workflow file. It reuses the existing DAG scheduler and dependency resolution rather than creating a second scheduler. An explicit `execution_mode: "dag"` switch allows independent calls with no dependency edges to run concurrently.

Before dispatch, validate the entire batch: maximum call count, unique IDs, server/tool existence, argument shape, dependency references, and dependency ordering. Each call must then pass the normal gateway permission, scope, argument-normalization, and session-context path immediately before execution.

## 4. Scheduling and concurrency policy

Phase B v1 currently enforces a 32-call batch limit, a global four-worker scheduler limit, and one in-flight call per child server. Per-tool concurrency declarations and resource-key locks are deferred until the first-party tool audit is complete. Calls on different servers are treated as independent unless the caller declares a dependency; callers must declare ordering for operations that share a resource.


Same-server calls remain serialized regardless of tool. Cross-server calls can overlap under the caller-declared independence model. This is a bounded first step, not proof that arbitrary tools are globally race-free; per-tool safety declarations and resource keys remain required before relaxing same-server serialization.

Independent calls across different servers should run concurrently immediately, subject to the global limit. Same-server parallelism is enabled only after the transport and tool concurrency contracts are implemented and tested.

The first-party MCP Python SDK v2 can run synchronous handlers in worker threads, but third-party tools may share mutable state, files, database sessions, or other non-thread-safe resources. Audit each first-party child server before marking its tools parallel-safe.

## 5. Child-process transport redesign

`MCPProcess` needs request multiplexing before same-server concurrency can be enabled:

- One dedicated stdout reader thread owns reads from the child stdout pipe.
- Each outgoing JSON-RPC request receives a unique request ID and a pending-request entry.
- A narrow stdin write lock protects line writes; it must not be held while waiting for responses.
- The reader parses each response and resolves the matching pending request by ID.
- Notifications and unexpected messages are handled explicitly; malformed protocol output is a transport-level failure.
- Each pending request has its own timeout/error state.
- Process termination atomically marks the process unavailable and completes every pending request with a deterministic transport error.
- Late responses for timed-out/cancelled requests are safely recognized and discarded or recorded, never delivered to another call.

Do not kill the entire child process merely because one request timed out if other calls are active. Distinguish an individual tool timeout from a broken/unresponsive child transport. A hard process kill remains a process-level recovery action, not a per-request cancellation mechanism.

## 6. Dependency and context semantics

- A call with no dependencies can launch as soon as preflight completes.
- A dependent call launches only after all declared dependencies succeed.
- Dependency references must be validated before any call begins.
- Reuse existing workflow output-reference semantics where practical; document exactly which result paths can be referenced.
- Each call receives an isolated copy of the relevant `contextvars` context so permission scope and trace context propagate without sharing one mutable `Context` concurrently.
- Resolve workspace/database/SSH/workbook context per call through the existing `SessionContext` path; avoid a shared mutable argument object.
- If a dependency fails, dependent calls are marked `skipped_dependency_failed`; independent branches should retain their ability to complete unless an explicit fail-fast policy is selected.

## 7. Aggregate response contract

Return one structured response containing:

- `execution_id` and trace/correlation metadata.
- `status`: `success`, `partial`, `failed`, or `cancelled`.
- Summary counts: total, succeeded, failed, skipped, timed out, cancelled.
- `results`: one record per input call in declaration order, regardless of completion order.
- Per-call identity, server/tool, status, start/end/duration, dependency IDs, compact result, and error details.
- Artifact handles or bounded references for large outputs rather than duplicating large payloads.
- Explicit indication that execution was partial and why.

MWS should provide deterministic aggregation and context/provenance. It should not claim to perform an LLM-level semantic synthesis unless a separately configured summarization capability is explicitly invoked. The agent can reason over the consolidated structured evidence.

## 8. Failure, timeout, and cancellation

- Preserve successful results when another call fails.
- Do not automatically retry calls; a timeout does not prove that a side effect did not occur.
- Cancellation should stop not-yet-started work immediately. Running calls can only be cancelled if the child transport/tool supports cooperative cancellation.
- The MCP Tasks extension may be evaluated for long-running asynchronous batches after protocol-version/capability compatibility is confirmed. It is not required for the first synchronous API.
- A batch-level timeout must return accurate per-call states and must not report a running side effect as cancelled unless cancellation is confirmed.

## 9. Security and isolation

- Apply existing effective-mode, scope-filter, and per-tool permission checks independently to every call.
- Do not allow a dependency result to override explicit arguments or trusted session context without a declared mapping rule.
- Bound batch size, concurrency, output size, and execution duration.
- Keep per-agent/session isolation; one batch must not inherit another session's workspace or credentials.
- Record audit events with execution ID and per-call identity, while redacting secrets from arguments and outputs.
- Never auto-retry writes or other non-idempotent tools.

## 10. Rollout plan

### Phase A — Baseline and tests (verified 2026-12-06)

- Added regression tests for same-server DAG serialization and Hub transport out-of-order response correlation.
- Audited the default gateway transport separately from the Hub ProcessSupervisor transport.
- Recorded a preliminary first-party shared-state risk scan in the research notes.
- Targeted baseline: 85 tests passed; Ruff and diff checks passed.

### Phase B - Batch API using existing safe behavior (complete 2026-12-06)

- Added the `parallel_execute` gateway tool with a 32-call bound.
- Added explicit DAG mode so independent calls with no dependency edges can run concurrently.
- Retained same-server serialization and the existing four-worker global cap.
- Added strict IDs, server/tool existence, argument shape, dependency, and workflow preflight checks.
- Dispatches every child call through `call_tool`, preserving per-call permission, scope, and session-context checks.
- Returns declaration-order results with per-call status/duration and aggregate success/partial/failed counts.
- Added preflight handling for parameters injected by the active session context while retaining runtime schema and permission checks.
- Targeted verification: 93 tests passed; Ruff and diff checks passed.
- Commit: `4da4012` (`feat: add bounded parallel gateway execution`), pushed to `feature/agent-intelligence`.

### Phase C - Same-server multiplexing (implementation underway)

- Added a persistent stdout reader and request-ID pending registry to the default `MCPProcess` transport.
- Added a narrow stdin write lock; callers no longer hold a process-wide lock while waiting for responses.
- Out-of-order responses are correlated by ID; server-initiated requests, unknown IDs, duplicate/late responses are not delivered to request waiters.
- Per-request timeout detaches only that waiter; late responses are discarded, and other in-flight low-level requests continue. Detached IDs remain tracked so idle reaping does not kill a still-busy child. High-level tool/capability calls reject new operations while a detached request remains, preventing an unsafe retry/overlap. No automatic retries are introduced.
- EOF/process failure wakes all pending callers; process-tree termination remains available for explicit cleanup and broken transport. Idle reaping skips processes with pending requests.
- High-level same-server tool/capability operations and same-server workflow calls remain serialized until tool/server safety declarations and resource-key policies are implemented.
- Added real-child-process tests for reverse-order responses, late/unknown/duplicate IDs, per-request timeout isolation, and EOF fan-out. Broader verification is still in progress.

### Phase D — Optional async tasks

- Reconcile the child protocol version and negotiated capabilities.
- Evaluate MCP Tasks/progress only for clients and servers that explicitly support them.

## 11. Open decisions

- How per-tool concurrency declarations and resource keys are stored, reviewed, and discovered.
- Whether a child server may opt in globally, or only individual tools may opt in.
- The representation for mapping dependency outputs into downstream arguments.
- Whether MWS needs a protocol-version negotiation change before optional asynchronous task support.
- Which first-party child tools can be marked parallel-safe in the first release.

## 12. Exit criteria for implementation approval

- No request/response cross-talk under concurrent load.
- No permission or session-context leakage across concurrent calls.
- Cross-server concurrency is measured and demonstrated.
- Same-server concurrency is only enabled for audited tools.
- Per-call timeouts, partial failures, and child termination are deterministic.
- All existing process lifecycle, circuit-breaker, timeout, workflow, and tunnel tests remain green.
- No automatic retry or silent fallback behavior is introduced.
