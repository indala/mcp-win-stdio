# Changelog

All notable changes to MWS are documented here.

## [0.6.4] - 2026-12-30

### Security
- **Authorization-before-introspection ordering (SEC-01, SEC-02):** Enforced server and tool scope validation and authorization *before* schema introspection, catalog lookups, or child-process spawning across `call_tool`, `describe_tool`, `list_servers(include_tools=True)`, `search_tools(detail=True)`, `parallel_execute`, and workflow preflight, while retaining final authorization immediately before dispatch. Prevented `get_server_catalog()` from leaking unrestricted static `tools_count` under an active `allow_tools` scope, and preserved `Permission Denied` errors instead of masking them as unknown-tool/schema errors. Normalized hyphenated server prefixes (e.g. `excel-db`) in tool-scope rules.
- **Excel-DB Python isolation & SQL read-only authorization (SEC-03, SEC-04):** Replaced unrestricted in-process `exec()` with a fail-closed isolated sandbox runner (`excel_db/sandbox.py`). Enforced conservative per-dialect default-deny function allowlists, SQLite authorizer enforcement, PostgreSQL built-in cast/literal type allowlists, case-sensitive quoted-identifier matching, and transaction-local `search_path` enforcement (`excel_db/sql_guard.py`). Removed duplicate SQLAlchemy engine creation in `stream_db_to_excel()` and retained guaranteed disposal. **Python execution remains fail-closed** when no verified OS-level isolation backend is available.
- **SSH command & environment hardening (SEC-05):** Validated environment variable names against `^[A-Za-z_][A-Za-z0-9_]*$` and hardened process-filter grep construction to avoid nested shell quoting interpolation.
- **MySQL/MariaDB identifier quoting (SEC-06):** Centralized backtick identifier quoting (doubling embedded backticks) across dynamic DDL, inspection, CRUD, clone, and backup SQL paths while keeping value parameters bound via driver placeholders.
- **RAG crawler SSRF & DNS-pinned proxy (SEC-07):** Added URL/authority validation, prohibited IP/encoding rejection, `service_workers="block"`, and a loopback authenticated `DNSPinnedEgressProxy` that dials validated IP literals directly and revalidates HTTP redirect `Location` headers. Fixed plain-HTTP navigation detection in `DNSPinnedEgressProxy._handle_http()` to honor `Upgrade-Insecure-Requests: 1` (sent by Chromium on HTTP origins where `Sec-Fetch-*` headers are omitted), closing cross-origin HTTP 302 redirect bypasses.
- **Excel computed-column expression evaluator (SEC-08):** Replaced arbitrary `df.eval()` execution with a restricted AST evaluator supporting arithmetic, comparisons, boolean operators, literal containers, and approved column references only.
- **Permissions manifest reconciliation (SEC-09):** Reconciled `SAFE_READ_TOOLS`, `MUTATING_TOOLS`, and `UNAUTHENTICATED_RESTRICTED_TOOLS` across all 285 tools (including adding `word.find_text` and `word.inspect_document` to `UNAUTHENTICATED_RESTRICTED_TOOLS` while keeping them in `SAFE_READ_TOOLS`).
- **TLS private keys, OpenSSL validation, health disclosure & CORS (SEC-10, SEC-11):** Enforced restrictive ACLs/permissions on TLS private keys (including fail-closed verification), strict hostname/SAN validation for OpenSSL and `cryptography` certificate generation, minimized unauthenticated `/health` and `/status` responses, and removed wildcard (`*`) CORS origins in favor of an explicit allowlist (`MWS_TUNNEL_ALLOWED_ORIGINS`).
- **Explorer filesystem containment (SEC-12):** Added consistent allowed-root validation across Explorer read, write, edit, move, and delete operations (`explorer/shared/path_guard.py`), including symlink/junction ancestor checks, and made invalid or unreadable `explorer_allowed_roots` configuration fail closed rather than silently reverting to unrestricted access.
- **Child environment & foreign MCP trust boundaries (SEC-13):** Restricted inherited secrets in child process environments and validated foreign MCP executable/configuration paths.

