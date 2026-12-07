# RFC: Tool-Level Concurrency Contracts and Resource-Key Scheduling

**Status:** Registry, lock manager, gateway integration, and initial first-party audit/opt-ins implemented locally; full validation and CI pending
**Date:** 2026-12-06
**Parent:** [Parallel Execution RFC](parallel-execution-rfc.md)

## 1. Problem

Transport multiplexing allows multiple JSON-RPC requests to be in flight, but does not make child tools safe to execute concurrently. MWS child servers share process state, external resources, and mutable files. A server-wide parallel-safe flag is too coarse.

## 2. Goals

- Keep every tool serialized unless MWS has an explicit reviewed concurrency contract for that exact server/tool.
- Permit independent operations on different resources to overlap.
- Serialize operations that resolve to the same resource key.
- Preserve per-call permission, scope, argument normalization, session context, audit, and timeout behavior.
- Keep scheduling bounded and deterministic in result ordering.
- Make policy inspectable and testable without asking the model to infer safety from tool names or descriptions.

## 3. Non-goals

- No optimistic concurrency based only on read-only labels or HTTP/MCP annotations.
- No automatic retries.
- No implicit resource-key inference from arbitrary argument values.
- No enabling all tools from a server at once.
- No claiming that a read operation is safe if it mutates process caches, active-session state, or external resources.

## 4. Contract model

Each reviewed tool policy has:
- `server` and exact canonical `tool` identity.
- `mode`: `serialized`, `parallel`, or `resource_locked`.
- Optional deterministic resource-key resolver for `resource_locked`.
- Rationale, owner/review reference, and tests that prove the declared behavior.

Semantics:
- `serialized`: acquire the server-wide lock. This is the default for unknown tools and missing policy.
- `parallel`: acquire a shared server gate, allowing overlap with other shared-mode operations while excluding server-wide serialized operations. Use only when the operation is proven independent and thread-safe.
- `resource_locked`: acquire the shared server gate plus a lock for the resolved resource key. Calls on different keys may overlap; calls on the same key serialize. Server-wide serialized operations exclude both shared modes. Missing/invalid keys reject; never silently run unlocked.

Policy is code-owned and versioned initially. Child-server self-declarations are not trusted for authorization or concurrency policy.

## 5. Resource-key rules

- Keys are namespaced by server and normalized deterministically.
- Keys must be derived only from validated, normalized arguments and trusted session context.
- Resolver functions must be pure, bounded, and side-effect free.
- A resolver must not return secrets or raw credentials.
- Path keys must canonicalize under an authorized workspace root before use.
- Database keys must use stable connection identity plus schema/table or transaction scope, not passwords or raw DSNs.
- Git keys must identify the repository explicitly; mutable process-global active-repository state is not a safe key.
- Excel keys must identify the canonical workbook path.
- SSH keys must identify a configured host/session boundary, not credentials.
- Unknown resource dimensions remain serialized.

## 6. Scheduling

- Preserve the global four-worker cap until load tests justify changing it.
- For each call, resolve the policy after normal argument/context resolution and before child invocation.
- Acquire a server lock for `serialized`; a resource lock for `resource_locked`; no lock only for explicitly reviewed `parallel`.
- Lock registries must be bounded or lifecycle-managed; do not retain unbounded keys forever.
- A call must release locks in `finally`, including tool errors, transport failures, and timeouts.
- Recovery hooks are independent calls and must use the same policy path.
- Dependency scheduling remains authoritative: resource locks do not replace `depends_on`.

## 7. Process transport constraints

- Gateway child-tool calls resolve a reviewed policy and acquire the corresponding server/resource gate before invoking the child.
- The transport-wide `MCPProcess` operation lock remains the default for direct/internal callers; the gateway bypasses it only while holding the policy lock manager.
- Multiplexed low-level JSON-RPC requests must retain unique IDs and per-request waiters.
- A timed-out detached request blocks new high-level operations for that child process. A resource lock cannot prove the timed-out side effect has stopped.
- Do not release a resource lock and permit overlapping work when a timeout leaves the child operation's completion unknown. The scheduler must treat this as an unresolved server-level hazard until the late response arrives or the child is stopped.
- No automatic retries after timeout or transport failure.

## 8. Rollout

1. [x] Implement a central policy registry with a strict serialized default and introspection.
2. [x] Add deterministic policy-resolution and lock-manager tests, including exception cleanup and mode interaction.
3. [x] Audit installed first-party and foreign child servers for module-level state and filesystem/database/remote resource boundaries.
4. [x] Add narrow tool-level opt-ins with direct policy regression tests.
5. [x] Enable workflow same-server overlap only for opted-in tools; keep unknown tools serialized.
6. [ ] Complete the full test suite, Windows-specific transport tests, stress tests, and CI on the feature branch.

## 9. Initial audit disposition

