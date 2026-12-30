#!/usr/bin/env python3
"""
Master Data Migration and Synchronization Engine.
Generates transactional SQL upserts with FK pre-flight validation and executes dry-run syncs.
"""

import json
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import pandas as pd
from mcp_win_stdio.excel_db.stream import resolve_sqlalchemy_url
from sqlalchemy import create_engine, literal, text
from sqlalchemy.dialects import mysql as mysql_dialect
from sqlalchemy.dialects import postgresql as pg_dialect
from sqlalchemy.dialects import sqlite as sqlite_dialect
from sqlalchemy.engine.interfaces import Dialect
from typing_extensions import TypedDict


class FkError(TypedDict):
    target_table: str
    excel_row: int
    column: Optional[str]
    unresolved_value: str
    lookup_table: Optional[str]


class TableMigrationSummary(TypedDict):
    sheet_name: Union[str, int]
    target_table: str
    total_excel_rows: int
    valid_migratable_rows: int
    fk_unresolved_errors_count: int


class MasterMigrationPlan(TypedDict):
    status: str
    target_table: str
    dialect: str
    total_excel_rows: int
    valid_migratable_rows: int
    fk_unresolved_errors_count: int
    fk_errors_sample: List[FkError]
    generated_statements_count: int
    output_sql_file: Optional[str]
    sql_preview: List[str]
    dialect_warnings: List[str]
    duration_seconds: float


class MultiTableMigrationPlan(TypedDict):
    status: str
    dialect: str
    tables_count: int
    total_excel_rows: int
    valid_migratable_rows: int
    fk_unresolved_errors_count: int
    fk_errors_sample: List[FkError]
    generated_statements_count: int
    output_sql_file: Optional[str]
    sql_preview: List[str]
    tables: List[TableMigrationSummary]
    dialect_warnings: List[str]
    duration_seconds: float


_SQL_IDENT_PART_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_$]*\Z")


def _resolve_dialect(engine: Any = None) -> Tuple[str, Dialect]:
    """Resolve the SQLAlchemy Dialect name and Dialect instance for an engine or mock."""
    dialect_obj = getattr(engine, "dialect", None) if engine is not None else None
    dialect_name = str(getattr(dialect_obj, "name", "") or "").lower()
    if isinstance(dialect_obj, Dialect):
        return dialect_name or "postgresql", dialect_obj
    if dialect_name in ("mysql", "mariadb"):
        return dialect_name, mysql_dialect.dialect()
    if dialect_name == "sqlite":
        return dialect_name, sqlite_dialect.dialect()
    return dialect_name or "postgresql", pg_dialect.dialect()


def _mysql_dialect_warnings(uses_update: bool, uses_ignore: bool) -> List[str]:
    """Return explicit semantic compatibility notes for MySQL/MariaDB upsert statements."""
    warnings: List[str] = []
    if uses_update:
        warnings.append(
            "MySQL ON DUPLICATE KEY UPDATE triggers on a conflict with any PRIMARY KEY or UNIQUE index "
            "(not solely the supplied key_columns), and VALUES(col) is deprecated as of MySQL 8.0.20 "
            "though still supported in current MySQL/MariaDB versions."
        )
    if uses_ignore:
        warnings.append(
            "MySQL INSERT IGNORE suppresses or downgrades other row-level errors (such as data truncation, "
            "invalid values, or missing NOT NULL defaults) in addition to duplicate-key conflicts."
        )
    return warnings