### Changed
- **Dynamic catalog & strict schema validation (Group 5):** Added Draft 2020-12 JSON Schema argument validation after alias normalization (supporting `additionalProperties` as `true`, schema object, or `false`/omitted strict default), `_IN_MEMORY_CACHE_LOCK` synchronization, defensive `deepcopy()` copies at catalog boundaries, safe debug logging for disk cache write errors, `search_tools` pagination, typed tool payloads (`TypedDict`), updated discovery tool counts, and standardized error envelopes (`core/errors.py`).
- **Focused tool consolidation (Group 6):**
  - Made `db.schema_overview(detail="summary" | "compact")` canonical while retaining `db.compact_schema_overview` as a deprecated thin wrapper (`max_tables=80` default and exact legacy response keys).
  - Made `word.find_text` canonical while retaining `word.search_word_document` as a deprecated thin wrapper preserving legacy `Paragraph #N`/`style`/full `text`, `Table N, Row N, Col N`, `Section N Header/Footer` locations, nested-table coverage, additive anchor fields, and graceful error handling on reload failure.
  - Cross-referenced `excel.preview_sheet`, `excel.read_range`, and `excel.query_rows` docstrings (kept separate by design).
- **Word & DB test alignment:** Updated `test_gateway_tool_permissions.py` to count `async def` tools (`137` safe + `148` mutating = `285`), updated `test_cli.py` discovery counts (`explorer=25`, `db=37`, `terminal=11`), updated tunnel CORS tests for explicit allowlist semantics, and added `Upgrade-Insecure-Requests: 1` redirect regression coverage.

### Performance
- **Database connection pooling & session reset (PERF-01):** Added pooled connection reuse with opt-out (`MWS_DB_POOL_DISABLE`). PostgreSQL connections execute `DISCARD ALL; RESET ROLE;` on release (physically closing on any reset failure); MySQL connections without driver-supported full session reset (e.g. `pymysql`) and failed `lock_wait_timeout` restorations are physically closed rather than pooled.
- **Excel SQLite views (PERF-02):** Replaced duplicate DataFrame table copies with SQLite views while preserving alias compatibility.
- **Expanded parallel execution (PERF-03):** Enabled safe concurrent execution for non-COM, non-file-output tools while keeping stateful/COM operations serialized.
- **Async RAG crawler & explicit browser setup (PERF-04, PERF-05):** Converted the RAG crawl tool to `async def` to eliminate event-loop deadlocks and removed implicit Playwright browser installation at runtime.

### Deprecated
- **`db.compact_schema_overview`** → Use **`db.schema_overview(detail="compact")`** instead. Removal target: **`1.0.0`** (minimum 90-day notice; extended if usage telemetry shows active callers).
- **`word.search_word_document`** → Use **`word.find_text`** instead. Removal target: **`1.0.0`** (minimum 90-day notice; extended if usage telemetry shows active callers).

### Removed
- **`db.backup_capabilities`:** Removed from `mcp-win-stdio-db`, `SAFE_READ_TOOLS`, `discovery.py`, and permission audit tests (bringing `db` from 38 to 37 tools, child tools from 268 to 267, and total registered tools from 286 to 285).

### Migration Notes
- **New environment variables:**
  - `MWS_EXPLORER_ALLOWED_ROOTS` — optional explicit allowed roots for Explorer operations (invalid/unreadable configuration fails closed).
  - `MWS_TUNNEL_ALLOWED_ORIGINS` — comma-separated explicit CORS origin allowlist for `mws tunnel` (wildcard `*` is no longer permitted).
  - `MWS_DB_POOL_DISABLE` — set to disable DB connection pooling.
- **Breaking-behavior hardening to verify before upgrading:**
  - Browser clients calling `mws tunnel` cross-origin must configure `MWS_TUNNEL_ALLOWED_ORIGINS`.
  - PostgreSQL read-only queries in `excel-db` require canonical `pg_catalog.` qualification for built-in functions and built-in types only.
  - `excel-db` Python execution requires a verified isolation backend and fails closed otherwise.
  - Existing direct TLS private keys (e.g. `~/.mcp-win-stdio/certs/direct_key.pem`) must have non-inherited owner/SYSTEM/Administrators DACLs before direct HTTPS tunnel startup.

### Known Verification Limitations
- **SEC-03 (Python sandbox):** Live OS-level sandbox execution (AppContainer on Windows / Docker with pre-cached `pandas`+`numpy`) has not been demonstrated on the release host; execution remains fail-closed.
- **SEC-07 (RAG proxy):** Verified live with system Google Chrome (`HeadlessChrome/159.0.0.0`) over loopback fake DNS/upstream servers (including HTTPS `CONNECT` TLS tunneling, 407 auth, DNS rebinding, redirects, and subresources). Playwright-bundled Chromium and public-Internet HTTPS targets remain unverified.
- **Outstanding live integration checks:** PostgreSQL `DISCARD ALL; RESET ROLE;` under `ALTER ROLE/DATABASE SET role`, MySQL/MariaDB live pooling/quoting, live SSH execution across remote shells, and live external MCP server spawning.

