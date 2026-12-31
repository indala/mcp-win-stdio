# Complete MCP Servers & Tools Reference

This file is the canonical inventory of built-in child servers and their tools. The website catalog and generated tool counts are derived from this reference. The Unified Gateway (`mws server`) exposes a separate discovery and execution interface, and user-configured foreign MCP proxies (`~/.mcp-win-stdio/foreign_mcp.json`) are proxied on demand alongside the built-in servers.

You do not need to load every child-tool schema at once. Start with `list_servers` or `search_tools`, inspect a matching tool with `describe_tool`, then call it through `call_tool`. Gateway tools are separate from child-server tools and tools provided by foreign MCPs.

---

## 🧭 Engineering Task Planning

`plan_engineering_task(task, project_path?, max_tools_per_stage?)` classifies an engineering objective, maps investigation stages to installed MCP servers, and returns ranked tool recommendations with dependencies and safety boundaries. It is planning-only: it does not execute child tools, run commands, modify files, or access databases. The optional project path is recorded as scope context only; it does not change the active workspace.

Start with this tool for cross-layer audits, bug investigations, security/performance reviews, feature design, and test-coverage planning. Unclassified requests return `needs_clarification` rather than silently guessing an intent. Every ready plan includes a `plan_id` for traceability. Review the plan, then discover exact schemas and execute approved operations separately through `call_tool` with an explicit server and tool.

`create_engineering_report(task, project_path, intent?, plan_id?, planned_stage_ids?, evidence?, findings?, test_results?, unresolved_questions?)` accepts agent-collected evidence and writes paired Markdown/JSON files beneath `.mws/reports/engineering/`. Planned stage IDs can be included so evidence is checked against the selected plan. Evidence source references must be existing project-relative files with valid line ranges. Findings must link to submitted evidence IDs. Test outcomes are recorded separately from tool observations. The report explicitly marks submitted evidence as not independently verified; this tool does not execute tests or investigation steps.

## 📦 Package Summary

| Package | Standalone PyPI Distribution | Tools | Domain |
| :--- | :--- | :---: | :--- |
| **mws Server / Hub** | `mcp-win-stdio` | 18 (gateway) | On-demand dynamic tool router, engineering planner, evidence reporting, workflow engine, and tunnel bridge |
| **Git & GitHub** | `mcp-win-stdio-git` | 46 | Local repository operations, bookmarks, diffs, and GitHub CLI workflows |
| **Excel** | `mcp-win-stdio-excel` | 45 | Pandas querying, cell formatting, formulas, fuzzy reconciliation, live desktop COM automation |
| **Database** | `mcp-win-stdio-db` | 37 | PostgreSQL & MySQL connection pooling, schema diffs, index audits, safe queries |
| **SSH** | `mcp-win-stdio-ssh` | 34 | Multi-host connection pool, PTY terminal sessions, background jobs, SFTP |
| **Word** | `mcp-win-stdio-word` | 30 | Multi-unit geometry, typography, tables, stable anchors, run-preserving edits, atomic transactions, template filling, COM PDF export |
| **Explorer** | `mcp-win-stdio-explorer` | 25 | Token-safe navigation, code intelligence, project dependency graph, safe multi-file refactoring |
| **TypeScript** | `mcp-win-stdio-tsc` | 12 | In-memory diagnostic cache, multi-project watchers, actionable diagnostic fixes |
| **RAG** | `mcp-win-stdio-rag` | 11 | Web crawling, local & remote repository indexing, hybrid BM25 + TF-IDF search |
| **Excel & DB** | `mcp-win-stdio-excel-db` | 11 | Out-of-band DB-to-Excel streaming, chunked upserts, cross-source joins |
| **Arch** | `mcp-win-stdio-arch` | 5 | Vertical full-stack blueprint flowcharts, execution tracing, ERD diagrams |
| **Terminal** | `mcp-win-stdio-terminal` | 11 | Session-isolated command execution, workspace aliases, and managed persistent process sessions |