def _quote_sql_identifier(ident: str, engine: Any = None, *, allow_qualified: bool = False) -> str:
    """Validate and dialect-quote a SQL identifier (table or column) to prevent SQL injection."""
    if not isinstance(ident, str) or not ident.strip():
        raise ValueError(f"Invalid empty SQL identifier: {ident!r}")
    raw = ident.strip()
    parts = raw.split(".") if allow_qualified else [raw]
    if not (1 <= len(parts) <= (3 if allow_qualified else 1)):
        raise ValueError(f"Invalid SQL identifier '{ident}'.")

    dialect_name = ""
    if engine is not None and getattr(engine, "dialect", None) is not None:
        dialect_name = str(getattr(engine.dialect, "name", "") or "").lower()
    quote_char = "`" if dialect_name in ("mysql", "mariadb") else '"'

    quoted_parts: List[str] = []
    for part in parts:
        if not _SQL_IDENT_PART_RE.match(part):
            raise ValueError(
                f"Invalid SQL identifier '{ident}': segment '{part}' contains disallowed characters."
            )
        quoted_parts.append(f"{quote_char}{part}{quote_char}")
    return ".".join(quoted_parts)


def _clean_sql_val(v: Any, engine: Any = None) -> str:
    """Format a Python value safely for standalone SQL script generation using dialect-aware literal rendering."""
    if pd.isna(v) or v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        if math.isnan(v) or math.isinf(v):
            return "NULL"
        return str(v)
    dialect_name, dialect_obj = _resolve_dialect(engine)
    value = str(v)
    if dialect_name == "postgresql":
        # PostgreSQL's default standard_conforming_strings=on treats backslashes
        # literally. Escape only single quotes; SQLAlchemy's generic PostgreSQL
        # literal processor doubles backslashes, which changes the stored value
        # under the default server setting.
        return "'" + value.replace("'", "''") + "'"
    compiled = literal(value).compile(dialect=dialect_obj, compile_kwargs={"literal_binds": True})
    return str(compiled)


def _normalize_param_val(v: Any) -> Any:
    """Normalize a Python/pandas value for SQLAlchemy parameterized execution."""
    if pd.isna(v) or v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        if math.isnan(v) or math.isinf(v):
            return None
        return v.item() if hasattr(v, "item") else v
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime()
    return v.item() if hasattr(v, "item") else v


def _resolve_fk_mappings(engine, fk_lookups: Optional[Dict[str, Dict[str, str]]]) -> Dict[str, Dict[str, Any]]:
    """
    Fetch lookup maps from database for resolving human-readable codes (e.g. 'm')
    to database foreign key IDs (UUIDs).
    """
    if not fk_lookups:
        return {}

    resolved_maps = {}
    with engine.connect() as conn:
        for target_col, spec in fk_lookups.items():
            tbl = spec.get("table")
            lookup_col = spec.get("lookup_col", "code")
            id_col = spec.get("id_col", "id")

            q_tbl = _quote_sql_identifier(tbl or "", engine=engine, allow_qualified=True)
            q_lookup = _quote_sql_identifier(lookup_col or "", engine=engine)
            q_id = _quote_sql_identifier(id_col or "", engine=engine)
            query = text(f"SELECT {q_lookup}, {q_id} FROM {q_tbl}")
            rows = conn.execute(query).fetchall()

            # Map both exact and lowercase lookup
            val_to_id = {}
            for r in rows:
                code_val = str(r[0]).strip()
                target_id = r[1]
                val_to_id[code_val] = target_id
                val_to_id[code_val.lower()] = target_id
            resolved_maps[target_col] = val_to_id

    return resolved_maps


