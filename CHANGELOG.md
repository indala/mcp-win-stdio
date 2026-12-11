# Changelog

All notable changes to MWS are documented here.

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
