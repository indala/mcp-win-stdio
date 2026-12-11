# mcp-win-stdio-db

Unified Database Model Context Protocol (MCP) server for **PostgreSQL** and **MySQL** with multi-server in-memory pooling, sibling database auto-derivation, cross-schema resolution, and complete DBA operations.

Part of the **`mcp-win-stdio`** Windows-optimized suite.

## Quick Start

```powershell
pip install mcp-win-stdio-db
mws guide db
```

Add the generated configuration to your MCP client. `mws guide` prints setup snippets without editing client files.

---

## 🚀 Features (37 Tools)

- **Polyglot Database Engine**: Handles PostgreSQL (`psycopg2`) and MySQL (`pymysql`) transparently side-by-side.
- **Dynamic Config Management**: Persistently stored in `~/.mcp-win-stdio/db_connections.json`, shared between `db` and `excel-db`. No required environment variables!
- **Entity-Relationship Diagrams (`generate_erd`)**: Generates clean GitHub/Mermaid markdown ER diagrams from foreign key metadata.
- **Row-Level Data Diffing (`diff_data`)**: Compares data across tables, schemas, or connections with column-by-column diffs.
- **Performance & Lock Auditing (`list_slow_queries`, `get_locks`)**: Real-time blocking dependency trees and slow query analysis (`pg_stat_statements` / `performance_schema`).
- **Streaming Export & Batch Import (`export_table`, `import_csv`)**: Streams tables/queries to CSV, JSON, or TSV on disk, and safely batch imports CSVs with transaction dry-run simulation.
- **Database Health & Schema Diff**: Unindexed foreign keys, unused indexes, bloated tables with recommended SQL fixes (`audit_database_health`, `compare_schemas`).
- **In-Memory Connection Pooling**: Fast continuous queries with zero reconnection latency and persistent `use_database` sticky state.
- **Detailed Diagnostic Error Reporting**: Native error codes (e.g. 23503 FK violation, 23505 unique violation), offending constraint names, and suggestions.
- **DBA & Management Tools**: `create_database`, `drop_database` (with safety guard), `clone_database` (instant template clone), `terminate_connections`, `dump_database`, and `restore_database`.

---

## 🛠️ Included Tools (37 Tools)

1. `list_connections`: Lists all active and configured database connections.
2. `use_database`: Switches active connection or switches database on current server.
3. `add_connection`: Dynamically adds a new PostgreSQL or MySQL connection string at runtime.
4. `edit_connection`: Dynamically updates an existing connection URL, credentials, or alias name.
5. `remove_connection`: Removes a saved connection from persistent configuration.
6. `test_connection`: Verifies connectivity to an existing or ad-hoc database connection.
7. `list_databases`: Lists all databases on the active server.
8. `list_schemas`: Lists all schemas in the active PostgreSQL database.
9. `describe_table`: Detailed schema inspection (columns, nullability, PKs, FKs, indexes). Auto-resolves cross-schema tables in PostgreSQL.
10. `schema_overview`: Compact overview of all user tables and views.
11. `compact_schema_overview`: Ultra-compact one-liner per table: schema.table (col: type PK, col2: FK->ref).
12. `get_table_sample`: Returns sample rows and estimated row count with PII masking.
13. `search_schema`: Case-insensitive regex search for table, view, or column names.
14. `get_table_ddl`: Complete CREATE TABLE DDL reconstruction.
15. `get_database_stats`: Table sizes, row estimates, index sizes, and total database size.
16. `read_query`: Safe SELECT queries returning structured JSON with row counts.
17. `execute_query`: Executes DML / DDL statements with transaction commit/rollback and `dry_run` support.
18. `execute_sql_file`: Executes multi-statement `.sql` script files with transactional dry-run and confirmation guards.
19. `undo_query`: Reverts a recent `execute_query` DML mutation using captured before-image snapshots.
20. `get_audit_log`: Returns recent database mutation audit log entries.
21. `explain_query`: Generates EXPLAIN / EXPLAIN ANALYZE execution plan.
22. `list_active_queries`: Lists running queries, connection duration, and process IDs.
23. `analyze_table_indexes`: Table index analysis: PKs, missing FK indexes, unused indexes.
24. `compare_schemas`: Schema diff between databases/schemas with generated migration SQL.
25. `audit_database_health`: Unindexed FKs, unused indexes, bloated tables with SQL fixes.
26. `generate_erd`: Entity-Relationship Diagram in GitHub/Mermaid markdown syntax from foreign keys.
27. `diff_data`: Row-level data comparison with field-level diffs and key matching.
28. `list_slow_queries`: Slow query analysis (`pg_stat_statements` / `performance_schema`).
29. `get_locks`: Real-time blocking dependency trees and lock distributions.
30. `export_table`: Streams table contents or SQL query results directly to CSV, JSON, or TSV on disk.
31. `import_csv`: Batch imports CSV file into table with transaction safety and dry-run rollback.
32. `create_database`: Creates a new database on the active server.
33. `drop_database`: Safety-guarded DROP DATABASE (requires `confirmName` matching target name).
34. `clone_database`: Fast database cloning using PostgreSQL TEMPLATE mechanism.
35. `terminate_connections`: Terminates active connections to a specific database.
36. `dump_database`: Dumps database to SQL file using native `pg_dump` or `mysqldump`.
37. `restore_database`: Restores database from SQL dump file using native `psql` or `mysql`.

---

## 📦 Installation

```powershell
pip install mcp-win-stdio-db
```
*(Installing this package automatically installs `mws` CLI orchestrator)*.

---

## 🚀 Non-Invasive Configuration (`mws guide`)

```powershell
# Print client-ready JSON snippets for Claude, Gemini, Cursor, VS Code, etc.:
mws guide db
# Add database connections interactively:
mws config db
```

### Manual Configuration Example (Zero-Env)
In `%APPDATA%\Claude\claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "db": {
      "command": "python",
      "args": ["-m", "mcp_win_stdio.db"]
    }
  }
}
```
*Note: Connections are stored and managed dynamically in `~/.mcp-win-stdio/db_connections.json` using `add_connection` and `edit_connection`. No environment variables are required in client configuration! Optional fallback environment variables (`CONFIG_FILE`, `SERVERS`, `DATABASE_URL`) are also supported.*

---

## 📖 CLI Commands & Interactive Guide

```powershell
mws guide db       # Print client configuration snippets & tool reference
mws db guide       # Complete tool reference & prompt recipes
mws-db doctor      # Verify PostgreSQL/MySQL adapters and native dump tools
mws config db      # Configure database connections interactively
mws db run         # Launch server over stdio
```

---

## 📜 License
MIT License. Copyright (c) 2026 Mohan Kumar Indala.