def _generate_table_operations(
    df: pd.DataFrame,
    target_table: str,
    key_columns: List[str],
    column_mapping: Dict[str, str],
    engine: Any = None,
    on_conflict_action: str = "update",
    fk_lookups: Optional[Dict[str, Dict[str, str]]] = None,
) -> Tuple[List[str], List[Tuple[str, Dict[str, Any]]], List[FkError], int]:
    """
    Build both standalone dialect-rendered SQL statements and parameterized SQLAlchemy
    (template, params) operations for a single DataFrame -> table mapping.
    """
    df = df.copy()
    df.columns = [c.strip() for c in df.columns]

    fk_resolved_maps: Dict[str, Dict[str, Any]] = {}
    if engine is not None and fk_lookups:
        fk_resolved_maps = _resolve_fk_mappings(engine, fk_lookups)

    db_columns = list(column_mapping.values())
    unmapped_keys = [k for k in key_columns if k not in db_columns]
    if unmapped_keys:
        raise ValueError(f"Key columns {unmapped_keys} must be mapped in column_mapping for '{target_table}'.")

    q_target_table = _quote_sql_identifier(target_table, engine=engine, allow_qualified=True)
    q_db_columns = {c: _quote_sql_identifier(c, engine=engine) for c in db_columns}
    q_key_columns = [_quote_sql_identifier(k, engine=engine) for k in key_columns]

    inv_mapping = {v: k for k, v in column_mapping.items()}
    update_cols = [c for c in db_columns if c not in key_columns]

    dialect_name, _ = _resolve_dialect(engine)
    is_mysql = dialect_name in ("mysql", "mariadb")

    if on_conflict_action.lower() == "update" and update_cols:
        if is_mysql:
            update_clauses = [f"{q_db_columns[c]} = VALUES({q_db_columns[c]})" for c in update_cols]
            conflict_sql = "ON DUPLICATE KEY UPDATE\n    " + ",\n    ".join(update_clauses)
        else:
            update_clauses = [f"{q_db_columns[c]} = EXCLUDED.{q_db_columns[c]}" for c in update_cols]
            conflict_sql = f"ON CONFLICT ({', '.join(q_key_columns)}) DO UPDATE SET\n    " + ",\n    ".join(
                update_clauses
            )
    else:
        if is_mysql:
            conflict_sql = None  # Will use INSERT IGNORE
        else:
            conflict_sql = f"ON CONFLICT ({', '.join(q_key_columns)}) DO NOTHING"

    col_list_str = ", ".join(q_db_columns[c] for c in db_columns)
    param_names = [f"p_{i}" for i in range(len(db_columns))]
    bind_placeholders = ", ".join(f":{p}" for p in param_names)

    statements: List[str] = []
    param_ops: List[Tuple[str, Dict[str, Any]]] = []
    fk_errors: List[FkError] = []

    for idx, row in df.iterrows():
        row_num = int(idx) + 2 if isinstance(idx, (int, float)) else 2
        row_data: Dict[str, Any] = {}
        has_error = False

        for db_col in db_columns:
            xl_col = inv_mapping.get(db_col)
            val = row.get(xl_col)

            if fk_lookups and db_col in fk_lookups:
                code_str = str(val).strip() if pd.notnull(val) else ""
                lookup_map = fk_resolved_maps.get(db_col, {})
                if code_str in lookup_map:
                    val = lookup_map[code_str]
                elif code_str.lower() in lookup_map:
                    val = lookup_map[code_str.lower()]
                else:
                    fk_errors.append(
                        {
                            "target_table": target_table,
                            "excel_row": row_num,
                            "column": xl_col,
                            "unresolved_value": code_str,
                            "lookup_table": fk_lookups[db_col].get("table"),
                        }
                    )
                    has_error = True

            row_data[db_col] = val

        if has_error:
            continue

        val_list_str = ", ".join(_clean_sql_val(row_data[c], engine=engine) for c in db_columns)
        params = {p: _normalize_param_val(row_data[c]) for p, c in zip(param_names, db_columns)}

        if is_mysql and conflict_sql is None:
            stmt = f"INSERT IGNORE INTO {q_target_table} ({col_list_str})\nVALUES ({val_list_str});"
            param_stmt = f"INSERT IGNORE INTO {q_target_table} ({col_list_str})\nVALUES ({bind_placeholders});"
        else:
            stmt = f"INSERT INTO {q_target_table} ({col_list_str})\nVALUES ({val_list_str})\n{conflict_sql};"
            param_stmt = f"INSERT INTO {q_target_table} ({col_list_str})\nVALUES ({bind_placeholders})\n{conflict_sql};"
        statements.append(stmt)
        param_ops.append((param_stmt, params))

    return statements, param_ops, fk_errors, len(df)