---

## 🛠️ Detailed Tool Breakdown by Server

### 1. Git & GitHub MCP (`mcp-win-stdio-git`) — 46 Tools
* **Local Git Management**: `git_init`, `git_remote`, `git_restore`, `use_repo`, `list_repos`, `add_repo`, `remove_repo`, `rename_alias`, `git_status`, `git_diff`, `git_log`, `git_commit`, `git_branch`, `git_stash`, `git_sync`, `git_blame`, `git_reset`, `git_tag`, `git_grep`, `git_worktree`, `git_config`, `git_conflict_resolve`, `git_cherry_pick`, `git_clean_untracked`.
* **GitHub CLI Integration (`gh`)**: `gh_auth_status`, `gh_switch_account`, `gh_pr_list`, `gh_pr_view`, `gh_pr_diff`, `gh_pr_checkout`, `gh_pr_action`, `gh_pr_checks`, `gh_pr_review_comments`, `gh_release_list`, `gh_release_create`, `gh_issue_list`, `gh_issue_view`, `gh_issue_create`, `gh_issue_comment`, `gh_run_status`, `gh_gist_create`, `gh_search`, `gh_api`.
* **Composite Workflows**:
  * `repo_overview`: Consolidated repository overview combining branch state, commit ahead/behind, open pull request, and active GitHub Actions runs.
  * `pr_quickstart`: Stage, commit, push, and open PR in one turn.
  * `issue_start_work`: Fetches issue metadata and branches cleanly to `feature/<id>-<slug>`.

### 2. Polyglot Database MCP (`mcp-win-stdio-db`) — 37 Tools
* **Schema & Inspection**: `list_connections`, `use_database`, `list_databases`, `list_schemas`, `describe_table` (automatic cross-schema resolution), `get_table_ddl`, `schema_overview`, `compact_schema_overview`, `get_table_sample`, `search_schema`, `generate_erd`.
* **Execution & Diagnostics**: `read_query` (hardened read-only execution with lexical/token SQL validation and database-level transaction limits), `execute_query` (transactional DDL/DML with destructive-DDL confirmation and before-image DML undo), `execute_sql_file` (bounded `.sql` migration/script execution directly from disk via `execute_query` safety guardrails), `explain_query`, `undo_query`, `get_database_stats`, `analyze_table_indexes`, `compare_schemas` (structural diff with migration SQL), `audit_database_health` (unindexed foreign keys, dead tuples, table bloat), `list_slow_queries`, `get_locks`, `diff_data`.
* **Connection & DBA Operations**: `add_connection`, `edit_connection`, `remove_connection`, `test_connection`, `create_database`, `drop_database` (safety confirmation required), `clone_database` (instant template clone on PostgreSQL), `terminate_connections`, `list_active_queries`, `get_audit_log`.
* **Streaming Utilities**: `dump_database` (`pg_dump`/`mysqldump`), `restore_database` (`psql`/`mysql`), `export_table`, `import_csv`.

### 3. Excel MCP (`mcp-win-stdio-excel`) — 45 Tools
* **Pandas Querying & Analysis**: `get_workbook_info`, `preview_sheet`, `query_rows`, `read_range`, `get_column_values`, `compare_column_values`, `summarize_column`, `search_text`, `profile_sheet`, `query_excel_sql`.
* **Reconciliation & Merging**: `analyze_reconciliation_keys`, `reconcile_and_merge` (RapidFuzz fuzzy joins with 3-tab audit workbook).
* **OpenPyXL Editing & Formatting**: `create_workbook`, `append_rows`, `add_sheet`, `rename_sheet`, `delete_sheet`, `update_cells`, `write_range`, `batch_update_sheets`, `format_cells`, `get_cell_formatting`, `apply_conditional_formatting`, `set_sheet_layout_and_freeze`, `clean_and_deduplicate_sheet`, `transform_sheet_data`, `export_transformed_workbook`, `audit_formulas`, `search_and_replace_cells`, `create_table`, `list_tables`, `insert_column`, `delete_column`, `insert_rows`, `delete_rows`, `merge_cells`, `diff_workbooks`, `create_chart`, `export_to_csv`, `export_to_json`.
* **Native Windows COM Automation**: `recalculate_and_save`, `export_to_pdf`, `refresh_data_and_pivots`, `run_vba_macro`, `get_active_excel_window`.

