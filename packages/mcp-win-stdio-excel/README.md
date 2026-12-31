# mcp-win-stdio-excel

Windows-native **Model Context Protocol (MCP)** server for Microsoft Excel: 45 tools combining high-speed Pandas querying, OpenPyXL bulk write & editing, native Excel Tables (`ListObject`), column/row structural mutations, cell merging, professional styling & conditional formatting, charts, data cleaning, transformations, RapidFuzz reconciliation, diff auditor, and native Windows Excel COM automation.

Part of the **`mcp-win-stdio`** Windows-optimized suite.

## Quick Start

```powershell
pip install mcp-win-stdio-excel
mws guide excel
```

Add the generated configuration to your MCP client. `mws guide` prints setup snippets without editing client files.

---

## 🚀 Features (45 Tools)

- **Native Excel Tables (`ListObject`)**: Create named, styled tables (`create_table`) with auto-filters and list all tables across sheets (`list_tables`).
- **Structural Row & Column Mutations**: Insert/delete columns with dynamic formula templates (`insert_column`, `delete_column`), insert/delete rows (`insert_rows`, `delete_rows`), and merge cell ranges (`merge_cells`).
- **Deterministic Workbook Diffing**: Compare two workbooks cell-by-cell or key-aligned with numeric tolerance (`diff_workbooks`).
- **Vectorized Data Queries**: High-speed Pandas slicing, filtering, and aggregation on large spreadsheets (`query_rows`, `query_excel_sql`).
- **Bulk 2D Matrix Writing**: High-efficiency table writes (`write_range`) with automatic leftover row cleanup (`clear_subsequent_rows=True`).
- **Professional Cell Styling & Layout**: Apply fonts, hex colors, fills, borders, text wrapping, and currency/percent/date formats (`format_cells`).
- **Dynamic Conditional Formatting**: Highlight threshold cells, duplicate/unique values, 2/3-color heatmap gradients, and formula rules (`apply_conditional_formatting`).
- **Sheet Layout & Panes**: Auto-fit column widths, freeze header panes, adjust row heights, and toggle gridlines (`set_sheet_layout_and_freeze`).
- **Chart Generation**: Native embedded Excel charts (Bar, Column, Line, Pie, Area) with custom titles, dimensions, and legends (`create_chart`).
- **Data Hygiene & Deduplication**: Automated string trimming, date normalization, blank stripping, and key deduplication (`clean_and_deduplicate_sheet`).
- **In-Memory Transforms & Grouping**: Pandas grouping, multi-column aggregations (`sum`, `mean`, `count`), filtering, and sorting (`transform_sheet_data`).
- **Typo-Tolerant Reconciliation**: Pre-flight key diagnostics (`analyze_reconciliation_keys`) and fuzzy joins (`reconcile_and_merge`) producing clean 3-tab audit workbooks (`Matched`, `Unmatched_Source`, `Unmatched_Target`).
- **OpenPyXL Direct Editing**: Safe cell updates with inline styling, row appending, multi-sheet management, broken formula audits (`audit_formulas`), search & replace (`search_and_replace_cells`), and CSV/JSON exports.
- **Native Windows Excel COM Automation**: Exact-workbook desktop attachment, formula recalculation, pivot/data refresh, PDF export, and VBA macro execution.

---

## Workbook Concurrency & Excel Session Safety

Excel workbooks may be open in desktop Excel while MCP tools are running. The server uses an explicit policy to avoid editing a stale on-disk copy or silently creating a second copy of a workbook.

Implementation is split by responsibility: `workbook_locking.py` owns thread/process locks, `com_session.py` owns desktop Excel attachment and COM lifecycle, and `com_operations.py` owns live workbook edit adapters. `server.py` retains MCP tool registration and file-engine orchestration.

### Locking and file-engine operations

- Path-based operations acquire deterministic, re-entrant thread locks and OS-level cross-process locks for the full tool transaction. Lock acquisition times out after 30 seconds by default. Lock files are stored in the operating system temporary directory under `mws_excel_locks`.
- File-engine writes (OpenPyXL and Pandas) capture a SHA-256 revision and verify that the source has not changed before saving. Writes use a temporary file in the destination directory and an atomic replacement where supported.
- Pandas append operations stage a copy of the existing workbook before writing, rather than opening the destination in-place.
- File-engine reads are rejected if the corresponding workbook is open in Excel with unsaved changes; otherwise the disk copy could return stale data.
- File-engine writes are rejected when the target workbook is open in desktop Excel. Use a supported live-COM edit operation or close the workbook before retrying.

### Live desktop Excel operations