def _generate_table_statements(
    df: pd.DataFrame,
    target_table: str,
    key_columns: List[str],
    column_mapping: Dict[str, str],
    engine: Any = None,
    on_conflict_action: str = "update",
    fk_lookups: Optional[Dict[str, Dict[str, str]]] = None,
) -> Tuple[List[str], List[FkError], int]:
    """
    Build INSERT/UPSERT SQL statements and FK errors for a single DataFrame -> table mapping.

    Note on MySQL/MariaDB semantics:
    - ``ON DUPLICATE KEY UPDATE`` triggers on a conflict with any PRIMARY KEY or UNIQUE index
      (not solely ``key_columns``), and ``VALUES(col)`` is deprecated in MySQL >= 8.0.20.
    - ``INSERT IGNORE`` (used for ``on_conflict_action="nothing"`` or key-only tables) suppresses
      or downgrades other row-level errors (e.g. truncation/invalid values) beyond duplicate keys.
    """
    statements, _, fk_errors, total_rows = _generate_table_operations(
        df=df,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=column_mapping,
        engine=engine,
        on_conflict_action=on_conflict_action,
        fk_lookups=fk_lookups,
    )
    return statements, fk_errors, total_rows


def _build_master_migration_plan(
    excel_path: str,
    target_table: str,
    key_columns: List[str],
    column_mapping: Dict[str, str],
    connection_name_or_url: Optional[str] = None,
    sheet_name: Optional[Union[str, int]] = 0,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
    fk_lookups: Optional[Dict[str, Dict[str, str]]] = None,
    price_history_table: Optional[str] = None,
    db_resolver_func=None,
) -> Tuple[MasterMigrationPlan, List[Tuple[str, Dict[str, Any]]]]:
    t_start = datetime.now()
    xl_file = Path(excel_path).resolve()
    if not xl_file.exists():
        raise FileNotFoundError(f"Excel file not found: {xl_file}")

    df = pd.read_excel(xl_file, sheet_name=sheet_name)
    if isinstance(df, dict):
        df = next(iter(df.values()))

    engine = None
    if connection_name_or_url:
        db_url = db_resolver_func(connection_name_or_url) if db_resolver_func else connection_name_or_url
        engine = create_engine(resolve_sqlalchemy_url(db_url))

    insert_stmts, param_ops, fk_errors, total_rows = _generate_table_operations(
        df=df,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=column_mapping,
        engine=engine,
        on_conflict_action=on_conflict_action,
        fk_lookups=fk_lookups,
    )

    header_comment = f"-- Migration Script for {target_table}\n-- Generated from {xl_file.name} at {datetime.now().isoformat()}\nBEGIN;\n"
    sql_statements = [header_comment, *insert_stmts, "\nCOMMIT;\n"]

    full_sql_text = "\n".join(sql_statements)
    out_file_str = None
    if output_sql_path:
        out_p = Path(output_sql_path).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            f.write(full_sql_text)
        out_file_str = str(out_p)

    duration = (datetime.now() - t_start).total_seconds()
    processed_count = len(insert_stmts)
    dialect_name, _ = _resolve_dialect(engine)
    db_columns = list(column_mapping.values())
    update_cols = [c for c in db_columns if c not in key_columns]
    uses_update = on_conflict_action.lower() == "update" and bool(update_cols)
    dialect_warnings = (
        _mysql_dialect_warnings(uses_update=uses_update, uses_ignore=not uses_update)
        if dialect_name in ("mysql", "mariadb")
        else []
    )

    plan: MasterMigrationPlan = {
        "status": "success",
        "target_table": target_table,
        "dialect": dialect_name,
        "total_excel_rows": total_rows,
        "valid_migratable_rows": processed_count,
        "fk_unresolved_errors_count": len(fk_errors),
        "fk_errors_sample": fk_errors[:10],
        "generated_statements_count": processed_count,
        "output_sql_file": out_file_str,
        "sql_preview": sql_statements[:5],
        "dialect_warnings": dialect_warnings,
        "duration_seconds": round(duration, 3),
    }
    return plan, param_ops


