# Phase C — Same-Server MCP Transport Multiplexing

## Objective

Remove the default gateway transport's process-wide request/response lock so independent calls to one child MCP server can be in flight concurrently, while preserving JSON-RPC correlation, lifecycle safety, bounded resource use, and current timeout semantics.

## Current state (verified 2026-12-06)

`src/mcp_win_stdio/server/process_pool.py::MCPProcess.send_request` holds one `threading.Lock` across stdin write, stdout read, and response matching. This prevents response theft but serializes every request to a child process. The workflow DAG scheduler already allows four workers, but `server_locks` in `core/workflows.py` serializes same-server calls before they reach the transport. The existing Hub `ProcessSupervisor` has a persistent stdout reader and pending-response correlation, but it is a separate execution path and is not used by the default gateway's `GLOBAL_POOL`.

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
   - Phase C only removes transport-level serialization. Subsequent tool-safety/resource policy must still serialize unsafe shared-state operations, and the workflow layer must not assume all same-server calls are safe.
   - Preserve current high-level semantics with an operation lock around `call_tool`, `list_tools`, and capability calls. The low-level JSON-RPC transport can multiplex, but ordinary same-server tool calls remain serialized until tool safety metadata and resource-key policy are implemented and tested.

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

- Do not enable same-server parallel workflow scheduling in this phase.
- Do not automatically retry timed-out or failed calls.
- Do not add multiple child processes per server.
- Do not change MCP tool permission or workspace scope behavior.
- Do not migrate the default gateway to the Hub supervisor path.

## Rollout gates

1. Add deterministic process-level tests before changing transport behavior.
2. Implement reader/pending-map/write-lock transport.
3. Run focused transport, timeout, process-pool, gateway, and workflow suites.
4. Run full test suite and static checks; inspect Windows-specific cleanup behavior.
5. Keep Phase C uncommitted until the user reviews the diff and verification results.