When a target workbook is open in the accessible desktop Excel instance, these editing tools operate on that exact workbook through COM: `append_rows`, `add_sheet`, `rename_sheet`, `delete_sheet`, `update_cells`, `write_range`, `insert_column`, `delete_column`, `insert_rows`, `delete_rows`, `merge_cells`, `create_table`, `batch_update_sheets`, `format_cells`, `set_sheet_layout_and_freeze`, `search_and_replace_cells`, and `create_chart`.

The COM session checks the resolved workbook path rather than relying on the active workbook name. COM calls are serialized and transient rejected-call responses are retried within a bounded window. A COM operation can partially change the in-memory workbook before an error occurs; if a tool reports a partial-mutation warning, inspect the workbook and use Excel Undo where appropriate before saving.

### Protected View and read-only workbooks

- Workbooks in Protected View are discoverable for inspection, but they are not editable through MCP. The server does not click **Enable Editing**, dismiss Protected View, or attempt a file-engine write behind Excel's back.
- Read-only workbooks are not editable. Close or reopen the workbook with write access before retrying.
- An unsaved desktop workbook is not silently overwritten or edited by MCP. Save it in Excel first, then use a supported live-COM edit operation; for file-engine-only operations, close it after saving before retrying. `export_to_pdf` is read-only and may export the current in-memory workbook state.
- If Excel process detection or workbook attachment is ambiguous (for example, multiple independent Excel instances), the operation fails closed instead of guessing which instance owns the target workbook.

### Operations that still require a closed workbook

The following operations do not have live-COM editing adapters and must be run with the target workbook closed: `apply_conditional_formatting`, `clean_and_deduplicate_sheet`, `transform_sheet_data`, `export_transformed_workbook`, and `reconcile_and_merge`. `create_workbook` creates a new file and is not a live edit of an already-open workbook.

### Troubleshooting

1. Use `get_active_excel_window` to inspect running Excel instances, open workbooks, and Protected View workbooks.
2. Confirm the exact workbook path supplied to the tool; matching is path-based, not just filename-based.
3. For a Protected View or read-only workbook, do not retry an edit until it has been opened with write access in Excel.
4. For file-engine-only operations, save and close the target workbook before retrying.
5. If a COM edit reports a partial mutation, inspect the affected cells/sheets before retrying to avoid applying the change twice.

## 🛠️ Included Tools (45 Tools)

* **Inspection**: `get_workbook_info`, `preview_sheet`, `get_column_values`, `compare_column_values`, `summarize_column`, `search_text`, `profile_sheet`, `list_tables`.
* **Structural & Tables**: `create_table`, `insert_column`, `delete_column`, `insert_rows`, `delete_rows`, `merge_cells`, `diff_workbooks`.
* **Querying & Slices**: `query_rows` (Pandas vectorized expressions), `read_range`, `query_excel_sql` (in-memory SQLite queries).
* **Editing & Export**: `create_workbook`, `append_rows`, `write_range` (bulk 2D write), `update_cells` (values + inline styles), `batch_update_sheets`, `add_sheet`, `rename_sheet`, `delete_sheet`, `export_to_csv`, `export_to_json`, `export_transformed_workbook`, `audit_formulas`, `search_and_replace_cells`.
* **Styling & Layout**: `format_cells`, `get_cell_formatting`, `apply_conditional_formatting`, `set_sheet_layout_and_freeze`.
* **Analysis & Copilot Tools**: `create_chart`, `clean_and_deduplicate_sheet`, `transform_sheet_data`.
* **Reconciliation**: `analyze_reconciliation_keys`, `reconcile_and_merge`.
* **Windows COM Automation**: `recalculate_and_save`, `export_to_pdf`, `refresh_data_and_pivots`, `run_vba_macro`, `get_active_excel_window`.

---

## 📦 Installation

```powershell
pip install mcp-win-stdio-excel
```
*(Installing this package automatically installs `mws` CLI orchestrator)*.

---

## 🚀 Non-Invasive Configuration (`mws guide`)

```powershell
# Print client-ready JSON snippets for Claude, Gemini, Cursor, VS Code, etc.:
mws guide excel
```

### Manual Configuration Example
In `%APPDATA%\Claude\claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "excel": {
      "command": "python",
      "args": ["-m", "mcp_win_stdio.excel"]
    }
  }
}
```

---

## 📖 CLI Commands & Interactive Guide

```powershell
mws guide excel     # Print client configuration snippets
mws excel guide     # Complete tool reference & prompt recipes
mws-excel doctor    # Verify Excel COM automation, Pandas, and OpenPyXL
mws excel run       # Launch server over stdio
```

---

## 📜 License
MIT License. Copyright (c) 2026 Mohan Kumar Indala.