def generate_master_migration_plan(
    excel_path: str,
    target_table: str,
    key_columns: List[str],
    column_mapping: Dict[str, str],
    connection_name_or_url: Optional[str] = None,
    sheet_name: Optional[Union[str, int]] = 0,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
    fk_lookups: Optional[Dict[str, Dict[str, str]]] = None,
    price_history_table: Optional[str] = None,
    db_resolver_func=None,
) -> Dict[str, Any]:
    """
    Generate atomic, transactional PostgreSQL/MySQL migration SQL from an Excel master.
    Includes pre-flight foreign key validation and safe dry-run preview.
    """
    plan, _ = _build_master_migration_plan(
        excel_path=excel_path,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=column_mapping,
        connection_name_or_url=connection_name_or_url,
        sheet_name=sheet_name,
        output_sql_path=output_sql_path,
        on_conflict_action=on_conflict_action,
        fk_lookups=fk_lookups,
        price_history_table=price_history_table,
        db_resolver_func=db_resolver_func,
    )
    return dict(plan)


def sync_master_to_db(
    excel_path: str,
    target_table: str,
    key_columns: List[str],
    column_mapping: Dict[str, str],
    connection_name_or_url: str,
    sheet_name: Optional[Union[str, int]] = 0,
    fk_lookups: Optional[Dict[str, Dict[str, str]]] = None,
    dry_run: bool = True,
    chunk_size: int = 500,
    db_resolver_func=None,
) -> Dict[str, Any]:
    """
    Safely execute master data synchronization against live PostgreSQL/MySQL/SQLite database
    using parameterized SQLAlchemy execution.
    Supports transactional dry-run mode that guarantees zero database side-effects while
    validating constraints, types, and primary keys.

    Note on MySQL/MariaDB semantics:
    - ``ON DUPLICATE KEY UPDATE`` matches any PRIMARY KEY or UNIQUE index on the target table,
      not solely ``key_columns``, and ``VALUES(col)`` is deprecated in MySQL >= 8.0.20.
    - ``INSERT IGNORE`` (when all columns are keys) suppresses/downgrades other row-level errors
      (e.g. truncation or invalid values) beyond duplicate keys.
    """
    t_start = datetime.now()
    plan, param_ops = _build_master_migration_plan(
        excel_path=excel_path,
        target_table=target_table,
        key_columns=key_columns,
        column_mapping=column_mapping,
        connection_name_or_url=connection_name_or_url,
        sheet_name=sheet_name,
        fk_lookups=fk_lookups,
        db_resolver_func=db_resolver_func,
    )

    if plan["fk_unresolved_errors_count"] > 0:
        return {
            "status": "aborted",
            "reason": f"Foreign key validation failed for {plan['fk_unresolved_errors_count']} rows.",
            "fk_errors": plan["fk_errors_sample"],
            "dialect": plan["dialect"],
            "dialect_warnings": plan["dialect_warnings"],
        }

    db_url = db_resolver_func(connection_name_or_url) if db_resolver_func else connection_name_or_url
    engine = create_engine(resolve_sqlalchemy_url(db_url))

    executed_count = 0
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            for stmt_sql, params in param_ops:
                conn.execute(text(stmt_sql), params)
                executed_count += 1

            if dry_run:
                trans.rollback()
                mode_status = "dry_run_success"
                msg = f"Dry-run simulation succeeded. Verified {executed_count} statements against {target_table}. Transaction rolled back."
            else:
                trans.commit()
                mode_status = "committed"
                msg = f"Successfully synced {executed_count} master rows into {target_table}."

        except Exception as e:
            trans.rollback()
            raise RuntimeError(f"Database sync failed during transaction: {str(e)}")

    duration = (datetime.now() - t_start).total_seconds()

    return {
        "status": mode_status,
        "message": msg,
        "dry_run": dry_run,
        "rows_processed": executed_count,
        "target_table": target_table,
        "dialect": plan["dialect"],
        "dialect_warnings": plan["dialect_warnings"],
        "duration_seconds": round(duration, 3),
    }