The audit covers the installed built-in servers (Arch, DB, Excel, Excel-DB, Explorer, Git, RAG, SSH, TSC, Terminal, Word) and the installed foreign browser servers (Chrome DevTools and Playwright). No whole server is marked parallel-safe.

The first narrow opt-in is Explorer's read-only inspection set: `list_dir`, `get_directory_tree`, `find_files`, `fuzzy_find`, `grep_search`, `get_code_outline`, `read_file`, `read_head_tail`, `get_file_info`, `workspace_summary`, `find_symbol`, `get_code_stats`, and `find_duplicate_files`. The server module has immutable module-level extension/directory sets and no mutable request cache. These handlers inspect filesystem state without modifying it. Explorer's `export_tree_to_file`, `replace_in_file`, and `write_file` remain `serialized`; their exclusive server gate excludes the shared read operations. This policy coordinates MWS-mediated Explorer calls, not external filesystem writers.

No other server/tool opt-ins are approved. Arch was explicitly not opted in because its `_GRAPH`, `_SCANNED_KEY`, and `_LAST_DIAGNOSTICS` module globals are mutated by `_ensure_graph`, creating a race during concurrent scans.

## 10. Exit criteria

- Unknown tools always serialize.
- Same-resource calls never overlap under `resource_locked`.
- Different-resource calls overlap only where explicitly permitted.
- All locks release after success, tool error, timeout, cancellation, and process failure.
- A timed-out unresolved operation prevents unsafe overlap.
- Per-call permissions and session context remain enforced.
- Tests demonstrate cross-server and eligible same-server concurrency without response cross-talk.


## 11. Server audit records

### Git audit — narrow opt-ins

- Enabled git_log, git_blame, and git_grep as shared-mode reads after inspecting their handlers: they invoke read-only Git commands and build results locally without modifying repository state or shared module caches.
- Kept git_status and git_diff serialized because Git may refresh/write index metadata during these operations; kept all repository/bookmark mutations and GitHub write operations serialized. gh_api remains serialized because its HTTP method is caller-controlled.
- DB remains fully serialized: _RAW_CONFIG, _CONNECTION_REGISTRY, and _ACTIVE_CONNECTION are process-global state, and connection resolution can mutate the registry even for query tools.


### Excel audit — narrow opt-ins

- Enabled nine read-only inspection tools: get_workbook_info, preview_sheet, query_rows, read_range, get_column_values, compare_column_values, summarize_column, search_text, and profile_sheet. They use per-call openpyxl readers or pandas DataFrames and do not write workbooks or mutate shared module state.
- All workbook mutation/export, COM automation, and ambiguous dual-purpose tools remain serialized. The server-wide exclusive gate ensures Excel writers cannot overlap with these shared-mode readers through MWS.
- This coordination boundary covers MWS gateway calls only; external Excel processes or other programs modifying a workbook are outside the in-process policy manager.


### SSH audit — no opt-ins

- Kept all SSH/SFTP tools serialized. The server shares a process-global Paramiko client pool guarded by _POOL_LOCK and a mutable _ACTIVE_HOST default. Host resolution can persist a default host when the host argument is omitted.
- Although Paramiko transports can open multiple channels, the complete server tool paths (including PTY sessions, background jobs, SFTP, tunnels, connection teardown, and pooled-client lifecycle) have not yet been proven safe for concurrent gateway execution. No tool was opted in based only on its read-like name.


### Remaining built-in and foreign server audit — no opt-ins

- RAG: no opt-ins. Every collection lookup constructs RAGVectorStore, whose initialization executes SQLite schema/PRAGMA setup. Indexing, pruning, deletion, and crawling also mutate the same on-disk collection stores. Query tools therefore are not isolated from initialization/writes by a simple tool-name classification.
- Word: no opt-ins. The read helpers can route legacy .doc inputs through Microsoft Word COM automation; the same server also has document writers and PDF export through COM. File-path collisions and COM application lifecycle make a read-only allowlist unsafe without per-file locks and a separately audited DOCX-only path.
- TSC: no opt-ins. The watcher server owns process-global WATCHED_PROJECTS, _ACTIVE_PROJECT, and a shared diagnostic cache guarded by CACHE_LOCK; project selection, watcher lifecycle, compilation, and diagnostic reads interact with that state.
- Excel-DB: no opt-ins. Tools combine SQL reads/writes, workbook reads/writes, migration planning, and report generation. Their resource identities span both database connections and file paths; no complete cross-resource lock contract is implemented.
- Terminal: no opt-ins. terminal_run executes arbitrary caller-supplied commands in a shared workspace; command side effects and process lifetimes cannot be classified safely by a static read-only policy.
- Foreign browser servers (chrome-devtools, playwright): no opt-ins. Both operate on shared browser/page/session state; navigation, selection, evaluation, screenshots, and mutations can race even when individual calls look observational.
- Any unrecognized child server/tool continues to use the strict serialized default. No server-wide concurrency opt-ins were added.