## [0.6.3] - 2026-12-29

### Added
- **Explorer project-aware tools & pagination** (`mcp-win-stdio-explorer`, **25 tools**):
  - Shared transactional write/rollback helpers (`explorer/shared/transaction.py`) and project-aware code intelligence services (`explorer/shared/project_graph.py`).
  - Added 7 new tools: `edit_files` (atomic multi-file edits with unified diffs), `move_path` (collision-checked move/rename with relative TS/JS import updates, dynamic import reporting, and rollback), `delete_path` (dependency-checked deletion), `get_imports`, `get_dependents`, `find_references`, and `rename_symbol`.
  - Enhanced `read_file` with `byte_offset` / `max_bytes` pagination and raised the line window cap from `500` to `2000`.
- **Terminal V2 persistent process manager** (`mcp-win-stdio-terminal`, **11 tools**):
  - Added `terminal_start`, `terminal_read`, `terminal_write`, `terminal_status`, and `terminal_stop` (`terminal/process_manager.py`) with opaque session-owned IDs, bounded cursor-based stdout/stderr buffers, separate wait/idle/hard/TTL timeouts, EOF/Ctrl+C handling, Win32 Job Object cleanup, and heuristic `possible_prompt` hints.
  - Added optional `stdin` and per-step `workspace` / `env` overrides to `terminal_run` while preserving backward compatibility.
- **Database backup capabilities & MariaDB/MySQL health audit** (`mcp-win-stdio-db`, **38 tools**):
  - Added `backup_capabilities`, `strategy` (`auto`/`native`/`driver`), PostgreSQL `plain`/`custom`/`directory` dump & `pg_restore` support, and SQLite online backup API fallback.
  - Extended `audit_database_health` to support MySQL and MariaDB with `server_variant` detection, `quick`/`deep` modes, server-wide connection scope labeling, and privilege-aware skipped checks.
- **Website:** Replaced the demos page with a live 4-step `mws` + `explorer` file-reading capture, simplified the "Connect your AI assistant" setup section, removed the User/Agent toggle and visible version badges, and moved tunnel errors into a Troubleshooting box.

### Fixed
- **CLI:** Fixed `mws config db` / `ssh` / `tsc` / `gateway` routing directly to `main_config_interactive(domain)` instead of failing with `Missing key for config command`.
- **DB:** Fixed `schema_only` (snake_case) being ignored in favor of `schemaOnly` during `dump_database`, and removed MySQL `-pPASSWORD` exposure from process arguments by using a restricted temporary `--defaults-extra-file`.
- **Release workflow:** Updated `.github/workflows/release.yml` to publish release notes from `CHANGELOG.md` with a direct link to the changelog file.

### Tests
- Added `tests/test_explorer_project_tools.py`, `tests/test_terminal_v2.py`, and expanded `tests/test_db_audit_health.py` (100 passed, 1 skipped across DB, Terminal, and Explorer suites).

## [0.6.2] - 2026-12-28