def _build_multi_table_migration_plan(
    excel_path: str,
    table_mappings: List[Dict[str, Any]],
    connection_name_or_url: Optional[str] = None,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
    db_resolver_func=None,
) -> Tuple[MultiTableMigrationPlan, List[Tuple[str, Dict[str, Any]]]]:
    t_start = datetime.now()
    xl_file = Path(excel_path).resolve()
    if not xl_file.exists():
        raise FileNotFoundError(f"Excel file not found: {xl_file}")
    if not isinstance(table_mappings, list) or not table_mappings:
        raise ValueError("table_mappings must be a non-empty list of mapping specifications.")

    engine = None
    if connection_name_or_url:
        db_url = db_resolver_func(connection_name_or_url) if db_resolver_func else connection_name_or_url
        engine = create_engine(resolve_sqlalchemy_url(db_url))

    all_insert_stmts: List[str] = []
    all_param_ops: List[Tuple[str, Dict[str, Any]]] = []
    sql_chunks: List[str] = [
        f"-- Multi-Table Migration Script\n-- Generated from {xl_file.name} at {datetime.now().isoformat()}\nBEGIN;\n"
    ]
    all_fk_errors: List[FkError] = []
    table_summaries: List[TableMigrationSummary] = []
    total_rows_read = 0
    uses_mysql_update = False
    uses_mysql_ignore = False
    dialect_name, _ = _resolve_dialect(engine)
    is_mysql = dialect_name in ("mysql", "mariadb")

    with pd.ExcelFile(xl_file) as xls:
        for spec in table_mappings:
            if not isinstance(spec, dict):
                raise ValueError("Each item in table_mappings must be a dict.")

            sheet_name = spec.get("sheet_name", 0)
            target_table = spec.get("target_table")
            key_columns = spec.get("key_columns") or []
            raw_col_map = spec.get("column_mapping") or spec.get("column_mapping_json")
            col_mapping = json.loads(raw_col_map) if isinstance(raw_col_map, str) else raw_col_map
            raw_fk = spec.get("fk_lookups") or spec.get("fk_lookups_json")
            fk_lookups = json.loads(raw_fk) if isinstance(raw_fk, str) else raw_fk
            conflict_action = spec.get("on_conflict_action") or on_conflict_action

            if not target_table or not key_columns or not isinstance(col_mapping, dict):
                raise ValueError(
                    "Each table mapping requires 'target_table', 'key_columns', and 'column_mapping'."
                )

            df = pd.read_excel(xls, sheet_name=sheet_name)
            stmts, param_ops, fk_errors, row_count = _generate_table_operations(
                df=df,
                target_table=target_table,
                key_columns=key_columns,
                column_mapping=col_mapping,
                engine=engine,
                on_conflict_action=conflict_action,
                fk_lookups=fk_lookups,
            )

            if is_mysql:
                db_cols = list(col_mapping.values())
                has_update_cols = any(c not in key_columns for c in db_cols)
                if conflict_action.lower() == "update" and has_update_cols:
                    uses_mysql_update = True
                else:
                    uses_mysql_ignore = True

            total_rows_read += row_count
            all_fk_errors.extend(fk_errors)
            all_insert_stmts.extend(stmts)
            all_param_ops.extend(param_ops)

            sql_chunks.append(f"\n-- Table: {target_table} (sheet: {sheet_name})")
            sql_chunks.extend(stmts)

            table_summaries.append(
                {
                    "sheet_name": sheet_name,
                    "target_table": target_table,
                    "total_excel_rows": row_count,
                    "valid_migratable_rows": len(stmts),
                    "fk_unresolved_errors_count": len(fk_errors),
                }
            )

    sql_chunks.append("\nCOMMIT;\n")

    out_file_str = None
    if output_sql_path:
        out_p = Path(output_sql_path).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            f.write("\n".join(sql_chunks))
        out_file_str = str(out_p)

    duration = (datetime.now() - t_start).total_seconds()
    dialect_warnings = (
        _mysql_dialect_warnings(uses_update=uses_mysql_update, uses_ignore=uses_mysql_ignore)
        if is_mysql
        else []
    )
    plan: MultiTableMigrationPlan = {
        "status": "success",
        "dialect": dialect_name,
        "tables_count": len(table_summaries),
        "total_excel_rows": total_rows_read,
        "valid_migratable_rows": len(all_insert_stmts),
        "fk_unresolved_errors_count": len(all_fk_errors),
        "fk_errors_sample": all_fk_errors[:10],
        "generated_statements_count": len(all_insert_stmts),
        "output_sql_file": out_file_str,
        "sql_preview": sql_chunks[:6],
        "tables": table_summaries,
        "dialect_warnings": dialect_warnings,
        "duration_seconds": round(duration, 3),
    }
    return plan, all_param_ops


