# mcp-win-stdio

mcp-name: io.github.indala/mcp-win-stdio

**A unified, on-demand MCP gateway for managing and using multiple MCP servers across AI development environments.**

[![PyPI Version](https://img.shields.io/pypi/v/mcp-win-stdio.svg)](https://pypi.org/project/mcp-win-stdio/)
[![Python: 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-blue.svg)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/indala/mcp-win-stdio/blob/main/LICENSE)

`mcp-win-stdio` (`mws`) is a Windows-focused Model Context Protocol (MCP) gateway, server suite, and CLI package manager that brings built-in and third-party MCP servers together behind a single centralized interface.

It is built for developers and teams who use AI coding assistants and desktop/web agents (such as Claude, ChatGPT, Gemini, Cursor, Windsurf, Kiro, OpenCode, and GitHub Copilot) and want one consistent way to discover, configure, isolate, and govern local MCP capabilities.

## Choose Your Path

| If you want to... | Start here |
| :--- | :--- |
| Connect a local AI client to MWS | Install the core package and the server packages you need, then run `mws guide <client>` for that client's configuration. |
| Find or install a built-in server | Use `mws list` to see available servers and `mws install <server>` to install one. |
| Connect a web or remote client | Start with `mws tunnel --auth oauth`. Remote access defaults to `read_only`; see the [tunnel guide](./docs/tunnel-and-remote-access.md). |
| Understand the available tools | Browse the [tools reference](./docs/tools-reference.md) or the [documentation index](./docs/README.md). |

## Quick Start: Local Gateway

Install the gateway and one example server, check the environment, then print setup instructions for your client:

```powershell
pip install mcp-win-stdio mcp-win-stdio-explorer
mws doctor
mws guide copilot
```

Add the generated snippet to your client and restart it. Replace `copilot` with another supported client name as needed; `mws guide` prints configuration without editing client files.

### Why MWS?

- **Reduce tool bloat:** Expose a compact gateway surface so agents discover and invoke only the tools they need, instead of loading every server's full tool catalog into context upfront.
- **One configuration hub:** Manage server registries, database/SSH/project settings, and foreign MCP definitions in one place (`~/.mcp-win-stdio/` and `./.mws/`).
- **Cross-client integration:** Use the same local MWS installation across multiple AI IDEs, CLI agents, and web clients via `mws guide` and `mws tunnel`.
- **On-demand execution:** Spawn child MCP servers lazily when called, pool active processes, and stop idle or unneeded servers on demand.
- **Built-in and foreign MCP support:** Run MWS-provided servers alongside compatible external stdio MCP servers (`npx`, `uvx`, `node`, `python`) and custom local plugins.
- **Centralized management:** Install, update, inspect, diagnose, and uninstall packages through the `mws` CLI.
- **Security controls:** Enforce `read_only` / `read_write` permission ceilings, server/tool scope filters, session-isolated context, secret redaction, and authenticated remote access with OAuth 2.0 PKCE + optional TOTP MFA.

---

## What Problem Does MWS Solve?

1. **MCP tool bloat:** Connecting many MCP servers directly to an AI client floods the model's context window with hundreds of tool schemas on every turn. MWS keeps the upfront surface small (`mws server`) and resolves schemas only when an agent searches for or describes a tool.
2. **Repeated MCP configuration across AI clients:** Instead of duplicating server commands, paths, and credentials across Claude Desktop, Cursor, Gemini CLI, Windsurf, and Kiro, you configure MWS once and point each client to `mws server`.
3. **Difficult server lifecycle management:** Separate stdio servers stay running or fail silently across clients. MWS pools child processes, tracks live PIDs/idle times, reaps idle servers, and manages graceful process cleanup internally with Windows Job Object process-tree termination.
4. **Managing credentials and environment variables:** MWS keeps connection profiles, SSH hosts, and foreign MCP environment maps inside `~/.mcp-win-stdio/` and `./.mws/` rather than scattering secrets across client JSON files.
5. **Lack of centralized control over local MCP servers:** Local-first execution, permission ceilings (`read_only` default on remote tunnels), granular `ToolScopeFilter` rules, and audit logging sit in one enforcement layer before any child tool runs.

---

## How MWS Works

MWS separates **gateway orchestration** from **child-server execution**. Your AI client connects only to `mws`—never independently to every child server.

```text
+-----------------------------------------------------------------------+
|                              AI Clients                               |
|     ChatGPT  ·  Claude  ·  Gemini  ·  Cursor  ·  Windsurf  ·  Kiro    |
+-----------------------------------+-----------------------------------+
                                    |
                    stdio (local) or StreamableHTTP (tunnel)
                                    v
+-----------------------------------------------------------------------+
|                         MWS Unified Gateway                           |
|   • On-demand discovery (list_servers, search_tools, describe_tool)   |
|   • Lazy child-process pooling & Windows Job Object cleanup           |
|   • Session-isolated SessionContext & Workspace Aliases               |
|   • Permission ceilings, ToolScopeFilter, & secret redaction          |
+-----------------+-----------------------------------+-----------------+
                  |                                   |
     stdio (lazy) v                                   v stdio (lazy)
+-----------------------------------+ +---------------------------------+
|      Built-in MCP Servers         | |      Foreign MCP Servers        |
|  terminal · git · db · explorer   | |  User-configured external MCPs  |
|  excel · word · ssh · tsc · rag   | |  (~/.mcp-win-stdio/             |
|  excel-db · arch                  | |   foreign_mcp.json & plugins/)  |
+-----------------------------------+ +---------------------------------+
```

- **Gateway architecture:** `mws server` exposes 19 gateway meta-tools (`list_servers`, `search_tools`, `describe_tool`, `plan_engineering_task`, `create_engineering_report`, `call_tool`, `manage_context`, `get_active_sessions`, `read_artifact`, `list_workflows`, `save_workflow`, `run_workflow`, `delete_workflow`, `parallel_execute`, plus MCP resource and prompt proxies).
- **Bounded parallel execution:** `parallel_execute` runs up to 32 independent or dependency-linked child calls through the existing DAG scheduler. Independent cross-server calls can overlap; same-server calls overlap only for explicitly audited parallel-safe tools. Unknown tools remain serialized. Every child call passes through the normal gateway permission, scope, and session-context checks.
- **Intent-based engineering planning:** `plan_engineering_task` turns a natural-language audit, investigation, feature, security, performance, or testing objective into a staged plan grounded in installed server capabilities. It is planning-only and never executes child tools. `create_engineering_report` validates agent-collected evidence, project-relative source references, linked findings, test outcomes, and unresolved questions, then writes durable Markdown and JSON reports under `.mws/reports/engineering/`.
- **On-demand discovery and execution:** Tool schemas are cached cleanly and queried with `search_tools` / `describe_tool`. Child servers are spawned on demand when `call_tool` or capability proxies target them.
- **Child servers remain separate:** Each built-in or foreign server runs in its own isolated stdio subprocess and can also be launched directly with `mws run <server>`.
- **Session-isolated context:** `SessionContext` stores active database connections, SSH hosts, workbooks, Terminal shell/env settings, and Workspace Aliases per transport session—never in child-server globals.

---

## Installation

### Prerequisites

- **OS:** Windows 10 / 11 (primary target; selected servers such as Terminal also support POSIX shells)
- **Python:** 3.11 or newer (tested through Python 3.15)
- **Optional external tools depending on servers used:** Microsoft Excel / Word (for Office COM features), `git` / `gh` (for Git & GitHub), OpenSSH client (for SSH), Node.js / `tsc` (for TypeScript watcher), `cloudflared` or `ngrok` (for remote tunnels)

### Install MWS

Install the core gateway and CLI orchestrator:

```powershell
pip install mcp-win-stdio
```

Install individual built-in servers as needed (each standalone package also installs `mcp-win-stdio`):

```powershell
pip install mcp-win-stdio-terminal mcp-win-stdio-git mcp-win-stdio-explorer
```

Or install the full built-in suite:

```powershell
pip install "mcp-win-stdio[all]"
```

For local development from source:

```powershell
git clone https://github.com/indala/mcp-win-stdio.git
cd mcp-win-stdio
pip install -e .
```

### Verify Installation & Initial Setup

Run diagnostics (and optionally fix Windows User `PATH` so `mws` is available everywhere):

```powershell
mws doctor
mws doctor --fix-path
```

Inspect readiness or open the interactive configuration hub:

```powershell
mws status
mws config
```

---

## Update and Uninstall

### Updating (`mws update`)

```powershell
mws update           # Check PyPI and upgrade core mcp-win-stdio
mws update all       # Upgrade core + installed built-in server packages
mws update terminal  # Upgrade a specific server package
```

- **What changes:** Installs newer versions of the selected `mcp-win-stdio*` Python packages from PyPI.
- **What is preserved:** Your `~/.mcp-win-stdio/` configuration, `foreign_mcp.json`, saved OAuth/MFA state, custom plugins, and project-local `./.mws/` files are preserved.

### Uninstalling (`mws uninstall`)

```powershell
mws uninstall terminal  # Remove a single built-in server package
mws uninstall all       # Remove all installed standalone server packages
mws uninstall self      # Atomically uninstall all mcp-win-stdio* packages
```

- **What changes:** Removes the selected Python package distributions from your Python environment.
- **What is preserved:** User configuration and state directories (`~/.mcp-win-stdio/` and `./.mws/`) are not deleted automatically, so your configs and keys are not lost by accident.

---

## CLI Command Reference

`mws` follows a non-invasive philosophy: it does not edit your AI client's configuration files behind your back.

| Command | Description |
| :--- | :--- |
| `mws server` | Run the unified on-demand MCP gateway |
| `mws guide` | Generate setup instructions and configuration snippets for AI clients |
| `mws run` | Launch an individual MCP server over stdio |
| `mws config` | Manage hierarchical configuration and the MWS hub (`cfg`, `configure`) |
| `mws doctor` | Check system health, dependencies, COM readiness, and `PATH` |
| `mws list` | Show built-in servers and custom plugins with install status |
| `mws status` | Inspect environment readiness without modifying files |
| `mws update` | Update MWS or individual server packages from PyPI (`upgrade`) |
| `mws install` | Install standalone MCP server packages from PyPI |
| `mws uninstall` | Uninstall MCP server packages (or `self` for full suite removal) |
| `mws workflow` | Manage and execute composite workflows (`wf`) |
| `mws hub` | Manage and operate the background MCP Hub orchestrator |
| `mws tunnel` | Expose local MWS capabilities through `cloudflare`, `ngrok`, or `direct` |
| `mws mcp` | Manage foreign MCP server configurations (`foreign`) |

**Common options & subcommands:**
- `mws server [list [-v|--verbose] [-r|--refresh] | doctor | guide | stop [server]]` with `--allow-servers`, `--disallow-servers`, `--allow-tools`, `--disallow-tools`
- `mws run <server> [--env-file PATH]` · `mws doctor [--fix-path] [-y|--yes]` · `<server> <command>` shorthand (e.g. `mws git guide`)
- `mws config [view | get <key> | set <key> <value> | enable <domain> | disable <domain>] [-w|--workspace | --global]` (domains include `gateway` and built-in servers)
- `mws workflow [list | run <name> [--params JSON] | view <name> | delete <name>]`
- `mws hub [start | status | stop | restart]` (configured via `hub.yaml` / `hub.json`, `MWS_HUB_CONFIG`, and `MWS_HTTP_AUTH_TOKEN`)
- `mws mcp add [name] [--command BIN --args ... --env KEY=VALUE --cwd DIR --desc TEXT | --json JSON]`
- `mws tunnel mfa [enroll [--account NAME --issuer NAME] | status [--json] | regenerate-codes | reset --reason REASON]`

---

## Built-in MCP Servers

For full parameter schemas and examples, see [Complete MCP Servers & Tools Reference](https://github.com/indala/mcp-win-stdio/blob/main/docs/tools-reference.md).

### Workspace Terminal (`mcp-win-stdio-terminal`)
- **Purpose & problem solved:** Runs bounded foreground commands and multi-step pipelines locally without leaking state across agents or leaving orphan processes behind on Windows.
- **Capabilities & tools:** `terminal_configure`, `terminal_run`, `terminal_workspace_add`, `terminal_workspace_list`, `terminal_workspace_remove`, `terminal_workspace_select`.
- **Configuration & limitations:** Supports `powershell`, `pwsh`, `cmd`, `bash` (Git Bash), and `wsl` (`sh`/`zsh` on POSIX). Each `terminal_run` runs in a fresh subprocess (`cd` and shell variables do not persist between separate calls; use `steps` for sequential commands). Enforces `MWS_TERMINAL_ALLOWED_ROOTS`, `max_output_bytes` (default 64 KiB, max 1 MiB) with explicit truncation metadata, and `timeout_seconds` (default 120s, max 600s). Blocked in `read_only` mode (except `terminal_workspace_list`) and on `--auth none` tunnels.

### Git & GitHub (`mcp-win-stdio-git`)
- **Purpose & problem solved:** Combines local repository state management and GitHub CLI (`gh`) workflows under named repository aliases.
- **Capabilities & tools:** 46 tools covering `add_repo`, `use_repo`, `list_repos`, `remove_repo`, `rename_alias`, `repo_overview`, `git_init`, `git_status`, `git_diff`, `git_commit`, `git_branch`, `git_stash`, `git_sync`, `git_worktree`, `git_conflict_resolve`, `issue_start_work`, `pr_quickstart`, and `gh_*` (PRs, issues, releases, gists, Actions runs, auth/account switching).
- **Requirements:** `git` on `PATH`; `gh` CLI authenticated for `gh_*` tools.

### Workspace Explorer (`mcp-win-stdio-explorer`)
- **Purpose & problem solved:** Provides token-safe repository navigation, search, and targeted file edits without reading whole large trees or binaries into context.
- **Capabilities & tools:** 16 tools: `workspace_summary`, `get_directory_tree`, `list_dir`, `find_files`, `fuzzy_find`, `grep_search`, `find_symbol`, `get_code_outline`, `get_code_stats`, `get_file_info`, `find_duplicate_files`, `read_file`, `read_head_tail`, `replace_in_file`, `write_file`, `export_tree_to_file`.
- **Configuration:** Respects `.gitignore` and collapses heavy dependency directories.

### Polyglot Database (`mcp-win-stdio-db`)
- **Purpose & problem solved:** Manages multiple PostgreSQL and MySQL connections with lexical read/write separation and schema diagnostics.
- **Capabilities & tools:** 37 tools including `add_connection`, `use_database`, `list_connections`, `test_connection`, `read_query`, `execute_query`, `execute_sql_file`, `explain_query`, `schema_overview`, `compact_schema_overview`, `describe_table`, `get_table_ddl`, `compare_schemas`, `diff_data`, `analyze_table_indexes`, `list_slow_queries`, `get_locks`, `generate_erd`, `dump_database`, `restore_database`, `import_csv`, `export_table`, `undo_query`, and `get_audit_log`.
- **Configuration:** Connections are configured via `mws config db` or `add_connection`.

### Excel (`mcp-win-stdio-excel`)
- **Purpose & problem solved:** Enables programmatic spreadsheet inspection, SQL/Pandas querying, fuzzy reconciliation, and formatting/PDF export.
- **Capabilities & tools:** 45 tools including `create_workbook`, `get_workbook_info`, `preview_sheet`, `read_range`, `write_range`, `update_cells`, `append_rows`, `query_rows`, `query_excel_sql`, `reconcile_and_merge`, `analyze_reconciliation_keys`, `diff_workbooks`, `create_table`, `create_chart`, `format_cells`, `apply_conditional_formatting`, `audit_formulas`, `export_to_csv`, `export_to_json`, `export_to_pdf`, `recalculate_and_save`, and `run_vba_macro`.
- **Requirements:** `openpyxl`/`pandas` work cross-platform; COM-backed tools (`get_active_excel_window`, COM PDF export, VBA macro execution, recalculation) require Microsoft Excel on Windows.

### Word (`mcp-win-stdio-word`)
- **Purpose & problem solved:** Automates structured `.docx` creation, layout/typography inspection, template filling, and PDF conversion.
- **Capabilities & tools:** 20 tools including `create_document`, `read_word_document`, `get_document_metadata`, `get_document_outline`, `get_document_layout`, `get_document_typography`, `get_document_tables`, `get_document_images`, `get_headers_and_footers`, `get_paragraph_spacing_and_indentation`, `inspect_revisions_and_comments`, `add_heading`, `add_paragraph`, `edit_paragraph`, `insert_table`, `insert_image`, `replace_text`, `search_word_document`, `fill_template`, and `export_to_pdf`.
- **Requirements:** `export_to_pdf` uses Word COM automation on Windows when Microsoft Word is installed.

### Multi-SSH (`mcp-win-stdio-ssh`)
- **Purpose & problem solved:** Pools remote SSH/SFTP connections, discovers `~/.ssh/config`, and supports non-blocking background jobs and PTY sessions.
- **Capabilities & tools:** 34 tools including `add_host`, `use_host`, `list_hosts`, `test_host`, `disconnect_host`, `ssh_exec`, `ssh_exec_sudo`, `ssh_exec_script`, `ssh_exec_background`, `ssh_check_job`, `ssh_kill_job`, `ssh_pty_start`/`send`/`read`/`close`, `sftp_list_dir`, `sftp_read_file`, `sftp_write_file`, `sftp_upload`, `sftp_download`, `ssh_tunnel_open`/`close`/`list`, `ssh_service_action`, and `ssh_tail_logs`.
- **Security note:** Blocked on `--auth none` tunnels; `ssh_exec*` and mutating SFTP/service actions require `read_write` mode.

### TypeScript Diagnostic Watcher (`mcp-win-stdio-tsc`)
- **Purpose & problem solved:** Keeps background `tsc` watchers warm so agents query compiler errors instantaneously instead of re-running cold builds.
- **Capabilities & tools:** 12 tools: `add_project`, `use_project`, `list_projects`, `list_watched_projects`, `remove_project`, `watch_project`, `restart_tsc_watcher`, `get_tsc_errors`, `get_file_errors`, `get_error_summary`, `get_error_category_breakdown`, `suggest_error_fixes`.
- **Requirements:** Node.js and `tsc` available in the target project or on `PATH`.

### RAG (`mcp-win-stdio-rag`)
- **Purpose & problem solved:** Indexes local codebases, remote repositories, and crawled documentation URLs for hybrid BM25 + TF-IDF retrieval.
- **Capabilities & tools:** 11 tools: `index_local_codebase`, `index_remote_repo`, `crawl_and_index_url`, `query_knowledge_base`, `get_chunk_context`, `find_related_chunks`, `get_knowledge_tree`, `list_rag_collections`, `delete_rag_collection`, `prune_rag_cache`, `rag_status`.

### Excel & DB Power Engine (`mcp-win-stdio-excel-db`)
- **Purpose & problem solved:** Bridges spreadsheets and SQL databases with streaming transfers, cross-source queries, reconciliation, and migration planning.
- **Capabilities & tools:** 11 tools: `db_to_excel_stream`, `db_to_excel_template`, `excel_to_db_upsert`, `query_unified_sources`, `compare_master_datasets`, `reconcile_db_vs_excel`, `generate_master_migration_plan`, `generate_multi_table_migration_plan`, `sync_master_to_db`, `sync_multi_table_to_db`, `py_template_pipeline`.

### Architecture Knowledge Graph (`mcp-win-stdio-arch`)
- **Purpose & problem solved:** Builds structural blueprints, execution traces, ERDs, and blast-radius impact analyses across a codebase.
- **Capabilities & tools:** 5 tools: `blueprint_audit`, `blueprint_erd`, `blueprint_feature`, `blueprint_impact`, `blueprint_trace`.

---

## Foreign MCP Servers & Custom Plugins

### Foreign MCP Servers (`mws mcp`)

Register external stdio MCP servers (`npx`, `uvx`, `node`, `python`, etc.) so MWS discovers and proxies them alongside built-in servers:

```powershell
mws mcp view
mws mcp add filesystem --command npx --args -y @modelcontextprotocol/server-filesystem C:\projects
mws mcp edit filesystem
mws mcp enable filesystem
mws mcp disable filesystem
mws mcp remove filesystem
```

- **Configuration file:** `%USERPROFILE%\.mcp-win-stdio\foreign_mcp.json` using the standard `mcpServers` JSON structure (`command`, `args`, optional `env`, `cwd`, `description`, and `disabled`).
- **Validation & collision protection:** `add` and `edit` spawn the server and verify `initialize` + `tools/list` before saving. Canonicalized name collisions with built-in servers, plugins, or existing foreign entries are rejected.
- **Gateway proxying & security:** Enabled foreign servers appear in `list_servers` and run via `call_tool`; child-process lifecycle is managed internally by MWS. Because MWS cannot statically classify third-party tools as read-only, foreign MCP tools are fail-closed in `read_only` mode and require `--mode read_write` (and authentication on tunnels).

### Custom Python Plugins

Drop standalone Python MCP scripts into `%USERPROFILE%\.mcp-win-stdio\plugins\my_plugin.py` to make them discoverable via `mws list`, runnable via `mws run my_plugin`, and proxied on demand by `mws server`.

---

## AI Client Setup

Generate client-specific snippets and inspect exact config paths without modifying files:

```powershell
mws guide            # Overview across supported clients
mws guide claude     # Claude Desktop
mws guide claudecode # Claude Code CLI
mws guide gemini     # Gemini CLI & Antigravity
mws guide openai     # ChatGPT Desktop & Codex (aliases: chatgpt, codex)
mws guide cursor     # Cursor
mws guide windsurf   # Windsurf
mws guide kiro       # Kiro
mws guide opencode   # OpenCode
mws guide copilot    # GitHub Copilot
```

For web-based clients (ChatGPT, Claude Web, Gemini Web) over HTTPS, use `mws tunnel`:

```powershell
mws tunnel                                   # Default: bearer auth + read_only (from config.json)
mws tunnel --auth oauth                      # OAuth 2.0 PKCE + PIN / TOTP MFA
mws tunnel --type ngrok --mode read_write    # ngrok with read_write enabled
mws tunnel --auth bearer                     # Ephemeral or --token bearer auth
```

See [Remote Access & Secure Tunneling Guide](https://github.com/indala/mcp-win-stdio/blob/main/docs/tunnel-and-remote-access.md) for Cloudflare, ngrok, and Direct HTTPS certificate setup.

---

## Security and Permissions

Full threat model and implementation details live in [Security Architecture & Defense-in-Depth](https://github.com/indala/mcp-win-stdio/blob/main/docs/security-architecture.md).

### Key Controls

- **Local-first architecture:** By default (`mws server`), MWS runs over local `stdio` with no open network ports.
- **Permission ceilings:** `read_only` permits only allowlisted read tools (`SAFE_READ_TOOLS`); `read_write` enables mutating tools and foreign MCP proxies. Remote tunnels default to `read_only`.
- **Granular scope filtering:** `ToolScopeFilter` (`--allow-servers`, `--disallow-servers`, `--allow-tools`, `--disallow-tools`) restricts exposed servers and tools on both `mws server` and `mws tunnel`.
- **Session isolation:** `SessionContext` isolates active database/SSH/workbook/Terminal settings and Workspace Aliases per transport session ID.
- **Environment & secret handling:** Configured Terminal `env` values, OAuth signing keys, TOTP secrets, and recovery codes are masked from context snapshots/summaries and audit logs (`~/.mcp-win-stdio/logs/audit.jsonl`). TOTP secrets are sealed with Windows DPAPI on Windows.
- **Tunnel authentication & MFA:** Supports OAuth 2.0 PKCE (`S256`) with terminal 6-digit Host-Owner Approval PIN and four MFA policies (`pin_only` default, `pin_or_totp`, `totp_required`, `pin_and_totp`). The three TOTP policies require an enrolled credential; `mws tunnel` guides first-time enrollment before starting the bridge. Enrollment, status, recovery-code regeneration, and reset are managed with `mws tunnel mfa`.

### Implementation Status & Honest Guarantees

- **Implemented & tested:** Gateway routing, lazy process pooling, Windows Job Object cleanup, `read_only` / `read_write` permission enforcement, `ToolScopeFilter`, `SessionContext` isolation, Terminal Workspace Aliases + `MWS_TERMINAL_ALLOWED_ROOTS`, OAuth 2.0 PKCE + PIN + TOTP MFA, and DCR state persistence across process restarts.
- **Requires configuration / environment:** `MWS_TERMINAL_ALLOWED_ROOTS` must be set by the administrator to restrict Terminal paths; Office COM tools require local Excel/Word; `cloudflare`/`ngrok` tunnels require the corresponding tunnel binary; first-time TOTP enrollment requires an interactive terminal and compatible authenticator app.
- **What MWS does NOT guarantee:**
  - MWS is **not** a kernel sandbox or VM: when `read_write` is enabled, local tools (`terminal_run`, `write_file`, `ssh_exec`) execute with the host user's OS privileges.
  - Secret redaction masks configured secret-named env vars and structured token patterns (`Bearer ...`, `KEY=val`, URI credentials); it does **not** guarantee detection of arbitrary unprefixed secrets printed to stdout.
  - Directory symlink/junction tests depend on OS privileges (`SeCreateSymbolicLinkPrivilege` on Windows when creating test symlinks).

---

## Configuration Reference

- **Global configuration directory (`~/.mcp-win-stdio/`):**
  - `config.json`: Global tunnel, hub, and server defaults
  - `foreign_mcp.json`: External stdio MCP server definitions (`mcpServers`)
  - `plugins/`: Custom standalone Python MCP scripts
  - `certs/`: Stored TLS certificates for `mws tunnel --type direct`
  - `tunnel_oauth_state.json` / `tunnel_mfa_state.json`: Persisted OAuth DCR/signing state and DPAPI-sealed TOTP MFA state
  - `logs/audit.jsonl`: Redacted JSONL audit log
- **Workspace configuration directory (`./.mws/`):**
  - Project-scoped overrides (`config.json`) and composite workflows (`./.mws/workflows/`)
- **Precedence:** CLI flags override workspace config (`./.mws/`), which overrides global config (`~/.mcp-win-stdio/`), which overrides built-in defaults.
- **Key environment variables:**
  - `MWS_TERMINAL_ALLOWED_ROOTS`: Semicolon- or `os.pathsep`-delimited allowed root directories for Terminal workspaces and aliases
  - `MWS_OAUTH_ISSUER`: Override OAuth issuer URL for tunnels
  - `MWS_OAUTH_STATE_FILE`: Custom path for persisted OAuth state
  - `MWS_HUB_CONFIG`: Custom path for `hub.yaml` / `hub.json` used by `mws hub`
  - `MWS_HTTP_AUTH_TOKEN`: Default bearer token env var for Hub HTTP transport

---

## Troubleshooting, FAQ & Contributing

- **`mws` command not found after `pip install`:** Run `python -m mcp_win_stdio.cli doctor --fix-path` and restart your terminal.
- **Child server fails or hangs:** Inspect with `mws doctor` and `get_active_sessions`. For manual local maintenance, use the administrative CLI command `mws server stop <server>`.
- **Why didn't `cd` persist across two `terminal_run` calls?** Each `terminal_run` runs in a fresh subprocess. Use `terminal_workspace_add` / `terminal_workspace_select` (or `terminal_run(..., workspace="alias")`) for repositories, and `steps` for short multi-command sequences.
- **Documentation & Governance:**
  - [Complete Tools Reference](https://github.com/indala/mcp-win-stdio/blob/main/docs/tools-reference.md)
  - [Tunnel & Remote Access Guide](https://github.com/indala/mcp-win-stdio/blob/main/docs/tunnel-and-remote-access.md)
  - [Security Architecture](https://github.com/indala/mcp-win-stdio/blob/main/docs/security-architecture.md)
  - [Contributing Guide](https://github.com/indala/mcp-win-stdio/blob/main/CONTRIBUTING.md)
  - [Security Policy](https://github.com/indala/mcp-win-stdio/blob/main/SECURITY.md)

## License

MIT License. Copyright (c) 2026 Mohan Kumar Indala.