### 4. Multi-SSH MCP (`mcp-win-stdio-ssh`) — 34 Tools
* **Host Management**: `list_hosts`, `use_host`, `add_host`, `remove_host`, `test_host`, `list_active_connections`, `disconnect_host`, `ssh_system_overview`.
* **Execution & Interactive Shells**: `ssh_exec`, `ssh_exec_sudo`, `ssh_exec_script`, `ssh_exec_background`, `ssh_check_job`, `ssh_kill_job`, `ssh_pty_start`, `ssh_pty_send`, `ssh_pty_read`, `ssh_list_pty_sessions`, `ssh_pty_close`.
* **Remote Service & Package Management**: `ssh_list_packages`, `ssh_list_services`, `ssh_service_action` (start, stop, restart systemd units), `ssh_tail_logs`, `ssh_list_processes`.
* **SFTP & Port Forwarding**: `sftp_list_dir`, `sftp_read_file`, `sftp_write_file`, `sftp_stat`, `sftp_upload`, `sftp_download`, `sftp_remove`, `ssh_tunnel_open`, `ssh_tunnel_list`, `ssh_tunnel_close`.

### 5. Word MCP (`mcp-win-stdio-word`) — 30 Tools
* **Geometry & Layout**: `get_document_layout` (margins in inches, cm, mm, pt, orientation, section breaks), `get_paragraph_spacing_and_indentation`.
* **Typography & Styles**: `get_document_typography` (font names, point sizes, hex colors).
* **Images & Tables**: `get_document_images` (inline vs anchored floating graphics, dimensions, placement), `get_document_tables`, `insert_table`, `insert_image`.
* **Document Authoring**: `create_document`, `add_paragraph`, `add_heading`, `fill_template` (placeholder substitution), `replace_text`, `edit_paragraph`.
* **Precision Editing & Transactions (v2)**: `inspect_document`, `find_text`, `format_paragraph`, `format_text_range`, `replace_text_range`, `insert_paragraph_at`, `delete_paragraph`, `move_paragraphs`, `edit_hyperlink`, `apply_document_edits`.
* **Inspection & Conversion**: `read_word_document`, `search_word_document`, `get_document_outline`, `get_document_metadata`, `get_headers_and_footers`, `inspect_revisions_and_comments`, `export_to_pdf` (Word COM automation).

### 6. Workspace Explorer MCP (`mcp-win-stdio-explorer`) — 25 Tools
* **Token-Safe Directory Navigation**: `list_dir`, `get_directory_tree` (collapses heavy dependencies like `node_modules`, `.next`, `dist`, `.git`), `workspace_summary`, `export_tree_to_file`.
* **Fast Search**: `find_files` (glob matching), `fuzzy_find` (RapidFuzz typo-tolerant filename searching), `grep_search` (in-file regex grep with context windows).
* **Code Intelligence**: `get_code_outline` (AST extraction of Python classes/functions and JS/TS signatures), `get_file_info`, `find_symbol`, `get_code_stats`, `find_duplicate_files`.
* **Content Access**: `read_file` (windowed line slicing with binary protection), `read_head_tail`.
* **File Authoring (Mutating)**: `replace_in_file` (exact contiguous text replacement), `write_file` (file creation, overwrite, or append at the supplied host path).
* **Structured Replacement (Mutating)**: `replace_text` (find and replace text or multi-line sentences across files, with preview diffs by default), `replace_symbol` (AST-aware replacement of Python and TypeScript/JavaScript declarations, with syntax validation and preview diffs by default).
* **Project Graph & Refactoring**: `get_imports` (resolve static and dynamic imports), `get_dependents` (find files importing a target), `find_references` (locate symbol references), `edit_files` (atomic multi-file targeted edits with unified diffs), `move_path` (move files/directories and update relative TS/JS imports), `delete_path` (dependency-aware deletion), `rename_symbol` (atomic cross-file symbol rename). Mutating operations default to preview/dry-run where supported.