def generate_multi_table_migration_plan(
    excel_path: str,
    table_mappings: List[Dict[str, Any]],
    connection_name_or_url: Optional[str] = None,
    output_sql_path: Optional[str] = None,
    on_conflict_action: str = "update",
    db_resolver_func=None,
) -> Dict[str, Any]:
    """Generate a single atomic multi-table SQL migration script from multiple sheets of an Excel workbook."""
    plan, _ = _build_multi_table_migration_plan(
        excel_path=excel_path,
        table_mappings=table_mappings,
        connection_name_or_url=connection_name_or_url,
        output_sql_path=output_sql_path,
        on_conflict_action=on_conflict_action,
        db_resolver_func=db_resolver_func,
    )
    return dict(plan)


def sync_multi_table_to_db(
    excel_path: str,
    table_mappings: List[Dict[str, Any]],
    connection_name_or_url: str,
    dry_run: bool = True,
    on_conflict_action: str = "update",
    db_resolver_func=None,
) -> Dict[str, Any]:
    """
    Synchronize multiple Excel sheets into multiple DB tables within a single atomic transaction
    using parameterized SQLAlchemy execution.
    """
    t_start = datetime.now()
    plan, all_param_ops = _build_multi_table_migration_plan(
        excel_path=excel_path,
        table_mappings=table_mappings,
        connection_name_or_url=connection_name_or_url,
        on_conflict_action=on_conflict_action,
        db_resolver_func=db_resolver_func,
    )

    if plan["fk_unresolved_errors_count"] > 0:
        return {
            "status": "aborted",
            "reason": f"Foreign key validation failed for {plan['fk_unresolved_errors_count']} rows.",
            "fk_errors": plan["fk_errors_sample"],
            "tables": plan["tables"],
            "dialect": plan["dialect"],
            "dialect_warnings": plan["dialect_warnings"],
        }

    db_url = db_resolver_func(connection_name_or_url) if db_resolver_func else connection_name_or_url
    engine = create_engine(resolve_sqlalchemy_url(db_url))

    executed_count = 0
    with engine.connect() as conn:
        trans = conn.begin()
        try:
            for stmt_sql, params in all_param_ops:
                conn.execute(text(stmt_sql), params)
                executed_count += 1

            if dry_run:
                trans.rollback()
                mode_status = "dry_run_success"
                msg = (
                    f"Dry-run simulation succeeded. Verified {executed_count} statements across "
                    f"{plan['tables_count']} tables. Transaction rolled back."
                )
            else:
                trans.commit()
                mode_status = "committed"
                msg = f"Successfully synced {executed_count} rows across {plan['tables_count']} tables."
        except Exception as e:
            trans.rollback()
            raise RuntimeError(f"Multi-table database sync failed during transaction: {str(e)}")

    duration = (datetime.now() - t_start).total_seconds()
    return {
        "status": mode_status,
        "message": msg,
        "dry_run": dry_run,
        "tables_count": plan["tables_count"],
        "rows_processed": executed_count,
        "tables": plan["tables"],
        "dialect": plan["dialect"],
        "dialect_warnings": plan["dialect_warnings"],
        "duration_seconds": round(duration, 3),
    }
