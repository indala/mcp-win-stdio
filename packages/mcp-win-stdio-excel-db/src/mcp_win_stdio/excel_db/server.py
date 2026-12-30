#!/usr/bin/env python3
"""
High-Performance Excel & DB Power Engine MCP Server.
Part of mcp-win-stdio.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

from mcp_win_stdio.excel_db.auditor import compare_master_datasets as audit_compare_masters
from mcp_win_stdio.excel_db.auditor import reconcile_db_vs_excel as audit_reconcile
from mcp_win_stdio.excel_db.engine import run_cross_source_query
from mcp_win_stdio.excel_db.migrator import generate_master_migration_plan as gen_migration_plan
from mcp_win_stdio.excel_db.migrator import (
    generate_multi_table_migration_plan as gen_multi_table_migration_plan,
)
from mcp_win_stdio.excel_db.migrator import sync_master_to_db as execute_sync
from mcp_win_stdio.excel_db.migrator import sync_multi_table_to_db as execute_multi_table_sync
from mcp_win_stdio.excel_db.stream import py_template_pipeline as run_py_template_pipeline
from mcp_win_stdio.excel_db.stream import stream_db_to_excel, stream_db_to_template, stream_excel_to_db

mcp = FastMCP("excel-db-mcp")

try:
    from mcp_win_stdio.core.config import DB_CONNECTIONS_FILE, USER_DIR, ensure_workspace_dirs
except Exception:
    USER_DIR = Path.home() / ".mcp-win-stdio"
    DB_CONNECTIONS_FILE = USER_DIR / "db_connections.json"

    def ensure_workspace_dirs():
        USER_DIR.mkdir(parents=True, exist_ok=True)
        return {"root": USER_DIR}

LEGACY_DB_CONFIG = Path.home() / ".gemini" / "config" / "mcp-servers" / "database-mcp" / "connections.json"


def _get_db_config(conn_name_or_url: Optional[str] = None) -> str:
    """Resolve database connection identifier against ~/.mcp-win-stdio/db_connections.json, SERVERS env, or raw URL."""
    # 1. Check if raw connection string
    if conn_name_or_url and any(conn_name_or_url.startswith(prefix) for prefix in ("postgresql://", "postgres://", "mysql://", "sqlite://")):
        return conn_name_or_url

    # 2. Check ~/.mcp-win-stdio/db_connections.json (shared single-source hub)
    config_file_env = os.environ.get("CONFIG_FILE")
    cfg_paths = [
        Path(config_file_env) if config_file_env else DB_CONNECTIONS_FILE,
        LEGACY_DB_CONFIG,
    ]
    for cp in cfg_paths:
        if cp.exists():
            try:
                with open(cp, "r", encoding="utf-8") as f:
                    data = json.load(f)
                target_key = conn_name_or_url
                if not target_key or target_key.lower() == "default":
                    target_key = data.get("active_connection") or data.get("default")

                conns = data.get("connections", data)
                if isinstance(conns, dict):
                    # Check direct or case-insensitive match
                    if target_key:
                        for k, v in conns.items():
                            if k.lower() == str(target_key).lower():
                                return v if isinstance(v, str) else v.get("url", str(v))
                    elif conns:
                        first_entry = next(iter(conns.values()))
                        return first_entry if isinstance(first_entry, str) else first_entry.get("url", str(first_entry))
            except Exception:
                pass

    # 3. Environment variable fallback (SERVERS / DATABASE_URL)
    servers_env = os.environ.get("SERVERS")
    if servers_env:
        try:
            parsed = json.loads(servers_env)
            s_map = parsed.get("SERVERS", parsed) if isinstance(parsed, dict) else {}
            if conn_name_or_url and conn_name_or_url in s_map:
                return s_map[conn_name_or_url]
            elif (not conn_name_or_url or conn_name_or_url == "default") and s_map:
                return next(iter(s_map.values()))
        except Exception:
            pass

    db_url_env = os.environ.get("DATABASE_URL")
    if db_url_env:
        return db_url_env

    # 4. Unknown connection alias
    if conn_name_or_url and "://" not in conn_name_or_url and conn_name_or_url != "default":
        raise ValueError(
            f"Unknown database connection alias '{conn_name_or_url}'. "
            f"Please configure it in ~/.mcp-win-stdio/db_connections.json or pass a full database URL."
        )

    if not conn_name_or_url or conn_name_or_url == "default":
        raise ValueError("No database connection specified and no default connection found in ~/.mcp-win-stdio/db_connections.json or DATABASE_URL.")

    return conn_name_or_url


@mcp.tool()
def db_to_excel_stream(
    sql_query: str,
    target_excel_path: str,
    connection_name_or_url: Optional[str] = None,
    sheet_name: str = "QueryResults",
    if_sheet_exists: str = "replace",
    table_style: Optional[str] = "TableStyleMedium9",
    autofit_columns: bool = True,
) -> Dict[str, Any]:
    """
    Stream database query results directly to an Excel file without loading intermediate rows into LLM context.

    Args:
        sql_query: SQL SELECT query to execute on the database.
        target_excel_path: Path to the target .xlsx file.
        connection_name_or_url: Optional database connection alias or URL. Omit to use the active persisted connection (from use_database / db_connections.json); passing a value overrides it for this call only.
        sheet_name: Worksheet name to write to.
        if_sheet_exists: 'replace', 'overlay', or 'new'.
        table_style: Excel table style (e.g. 'TableStyleMedium9' or None).
        autofit_columns: Auto-adjust column widths based on contents.
    """
    db_conn = _get_db_config(connection_name_or_url)
    res = stream_db_to_excel(
        sql_query=sql_query,
        target_excel_path=target_excel_path,
        db_url_or_config=db_conn,
        sheet_name=sheet_name,
        if_sheet_exists=if_sheet_exists,
        table_style=table_style,
        autofit_columns=autofit_columns,
    )
    return dict(res)


@mcp.tool()
def excel_to_db_upsert(
    excel_path: str,
    target_table: str,
    connection_name_or_url: Optional[str] = None,
    sheet_name: Optional[Union[str, int]] = 0,
    if_table_exists: str = "append",
    chunk_size: int = 1000,
) -> Dict[str, Any]:
    """
    Bulk stream an Excel worksheet directly into a database table with chunking.

    Args:
        excel_path: Path to the source Excel file.
        target_table: Destination database table name.
        connection_name_or_url: Optional database connection alias or URL. Omit to use the active persisted connection (from use_database / db_connections.json); passing a value overrides it for this call only.
        sheet_name: Sheet name or index (default: 0).
        if_table_exists: 'append', 'replace', or 'fail'.
        chunk_size: Batch size for chunked database insertion.
    """
    db_conn = _get_db_config(connection_name_or_url)
    res = stream_excel_to_db(
        excel_path=excel_path,
        target_table=target_table,
        db_url_or_config=db_conn,
        sheet_name=sheet_name,
        if_table_exists=if_table_exists,
        chunk_size=chunk_size,
    )
    return dict(res)


@mcp.tool()
def query_unified_sources(pipeline_spec_json: Union[Dict[str, Any], str]) -> Dict[str, Any]:
    """
    Execute a unified cross-source SQL query joining SQL Database tables and Excel spreadsheets in memory.

    Args:
        pipeline_spec_json: Spec dictionary or JSON string defining data sources, transformation SQL, and export target.
    """
    spec = json.loads(pipeline_spec_json) if isinstance(pipeline_spec_json, str) else pipeline_spec_json
    sources = spec.get("sources", [])
    transformation_sql = spec.get("transformation_sql")
    target = spec.get("target")

    if not transformation_sql:
        raise ValueError("Missing 'transformation_sql' in pipeline spec.")

    res = run_cross_source_query(
        sources=sources, transformation_sql=transformation_sql, target=target, db_resolver_func=_get_db_config
    )
    return res


@mcp.tool()
def reconcile_db_vs_excel(
    sql_query: str,
    excel_path: str,
    key_columns: List[str],
    connection_name_or_url: Optional[str] = None,
    sheet_name: Optional[Union[str, int]] = 0,
    compare_columns: Optional[List[str]] = None,
    output_report_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compare a database query against an Excel spreadsheet, detecting missing records and field-level mismatches.
    """
    db_conn = _get_db_config(connection_name_or_url)
    res = audit_reconcile(
        sql_query=sql_query,
        excel_path=excel_path,
        key_columns=key_columns,
        db_url_or_config=db_conn,
        sheet_name=sheet_name,
        compare_columns=compare_columns,
        output_report_path=output_report_path,
    )
    return res


