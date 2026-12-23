# MWS 0.6.1 Cross-Package Architecture & Decomposition Plan

## 1. Cross-Package Dependency & Responsibility Matrix (AST-Verified)

- **Child packages:** 11 (`arch`, `db`, `excel`, `excel-db`, `explorer`, `git`, `rag`, `ssh`, `terminal`, `tsc`, `word`)
- **Child → child cross-imports:** **0**
- **Core → child imports:** **1 lazy import** (`src/mcp_win_stdio/cli.py:1166` → `mcp_win_stdio.ssh.connection`)
- **All child packages declare** `mcp-win-stdio>=0.6.1` and resolve directly via editable/wheel installs without `sys.path` mutation.

| Responsibility | Authoritative Owner | Consumers |
| :--- | :--- | :--- |
| Atomic JSON persistence & cross-process advisory locks | `mcp_win_stdio.core.json_store` | `core/config.py`, `core/installer.py`, `core/updater.py`, `core/wizard.py`, `server/config.py`, `server/catalog.py`, `db`, `git`, `ssh`, `tsc` |
| System & workspace config paths/schemas | `mcp_win_stdio.core.config` | `db`, `excel-db`, `explorer`, `git`, `ssh`, `tsc`, core |
| Claude Desktop / Code CLI setup & removal | `mcp_win_stdio.core.installer` | `cli.py`, `excel/cli.py`, `explorer/cli.py` |
| Session context injection | `mcp_win_stdio.core.context` | Gateway tool dispatch (incl. scoped Explorer `path`/`search_path`) |
| Audit logging & Hub state | `mcp_win_stdio.core.audit`, `core.hub` | Gateway, `terminal` |
| Monorepo `sys.path` bootstrap | Opt-in via `MWS_MONOREPO_BOOTSTRAP=1` in `cli.py` | Source-checkout execution only |

## 2. Persistence Surface Classification

- **Strict atomic config stores (`strict=True` + lock/replace):** `foreign_mcp.json`, `db_connections.json`, `ssh_hosts.json`, `git_repos.json`, `tsc_projects.json`, Claude Desktop/CLI configs.
- **Rebuildable caches (`strict=False` + atomic write):** `server_cache.json`, `version_cache.json`, `server_custom.json` (read fallback logged, write atomic).
- **Non-config persistence (left domain-owned):** `core/artifacts.py`, `core/audit.py` (JSONL), `core/workflows.py`, `rag/store.py` (SQLite), `excel`/`excel_db` (`:memory:` SQLite), data export writers.

## 3. T5 Decomposition Roadmap (Next Phase)

1. **`src/mcp_win_stdio/cli.py` (4,894 lines)** — extract into `cli/` package keeping `cli.py` facade:
   - `client_setup.py` (Claude/Cursor/Codex/Windsurf setup & removal)
   - `project_config.py` (workspace/project auto-config)
   - `hub_commands.py` (Hub lifecycle)
   - `tunnel_commands.py` (cloudflared/ngrok/MFA/OAuth flows)
   - `foreign_commands.py` (foreign MCP CRUD)
   - `update_commands.py` (install/update/uninstall)
2. **`packages/mcp-win-stdio-db/.../db/server.py` (7,767 lines)**:
   - `config.py` (connection store + migration, reusing `core.json_store`)
   - `sql_safety.py` (sqlglot analysis & guards)
   - `audit.py` (mutation audit/undo)
   - `query.py` (read/write execution)
   - `dba.py` (create/drop/clone/dump/terminate)
3. **`packages/mcp-win-stdio-excel/.../excel/server.py` (3,971 lines)**:
   - Group pandas query, openpyxl styling/charts, RapidFuzz reconciliation, and COM automation helpers behind existing `server.py` tool decorators.

## 4. T7 Selective MCP Capability Rollout

- `mcp 2.3.0` `MCPServer.tool(..., annotations=ToolAnnotations(...))` is confirmed supported.
- Annotate `word` (30 tools) and `db` (37 tools) first with accurate `readOnlyHint`, `destructiveHint`, `idempotentHint`, and `openWorldHint` hints.
- Treat annotations and `Context.report_progress` strictly as client hints; gateway authorization and concurrency remain authoritative.

## 5. T8 Test Ownership Convention

- Keep root `tests/` with shared integration/security/gateway tests and package-focused suites (no 11 separate test harnesses required).
- Validate each of the 11 child packages via isolated import check before release.
