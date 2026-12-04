# Architecture & Usage Overview: `mcp-win-stdio-excel-db`

> **Status:** Released / Production Package (`11` registered tools)
> **Target Package:** `packages/mcp-win-stdio-excel-db`  
> **Module Name:** `mcp_win_stdio.excel_db`

---

## 🎯 Overview

`mcp-win-stdio-excel-db` is an advanced **Power Engine** designed to sit alongside core `excel-mcp` and `db-mcp` servers. While basic MCP servers handle standard reading, writing, and schema viewing, `excel-db-mcp` focuses on **high-performance, zero-context-cost data pipelines, cross-source analytical joins, direct streaming, and automated reconciliation**.

---

## 🏗️ Core Architecture & Dependencies

### Python Dependencies
* `mcp-win-stdio>=0.5.7`
* `mcp>=2.0.0`
* `pandas>=2.0.0`
* `openpyxl>=3.1.0`
* `sqlalchemy>=2.0.0` (PostgreSQL, MySQL, and SQLite connectors)
* Python stdlib `sqlite3` (in-memory SQL join engine for `query_unified_sources`)

---

## ⚡ Implemented Tool Matrix

### 1. `db_to_excel_stream`
* **Purpose:** Directly stream database query results into Excel `.xlsx` files on disk.
* **Key Arguments:**
  * `connection_name` (str): Database connection ID.
  * `sql_query` (str): SQL SELECT statement.
  * `target_excel_path` (str): Target `.xlsx` file path.
  * `sheet_name` (str): Worksheet name.
  * `table_style` (str): Excel native table style (`TableStyleMedium9`).
* **Benefit:** 100% token savings — data stays on disk, only a 1-line summary is returned to the LLM.

### 2. `excel_to_db_upsert`
* **Purpose:** Parse an Excel sheet and bulk stream rows directly into a database table using chunked transactions.
* **Key Arguments:**
  * `excel_path` (str): Path to `.xlsx` file.
  * `sheet_name` (str | int): Sheet name or index.
  * `connection_name` (str): Target DB connection ID.
  * `target_table` (str): Database table name.
  * `if_exists` (str): `'append' | 'replace' | 'upsert'`.
  * `chunk_size` (int): Batch insert size (default: 1000).

### 3. `query_unified_sources` (Cross-Source Join Engine)
* **Purpose:** Run unified SQL queries spanning live SQL databases and Excel files using an in-memory SQLite engine.
* **Key Arguments:**
  * `sources` (list of dicts): References to database queries & Excel file paths.
  * `sql_query` (str): SQLite cross-join query (e.g. `SELECT * FROM db_orders JOIN excel_vip ON ...`).
  * `export_target` (dict): Target file path or DB table.

### 4. `reconcile_db_vs_excel`
* **Purpose:** Compare a database query against an Excel spreadsheet and highlight row/cell differences.
* **Key Arguments:**
  * `db_query` (str) & `excel_path` (str).
  * `key_columns` (list of str): Primary keys to join on.
  * `output_report_path` (str): Path to write the diff report.

### 5. `db_to_excel_template`
* **Purpose:** Inject database query outputs into pre-designed Excel template files, preserving charts, pivot tables, and corporate styling.

### 6. `compare_master_datasets` (Deterministic Reconciliation Engine)
* **Purpose:** Compare two master datasets (Excel vs Excel, DB vs Excel, or DB vs DB) with column mapping and numeric tolerance.
* **Outputs:** Multi-tab styled audit workbook (`Audit Overview`, `Field Differences`, `New Records`, `Missing Records`).

### 7. `generate_master_migration_plan` (Safe SQL Generator)
* **Purpose:** Generate atomic, transactional PostgreSQL/MySQL UPSERT migration SQL from an Excel master with foreign key pre-flight validation.

### 8. `sync_master_to_db` (Safe Transactional Synchronizer)
* **Purpose:** Synchronize master data directly against database with `dry_run=True` simulation ensuring constraint verification before committing.

### 9. `generate_multi_table_migration_plan` (Multi-Table FK-Ordered Planner)
* **Purpose:** Generate an ordered, transaction-safe multi-table migration plan from an Excel workbook across parent/child tables.

### 10. `sync_multi_table_to_db` (Multi-Table Transactional Synchronizer)
* **Purpose:** Synchronize multi-sheet Excel master workbooks into PostgreSQL/MySQL/SQLite tables in dependency order with `dry_run` validation.

### 11. `py_template_pipeline` (Python Multi-Table Template Constructor)
* **Purpose:** Execute custom Python/Pandas logic over database queries or spreadsheets to split data into multiple DataFrames (e.g. Materials Summary + Serialized Inventory) and populate styled tables into an Excel template.

---

## 📁 Package Layout in Monorepo

```
mcp-win-stdio/
├── packages/
│   └── mcp-win-stdio-excel-db/
│       ├── pyproject.toml
│       └── src/
│           └── mcp_win_stdio/
│               └── excel_db/
│                   ├── __init__.py
│                   ├── __main__.py
│                   ├── cli.py
│                   └── server.py
```

---

## 🚀 Execution & CLI Integration

```powershell
# Run via unified CLI (stdio)
mws run excel-db

# Run standalone executable (stdio or SSE)
mws-excel-db
mws-excel-db --transport sse --port 8080
```

Configuration environment variables: `CONFIG_FILE`, `SERVERS`, and `DATABASE_URL`.