@mcp.tool()
def compare_master_datasets(
    source_a: Optional[Any] = None,
    source_b: Optional[Any] = None,
    key_columns: Optional[List[str]] = None,
    source_a_json: Optional[str] = None,
    source_b_json: Optional[str] = None,
    source_a_path: Optional[str] = None,
    source_b_path: Optional[str] = None,
    column_mapping: Optional[Union[Dict[str, str], str]] = None,
    column_mapping_json: Optional[str] = None,
    compare_columns: Optional[List[str]] = None,
    numeric_tolerance: float = 0.001,
    tolerance: Optional[float] = None,
    ignore_whitespace_case: bool = True,
    output_report_path: Optional[str] = None,
    output_audit_path: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Deterministically compare two master datasets (Excel vs Excel, DB vs Excel, or DB vs DB).
    Detects additions, removals, and field discrepancies with floating-point tolerance.
    Produces a styled multi-tab Excel audit report with KPI summary cards and highlighted diffs.

    Args:
        source_a: Baseline dataset path, dict, or JSON spec.
        source_b: Comparison dataset path, dict, or JSON spec.
        key_columns: Primary key column list in Source A (e.g. ["material_number"]).
        source_a_json: Optional baseline dataset JSON string or path.
        source_b_json: Optional comparison dataset JSON string or path.
        source_a_path: Optional baseline Excel/CSV file path.
        source_b_path: Optional comparison Excel/CSV file path.
        column_mapping: Optional dictionary or JSON mapping Source B columns to Source A columns.
        column_mapping_json: Optional JSON string mapping Source B columns to Source A columns.
        compare_columns: Optional subset of columns to compare.
        numeric_tolerance: Floating-point delta threshold (default 0.001).
        tolerance: Alias for numeric_tolerance.
        ignore_whitespace_case: Trim whitespace and ignore case for text comparison (default True).
        output_report_path: Optional path to generate a styled 4-tab Excel audit diff workbook.
        output_audit_path: Alias for output_report_path.
    """
    raw_a = source_a_path if source_a_path is not None else (source_a if source_a is not None else source_a_json)
    if raw_a is None:
        raise ValueError("source_a must be provided (as a file path, dict spec, or JSON string).")
    if isinstance(raw_a, str):
        try:
            parsed_a = json.loads(raw_a)
            src_a: Union[str, Dict[str, Any]] = parsed_a if isinstance(parsed_a, dict) else raw_a
        except Exception:
            src_a = raw_a
    elif isinstance(raw_a, dict):
        src_a = raw_a
    else:
        src_a = str(raw_a)

    raw_b = source_b_path if source_b_path is not None else (source_b if source_b is not None else source_b_json)
    if raw_b is None:
        raise ValueError("source_b must be provided (as a file path, dict spec, or JSON string).")
    if isinstance(raw_b, str):
        try:
            parsed_b = json.loads(raw_b)
            src_b: Union[str, Dict[str, Any]] = parsed_b if isinstance(parsed_b, dict) else raw_b
        except Exception:
            src_b = raw_b
    elif isinstance(raw_b, dict):
        src_b = raw_b
    else:
        src_b = str(raw_b)

    raw_map = column_mapping if column_mapping is not None else column_mapping_json
    mapping: Optional[Dict[str, str]] = None
    if isinstance(raw_map, str):
        try:
            parsed_map = json.loads(raw_map)
            if isinstance(parsed_map, dict):
                mapping = {str(k): str(v) for k, v in parsed_map.items()}
        except Exception:
            mapping = None
    elif isinstance(raw_map, dict):
        mapping = dict(raw_map)

    effective_keys = key_columns or []
    effective_tol = tolerance if tolerance is not None else numeric_tolerance
    out_path = output_audit_path or output_report_path

    res = audit_compare_masters(
        source_a=src_a,
        source_b=src_b,
        key_columns=effective_keys,
        column_mapping=mapping,
        compare_columns=compare_columns,
        numeric_tolerance=effective_tol,
        ignore_whitespace_case=ignore_whitespace_case,
        output_report_path=out_path,
        db_resolver_func=_get_db_config,
    )
    return res


@mcp.tool()
def generate_master_migration_plan(
    excel_path: str,
    target_table: str,
    key_columns: List[str],
    column_mapping_json: Union[Dict[str, str], str],
    connection_name_or_url: Optional[str] = None,
    sheet_name: Optional[Union[str, int]] = 0,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
    fk_lookups_json: Optional[Union[Dict[str, Any], str]] = None,
    price_history_table: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate atomic, transactional PostgreSQL/MySQL migration SQL from an Excel master.
    Includes pre-flight foreign key validation (resolving codes like 'm' to UUIDs against live DB)
    and conflict handling (UPSERT).

    Args:
        excel_path: Path to Excel master spreadsheet.
        target_table: Destination DB table (e.g. 'props_management.materials').
        key_columns: Primary/unique key columns (e.g. ['material_number']).
        column_mapping_json: Dict or JSON mapping Excel headers to DB columns.
        connection_name_or_url: Optional DB connection alias (e.g. 'app_db') to validate live schema and resolve FKs. Omit to use the active persisted connection (from use_database / db_connections.json); passing a value overrides it for this call only.
        sheet_name: Sheet name or index (default 0).
        output_sql_path: Optional path to save the generated .sql migration script.
        on_conflict_action: 'update' (UPSERT) or 'nothing'.
        fk_lookups_json: Optional dict or JSON mapping columns to DB lookup tables for foreign keys.
            e.g. '{"base_uom_id": {"table": "props_management.units_of_measurement", "lookup_col": "code", "id_col": "id"}}'
        price_history_table: Optional audit table to log price modifications.
    """
    mapping = json.loads(column_mapping_json) if isinstance(column_mapping_json, str) else column_mapping_json
    fk_lookups = json.loads(fk_lookups_json) if isinstance(fk_lookups_json, str) else fk_lookups_json

    res = gen_migration_plan(
        excel_path=excel_path,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=mapping,
        connection_name_or_url=connection_name_or_url,
        sheet_name=sheet_name,
        output_sql_path=output_sql_path,
        on_conflict_action=on_conflict_action,
        fk_lookups=fk_lookups,
        price_history_table=price_history_table,
        db_resolver_func=_get_db_config,
    )
    return res


@mcp.tool()
def sync_master_to_db(
    excel_path: str,
    target_table: str,
    key_columns: List[str],
    column_mapping_json: Union[Dict[str, str], str],
    connection_name_or_url: str,
    sheet_name: Optional[Union[str, int]] = 0,
    fk_lookups_json: Optional[Union[Dict[str, Any], str]] = None,
    dry_run: bool = True,
    chunk_size: int = 500,
) -> Dict[str, Any]:
    """
    Execute master data synchronization against live database with transactional safety.
    Dry-run mode (default) simulates the entire migration and verifies all constraints without committing.

    Args:
        excel_path: Path to Excel master spreadsheet.
        target_table: Destination database table.
        key_columns: Primary/unique key columns.
        column_mapping_json: Dict or JSON mapping Excel headers to DB columns.
        connection_name_or_url: Target database connection alias.
        sheet_name: Sheet name or index.
        fk_lookups_json: Optional dict or JSON mapping columns to DB lookup tables for foreign keys.
        dry_run: If True (default), simulates the migration and rolls back safely. If False, commits changes.
        chunk_size: Batch transaction size.
    """
    mapping = json.loads(column_mapping_json) if isinstance(column_mapping_json, str) else column_mapping_json
    fk_lookups = json.loads(fk_lookups_json) if isinstance(fk_lookups_json, str) else fk_lookups_json

    res = execute_sync(
        excel_path=excel_path,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=mapping,
        connection_name_or_url=connection_name_or_url,
        sheet_name=sheet_name,
        fk_lookups=fk_lookups,
        dry_run=dry_run,
        chunk_size=chunk_size,
        db_resolver_func=_get_db_config,
    )
    return res


@mcp.tool()
def generate_multi_table_migration_plan(
    excel_path: str,
    table_mappings_json: Union[List[Dict[str, Any]], str],
    connection_name_or_url: Optional[str] = None,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
) -> Dict[str, Any]:
    """
    Generate a single atomic PostgreSQL/MySQL migration script from multiple sheets in an Excel workbook.
    Each item in table_mappings_json specifies:
      - sheet_name: Sheet name or 0-based index
      - target_table: Destination DB table
      - key_columns: List of primary/unique key columns
      - column_mapping: Dict mapping Excel headers to DB columns
      - fk_lookups: Optional FK lookup definitions
      - on_conflict_action: Optional override ('update' or 'nothing')
    """
    mappings = json.loads(table_mappings_json) if isinstance(table_mappings_json, str) else table_mappings_json
    return gen_multi_table_migration_plan(
        excel_path=excel_path,
        table_mappings=mappings,
        connection_name_or_url=connection_name_or_url,
        output_sql_path=output_sql_path,
        on_conflict_action=on_conflict_action,
        db_resolver_func=_get_db_config,
    )


@mcp.tool()
def sync_multi_table_to_db(
    excel_path: str,
    table_mappings_json: Union[List[Dict[str, Any]], str],
    connection_name_or_url: str,
    dry_run: bool = True,
    on_conflict_action: str = "update",
) -> Dict[str, Any]:
    """
    Synchronize multiple Excel sheets into multiple database tables within a single atomic transaction.
    Dry-run mode (default) validates all constraints and rolls back safely with zero side effects.
    """
    mappings = json.loads(table_mappings_json) if isinstance(table_mappings_json, str) else table_mappings_json
    return execute_multi_table_sync(
        excel_path=excel_path,
        table_mappings=mappings,
        connection_name_or_url=connection_name_or_url,
        dry_run=dry_run,
        on_conflict_action=on_conflict_action,
        db_resolver_func=_get_db_config,
    )


@mcp.tool()
def py_template_pipeline(
    template_excel_path: str, output_excel_path: str, pipeline_spec_json: Union[Dict[str, Any], str]
) -> Dict[str, Any]:
    """
    Execute custom Python/Pandas logic across multiple read-only data sources to construct
    structured DataFrames (e.g. Materials Summary + Inventory Details), and inject them
    into a styled Excel template workbook as styled tables.

    Security contract:
      - User-supplied python_script executes strictly inside an OS-enforced isolation boundary
        (hardened Docker container with --network=none and read-only rootfs, or zero-capability
        Windows AppContainer + hardened Win32 Job Object).
      - Fails closed (raises SandboxUnavailableError) if no OS isolation backend is available
        or if MWS_EXCEL_DB_ALLOW_PYTHON_PIPELINE=0. Never falls back to in-process exec().
      - Database source queries execute through read-only enforced boundaries.

    Args:
        template_excel_path: Path to master/template Excel workbook.
        output_excel_path: Path to save the populated workbook.
        pipeline_spec_json: Dict or JSON string defining data sources, python transformation script, and placement targets.
    """
    spec = json.loads(pipeline_spec_json) if isinstance(pipeline_spec_json, str) else pipeline_spec_json
    sources = spec.get("sources", [])
    python_script = spec.get("python_script", "")
    targets = spec.get("targets", [])

    res = run_py_template_pipeline(
        template_excel_path=template_excel_path,
        output_excel_path=output_excel_path,
        sources=sources,
        python_script=python_script,
        targets=targets,
        db_resolver_func=_get_db_config,
    )
    return dict(res)


@mcp.tool()
def db_to_excel_template(
    sql_query: str,
    template_excel_path: str,
    output_excel_path: str,
    connection_name_or_url: Optional[str] = None,
    sheet_name: str = "Sheet1",
    start_cell: str = "A2",
) -> Dict[str, Any]:
    """
    Inject database query results into a pre-styled Excel template preserving logos, charts, and formulas.

    Args:
        sql_query: SQL query to execute.
        template_excel_path: Path to existing template .xlsx.
        output_excel_path: Destination path for populated .xlsx.
        connection_name_or_url: Optional database connection alias or URL. Omit to use the active persisted connection (from use_database / db_connections.json); passing a value overrides it for this call only.
        sheet_name: Sheet name to write into.
        start_cell: Top-left anchor cell (e.g. 'A2', 'B5').
    """
    db_conn = _get_db_config(connection_name_or_url)
    res = stream_db_to_template(
        sql_query=sql_query,
        template_excel_path=template_excel_path,
        output_excel_path=output_excel_path,
        db_url_or_config=db_conn,
        sheet_name=sheet_name,
        start_cell=start_cell,
    )
    return dict(res)