Explorer file tools accept explicit host paths; the active workspace context is not an allowed-root boundary. Do not treat it as a filesystem sandbox.

### 7. TypeScript Diagnostic Watcher MCP (`mcp-win-stdio-tsc`) — 12 Tools
* **Dynamic Multi-Project Registry**: `list_projects`, `use_project`, `add_project`, `remove_project`.
* **Cached Diagnostic Querying**: `get_tsc_errors` (in-memory diagnostic cache), `get_file_errors`, `get_error_summary`, `get_error_category_breakdown`, `suggest_error_fixes`.
* **Compiler Watchers**: `list_watched_projects`, `watch_project`, `restart_tsc_watcher`.

### 8. RAG Knowledge Base MCP (`mcp-win-stdio-rag`) — 11 Tools
* **Ingestion & Crawling**: `crawl_and_index_url` (crawls documentation and extracts content), `index_local_codebase`, `index_remote_repo`.
* **Hybrid Search & Retrieval**: `query_knowledge_base` (hybrid BM25 + TF-IDF semantic retrieval), `find_related_chunks`, `get_chunk_context`, `get_knowledge_tree`.
* **Lifecycle & Maintenance**: `list_rag_collections`, `rag_status`, `delete_rag_collection`, `prune_rag_cache`.

### 9. Excel & DB Pipeline MCP (`mcp-win-stdio-excel-db`) — 11 Tools
* **Out-of-Band Streaming**: `db_to_excel_stream` (streams large database result sets directly to Excel without loading rows into the LLM context window).
* **Chunked Batch Upserting**: `excel_to_db_upsert` (bulk-inserts Excel data into PostgreSQL or MySQL with validation).
* **Federated Cross-Joins**: `query_unified_sources` (in-memory SQLite join across an SQL database table and an Excel sheet).
* **Master Reconciliation**: `reconcile_db_vs_excel`, `compare_master_datasets`, `generate_master_migration_plan`, `sync_master_to_db`, `generate_multi_table_migration_plan`, `sync_multi_table_to_db`, `py_template_pipeline`, `db_to_excel_template`.

### 10. Architecture Knowledge Graph MCP (`mcp-win-stdio-arch`) — 5 Tools
* **Blueprint Generation**: `blueprint_feature` (generates full-stack vertical feature flowcharts across UI, API, and database layers).
* **Tracing & Blast-Radius**: `blueprint_trace` (traces entry points through service layers down to database entities), `blueprint_impact` (dependency impact analysis for proposed refactors).
* **Diagramming & Auditing**: `blueprint_erd` (generates entity-relationship diagrams from schema models), `blueprint_audit` (audits workspace architecture health and cross-layer mismatches).

### 11. Workspace Terminal MCP (`mcp-win-stdio-terminal`) — 11 Tools
* **Session & Alias Management**: `terminal_configure` (persistent shell/workspace/environment configuration), `terminal_workspace_add`, `terminal_workspace_list`, `terminal_workspace_remove`, `terminal_workspace_select`.
* **Foreground Execution**: `terminal_run` for bounded foreground commands and multi-step execution across supported shells.
* **Managed Process Sessions**: `terminal_start` (launch a persistent process and return its process ID), `terminal_read` (read incremental stdout/stderr using byte cursors), `terminal_write` (send stdin, EOF, or supported interrupt signals), `terminal_status` (inspect process state and exit information), `terminal_stop` (terminate a process and its descendants).
