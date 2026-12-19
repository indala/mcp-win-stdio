# RFC: MWS Authorization and Process Isolation

**Status:** Implemented (verification record below)
**Date:** 2026-12-19
**Scope:** Gateway authorization, artifact ownership, and child-process lifecycle
**Related:** [Security Architecture](../security-architecture.md), [Parallel Tool Execution](parallel-execution-rfc.md)

## 1. Problem

MWS has request-scoped permission and session contexts, a bounded DAG executor, and a request-multiplexed child-process transport. However, authorization is currently distributed among gateway handlers, the child-tool dispatcher, and capability-specific checks. Some directly exposed gateway operations do not pass through the child-tool dispatcher, while internal child calls can bypass that dispatcher's policy checks.

The process pool also has a lifecycle race: a request can obtain a process before registering a pending request, while the idle reaper sees no pending request and terminates it. Finally, large-result artifacts live in a shared per-user directory and retrieval validates the handle/path but not the owning session or principal.

These are architectural consistency and isolation gaps. Fixing only the currently known handlers would leave future gateway operations vulnerable to the same class of omission.

## 2. Goals

- Enforce authorization on every externally reachable gateway operation at invocation time.
- Apply distinct, explicit policies to tools, capabilities, gateway mutations, and artifact reads.
- Preserve request/session context and per-call checks through DAGs and saved workflows.
- Make process acquisition atomic with protection from idle reaping.
- Avoid serializing unrelated server startup behind one global pool lock.
- Prevent one authenticated session from retrieving another session's artifacts by knowing or guessing a handle.
- Define regression tests that exercise exposed MCP routes, not only helper functions.

## 3. Non-goals

- Turning shared child processes into operating-system sandboxes.
- Making arbitrary child-server global state tenant-safe.
- Changing the `parallel_execute` dependency contract or raising its worker/batch bounds.
- Automatically retrying timed-out operations or claiming that in-flight side effects were cancelled.
- Replacing tunnel authentication, OAuth, or the Hub HTTP bridge.

MWS permission modes are application-level controls, not substitutes for OS account isolation, filesystem ACLs, network restrictions, or separate server processes for mutually untrusted tenants.

## 4. Threat model and trust boundaries

Assume a remote caller may be authenticated but intentionally limited by tool/server scope or `read_only` mode. Also consider unauthenticated tunnel deployments, where the effective permission ceiling must remain read-only and sensitive reads may be further restricted. Multiple transport sessions may concurrently use the same MWS process and child-server pool.

The caller may provide tool arguments, workflow definitions, dependency graphs, and artifact handles. Caller-provided session identifiers are not authoritative. Child servers are separately trusted components; sharing a child process does not isolate its mutable globals, caches, credentials, or active selections across sessions.

## 5. Proposed authorization architecture

### 5.1 One invocation-time policy boundary

Create a single gateway invocation boundary used by every registered gateway tool and capability handler. Discovery filtering may improve usability, but authorization must run again immediately before dispatch and before the first side effect.

Each operation declares a policy identity and requirements. The policy evaluator receives the effective permission mode, authentication mode, current scope, authenticated principal, transport session, and canonical target identity. It returns an explicit allow/deny decision; missing, malformed, or expired context fails closed.

The policy boundary must be applied to direct operations as well as `call_tool`. It must not infer that a gateway operation is safe because it is a gateway tool or because its implementation eventually calls another helper.

| Operation class | Required authorization dimensions |
|---|---|
| Child tool invocation | Effective mode, canonical server/tool scope, unauthenticated restrictions |
| DAG and saved workflow step | Batch/workflow access plus the normal child-tool decision for every executed step, including recovery steps |
| Resource read | Server scope, capability policy, resource identity/class, confidentiality restrictions |
| Prompt rendering | Server scope, capability policy, prompt identity, confidentiality restrictions |
| Capability discovery | Server scope and an explicit discovery policy; do not expose sensitive metadata accidentally |
| Gateway mutation | Effective mode and operation-specific mutation policy |
| Artifact read | Read permission, authenticated principal/session ownership, and artifact validity |

Tool allowlists and capability permissions are separate policy dimensions. If deployments need a tool allowlist to constrain all operations on a server, that behavior must be explicit and documented rather than assumed. Provide independent allow/deny rules for resource and prompt identities, with deny rules taking precedence.

### 5.2 Gateway mutations and internal calls