### Added
- **Tunnel:** Added opt-in `stateless_http` mode with fail-closed SDK checking (#24) and server-owned OAuth refresh policy settings.
- **Website:** Restructured docs routes and updated generated tool catalogs (#25), added interactive CLI simulators (#26), and refined theme-safe terminal styling.

### Changed
- **Dependencies:** Bumped the `python-minor-and-patch` group with 5 updates (#23).
- **Docs:** Streamlined PyPI-safe `README.md`, aligned docs index, and guarded relative links (#27).
- Tightened type annotations across core, server, and child packages and stabilized Windows CI test isolation.

## [0.6.1] - 2026-12-22

### Added
- **Word Engine v2 (Phase 0 + Phase 1)** — upgraded `mcp-win-stdio-word` from **20 → 30 tools** (**13 read-only**, **17 read-write**; **253** built-in child tools and **271** total tools across the gateway and 11 server packages):
  - Shared OOXML-preserving engine (`word/engine/`: `ooxml.py`, `anchors.py`, `locking.py`, `validation.py`, `text_mapping.py`, `transaction.py`), editing operations (`word/operations/editing.py`), and COM lifecycle module (`word/rendering/word_com.py`).
  - Part-aware paragraph anchors (`w14:paraId` persistent IDs, explicit `ambiguous_temporary_selector` for duplicate IDs, and `temporary_selector` for missing IDs) with recursive header/footer table traversal.
  - Destination-aware atomic transactions with `overwrite=False` guards for both in-place and separate output paths, pre-commit destination conflict checks, and cross-process locking.
  - Explicitly declared `lxml>=5.0.0` in `packages/mcp-win-stdio-word/pyproject.toml` and added regression + audit suites under `tests/word/`.
- **Windows MCP command resolver** (`src/mcp_win_stdio/core/command_resolver.py`) for `.cmd`/`.bat` script wrappers (e.g. `npx`, `npm`, `pnpm`, `yarn`, `uvx`) without enabling `shell=True`, applied consistently to `MCPProcess` (`server/process_pool.py`) and `ProcessSupervisor` (`core/hub/supervisor.py`), with regression tests in `tests/test_command_resolver.py`.

### Changed
- Upgraded all 18 gateway tool contracts, parameter schemas, error documentation, and interactive guide for TDQS 5/5 compliance; synchronized `search_tools` default (`25`), `parallel_execute` concurrency notes, and `delete_workflow` scope authorization docs.
- Updated `mws list` to display configured foreign MCP servers alongside built-in servers.
- Aligned all documentation, `docs/tools-reference.md`, `server.json`, `uv.lock`, and generated website catalogs (`capabilities.json`, `tools-catalog.json`, `release.json`) to `0.6.1` (**253** built-in child tools / **271** total).
- Added `[tool.hatch.build.targets.sdist]` excludes in root `pyproject.toml` to keep `website/node_modules`, build artifacts, and local scratch/articles directories out of the root sdist (resolves #20).

### Fixed
- Wrapped raw `httpcore.TimeoutException`, `httpcore.NetworkError`, `httpcore.ProtocolError`, and `httpcore.ProxyError` exceptions in `CIMDFetchError` inside `fetch_ssrf_safe_json()` (`core/tunnel_auth/cimd.py`), and stabilized `tests/test_tunnel_cimd.py` with `ThreadingHTTPServer` and explicit test timeouts for Windows CI.
- Updated `tests/test_audit_security_phase1.py` (`271` total, `131` safe, `140` mutating) and `tests/test_cli.py` (`word` = `30`).
- Added Windows registry availability guard (`Word.Application\CLSID`) to `tests/word/test_word_com_integration.py` so CI runners without Microsoft Word skip cleanly.

## [0.6.0] - 2026-12-19

### Security
- Implemented centralized invocation-time gateway authorization (`GatewayMCPServer.call_tool()` + `core/gateway_authorization.py`) with explicit policy declarations across all 18 gateway meta-tools, failing closed when policy or identity context is missing.
- Enforced independent workflow `project` / `global` scope policy (`ToolScopeFilter.check_workflow_scope()`, `authorize_workflow_scope()`, `get_visible_workflow_scopes()`): global workflow access requires an explicit `global` grant under restricted scopes, scoped `delete_workflow` requires an explicit `project` or `global` scope, `list_workflows(scope="all")` filters invisible scopes, `run_workflow` authorizes the resolved workflow scope before execution, and explicit `disallow_tools` rules targeting gateway tools are honored.
- Enforced atomic principal- and session-bound artifact ownership (`core/artifacts.py`) with 128-bit random handles (`secrets.token_hex(16)`), atomic link creation, and ownership verification prior to reads or access-time updates.
- Hardened `ProcessPool` lifecycle with operation leases, request tracking, and shutdown coordination (`_pending_acquisitions` + `_lifecycle_generation`) so queued startup waiters cannot spawn or register child processes after shutdown begins or returns.
- Added request-scoped principal and authentication context propagation in `TunnelAuthMiddleware` and tunnel auth providers.

### Fixed
- Normalized non-standard `{"type": "json", "data": ...}` blocks to standard MCP `{"type": "text", "text": ...}` blocks at the `GatewayMCPServer.call_tool()` boundary for `call_tool`, `parallel_execute`, and `run_workflow` so remote clients (including ChatGPT over `mws tunnel`) receive full payloads instead of `{}`.
- Validated explicit `server` arguments in `call_tool` before leasing: `server="mws"` returns a structured error directing agents to call gateway meta-tools directly, unknown servers list available names, and `ValueError` lease failures return structured errors instead of escaping as `UnexpectedToolError`.
- Added missing declared core dependencies (`httpx`, `httpcore`, `PyJWT`, `qrcode`) to the `sdk-min-compat` CI job in `.github/workflows/ci.yml`.
- Removed temporary diagnostic test `tests/test_tunnel_response_diagnostic.py` (superseded by `tests/test_tunnel_boundary_normalization.py`).

### Documentation
- Added [MWS Security Remediation RFC](docs/roadmap/mws-security-remediation-rfc.md) marked as Implemented with conformance notes and updated architecture documentation.

## [0.5.9] - 2026-12-19

### Changed
- Improved `mws` gateway instructions to list all available servers and capabilities cleanly with detailed agent guidance, without exposing internal process status (`active`/`inactive`) or server-origin labels (`builtin`/`foreign`/`plugin`).
- Simplified `list_servers` output to omit process status, PID, uptime, call count, and server type fields.
- Removed deprecated `get_active_sessions` MCP tool (now **18** gateway meta-tools; **261** total tools across the gateway and 11 server packages).
- Removed unused `requirements.txt` and `requirements-dev.txt` in favor of `pyproject.toml` + `uv.lock`, and scoped Dependabot `pip` updates to `/packages/*`.
- Removed local config/environment file paths from `db` and `ssh` server capability descriptions.
- Replaced `ssh.list_hosts` `keyPath` disclosure with a boolean `keyAuth` flag (matching `hasPassword`).
- Updated TOTP enrollment QR code rendering to use `qrcode`'s inverted Unicode half-block renderer (`print_ascii(invert=True)`), with automatic ASCII fallback for non-UTF-8 consoles.

### Fixed
- Fixed `StreamableHttpBridge._handle_call_tool()` silently dropping `{"type": "json", "data": ...}` content blocks and fixed mixed-content arrays (`text` + `json` + `image`) by normalizing each block individually.
- Fixed soft-failure JSON payloads (`success: false`, `ok: false`, `status: "error"`, non-empty `error` strings) not propagating as `isError: true`, ensuring `parallel_execute` and `run_workflow` properly skip dependent `depends_on` steps.
- Updated `tests/test_cli.py` and `tests/test_audit_security_phase1.py` tool count assertions to match the 18-tool gateway surface (261 total, 129 safe, 132 mutating).

## [0.5.8] - 2026-12-11

### Added
- Added bounded `parallel_execute` workflows with dependency-aware scheduling and request-multiplexed child-server transport.
- Added planning-only `plan_engineering_task` and evidence-validated `create_engineering_report` gateway tools.

### Changed
- Modularized MWS into the core gateway and 11 separately installable server packages, with aligned 0.5.8 package and registry metadata.
- Expanded gateway tool documentation and clarified the concurrency and authorization boundaries for parallel calls.

### Fixed
- Preserved complete database before-image values in durable audit records and improved handling of MySQL implicit-commit statements.
- Restored session-stacked tool fallback and preserved submitted SQL text for execution and audit correlation.
- Added the SQL parser dependency to the minimum-SDK CI smoke job.

## [0.5.7] - 2026-12-04

### Added
- Added the **Terminal MCP package** for session-isolated local command execution across supported shells, with workspace aliases and administrator-configurable allowed roots.
- Added OAuth 2.0 Authorization Code + PKCE authentication for remote tunnels, including persistent authorization state and MCP resource-bound tokens.
- Added optional TOTP-based multi-factor authentication with enrollment and policy controls, alongside the host-owner approval PIN.
- Added OAuth Client ID Metadata Document (CIMD) support for clients that publish their metadata at a stable HTTPS URL, including discovery metadata and `private_key_jwt` client authentication.
- Added support for custom OAuth issuer domains.
- Added database SQL-file execution and expanded Excel/database batch and multi-table synchronization workflows.

### Changed
- Standardized gateway context injection and MCP tool schemas/descriptions to make session-scoped and stacked context behavior explicit.
- Updated Python support to **Python 3.11+**, with CI coverage for Python 3.11 through 3.15.
- Expanded the suite to **12 distributions**: the core gateway and 11 built-in server packages.
- Improved TSC watcher shutdown by joining watcher threads and closing compiler output pipes during stop and cleanup.
- Updated documentation and CI workflows for the expanded package suite and current security controls.

### Security
- Hardened Windows file and directory permissions, including NTFS DACL protections and symlink/junction checks.
- Hardened OAuth state persistence and token-to-resource binding; protected persisted MFA state and sensitive values in logs/context summaries.
- Improved SSH host-key handling, dependency security, and GitHub Actions workflow permissions.
- Fixed a Windows concurrency race during lock-file initialization by serializing lock-file hardening and first-byte creation under the OS lock.

### Compatibility
- Python 3.10 is no longer supported. Use Python 3.11 or newer.
