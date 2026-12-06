# Phase C — Same-Server MCP Transport Multiplexing

**Status:** Transport implementation and tool-level concurrency policy integrated locally; full repository tests/static checks pass; CI pending. The original baseline and proposal below are retained as design history.

## Objective

Remove the default gateway transport's process-wide request/response lock so independent calls to one child MCP server can be in flight concurrently, while preserving JSON-RPC correlation, lifecycle safety, bounded resource use, and current timeout semantics.

## Historical baseline (verified 2026-12-06 before Phase C implementation)

At the time of the initial audit, the default transport serialized request/response handling and the DAG scheduler added a same-server lock. Phase C replaced that design in the default GLOBAL_POOL/MCPProcess path with a dedicated stdout reader and request-ID pending registry.

## Proposed transport architecture

1. **One stdout reader per child process**
   - Start immediately after process creation.
   - It is the only code allowed to read child stdout.
   - Parse each newline-delimited JSON-RPC message once.
   - Route response messages by JSON-RPC `id` to a pending-request registry.
   - Ignore/log notifications and unmatched/late responses without disturbing other callers.
   - On EOF or reader failure, fail every pending request promptly.

2. **Pending request registry**
   - Monotonically increasing integer request IDs.
   - Register a waiter before writing the request, preventing fast-response races.
   - Each entry owns an event and either a response or transport exception.
   - Remove entries on response, caller completion, write failure, or timeout.
   - Reject invalid response IDs; do not permit booleans to alias integer IDs.

3. **Narrow stdin write serialization**
   - Keep a dedicated write lock so each JSON line is written/flushed atomically.
   - Do not hold this lock while waiting for a response.
   - Serialize notifications with requests through the same writer path.

4. **Lifecycle and timeout behavior**
   - Coordinate registration/writes against process termination with a state lock.
   - A per-request timeout detaches only that waiter. Its late response is discarded by ID; other in-flight low-level requests continue and the child process remains available. Track detached request IDs until late response/transport failure so idle reaping cannot kill a still-busy child.
   - High-level tool/capability calls must reject new operations while a timed-out request remains detached. This prevents an unsafe retry/overlap while the original side effect may still be running.
   - Broken pipe, unexpected EOF, and process exit fail all pending requests and make the child unavailable; retain stderr diagnostics.
   - Shutdown must be idempotent, close pipes, and join reader threads without self-joining.
   - Idle reaping must not terminate a process while its pending-request registry is non-empty.

5. **Concurrency policy**
   - Transport multiplexing is not proof that every child tool is semantically concurrency-safe.
   - Transport multiplexing is not proof that every child tool is semantically concurrency-safe. The integrated tool-safety/resource policy serializes unsafe shared-state operations; the workflow layer delegates enforcement to the gateway.
   - Direct/internal MCPProcess callers retain serialized high-level operations by default. Gateway calls bypass the transport-wide operation lock only while holding the exact reviewed tool policy gate. Unknown tools remain serialized; audited Explorer, Git, and Excel reads may overlap within their server.

## Required tests

- Two simultaneous requests to one real child process receive correctly correlated responses when the child replies in reverse order.
- A response arriving immediately after write cannot beat pending registration.
- Late/unknown/duplicate response IDs do not wake the wrong waiter.
- One request timeout detaches only that request; late response is discarded and peer requests complete normally.
- Child EOF/crash or malformed JSON-RPC output wakes every pending request and makes the process unavailable.
- Broken stdin pipe and write failure clean pending registry entries.
- Notifications and requests do not interleave/corrupt JSON lines.
- Large stdout and stderr output remain bounded/drained; Windows pipe behavior is covered.
- High-level `call_tool` and capability operations remain serialized by default.
- Idle reaping skips processes with pending or detached requests until their response arrives or the transport fails.
- Initialization, tools/list, capabilities, and existing process-pool lifecycle behavior remain intact.

## Non-goals

- Do not enable same-server parallel scheduling for tools without an explicit reviewed policy.
- Do not automatically retry timed-out or failed calls.
- Do not add multiple child processes per server.
- Do not change MCP tool permission or workspace scope behavior.
- Do not migrate the default gateway to the Hub supervisor path.

## Rollout gates

1. [x] Add deterministic process-level tests before changing transport behavior.
2. [x] Implement reader/pending-map/write-lock transport.
3. [x] Run focused transport, timeout, process-pool, gateway, and workflow suites.
4. [x] Run the full repository test suite in bounded batches (873 passed, 4 skipped), Ruff, and `git diff --check`; inspect Windows-specific cleanup diagnostics.
5. [ ] Run CI after the branch is pushed.
6. [ ] Keep changes uncommitted until the user reviews the diff and verification results.