- `create_engineering_report` must require write permission before validating or writing report output. Its fixed report location remains confined beneath the selected project directory.
- Workflow save/delete operations retain write checks, but those checks should use the shared policy boundary rather than private handler-only logic.
- `terminal_workspace_select` must not call `terminal_configure` through a raw process invocation. Either share a private terminal configuration implementation after authorizing the public operation, or dispatch the nested operation through the same policy evaluator with an explicit internal-dependency rule. The policy must define whether authorization for selecting a workspace implies permission to configure the terminal.
- Internal calls must preserve the originating request's principal, session, effective mode, and scope. They must not receive broader implicit permissions than their caller.

### 5.3 Batch semantics

Keep `parallel_execute` bounded and preserve preflight validation before any execution. Every step—including recovery operations—continues to use the normal per-tool authorization and concurrency contract. A failed dependency cannot enable a dependent step. Independent branches may complete after another branch fails, as documented.

The scheduler should eventually expose a bounded batch deadline and explicit queued/running/completed/failed/skipped states. Cancelling queued work must prevent it from starting; a running child operation is not reported as cancelled unless cooperative cancellation is confirmed.

### 5.4 Phase A gateway-operation inventory

The root `FastMCP` server currently registers 18 tools. It has no native `@mcp.resource` or `@mcp.prompt` handlers; child resource and prompt capabilities are exposed through the five gateway proxy tools below.

| Registered tool | Required policy | Current side effects / data access |
|---|---|---|
| `list_server_resources` | Target server scope plus resource-discovery policy | May spawn child; exposes resource metadata |
| `list_server_resource_templates` | Target server scope plus resource-template discovery policy | May spawn child; exposes template metadata |
| `read_server_resource` | Target server, resource identity/class, read permission, confidentiality policy | May spawn child; reads child resource data |
| `list_server_prompts` | Target server scope plus prompt-discovery policy | May spawn child; exposes prompt metadata |
| `get_server_prompt` | Target server, prompt identity, read permission, confidentiality policy | May spawn child; returns rendered prompt data |
| `manage_context` | Session ownership; action-level read/write policy | Reads or mutates in-memory session context and terminal aliases |
| `plan_engineering_task` | Discovery policy; filtered to the caller's permitted capabilities | Planning only; no child execution or project-file access |
| `create_engineering_report` | Gateway write permission before report validation/output | Writes JSON and Markdown beneath the selected project's `.mws/reports/engineering/` |
| `list_servers` | Discovery policy and server visibility; refresh must remain scoped | May probe/spawn child servers and update catalog cache |
| `search_tools` | Discovery policy and server/tool visibility | May probe child servers and update catalog cache |
| `describe_tool` | Discovery policy and server/tool visibility | May probe child servers and update catalog cache |
| `call_tool` | Effective mode, canonical server/tool scope, authentication restrictions, session context, concurrency policy | Executes arbitrary permitted child-tool effects; may spill large results to artifact storage |
| `read_artifact` | Read permission plus principal/session ownership on every call | Reads payload; may create storage directories, refresh file access time, and prune expired/over-cap files |
| `list_workflows` | Workflow discovery and project/global scope visibility | Reads workflow files; directory/config initialization may create user-level directories |
| `save_workflow` | Gateway write permission and project/global scope policy | Creates or overwrites a workflow JSON file |
| `parallel_execute` | Batch admission plus normal authorization/concurrency check for every child step | Executes child effects; bounded batch and scheduler |
| `run_workflow` | Workflow read/execute policy plus normal authorization for every step and recovery step | Reads workflow files and executes child effects; large final output may create artifacts |
| `delete_workflow` | Gateway write permission and project/global scope policy | Deletes matching workflow files |

Direct child-process entry points found during inventory:

| Caller | Direct operation | Boundary implication |
|---|---|---|
| `server.py::_proxy_server_capability` | `request_capability` | Must authorize the canonical capability and its resource/prompt identity before process acquisition |
| `server.py::call_tool` | `call_tool` | Primary child-tool path; currently applies scope, effective-mode, authentication, and concurrency checks |
| `server.py::call_tool` terminal post-processing | Raw `terminal_configure` child call | Nested operation currently bypasses the primary child's independent authorization checks |
| `server/catalog.py::get_server_tools` | `list_tools` | Discovery can start a child and persist catalog cache; must honor visibility and resource budgets |
| `core/workflows.py::run_workflow` fallback caller | Raw `call_tool` when no caller is injected | Internal API path must not bypass the shared policy boundary; the exposed gateway wrapper currently injects `call_tool` |
| `cli.py` local discovery path | `list_tools` | Local CLI discovery path; not a remote gateway authorization route, but shares process lifecycle |

