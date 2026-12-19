# Changelog

All notable changes to MWS are documented here.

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