Other filesystem effects found: workflow save/delete, engineering report creation, artifact writes/reads/pruning, and catalog-cache updates. Child tools can cause additional effects and must remain governed by their per-tool policy. The inventory is a starting point for the Phase A route-level baseline and must be updated whenever a gateway operation is registered.

## 6. Artifact ownership and handle design

Treat artifact IDs as identifiers, not authorization tokens.

- Use at least 128 bits of cryptographic randomness for new opaque IDs.
- Persist an owner binding for each artifact: authenticated principal and transport session (or an explicitly configured sharing scope). Do not use a client-supplied session ID.
- Check ownership and read permission on every `read_artifact` invocation before returning any payload or metadata that could disclose it.
- Keep payload and ownership metadata consistent across atomic writes, pruning, and concurrent reads. A partially written artifact must not become retrievable.
- Continue path containment checks and bounded pagination. Do not rely on entropy as a replacement for ownership checks.
- Define expiry and storage quotas independently of ownership. Pruning must remove payload and metadata as one logical operation.
- Make cross-session sharing an explicit policy if required; do not make all artifacts in the user-wide directory implicitly shared.

New IDs should use a versioned format or a sufficiently long token accepted by a strict parser. Legacy artifacts without owner metadata should fail closed for remote retrieval; any local migration or cleanup behavior must be explicit.

## 7. Process-pool lifecycle model

### 7.1 Leases

Introduce an operation lease acquired atomically with process lookup. A caller must hold the lease from before it can dispatch a request until the high-level child operation has completed or failed. Releasing the lease occurs in `finally`.

The idle reaper may retire a process only when all of the following hold under lifecycle synchronization:

- The process has been idle longer than the configured threshold.
- No operation leases are active.
- No pending or detached requests remain.
- The process is not starting, shutting down, or otherwise transitioning.

The reaper atomically transitions an eligible process from `READY` to `RETIRING` before releasing lifecycle locks and terminating it. New acquisitions must not lease a retiring process. A process may be terminated outside the pool registry lock after it is detached from the ready registry.

Suggested states: `STARTING`, `READY`, `RETIRING`, `CLOSED`. Invalid state transitions fail closed and wake pending callers with a deterministic transport error.

### 7.2 Locking and startup

Use a short-held registry lock for pool-map changes and per-server coordination for startup and lifecycle. Do not hold the global registry lock while starting or initializing a child process. Concurrent requests for the same server should join one startup operation; startup for different servers should proceed independently.

Document and test a single lock ordering for registry, per-server lifecycle, transport state, and pending-request locks. Avoid invoking process termination while holding locks needed by response readers or lease releases.

### 7.3 Timeout and shutdown semantics

Keep request IDs and pending-response correlation. A timeout detaches only its waiter unless the transport itself is unhealthy; it does not imply the child operation stopped. Detached requests continue to protect the process from idle reaping and unsafe reuse until their late response arrives or the process is retired through an explicit broken-transport path.

Shutdown stops accepting new leases, prevents new startup, then drains or deterministically fails active operations according to the existing shutdown deadline. Never report an operation as cancelled when a child-side effect may still be running.

## 8. Session isolation

Retain transport-derived session identity and request-scoped context propagation. Add concurrent cross-session tests for context resolution, capability requests, and artifact retrieval.

Document that `SessionContext` isolation does not imply child-process isolation. For deployments with mutually untrusted clients, require separate MWS instances or another OS/process boundary until child-server state and credential isolation are demonstrated. Do not market the shared `ProcessPool` as a tenant sandbox.

## 9. Rollout

### Phase A — Policy inventory and regression baseline

- Enumerate every registered gateway tool, resource/prompt route, nested invocation, and tunnel/Hub path.
- Record its required policy dimensions and side effects.
- Add failing route-level tests for known bypasses before refactoring.

### Phase B — Central authorization enforcement

- Add the shared policy boundary and explicit operation policy declarations.
- Route direct gateway operations and capability handlers through it.
- Replace raw nested child calls with authorized internal dispatch.
- Verify unauthorized calls produce no side effects.

### Phase C — Artifact ownership

- Add owner metadata, opaque IDs, atomic metadata/payload handling, and ownership checks.
- Define legacy artifact behavior and explicit sharing semantics.
- Verify unauthenticated, wrong-principal, and wrong-session reads fail closed.

### Phase D — Process leases and per-server startup

- Add lease-aware acquisition and lifecycle transitions.
- Make reaping atomic against acquisition and dispatch.
- Replace the global startup critical section with per-server startup coordination.
- Add deterministic shutdown/drain behavior and preserve pending-request correlation.

### Phase E — Stress and conformance

- Run race tests repeatedly under barriers and injected delays.
- Run concurrent HTTP/tunnel requests using different sessions and permission scopes.
- Run the full test suite, static checks, and platform-specific process lifecycle tests.

## 10. Required regression tests

| Test | Required invariant |
|---|---|
| `test_engineering_report_denied_read_only` | A read-only request cannot create report files |
| `test_engineering_report_denied_unauthenticated` | Unauthenticated mode cannot write reports |
| `test_capability_proxy_respects_capability_policy` | Resource/prompt access obeys explicit capability scope |
| `test_terminal_workspace_select_authorizes_internal_configure` | A nested child operation cannot bypass tool scope or mode |
| `test_artifact_cross_session_access_denied` | Session B cannot retrieve Session A's artifact |
| `test_artifact_cross_principal_access_denied` | A different principal cannot retrieve an artifact |
| `test_artifact_ids_have_128_bits_entropy` | New handles use at least 128 bits of randomness |
| `test_reaper_cannot_terminate_leased_process` | A leased process is not eligible for reaping |
| `test_reaper_race_with_process_acquisition` | Acquisition and retirement cannot interleave unsafely |
| `test_startup_of_one_server_does_not_block_another` | A slow server startup does not hold a global startup lock |
| `test_parallel_execute_permission_context` | Every DAG and recovery call gets the request's policy context |
| `test_parallel_execute_dependency_failure` | A failed dependency prevents dependent dispatch |
| `test_cross_session_concurrent_context_stress` | Session context and artifacts do not cross clients |
| `test_http_bridge_policy_and_rich_content` | HTTP invocation checks canonical tool policy and preserves supported content |

Tests for race windows should use synchronization barriers or injected lifecycle hooks rather than sleeps alone. Route-level tests should exercise the exposed MCP operation through the relevant transport so they detect missing guards in wrappers.

## 11. Acceptance criteria

- Every externally reachable gateway operation and capability route has an explicit, tested policy declaration.
- Authorization runs at invocation time before the first side effect and fails closed on missing policy context.
- Tool, capability, artifact, and gateway-mutation permissions have documented composition semantics.
- Internal calls cannot bypass or broaden the originating request's policy.
- Cross-session and cross-principal artifact retrieval is denied unless sharing is explicitly configured.
- The reaper cannot terminate a process with an active lease, pending request, or detached request.
- Different child servers can initialize concurrently without holding a global startup lock.
- Concurrency stress tests show no process lifecycle race, cross-session context leak, or response mix-up.
- Existing transport, DAG, permission, and HTTP content-preservation tests remain green.
- No automatic retry or false cancellation claim is introduced.

## 12. Open decisions

- Which authenticated principal identity is stable enough for artifact ownership across reconnects, and whether ownership should also bind to the transport session.
- Whether capability allow/deny policy should match exact resource URIs/prompt names or support reviewed patterns/classes.
- Whether capability discovery is denied with payload access or governed separately.
- Whether saved workflows may opt into shared cross-session execution, and how the initiating owner's scope is preserved.
- Whether shutdown drains active leases or fails them immediately after a bounded grace period.
- Whether legacy artifacts are locally migrated, retained only for their creating process, or deleted on upgrade.

## 13. Implementation and conformance record

- **Gateway authorization:** Implemented in `src/mcp_win_stdio/core/gateway_authorization.py` and `GatewayMCPServer.call_tool()`.
- **Workflow project/global scope policy:** Implemented independently of `read_only`/`read_write` via `ToolScopeFilter.check_workflow_scope()`, `authorize_workflow_scope()`, and `get_visible_workflow_scopes()`. Global workflow access requires an explicit `global` workflow scope grant under restricted scopes; scoped deletes require explicit `project` or `global` scope; `list_workflows` filters invisible scopes; `run_workflow` authorizes the resolved workflow scope before execution; explicit `disallow_tools` rules targeting gateway tools are honored.
- **ProcessPool shutdown lifecycle:** Tracked queued acquisition attempts (`_pending_acquisitions`) before waiting on per-server startup locks and added `_lifecycle_generation` so shutdown waits for queued waiters and stale waiters cannot register processes across shutdown/restart.
- **Artifact ownership:** 128-bit random handles, atomic link creation, and per-principal/per-session ownership checks on reads.
- **Known outstanding item:** Full-repository Pyright type-check diagnostics remain outstanding (focused checks on the core authorization, artifact, permission, workflow, and catalog modules are clean).
