#!/usr/bin/env python3
"""
Unified Database MCP Server for PostgreSQL and MySQL
Part of mcp-win-stdio.
"""

import atexit
import base64
import collections
import csv
import decimal
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time as _time
import uuid
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union, cast
from urllib.parse import unquote, urlparse

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

# Database drivers
try:
    import psycopg2
    from psycopg2.extras import RealDictCursor

    PG_ERROR = psycopg2.Error
except (ImportError, Exception):
    psycopg2 = None
    RealDictCursor = None
    PG_ERROR = Exception

try:
    import pymysql
    from pymysql.cursors import DictCursor

    MY_ERROR = pymysql.MySQLError
except (ImportError, Exception):
    pymysql = None
    DictCursor = None
    MY_ERROR = Exception

mcp = FastMCP("database-mcp")


_SNAPSHOT_ENCODING = "mws-lossless-values-v1"


def _encode_snapshot_value(value: Any) -> List[Any]:
    if value is None:
        return ["null"]
    if isinstance(value, bool):
        return ["bool", value]
    if isinstance(value, int):
        return ["int", str(value)]
    if isinstance(value, float):
        return ["float", repr(value)]
    if isinstance(value, str):
        return ["str", value]
    if isinstance(value, decimal.Decimal):
        return ["decimal", str(value)]
    if isinstance(value, bytes):
        return ["bytes", base64.b64encode(value).decode("ascii")]
    if isinstance(value, bytearray):
        return ["bytearray", base64.b64encode(value).decode("ascii")]
    if isinstance(value, memoryview):
        return ["memoryview", base64.b64encode(value.tobytes()).decode("ascii")]
    if isinstance(value, uuid.UUID):
        return ["uuid", str(value)]
    if isinstance(value, datetime):
        return ["datetime", value.isoformat(), value.fold]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    if isinstance(value, time):
        return ["time", value.isoformat(), value.fold]
    if isinstance(value, list):
        return ["list", [_encode_snapshot_value(item) for item in value]]
    if isinstance(value, tuple):
        return ["tuple", [_encode_snapshot_value(item) for item in value]]
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("Snapshot JSON/object values must use string keys.")
        return ["dict", [[key, _encode_snapshot_value(item)] for key, item in value.items()]]
    raise TypeError(f"Unsupported before-image value type: {type(value).__module__}.{type(value).__qualname__}")


def _decode_snapshot_value(encoded: Any) -> Any:
    if not isinstance(encoded, list) or not encoded or not isinstance(encoded[0], str):
        raise ValueError("Malformed lossless before-image value.")

    kind = encoded[0]
    if kind == "null" and len(encoded) == 1:
        return None
    if kind == "bool" and len(encoded) == 2 and isinstance(encoded[1], bool):
        return encoded[1]
    if kind == "int" and len(encoded) == 2:
        return int(encoded[1])
    if kind == "float" and len(encoded) == 2:
        return float(encoded[1])
    if kind == "str" and len(encoded) == 2 and isinstance(encoded[1], str):
        return encoded[1]
    if kind == "decimal" and len(encoded) == 2:
        return decimal.Decimal(encoded[1])
    if kind in ("bytes", "bytearray", "memoryview") and len(encoded) == 2:
        raw = base64.b64decode(encoded[1], validate=True)
        if kind == "bytearray":
            return bytearray(raw)
        if kind == "memoryview":
            return memoryview(raw)
        return raw
    if kind == "uuid" and len(encoded) == 2:
        return uuid.UUID(encoded[1])
    if kind == "datetime" and len(encoded) == 3:
        return datetime.fromisoformat(encoded[1]).replace(fold=int(encoded[2]))
    if kind == "date" and len(encoded) == 2:
        return date.fromisoformat(encoded[1])
    if kind == "time" and len(encoded) == 3:
        return time.fromisoformat(encoded[1]).replace(fold=int(encoded[2]))
    if kind in ("list", "tuple") and len(encoded) == 2 and isinstance(encoded[1], list):
        values = [_decode_snapshot_value(item) for item in encoded[1]]
        return values if kind == "list" else tuple(values)
    if kind == "dict" and len(encoded) == 2 and isinstance(encoded[1], list):
        decoded: Dict[str, Any] = {}
        for pair in encoded[1]:
            if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
                raise ValueError("Malformed lossless before-image object.")
            decoded[pair[0]] = _decode_snapshot_value(pair[1])
        return decoded
    raise ValueError(f"Unknown or malformed lossless before-image value type: {kind}")


def _encode_snapshot_rows(rows: Any) -> List[Dict[str, Any]]:
    if not isinstance(rows, list):
        raise TypeError("Before-image rows must be a list.")
    encoded_rows = []
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(column, str) for column in row):
            raise TypeError("Before-image rows must be dictionaries with string column names.")
        encoded_rows.append({column: _encode_snapshot_value(value) for column, value in row.items()})
    return encoded_rows


def _decode_snapshot_rows(rows: Any) -> List[Dict[str, Any]]:
    if not isinstance(rows, list):
        raise ValueError("Malformed lossless before-image rows.")
    decoded_rows = []
    for row in rows:
        if not isinstance(row, dict) or not all(isinstance(column, str) for column in row):
            raise ValueError("Malformed lossless before-image row.")
        decoded_rows.append({column: _decode_snapshot_value(value) for column, value in row.items()})
    return decoded_rows


def _encode_before_image(before_image: Dict[str, Any]) -> Dict[str, Any]:
    encoded = dict(before_image)
    if encoded.get("snapshot_encoding") == _SNAPSHOT_ENCODING:
        raise ValueError("Before-image is already encoded.")
    encoded["snapshot_encoding"] = _SNAPSHOT_ENCODING
    encoded["rows"] = _encode_snapshot_rows(before_image.get("rows", []))
    children = before_image.get("cascaded_children", {})
    if not isinstance(children, dict):
        raise TypeError("Before-image cascaded children must be an object.")
    encoded_children = {}
    for table, child_data in children.items():
        if not isinstance(table, str) or not isinstance(child_data, dict):
            raise TypeError("Before-image cascaded child entries must be named objects.")
        encoded_child = dict(child_data)
        encoded_child["rows"] = _encode_snapshot_rows(child_data.get("rows", []))
        encoded_children[table] = encoded_child
    encoded["cascaded_children"] = encoded_children
    json.dumps(encoded, ensure_ascii=False, allow_nan=False)
    return encoded


def _decode_before_image(before_image: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(before_image, dict):
        raise ValueError("Malformed before-image object.")
    if before_image.get("snapshot_encoding") != _SNAPSHOT_ENCODING:
        return before_image
    decoded = dict(before_image)
    decoded["rows"] = _decode_snapshot_rows(before_image.get("rows", []))
    children = before_image.get("cascaded_children", {})
    if not isinstance(children, dict):
        raise ValueError("Malformed lossless before-image cascaded children.")
    decoded_children = {}
    for table, child_data in children.items():
        if not isinstance(table, str) or not isinstance(child_data, dict):
            raise ValueError("Malformed lossless before-image cascaded child.")
        decoded_child = dict(child_data)
        decoded_child["rows"] = _decode_snapshot_rows(child_data.get("rows", []))
        decoded_children[table] = decoded_child
    decoded["cascaded_children"] = decoded_children
    return decoded


def _validate_snapshot_values(
    rows: List[Dict[str, Any]], column_types: Dict[str, Optional[int]], engine: str
) -> None:
    try:
        for row in rows:
            for column, value in row.items():
                _encode_snapshot_value(value)
                type_code = column_types.get(column)
                is_json = (
                    (engine == "postgres" and type_code in (114, 3802))
                    or (engine == "mysql" and type_code == 245)
                )
                if is_json and value is None:
                    raise ValueError(
                        f"Cannot distinguish SQL NULL from JSON null in column '{column}'; "
                        "lossless undo is unavailable."
                    )
                if is_json:
                    json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError, decimal.InvalidOperation) as serialization_error:
        raise ValueError(f"Before-image value cannot be serialized safely: {serialization_error}") from serialization_error


def _snapshot_bind_values(
    row: Dict[str, Any], column_types: Optional[Dict[str, Any]], engine: str
) -> List[Any]:
    types = column_types or {}
    values = []
    for column, value in row.items():
        type_code = types.get(column)
        if value is None:
            values.append(None)
        elif engine == "postgres" and type_code in (114, 3802):
            if psycopg2 is None:
                raise RuntimeError("Cannot restore PostgreSQL JSON values without the psycopg2 driver.")
            from psycopg2.extras import Json

            values.append(Json(value))
        elif engine == "mysql" and type_code == 245 and isinstance(value, (dict, list, tuple)):
            values.append(json.dumps(value, ensure_ascii=False, allow_nan=False))
        elif isinstance(value, memoryview):
            values.append(value.tobytes())
        elif isinstance(value, bytearray):
            values.append(bytes(value))
        else:
            values.append(value)
    return values

try:
    from mcp_win_stdio.core.config import DB_CONNECTIONS_FILE, USER_DIR, ensure_workspace_dirs
except Exception:
    USER_DIR = Path.home() / ".mcp-win-stdio"
    DB_CONNECTIONS_FILE = USER_DIR / "db_connections.json"

    def ensure_workspace_dirs():
        USER_DIR.mkdir(parents=True, exist_ok=True)
        return {"root": USER_DIR}

LEGACY_DB_CONFIG = Path.home() / ".gemini" / "config" / "mcp-servers" / "database-mcp" / "connections.json"

# Global connection registry & cache
_RAW_CONFIG: Dict[str, Any] = {}
_CONNECTION_REGISTRY: Dict[str, Any] = {}
_ACTIVE_CONNECTION: Optional[str] = None


def _normalize_connection_param(conn: Any) -> Optional[str]:
    """Normalize connection argument, handling null, empty, None, or 'default' string representations from LLM tool calls."""
    if conn is None:
        return None
    s = str(conn).strip()
    if s.lower() in ("", "null", "none", "undefined", "default"):
        return None
    return s


def _is_db_url(url: Any) -> bool:
    """Check if value is a valid database URL string."""
    if not isinstance(url, str):
        return False
    s = url.strip()
    return any(s.startswith(p) for p in ("postgresql://", "postgres://", "mysql://"))


def _fetch_all(cur: Any) -> List[Any]:
    """Safely fetch all rows from cursor as a list of dictionaries/records."""
    rows = cur.fetchall()
    return list(rows) if rows else []


def _fetch_one(cur: Any) -> Dict[str, Any]:
    """Safely fetch single row from cursor as a dictionary."""
    row = cur.fetchone()
    return dict(row) if row else {}


def _parse_url(url: Union[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Parse connection URL or connection dictionary into structured connection info."""
    if isinstance(url, dict):
        if "url" in url and isinstance(url["url"], str):
            return _parse_url(url["url"])
        engine = url.get("engine", url.get("type", "postgres")).lower()
        return {
            "engine": "postgres" if "postgres" in engine else "mysql",
            "host": url.get("host", "localhost"),
            "port": int(url.get("port") or (5432 if "postgres" in engine else 3306)),
            "user": unquote(str(url.get("user", url.get("username", "postgres" if "postgres" in engine else "root")))),
            "password": unquote(str(url.get("password", ""))),
            "database": url.get("database", url.get("dbname", "")),
        }

    u = urlparse(url)
    engine = "postgres" if u.scheme in ("postgres", "postgresql") else "mysql"
    dbname = u.path.lstrip("/") if u.scheme else ""
    return {
        "engine": engine,
        "host": u.hostname or "localhost",
        "port": u.port or (5432 if engine == "postgres" else 3306),
        "user": unquote(u.username or ("postgres" if engine == "postgres" else "root")),
        "password": unquote(u.password or ""),
        "database": dbname or ("postgres" if engine == "postgres" else ""),
    }


def _hydrate_conn_info(entry: Union[str, Dict[str, Any]], name: str, url: str) -> Dict[str, Any]:
    """Hydrate structured connection dictionary with safety metadata (mode, env, description)."""
    info = _parse_url(url)
    info["name"] = name
    info["url"] = url
    if isinstance(entry, dict):
        info["mode"] = entry.get("mode", "read_write").strip().lower()
        info["env"] = entry.get("env", "dev").strip().lower()
        info["description"] = str(entry.get("description", "")).strip()
    else:
        info["mode"] = "read_write"
        info["env"] = "dev"
        info["description"] = ""
    return info


class AuditPersistenceError(Exception):
    """Raised when a required audit record cannot be serialized or durably stored."""

    def __init__(self, message: str, *, audit_id: Optional[str] = None, phase: Optional[str] = None):
        super().__init__(message)
        self.audit_id = audit_id
        self.phase = phase


class CommitOutcomeUnknownError(Exception):
    """Raised when commit() fails and the transaction's commit state cannot be confirmed."""

    def __init__(
        self,
        message: str,
        *,
        audit_id: str,
        protection: str,
        original_error: Exception,
    ):
        super().__init__(message)
        self.audit_id = audit_id
        self.protection = protection
        self.original_error = original_error


def _new_audit_id() -> str:
    return f"aud_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"


def _audit_file_path() -> Path:
    return DB_CONNECTIONS_FILE.parent / "db_audit.jsonl"


def _prepare_audit_directory() -> Path:
    """Create the audit directory. Failures must surface; they are not optional."""
    ensure_workspace_dirs()
    audit_file = _audit_file_path()
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    return audit_file


def _append_durable_audit_record(record: Dict[str, Any]) -> None:
    """Append one JSONL audit line and fsync it. Never coerce unknown values with default=str."""
    audit_id = record.get("audit_id") if isinstance(record.get("audit_id"), str) else None
    phase = record.get("audit_phase") if isinstance(record.get("audit_phase"), str) else None
    try:
        payload = json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n"
    except (TypeError, ValueError) as exc:
        raise AuditPersistenceError(
            f"Audit record could not be serialized without lossy conversion: {exc}",
            audit_id=audit_id,
            phase=phase,
        ) from exc
    try:
        audit_file = _prepare_audit_directory()
    except Exception as exc:
        raise AuditPersistenceError(
            f"Audit directory could not be created: {exc}",
            audit_id=audit_id,
            phase=phase,
        ) from exc
    try:
        with open(audit_file, "a", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except Exception as exc:
        raise AuditPersistenceError(
            f"Audit record could not be durably written: {exc}",
            audit_id=audit_id,
            phase=phase,
        ) from exc


def _snapshot_is_undo_protected(before_image: Optional[Dict[str, Any]], engine: str) -> bool:
    if not before_image or before_image.get("undo_supported", True) is False:
        return False
    if engine == "mysql":
        return bool(before_image.get("rows"))
    return bool(before_image.get("rows") or before_image.get("cascaded_children"))


def _undo_protection_for(
    before_image: Optional[Dict[str, Any]], accept_no_undo: bool, engine: str
) -> str:
    if _snapshot_is_undo_protected(before_image, engine):
        return "protected"
    if accept_no_undo:
        return "accepted_no_undo"
    return "not_applicable"


def _build_mutation_audit_record(
    *,
    audit_id: str,
    connection: str,
    sql: str,
    rows_affected: int,
    dry_run: bool,
    status: str,
    phase: str,
    outcome: str,
    protection: str,
    duration_ms: float = 0.0,
    before_image: Optional[Dict[str, Any]] = None,
    include_before_image: bool = False,
) -> Dict[str, Any]:
    record: Dict[str, Any] = {
        "audit_id": audit_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "connection": connection,
        "sql": sql,
        "rows_affected": rows_affected,
        "dry_run": dry_run,
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "audit_phase": phase,
        "mutation_outcome": outcome,
        "undo_protection": protection,
    }
    if include_before_image and protection == "protected":
        if not isinstance(before_image, dict):
            raise AuditPersistenceError(
                "Undo-protected mutation is missing a complete before-image.",
                audit_id=audit_id,
                phase=phase,
            )
        try:
            record["before_image"] = _encode_before_image(before_image)
        except (TypeError, ValueError) as exc:
            raise AuditPersistenceError(
                f"Before-image could not be serialized without lossy conversion: {exc}",
                audit_id=audit_id,
                phase=phase,
            ) from exc
    return record


def _audit_persistence_failure_response(
    exc: AuditPersistenceError, connection: str
) -> Dict[str, Any]:
    return {
        "error": True,
        "isError": True,
        "connection": connection,
        "committed": False,
        "undoSupported": False,
        "auditComplete": False,
        "auditDurable": False,
        "auditPhase": exc.phase,
        "message": str(exc),
    }


def _commit_outcome_unknown_response(
    exc: CommitOutcomeUnknownError, connection: str
) -> Dict[str, Any]:
    return {
        "error": True,
        "isError": True,
        "connection": connection,
        "committed": None,
        "commitOutcomeUnknown": True,
        "undoSupported": False,
        "auditId": exc.audit_id,
        "auditPhase": "unknown",
        "mutationOutcome": "commit_outcome_unknown",
        "auditComplete": False,
        "auditDurable": True,
        "undoProtection": exc.protection,
        "message": (
            f"Database commit raised an error ({exc}); the commit outcome is unknown and cannot be "
            "assumed rolled back. The pending audit record is durable; reconcile the database state "
            "before retrying or attempting undo_query."
        ),
    }


def _incomplete_audit_response(audit_result: Dict[str, Any], connection: str) -> Dict[str, Any]:
    return {
        "error": True,
        "isError": True,
        "connection": connection,
        "committed": True,
        "undoSupported": False,
        "auditId": audit_result.get("auditId"),
        "auditPhase": "pending",
        "auditComplete": False,
        "auditDurable": True,
        "undoProtection": audit_result.get("undoProtection"),
        "auditError": audit_result.get("auditError"),
        "message": audit_result.get("message"),
    }


def _apply_durable_audit(res_obj: Dict[str, Any], audit_result: Dict[str, Any]) -> Dict[str, Any]:
    """Merge a durable-audit result. An incomplete final status is never reported as undoable."""
    res_obj["auditId"] = audit_result.get("auditId")
    res_obj["auditPhase"] = audit_result.get("auditPhase")
    res_obj["auditComplete"] = audit_result.get("auditComplete")
    res_obj["auditDurable"] = audit_result.get("auditDurable")
    res_obj["undoProtection"] = audit_result.get("undoProtection")
    res_obj["committed"] = audit_result.get("committed", False)
    if not audit_result.get("auditComplete"):
        res_obj["error"] = True
        res_obj["isError"] = True
        res_obj["undoSupported"] = False
        res_obj["committed"] = True
        res_obj["auditPhase"] = "pending"
        res_obj["message"] = audit_result.get("message")
        res_obj["auditError"] = audit_result.get("auditError")
    return res_obj


def _finish_mutation_audit(
    *,
    audit_id: str,
    connection: str,
    sql: str,
    rows_affected: int,
    status: str,
    protection: str,
    before_image: Optional[Dict[str, Any]],
    duration_ms: float = 0.0,
) -> Dict[str, Any]:
    """Append the post-commit status line. Failure leaves the pending line as the durable record."""
    try:
        _append_durable_audit_record(
            _build_mutation_audit_record(
                audit_id=audit_id,
                connection=connection,
                sql=sql,
                rows_affected=rows_affected,
                dry_run=False,
                status=status,
                phase="committed",
                outcome="committed",
                protection=protection,
                duration_ms=duration_ms,
                before_image=before_image,
                include_before_image=False,
            )
        )
    except AuditPersistenceError as exc:
        return {
            "auditId": audit_id,
            "auditPhase": "pending",
            "auditComplete": False,
            "auditDurable": True,
            "undoProtection": protection,
            "committed": True,
            "auditError": str(exc),
            "message": (
                "The database mutation committed, but the final audit-status record could not be persisted. "
                "The pending audit record is durable and is not a completed undo snapshot. "
                "Reconcile it before attempting undo_query."
            ),
        }
    return {
        "auditId": audit_id,
        "auditPhase": "committed",
        "auditComplete": True,
        "auditDurable": True,
        "undoProtection": protection,
        "committed": True,
    }


def _persist_pending_mutation_audit(
    *,
    connection: str,
    sql: str,
    rows_affected: int,
    status: str,
    before_image: Optional[Dict[str, Any]],
    accept_no_undo: bool,
    engine: str,
    duration_ms: float = 0.0,
    audit_id: Optional[str] = None,
) -> Tuple[str, str]:
    protection = _undo_protection_for(before_image, accept_no_undo, engine)
    eff_audit_id = audit_id or _new_audit_id()
    _append_durable_audit_record(
        _build_mutation_audit_record(
            audit_id=eff_audit_id,
            connection=connection,
            sql=sql,
            rows_affected=rows_affected,
            dry_run=False,
            status=status,
            phase="pending",
            outcome="pending",
            protection=protection,
            duration_ms=duration_ms,
            before_image=before_image,
            include_before_image=True,
        )
    )
    return eff_audit_id, protection


def _mark_audit_failed(
    audit_id: str,
    connection: str,
    sql: str,
    status: str,
    protection: str,
) -> None:
    _append_durable_audit_record(
        _build_mutation_audit_record(
            audit_id=audit_id,
            connection=connection,
            sql=sql,
            rows_affected=-1,
            dry_run=False,
            status=status,
            phase="failed",
            outcome="rolled_back",
            protection=protection,
            include_before_image=False,
        )
    )


def _mark_audit_unknown(
    audit_id: str,
    connection: str,
    sql: str,
    status: str,
    protection: str,
    *,
    outcome: str = "commit_outcome_unknown",
) -> None:
    _append_durable_audit_record(
        _build_mutation_audit_record(
            audit_id=audit_id,
            connection=connection,
            sql=sql,
            rows_affected=-1,
            dry_run=False,
            status=status,
            phase="unknown",
            outcome=outcome,
            protection=protection,
            include_before_image=False,
        )
    )


def _mark_audit_partial(
    audit_id: str,
    connection: str,
    sql: str,
    status: str,
    protection: str,
) -> None:
    _append_durable_audit_record(
        _build_mutation_audit_record(
            audit_id=audit_id,
            connection=connection,
            sql=sql,
            rows_affected=-1,
            dry_run=False,
            status=status,
            phase="partial",
            outcome="partial_commit_possible",
            protection=protection,
            include_before_image=False,
        )
    )


def _commit_with_required_audit(
    *,
    connection: str,
    sql: str,
    rows_affected: int,
    status: str,
    before_image: Optional[Dict[str, Any]],
    accept_no_undo: bool,
    engine: str,
    commit: Any,
    rollback: Any,
    duration_ms: float = 0.0,
) -> Dict[str, Any]:
    """Persist the pending audit, then commit. A failed pending write rolls the mutation back."""
    try:
        audit_id, protection = _persist_pending_mutation_audit(
            connection=connection,
            sql=sql,
            rows_affected=rows_affected,
            status=status,
            before_image=before_image,
            accept_no_undo=accept_no_undo,
            engine=engine,
            duration_ms=duration_ms,
        )
    except AuditPersistenceError:
        try:
            rollback()
        except Exception:
            pass
        raise
    try:
        commit()
    except Exception as commit_exc:
        try:
            rollback()
        except Exception:
            pass
        try:
            _mark_audit_unknown(
                audit_id,
                connection,
                sql,
                "COMMIT OUTCOME UNKNOWN",
                protection,
                outcome="commit_outcome_unknown",
            )
        except AuditPersistenceError:
            pass
        raise CommitOutcomeUnknownError(
            str(commit_exc),
            audit_id=audit_id,
            protection=protection,
            original_error=commit_exc,
        ) from commit_exc
    return _finish_mutation_audit(
        audit_id=audit_id,
        connection=connection,
        sql=sql,
        rows_affected=rows_affected,
        status=status,
        protection=protection,
        before_image=before_image,
        duration_ms=duration_ms,
    )


def _log_statement_audit(
    connection: str,
    sql: str,
    rows_affected: int,
    dry_run: bool,
    status: str,
    duration_ms: float = 0.0,
    before_image: Optional[Dict[str, Any]] = None,
    audit_id: Optional[str] = None,
    audit_phase: Optional[str] = None,
    mutation_outcome: Optional[str] = None,
    undo_protection: Optional[str] = None,
) -> str:
    """Append one durable audit line. Raises AuditPersistenceError instead of swallowing it."""
    eff_audit_id = audit_id or _new_audit_id()
    record: Dict[str, Any] = {
        "audit_id": eff_audit_id,
        "timestamp": datetime.now(UTC).isoformat(),
        "connection": connection,
        "sql": sql,
        "rows_affected": rows_affected,
        "dry_run": dry_run,
        "status": status,
        "duration_ms": round(duration_ms, 2),
    }
    if audit_phase is not None:
        record["audit_phase"] = audit_phase
    if mutation_outcome is not None:
        record["mutation_outcome"] = mutation_outcome
    if undo_protection is not None:
        record["undo_protection"] = undo_protection
    if before_image:
        try:
            record["before_image"] = _encode_before_image(before_image)
        except (TypeError, ValueError) as exc:
            raise AuditPersistenceError(
                f"Before-image could not be serialized without lossy conversion: {exc}",
                audit_id=eff_audit_id,
                phase=audit_phase,
            ) from exc
    _append_durable_audit_record(record)
    return eff_audit_id


def _record_noncommitting_audit(
    connection: str,
    sql: str,
    rows_affected: int,
    status: str,
    *,
    before_image: Optional[Dict[str, Any]] = None,
    undo_protection: str = "not_applicable",
    phase: str = "dry_run",
    outcome: str = "rolled_back",
) -> Optional[Dict[str, Any]]:
    """Record a rolled-back or validated statement. Returns an error payload, or None on success."""
    try:
        _log_statement_audit(
            connection,
            sql,
            rows_affected,
            True,
            status,
            before_image=before_image,
            audit_phase=phase,
            mutation_outcome=outcome,
            undo_protection=undo_protection,
        )
    except AuditPersistenceError as exc:
        return {
            "error": True,
            "isError": True,
            "auditComplete": False,
            "auditDurable": False,
            "undoSupported": False,
            "committed": False,
            "auditError": str(exc),
            "message": str(exc),
        }
    return None


def _fold_audit_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse JSONL lines that share an audit_id. Later lines overlay earlier ones.

    A completion line may omit before_image; the pending line's image is kept.
    """
    folded: Dict[str, Dict[str, Any]] = {}
    last_pos: Dict[str, int] = {}
    for index, rec in enumerate(records):
        audit_id = rec.get("audit_id")
        key = audit_id if isinstance(audit_id, str) and audit_id else f"__line_{index}"
        if key not in folded:
            folded[key] = dict(rec)
        else:
            previous_image = folded[key].get("before_image")
            folded[key].update(rec)
            if "before_image" not in rec and previous_image is not None:
                folded[key]["before_image"] = previous_image
        last_pos[key] = index
    order = sorted(folded, key=lambda item: last_pos[item])
    return [folded[key] for key in order]


def _audit_record_undo_block(rec: Dict[str, Any]) -> Optional[str]:
    """Return why this effective audit record must not be treated as safely undoable."""
    phase = rec.get("audit_phase")
    outcome = rec.get("mutation_outcome")
    protection = rec.get("undo_protection")
    audit_id = rec.get("audit_id", "unknown")
    if rec.get("dry_run") is True or phase == "dry_run":
        return f"Audit record '{audit_id}' is a dry run and does not represent a committed mutation."
    if phase in ("pending", "failed", "rolled_back", "unknown", "partial") or outcome in (
        "pending",
        "rolled_back",
        "not_executed",
        "commit_outcome_unknown",
        "partial_commit_possible",
    ):
        state = phase or outcome
        return (
            f"Audit record '{audit_id}' is {state} and is not a completed undo snapshot. "
            "Reconcile it before attempting undo_query."
        )
    if protection == "accepted_no_undo":
        return (
            f"Audit record '{audit_id}' is an explicitly accepted no-undo mutation. "
            "It is not reversible through undo_query."
        )
    if phase == "committed" and protection not in (None, "protected"):
        return (
            f"Audit record '{audit_id}' is committed without undo protection "
            f"('{protection}') and cannot be reversed through undo_query."
        )
    return None


def _clean_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", "", sql, flags=re.DOTALL)
    sql = re.sub(r"--[^\r\n]*", "", sql)
    return sql.strip()


def _sqlglot_read_dialect(engine: Optional[str]) -> Optional[str]:
    if engine and "postgres" in engine.lower():
        return "postgres"
    if engine and "mysql" in engine.lower():
        return "mysql"
    return None


_MYSQL_CHARSET_RE = re.compile(r"\A[A-Za-z0-9_]+\Z")


def _quote_mysql_ident(ident: str) -> str:
    """Safely quote a single MySQL/MariaDB identifier using backticks.

    Rejects non-strings, empty identifiers, and NUL bytes, and doubles embedded backticks.
    """
    if not isinstance(ident, str):
        raise ValueError(f"MySQL identifier must be a string, got {type(ident).__name__}.")
    if not ident:
        raise ValueError("MySQL identifier must not be empty.")
    if "\x00" in ident:
        raise ValueError("MySQL identifier contains invalid NUL byte.")
    return "`" + ident.replace("`", "``") + "`"


def _quote_mysql_table(table: str) -> str:
    """Safely quote a MySQL/MariaDB table identifier, handling optional schema.table."""
    if not isinstance(table, str) or not table.strip():
        raise ValueError("MySQL table identifier must be a non-empty string.")
    if "\x00" in table:
        raise ValueError("MySQL table identifier contains invalid NUL byte.")
    cleaned = table.strip()
    if "." in cleaned and "`" not in cleaned:
        parts = cleaned.split(".")
        if len(parts) == 2 and all(p.strip() for p in parts):
            return f"{_quote_mysql_ident(parts[0].strip())}.{_quote_mysql_ident(parts[1].strip())}"
    return _quote_mysql_ident(cleaned)


def _unverified_mutation(sql: str, reason: Optional[str] = None) -> Dict[str, Any]:
    cleaned = _clean_sql_comments(sql)
    is_cte = bool(re.match(r"^\s*WITH\b", cleaned, re.IGNORECASE))
    result: Dict[str, Any] = {
        "operation": "UNVERIFIED_CTE_MUTATION" if is_cte else "UNVERIFIED_MUTATION",
        "table": "unknown",
        "where": None,
    }
    if reason:
        result["parse_error"] = reason
    return result


def _cte_contains_mutation(with_clause: Optional[exp.Expression]) -> bool:
    if not with_clause:
        return False
    mutation_types = (exp.Delete, exp.Insert, exp.Merge, exp.TruncateTable, exp.Update)
    return any(
        isinstance(node, mutation_types)
        for cte in with_clause.expressions
        if isinstance(cte, exp.CTE)
        for node in cte.this.walk()
    )


def _mutation_target(
    target_expr: exp.Expression, dialect: Optional[str]
) -> Optional[Tuple[exp.Table, str, str]]:
    base = target_expr.this if isinstance(target_expr, exp.Join) else target_expr
    if not isinstance(base, exp.Table) or not isinstance(base.this, exp.Identifier):
        return None

    target_table = base.copy()
    target_table.set("joins", None)
    alias = target_table.args.get("alias")
    qualifier = alias.this.copy() if isinstance(alias, exp.TableAlias) else base.this.copy()
    table_expr = target_table.copy()
    table_expr.set("alias", None)
    table_sql = table_expr.sql(dialect=dialect)
    target_ref = exp.Column(this=exp.Star(), table=qualifier).sql(dialect=dialect)
    return target_table, table_sql, target_ref


def _parse_modifying_statement(sql: str, engine: Optional[str] = None) -> Optional[Dict[str, Any]]:
    dialect = _sqlglot_read_dialect(engine)
    cleaned = _clean_sql_comments(sql)
    mutation_prefix = re.match(r"^\s*(?:UPDATE|DELETE|TRUNCATE)\b", cleaned, re.IGNORECASE)
    cte_prefix = re.match(r"^\s*WITH\b", cleaned, re.IGNORECASE)
    try:
        expression = sqlglot.parse_one(sql, read=dialect, error_level=sqlglot.ErrorLevel.RAISE)
        if expression is None:
            return _unverified_mutation(sql, "The SQL parser did not produce a statement.") if mutation_prefix else None
        return _classify_modifying_statement(sql, dialect, expression)  # type: ignore[arg-type]
    except SqlglotError as parse_error:
        cte_mutation = False
        if cte_prefix:
            try:
                cte_mutation = any(
                    token.token_type.name in {"INSERT", "UPDATE", "DELETE", "MERGE"}
                    for token in sqlglot.tokenize(sql, read=dialect)
                )
            except SqlglotError:
                cte_mutation = False
        if mutation_prefix or cte_mutation:
            return _unverified_mutation(sql, str(parse_error))
        return None


def _classify_modifying_statement(
    sql: str, dialect: Optional[str], expression: exp.Expression
) -> Optional[Dict[str, Any]]:
    with_clause = expression.args.get("with_")
    cte_prefix = with_clause.sql(dialect=dialect) if with_clause else None
    if _cte_contains_mutation(with_clause):
        return {
            "operation": "DATA_MODIFYING_CTE",
            "table": "unknown",
            "where": None,
            "cte_prefix": cte_prefix,
        }

    if isinstance(expression, exp.TruncateTable):
        tables = expression.expressions
        return {
            "operation": "TRUNCATE",
            "table": ", ".join(table.sql(dialect=dialect) for table in tables),
            "alias": None,
            "where": None,
            "cte_prefix": cte_prefix,
        }

    if isinstance(expression, (exp.Delete, exp.Update)):
        target_expr = expression.this
        target_info = _mutation_target(target_expr, dialect)
        if not target_info:
            return _unverified_mutation(sql, "The mutation target could not be identified.")

        base, table_sql, target_ref = target_info
        alias_expr = base.args.get("alias")
        target_alias = alias_expr.this.name if isinstance(alias_expr, exp.TableAlias) else None
        target_qualifier = target_alias or base.name
        if isinstance(expression, exp.Delete):
            delete_targets = expression.args.get("tables") or []
            if len(delete_targets) > 1:
                return _unverified_mutation(sql, "Multi-target DELETE statements are not supported.")
            if delete_targets:
                target_ref = delete_targets[0].sql(dialect=dialect)
        elif not expression.expressions:
            return _unverified_mutation(sql, "The UPDATE statement has no SET assignments.")
        elif isinstance(target_expr, exp.Join) or target_expr.args.get("joins"):
            for assignment in expression.expressions:
                lhs = assignment.this if isinstance(assignment, exp.EQ) else None
                if not isinstance(lhs, exp.Column) or (
                    not lhs.table or lhs.table.casefold() != target_qualifier.casefold()
                ):
                    return _unverified_mutation(
                        sql, "Joined UPDATE statements must assign columns only on the first target table."
                    )

        source_sql = target_expr.sql(dialect=dialect)
        is_joined = isinstance(target_expr, exp.Join) or bool(target_expr.args.get("joins"))
        if isinstance(expression, exp.Update):
            from_clause = expression.args.get("from_")
            if from_clause:
                sources_list = []
                from_target = from_clause.args.get("this")
                if isinstance(from_target, exp.Expression):
                    sources_list.append(from_target.sql(dialect=dialect))
                sources_list.extend(
                    item.sql(dialect=dialect)
                    for item in from_clause.expressions
                    if isinstance(item, exp.Expression)
                )
                sources = ", ".join(sources_list)
                source_sql = f"{source_sql}, {sources}"
                is_joined = True
        else:
            using = expression.args.get("using")
            if isinstance(using, list) and using:
                source_sql = f"{source_sql}, {', '.join(item.sql(dialect=dialect) for item in using)}"
                is_joined = True

        where_expr = expression.args.get("where")
        return {
            "operation": "UPDATE" if isinstance(expression, exp.Update) else "DELETE",
            "table": table_sql,
            "alias": target_alias,
            "where": where_expr.this.sql(dialect=dialect) if isinstance(where_expr, exp.Where) else None,
            "cte_prefix": cte_prefix,
            "_target_ref": target_ref,
            "_source_sql": source_sql,
            "_joined": is_joined,
            "_dialect": dialect,
            "_table_expr": base.copy(),
        }

    if re.match(r"^\s*(?:UPDATE|DELETE|TRUNCATE)\b", _clean_sql_comments(sql), re.IGNORECASE):
        return _unverified_mutation(sql, "The parsed statement is not a supported mutation form.")
    return None


def _check_write_policy(parsed: Optional[Dict[str, Any]], allow_unfiltered: bool = False, env: Optional[str] = None) -> Optional[str]:
    if not parsed:
        return None
    op = parsed.get("operation")
    has_where = bool(parsed.get("where"))
    table = parsed.get("table")

    if op in ("UPDATE", "DELETE") and not has_where:
        if not allow_unfiltered:
            return (
                f"Safety Guardrail: {op} statement has no WHERE clause on table '{table}'. "
                "Naked table-wide operations are blocked to prevent accidental data loss. "
                "Pass a specific WHERE clause, or explicitly set allow_unfiltered=True to bypass."
            )
    if op == "TRUNCATE" and not allow_unfiltered:
        return (
            f"Safety Guardrail: TRUNCATE is blocked on table '{table}' without explicit confirmation. "
            "Pass allow_unfiltered=True if you really intend to truncate."
        )
    if op in ("UNVERIFIED_MUTATION", "UNVERIFIED_CTE_MUTATION"):
        detail = f" Parser error: {parsed['parse_error']}" if parsed.get("parse_error") else ""
        return (
            "Safety Guardrail: Mutation parsing is unsupported or ambiguous; execution is blocked until the SQL "
            f"can be classified safely.{detail}"
        )
    if op == "DATA_MODIFYING_CTE" and not allow_unfiltered:
        return (
            f"Safety Guardrail: Data-modifying or unverified CTE statement ({op}) cannot be safely "
            "verified for WHERE clause boundaries and does not support automatic undo snapshots. "
            "Pass allow_unfiltered=True to confirm and execute."
        )
    return None


def _mask_sql_literals_and_comments(sql: str) -> str:
    """Replace SQL comments and single-quoted string literals with placeholders for safe keyword matching."""
    cleaned = _clean_sql_comments(sql)
    out: List[str] = []
    i = 0
    n = len(cleaned)
    in_sq = False
    while i < n:
        ch = cleaned[i]
        if in_sq:
            if ch == "'":
                if i + 1 < n and cleaned[i + 1] == "'":
                    i += 2
                    continue
                in_sq = False
                out.append("'")
            i += 1
        else:
            if ch == "'":
                in_sq = True
                out.append("'")
            else:
                out.append(ch)
            i += 1
    return "".join(out)


def _classify_destructive_ddl(sql: str) -> Optional[Dict[str, str]]:
    """
    Conservatively classify destructive DDL and ambiguous/dynamic SQL blocks.
    Returns metadata dict with 'kind' and 'impact' if destructive/ambiguous, else None.
    """
    cleaned = _clean_sql_comments(sql)
    if not cleaned:
        return None

    # Conservative fail-closed check for DO blocks and dynamic SQL (EXECUTE ...)
    if re.match(r"^\s*DO\b", cleaned, re.IGNORECASE) or re.search(
        r"\bEXECUTE\s+(?:IMMEDIATE\b|['\"(])", cleaned, re.IGNORECASE
    ):
        return {
            "kind": "DYNAMIC_OR_AMBIGUOUS_DDL",
            "impact": "DO blocks and dynamic EXECUTE statements cannot be statically verified and may perform destructive DDL or unfiltered writes.",
        }

    masked = _mask_sql_literals_and_comments(cleaned)

    if re.search(r"\bDROP\s+DATABASE\b", masked, re.IGNORECASE):
        return {
            "kind": "DROP_DATABASE",
            "impact": "Drops the entire database and all contained schemas, tables, and data.",
        }
    if re.search(r"\bDROP\s+SCHEMA\b", masked, re.IGNORECASE):
        return {
            "kind": "DROP_SCHEMA",
            "impact": "Drops the schema and potentially all contained tables, views, and functions.",
        }
    if re.search(r"\bDROP\s+(?:TEMPORARY\s+)?TABLE\b", masked, re.IGNORECASE):
        return {
            "kind": "DROP_TABLE",
            "impact": "Drops the table along with its rows, indexes, constraints, and triggers.",
        }
    if re.search(
        r"\bALTER\s+TABLE\b[\s\S]*?\bDROP\s+(?!CONSTRAINT\b|INDEX\b|KEY\b|PRIMARY\b|FOREIGN\b|CHECK\b|DEFAULT\b|NOT\s+NULL\b|TRIGGER\b|POLICY\b|RULE\b)(?:COLUMN\s+)?(?:IF\s+EXISTS\s+)?[`\"\w\.]+",
        masked,
        re.IGNORECASE,
    ):
        return {
            "kind": "DROP_COLUMN",
            "impact": "Removes the column from SQL access and discards its stored values.",
        }
    if re.search(r"\bTRUNCATE\s+(?:TABLE\s+)?", masked, re.IGNORECASE):
        return {
            "kind": "TRUNCATE",
            "impact": "Removes all rows from the table(s) without per-row before-image snapshots.",
        }
    return None


def _is_ddl_statement(sql: str) -> bool:
    """Return True if the statement is a DDL or DO block."""
    cleaned = _clean_sql_comments(sql)
    return bool(
        re.match(
            r"^\s*(?:CREATE|ALTER|DROP|TRUNCATE|RENAME|DO|COMMENT|GRANT|REVOKE)\b",
            cleaned,
            re.IGNORECASE,
        )
    )


def _is_mysql_implicit_commit_statement(sql: str) -> bool:
    """Return True if a statement can cause an implicit commit in MySQL."""
    if _is_ddl_statement(sql):
        return True
    cleaned = _clean_sql_comments(sql)
    return bool(
        re.match(
            r"^\s*(?:"
            # Account-management statements
            r"CREATE\s+USER|ALTER\s+USER|DROP\s+USER|RENAME\s+USER|"
            r"SET\s+(?:PASSWORD|DEFAULT\s+ROLE)\b|"
            # Transaction-control and locking statements
            r"START\s+TRANSACTION|BEGIN|COMMIT|LOCK\s+TABLES|UNLOCK\s+TABLES|"
            r"XA\s+(?:START|BEGIN|END|PREPARE|COMMIT|ROLLBACK|RECOVER)|"
            r"SET\s+(?:@@?(?:session\.)?)?autocommit\s*=\s*(?:1|ON|TRUE)\b|"
            # Table maintenance, administration, and plugin/component statements
            r"ANALYZE\s+TABLE|CHECK\s+TABLE|OPTIMIZE\s+TABLE|REPAIR\s+TABLE|"
            r"CACHE\s+INDEX|LOAD\s+INDEX|IMPORT\s+TABLE|"
            r"FLUSH|RESET|"
            r"INSTALL\s+(?:PLUGIN|COMPONENT)|UNINSTALL\s+(?:PLUGIN|COMPONENT)|"
            # Replication statements
            r"START\s+(?:SLAVE|REPLICA|GROUP_REPLICATION)|"
            r"STOP\s+(?:SLAVE|REPLICA|GROUP_REPLICATION)|"
            r"CHANGE\s+(?:MASTER|REPLICATION)|"
            r"PURGE\s+(?:BINARY|MASTER)\s+LOGS"
            r")\b",
            cleaned,
            re.IGNORECASE,
        )
    )


def _get_primary_key_columns(cur: Any, parsed: Dict[str, Any], engine: str) -> List[str]:
    table_expr = parsed["_table_expr"].copy()
    table_expr.set("alias", None)
    if engine == "postgres":
        cur.execute(
            """
            SELECT a.attname AS column_name
            FROM pg_index i
            JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)
            WHERE i.indrelid = %s::regclass
              AND i.indisprimary
            ORDER BY a.attnum;
            """,
            (table_expr.sql(dialect="postgres"),),
        )
    else:
        schema_expr = table_expr.args.get("db")
        schema_name = schema_expr.name if isinstance(schema_expr, exp.Identifier) else None
        cur.execute(
            """
            SELECT COLUMN_NAME AS column_name
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = COALESCE(%s, DATABASE())
              AND TABLE_NAME = %s
              AND CONSTRAINT_NAME = 'PRIMARY'
            ORDER BY ORDINAL_POSITION;
            """,
            (schema_name, table_expr.name),
        )

    return [
        row["column_name"] if isinstance(row, dict) else row[0]
        for row in cur.fetchall()
    ]


def _capture_before_image(
    cur: Any,
    parsed: Dict[str, Any],
    engine: str,
    limit: int = 100,
) -> Optional[Dict[str, Any]]:
    # Do not re-execute CTEs during capture: even read-only CTEs can contain volatile functions.
    if parsed.get("cte_prefix") or parsed.get("operation") in (
        "DATA_MODIFYING_CTE",
        "UNVERIFIED_CTE_MUTATION",
        "UNVERIFIED_MUTATION",
    ):
        return {
            "operation": parsed.get("operation"),
            "table": parsed.get("table", "unknown"),
            "rows": [],
            "columns": [],
            "cascaded_children": {},
            "capture_error": "Before-image capture is intentionally unavailable for CTE mutations.",
            "undo_supported": False,
        }

    op = parsed.get("operation")
    if op not in ("UPDATE", "DELETE"):
        return None

    table = parsed["table"]
    alias = parsed.get("alias")
    where = parsed.get("where")
    from_clause = parsed.get("_source_sql") or (f"{table} AS {alias}" if alias else table)

    # Isolate snapshot work so a failed SELECT cannot poison the mutation transaction.
    cur.execute("SAVEPOINT mws_before_image")
    keys_alias_sql = ""
    join_conditions = ""
    primary_key_columns: List[str] = []
    try:
        if parsed.get("_joined"):
            primary_key_columns = _get_primary_key_columns(cur, parsed, engine)
            if not primary_key_columns:
                raise RuntimeError("Joined mutation snapshots require a primary key on the target table.")
            target_table_expr = parsed["_table_expr"].copy()
            target_alias = target_table_expr.args.get("alias")
            target_qualifier = (
                target_alias.this.copy()
                if isinstance(target_alias, exp.TableAlias)
                else target_table_expr.this.copy()
            )
            target_ref = parsed["_target_ref"]
            if not target_ref.endswith(".*"):
                target_ref = f"{target_ref}.*"
            key_projection = ", ".join(
                exp.Column(
                    this=exp.Identifier(this=column, quoted=True),
                    table=target_qualifier.copy(),
                ).sql(dialect=parsed.get("_dialect"))
                for column in primary_key_columns
            )
            keys_alias = "mws_before_image_keys"
            if target_qualifier.name.casefold() == keys_alias.casefold():
                keys_alias = f"{keys_alias}_source"
            keys_alias_sql = exp.Identifier(this=keys_alias).sql(dialect=parsed.get("_dialect"))
            join_conditions = " AND ".join(
                f'{exp.Column(this=exp.Identifier(this=column, quoted=True), table=target_qualifier.copy()).sql(dialect=parsed.get("_dialect"))} = '
                f'{exp.Column(this=exp.Identifier(this=column, quoted=True), table=exp.Identifier(this=keys_alias)).sql(dialect=parsed.get("_dialect"))}'
                for column in primary_key_columns
            )
            target_from = target_table_expr.sql(dialect=parsed.get("_dialect"))
            select_sql = (
                f"SELECT {target_ref} FROM {target_from} JOIN "
                f"(SELECT DISTINCT {key_projection} FROM {from_clause}"
            )
        else:
            select_sql = f"SELECT * FROM {from_clause}"
        if where:
            select_sql += f" WHERE {where}"
        if parsed.get("_joined"):
            select_sql += f" LIMIT {limit + 1}) AS {keys_alias_sql} ON {join_conditions}"
        else:
            select_sql += f" LIMIT {limit + 1}"

        cur.execute(select_sql)
        rows, has_more, col_names, column_types = _fetch_rows_for_snapshot(cur, limit)
        if has_more:
            raise RuntimeError(
                f"Before-image snapshot was truncated: more than {limit} target rows matched; "
                "undo is unavailable."
            )
        if parsed.get("_joined") and not set(primary_key_columns).issubset(col_names):
            raise RuntimeError("Joined mutation snapshot did not include all target primary-key columns.")
        _validate_snapshot_values(rows, column_types, engine)
        cur.execute("RELEASE SAVEPOINT mws_before_image")
    except Exception as capture_error:
        try:
            cur.execute("ROLLBACK TO SAVEPOINT mws_before_image")
            cur.execute("RELEASE SAVEPOINT mws_before_image")
        except Exception as rollback_error:
            raise RuntimeError(
                f"Before-image capture failed ({capture_error}); savepoint recovery also failed "
                f"({rollback_error}). The transaction cannot safely continue."
            ) from rollback_error
        return {
            "operation": op,
            "table": table,
            "where": where,
            "rows": [],
            "columns": [],
            "column_types": {},
            "cascaded_children": {},
            "capture_error": str(capture_error),
            "undo_supported": False,
        }

    result: Dict[str, Any] = {
        "operation": op,
        "table": table,
        "where": where,
        "rows": rows,
        "columns": col_names,
        "column_types": column_types,
        "cascaded_children": {},
        "capture_error": None,
        "undo_supported": True,
    }

    if op == "DELETE" and engine == "postgres" and rows:
        cur.execute("SAVEPOINT mws_cascaded_before_image")
        try:
            cur.execute(
                """
                SELECT
                    conrelid::regclass::text AS child_table,
                    conname AS constraint_name,
                    pg_get_constraintdef(oid) AS definition
                FROM pg_constraint
                WHERE contype = 'f'
                  AND confrelid = %s::regclass
                  AND confdeltype = 'c';
                """,
                (table,),
            )
            child_constraints = cur.fetchall()
            for row in child_constraints:
                child_tbl = row["child_table"] if isinstance(row, dict) else row[0]
                def_str = row["definition"] if isinstance(row, dict) else row[2]
                fk_m = re.search(r"FOREIGN KEY\s*\(([^)]+)\)\s*REFERENCES\s*([^(]+)\(([^)]+)\)", def_str, re.IGNORECASE)
                if not fk_m:
                    continue
                child_fk_cols = [c.strip().strip('"') for c in fk_m.group(1).split(",")]
                parent_pk_cols = [c.strip().strip('"') for c in fk_m.group(3).split(",")]

                if len(parent_pk_cols) == 1 and len(child_fk_cols) == 1:
                    pk_name = parent_pk_cols[0]
                    fk_name = child_fk_cols[0]
                    parent_ids = list({r[pk_name] for r in rows if pk_name in r and r[pk_name] is not None})
                    if parent_ids:
                        cur.execute(
                            f'SELECT * FROM {child_tbl} WHERE "{fk_name}" = ANY(%s) LIMIT 501;',
                            (parent_ids,),
                        )
                        c_rows, c_has_more, c_cols, c_types = _fetch_rows_for_snapshot(cur, 500)
                        if c_has_more:
                            raise RuntimeError(
                                f"Cascaded before-image snapshot for {child_tbl} was truncated at 500 rows; "
                                "undo is unavailable."
                            )
                        _validate_snapshot_values(c_rows, c_types, "postgres")
                        if c_rows:
                            result["cascaded_children"][child_tbl] = {
                                "foreign_key": fk_name,
                                "parent_key": pk_name,
                                "rows": c_rows,
                                "columns": c_cols,
                                "column_types": c_types,
                            }
            cur.execute("RELEASE SAVEPOINT mws_cascaded_before_image")
        except Exception as cascade_error:
            try:
                cur.execute("ROLLBACK TO SAVEPOINT mws_cascaded_before_image")
                cur.execute("RELEASE SAVEPOINT mws_cascaded_before_image")
                result["cascade_capture_error"] = str(cascade_error)
                result["undo_supported"] = False
                result["rows"] = []
                result["columns"] = []
                result["cascaded_children"] = {}
            except Exception as rollback_error:
                raise RuntimeError(
                    f"Cascaded before-image capture failed ({cascade_error}); savepoint recovery also failed "
                    f"({rollback_error}). The transaction cannot safely continue."
                ) from rollback_error

    return result


def _extract_mysql_matched_changed_rows(cur: Any, conn: Any) -> Tuple[Optional[int], Optional[int]]:
    """Extract (matched_rows, changed_rows) from PyMySQL OK packet message if available."""
    try:
        res = getattr(cur, "_result", None) or getattr(conn, "_result", None)
        msg = getattr(res, "message", None)
        if msg:
            text = msg.decode("utf-8", errors="ignore") if isinstance(msg, bytes) else str(msg)
            m = re.search(r"Rows matched:\s*(\d+)\s+Changed:\s*(\d+)", text, re.IGNORECASE)
            if m:
                return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return None, None


def _get_db_config_file() -> Path:
    config_file_env = os.environ.get("CONFIG_FILE")
    if config_file_env:
        return Path(config_file_env)
    ensure_workspace_dirs()
    return DB_CONNECTIONS_FILE


def _load_db_config_data() -> Dict[str, Any]:
    from mcp_win_stdio.core.json_store import JsonStoreError, read_json

    cfg_path = _get_db_config_file()
    if cfg_path.exists():
        try:
            return read_json(cfg_path, default={"default": None, "connections": {}}, expect_dict=True, strict=True)
        except JsonStoreError as exc:
            raise RuntimeError(f"Failed to load database connections config {cfg_path}: {exc}") from exc

    # Migration fallback: check legacy path if primary doesn't exist yet
    if not os.environ.get("CONFIG_FILE") and LEGACY_DB_CONFIG.exists():
        try:
            data = read_json(LEGACY_DB_CONFIG, default={"default": None, "connections": {}}, expect_dict=True, strict=True)
            _save_db_config_data(data)
            return data
        except JsonStoreError:
            pass

    return {"default": None, "connections": {}}


def _save_db_config_data(data: Dict[str, Any]) -> None:
    from mcp_win_stdio.core.json_store import write_json_atomic

    cfg_path = _get_db_config_file()
    write_json_atomic(cfg_path, data)


def _save_connection(name: str, config_or_url: Union[str, Dict[str, Any]]) -> None:
    """Persist new or updated connection to db_connections.json."""
    from mcp_win_stdio.core.json_store import file_lock

    with file_lock(_get_db_config_file()):
        data = _load_db_config_data()
        if "connections" not in data or not isinstance(data["connections"], dict):
            flat_conns = {k: v for k, v in data.items() if k not in ("default", "active_connection") and (_is_db_url(v) or isinstance(v, dict))}
            data = {"default": data.get("default", name), "connections": flat_conns}
        data["connections"][name] = config_or_url
        if not data.get("default"):
            data["default"] = name
        _save_db_config_data(data)


def _save_active_connection(name: str) -> None:
    """Persist active connection choice to db_connections.json so state remains sticky across restarts."""
    from mcp_win_stdio.core.json_store import file_lock

    with file_lock(_get_db_config_file()):
        data = _load_db_config_data()
        data["default"] = name
        data["active_connection"] = name
        _save_db_config_data(data)


def _init_config() -> None:
    global _ACTIVE_CONNECTION

    # 1. Primary: load from ~/.mcp-win-stdio/db_connections.json
    data = _load_db_config_data()
    default_pointer = data.get("active_connection") or data.get("default")
    if isinstance(default_pointer, str):
        _ACTIVE_CONNECTION = default_pointer

    if "connections" in data and isinstance(data["connections"], dict):
        conns = data["connections"]
    elif "SERVERS" in data and isinstance(data["SERVERS"], dict):
        conns = data["SERVERS"]
    elif isinstance(data, dict):
        conns = {k: v for k, v in data.items() if k not in ("default", "active_connection") and (_is_db_url(v) or isinstance(v, dict))}
    else:
        conns = {}

    for k, v in conns.items():
        if _is_db_url(v) or isinstance(v, dict):
            _RAW_CONFIG[k] = v

    # 2. Environment variable SERVERS fallback / auto-migration
    servers_env = os.environ.get("SERVERS")
    if servers_env:
        try:
            parsed = json.loads(servers_env)
            s_map = parsed.get("SERVERS", parsed) if isinstance(parsed, dict) else {}
            for k, v in s_map.items():
                if (_is_db_url(v) or isinstance(v, dict)) and k not in _RAW_CONFIG:
                    _RAW_CONFIG[k] = v
                    _save_connection(k, v if isinstance(v, str) else v.get("url", ""))
        except Exception as e:
            sys.stderr.write(f"Warning: Failed to parse SERVERS env: {e}\n")

    # 3. Fallback DATABASE_URL
    db_url = os.environ.get("DATABASE_URL")
    if db_url and "default" not in _RAW_CONFIG:
        _RAW_CONFIG["default"] = db_url
        _save_connection("default", db_url)

    # Reconcile active connection
    if _ACTIVE_CONNECTION:
        matched = next((k for k in _RAW_CONFIG.keys() if k.lower() == _ACTIVE_CONNECTION.lower()), None)
        if matched:
            _ACTIVE_CONNECTION = matched
        elif _RAW_CONFIG:
            _ACTIVE_CONNECTION = next(iter(_RAW_CONFIG.keys()))
            _save_active_connection(_ACTIVE_CONNECTION)
        else:
            _ACTIVE_CONNECTION = None
    elif _RAW_CONFIG:
        _ACTIVE_CONNECTION = next(iter(_RAW_CONFIG.keys()))
        _save_active_connection(_ACTIVE_CONNECTION)

    # Pre-register all raw configs in connection registry
    for k, v in list(_RAW_CONFIG.items()):
        try:
            url = v if isinstance(v, str) else v.get("url", "")
            if url:
                info = _parse_url(url)
                info["name"] = k
                info["url"] = url
                _CONNECTION_REGISTRY[k] = info
        except Exception:
            pass


_init_config()


def _split_sql_statements(sql: str) -> List[str]:
    """
    Split SQL script into individual statements on semicolons,
    properly ignoring semicolons inside single quotes, double quotes,
    line comments (--), block comments (/* */), and PostgreSQL dollar quotes ($$ or $tag$).
    """
    statements = []
    current = []
    in_single_quote = False
    in_double_quote = False
    in_dollar_quote = False
    dollar_tag = ""
    in_line_comment = False
    in_block_comment = False
    i = 0
    n = len(sql)

    while i < n:
        c = sql[i]
        c2 = sql[i : i + 2]

        if in_line_comment:
            if c == "\n":
                in_line_comment = False
            current.append(c)
            i += 1
            continue

        if in_block_comment:
            if c2 == "*/":
                in_block_comment = False
                current.append(c2)
                i += 2
                continue
            current.append(c)
            i += 1
            continue

        if in_single_quote:
            if c == "'":
                if i + 1 < n and sql[i + 1] == "'":
                    current.append("''")
                    i += 2
                    continue
                in_single_quote = False
            current.append(c)
            i += 1
            continue

        if in_double_quote:
            if c == '"':
                in_double_quote = False
            current.append(c)
            i += 1
            continue

        if in_dollar_quote:
            if sql[i : i + len(dollar_tag)] == dollar_tag:
                in_dollar_quote = False
                current.append(dollar_tag)
                i += len(dollar_tag)
                continue
            current.append(c)
            i += 1
            continue

        # Check for comments
        if c2 == "--":
            in_line_comment = True
            current.append(c2)
            i += 2
            continue
        if c2 == "/*":
            in_block_comment = True
            current.append(c2)
            i += 2
            continue

        # Check for quotes
        if c == "'":
            in_single_quote = True
            current.append(c)
            i += 1
            continue
        if c == '"':
            in_double_quote = True
            current.append(c)
            i += 1
            continue

        # Check for postgres dollar quote ($$ or $tag$)
        if c == "$":
            m = re.match(r"^\$([a-zA-Z0-9_]*)\$", sql[i:])
            if m:
                dollar_tag = m.group(0)
                in_dollar_quote = True
                current.append(dollar_tag)
                i += len(dollar_tag)
                continue

        # Semicolon outside quotes/comments splits statement
        if c == ";":
            stmt = "".join(current).strip()
            if stmt:
                statements.append(stmt)
            current = []
            i += 1
            continue

        current.append(c)
        i += 1

    rem = "".join(current).strip()
    if rem:
        statements.append(rem)
    return statements


def _format_db_error(
    e: Exception, engine: str = "unknown", sql: Optional[str] = None, statement_idx: Optional[int] = None
) -> Dict[str, Any]:
    """
    Format PostgreSQL and MySQL database errors into rich, actionable diagnostic objects.
    Extracts native error codes, constraint names, details, hints, and statement locations.
    """
    error_payload: Dict[str, Any] = {
        "error": True,
        "engine": engine,
        "error_type": type(e).__name__,
        "message": str(e).strip(),
    }

    if statement_idx is not None:
        error_payload["failed_statement_index"] = statement_idx

    # 1. PostgreSQL error diagnostics
    if psycopg2 and isinstance(e, PG_ERROR):
        code = getattr(e, "pgcode", None)
        diag = getattr(e, "diag", None)
        error_payload["code"] = code

        if diag:
            if diag.message_primary:
                error_payload["message"] = diag.message_primary.strip()
            if diag.message_detail:
                error_payload["detail"] = diag.message_detail.strip()
            if diag.message_hint:
                error_payload["hint"] = diag.message_hint.strip()
            if diag.constraint_name:
                error_payload["constraint"] = diag.constraint_name
            if diag.table_name:
                error_payload["table"] = diag.table_name
            if diag.column_name:
                error_payload["column"] = diag.column_name
            if diag.statement_position:
                error_payload["statement_position"] = diag.statement_position
                if sql:
                    try:
                        pos = int(diag.statement_position) - 1
                        start_pos = max(0, pos - 40)
                        end_pos = min(len(sql), pos + 40)
                        error_payload["sql_context"] = (
                            f"... {sql[start_pos:pos]} >>> {sql[pos : pos + 1]} <<< {sql[pos + 1 : end_pos]} ..."
                        )
                    except Exception:
                        pass
        if getattr(e, "pgerror", None):
            error_payload["raw_pgerror"] = e.pgerror.strip()

        # Actionable AI suggestions for common PostgreSQL codes
        suggestions = {
            "23503": "Foreign key violation: The referenced key does not exist in the parent table. Verify the parent row exists before inserting or updating.",
            "23505": "Unique key violation: A record with this unique value already exists. Check existing records or use ON CONFLICT DO UPDATE.",
            "23502": "Not null violation: A required NOT NULL column was left empty or missing in INSERT/UPDATE.",
            "42P01": "Undefined table: The relation does not exist in the current search_path. Check schema prefix (e.g. public.table_name) or spelling.",
            "42703": "Undefined column: Column does not exist in table. Use describe_table to inspect available columns.",
            "42601": "Syntax error in SQL statement. Check commas, quotes, and keyword order.",
            "25P02": "Current transaction is aborted: Previous statement failed in this transaction. Rollback before executing further commands.",
            "55P03": "Lock timeout: Statement aborted while waiting to acquire a lock.",
            "57014": "Query canceled (statement timeout or external cancellation).",
        }
        err_text_lower = f"{error_payload.get('message', '')} {getattr(e, 'pgerror', '') or ''}".lower()
        if code == "55P03" and "lock timeout" in err_text_lower:
            error_payload["timeoutKind"] = "lock_timeout"
        elif code == "57014" and "statement timeout" in err_text_lower:
            error_payload["timeoutKind"] = "statement_timeout"
        if code and code in suggestions:
            error_payload["suggestion"] = suggestions[code]

    # 2. MySQL error diagnostics
    elif pymysql is not None and isinstance(e, getattr(pymysql, "Error", Exception)):
        code = e.args[0] if len(e.args) > 0 else None
        msg = e.args[1] if len(e.args) > 1 else str(e).strip()
        error_payload["code"] = code
        error_payload["message"] = msg

        mysql_suggestions = {
            1452: "Foreign key constraint failure: Parent row does not exist in referenced table.",
            1062: "Duplicate entry for key: Unique constraint violated.",
            1146: "Table doesn't exist. Check database name and table spelling with list_schemas.",
            1054: "Unknown column: Column does not exist in table. Use describe_table to check column names.",
            1064: "Syntax error in SQL query.",
            1205: "Lock wait timeout exceeded while waiting for a lock.",
        }
        if code == 1205:
            error_payload["timeoutKind"] = "lock_timeout"
        if code and code in mysql_suggestions:
            error_payload["suggestion"] = mysql_suggestions[code]

    if sql:
        error_payload["sql_snippet"] = sql[:150] + ("..." if len(sql) > 150 else "")

    return error_payload


def _resolve_conn(connection: Optional[str] = None, server: Optional[str] = None) -> Optional[str]:
    """Helper to resolve connection or server parameter interchangeably."""
    return _normalize_connection_param(connection) or _normalize_connection_param(server)


def _get_connection(
    target_name: Optional[str] = None, fallback_server: Optional[str] = None, visited: Optional[set] = None
) -> Dict[str, Any]:
    global _ACTIVE_CONNECTION
    if visited is None:
        visited = set()

    # Exact key match in registry first (before normalization)
    if target_name and target_name in _CONNECTION_REGISTRY:
        return _CONNECTION_REGISTRY[target_name]
    if target_name and target_name in _RAW_CONFIG:
        entry = _RAW_CONFIG[target_name]
        url = entry if isinstance(entry, str) else entry.get("url", "")
        info = _hydrate_conn_info(entry, target_name, url)
        _CONNECTION_REGISTRY[target_name] = info
        return info

    norm_name = _normalize_connection_param(target_name) or _normalize_connection_param(fallback_server)
    name = norm_name or _ACTIVE_CONNECTION
    if not name:
        raise ValueError("No database connection specified and no active connection set.")

    if name in visited:
        raise ValueError(
            f"Circular connection reference detected for '{name}'. Available connections: {list(_RAW_CONFIG.keys())}"
        )
    visited.add(name)

    # 0. Raw database URL
    if _is_db_url(name):
        info = _parse_url(name)
        info["name"] = info.get("database") or "custom"
        info["url"] = name
        return info

    # 1. Exact match in registry
    if name in _CONNECTION_REGISTRY:
        return _CONNECTION_REGISTRY[name]

    # 2. Exact match in raw config
    if name in _RAW_CONFIG:
        entry = _RAW_CONFIG[name]
        url = entry if isinstance(entry, str) else entry.get("url", "")
        info = _hydrate_conn_info(entry, name, url)
        _CONNECTION_REGISTRY[name] = info
        return info

    # 3. Case-insensitive match in raw config
    for k in _RAW_CONFIG.keys():
        if k.lower() == name.lower() and k not in visited:
            return _get_connection(k, visited=visited)

    # 4. Check if 'name' is the target database name inside any configured server
    for k, v in _RAW_CONFIG.items():
        if k in visited:
            continue
        try:
            url = v if isinstance(v, str) else v.get("url", "")
            if _is_db_url(url):
                p_info = _parse_url(url)
                if p_info.get("database", "").lower() == name.lower():
                    return _get_connection(k, visited=visited)
        except Exception:
            pass

    # 5. Try to derive sibling DB on active server or fallback server
    base_target = _normalize_connection_param(fallback_server) or _ACTIVE_CONNECTION
    if base_target and (base_target in _CONNECTION_REGISTRY or base_target in _RAW_CONFIG):
        try:
            curr = _get_connection(base_target, visited=visited)
            u = urlparse(curr["url"])
            new_url = f"{u.scheme}://{u.netloc}/{name}"
            info = _parse_url(new_url)
            info["name"] = name
            info["url"] = new_url

            # Test connect with strict 2-second timeout
            if info["engine"] == "postgres":
                if not psycopg2:
                    raise RuntimeError("PostgreSQL driver (psycopg2) is not available or blocked by system policy.")
                conn = psycopg2.connect(new_url, connect_timeout=2)
                conn.close()
            else:
                if not pymysql:
                    raise RuntimeError("MySQL driver (pymysql) is not available.")
                conn = pymysql.connect(
                    host=info["host"],
                    port=info["port"],
                    user=info["user"],
                    password=info["password"],
                    database=info["database"],
                    connect_timeout=2,
                )
                conn.close()

            _CONNECTION_REGISTRY[name] = info
            _RAW_CONFIG[name] = new_url
            return info
        except Exception:
            pass

    available = list(_RAW_CONFIG.keys())
    raise ValueError(
        f"Unknown connection alias '{name}'. Configured connections: {available}. "
        f"Use list_connections to inspect configured connections, or add_connection to register a new one."
    )


def _pool_enabled() -> bool:
    return os.environ.get("MWS_DB_POOL_DISABLE", "").strip().lower() not in ("1", "true", "yes")


def _pool_key_pg(url: str) -> Tuple[str, str, str]:
    parsed = urlparse(url)
    target = f"{parsed.scheme}://{parsed.hostname}:{parsed.port or 5432}{parsed.path}?{parsed.query}"
    cred_sig = hashlib.sha256(f"{parsed.username or ''}:{parsed.password or ''}".encode("utf-8")).hexdigest()
    return ("postgres", target, cred_sig)


def _pool_key_mysql(info: Dict[str, Any], database: str) -> Tuple[str, str, str]:
    target = f"mysql://{info['host']}:{info['port']}/{database}"
    cred_sig = hashlib.sha256(f"{info.get('user', '')}:{info.get('password', '')}".encode("utf-8")).hexdigest()
    return ("mysql", target, cred_sig)


def _mark_conn_non_reusable(conn: Any) -> None:
    """Mark a DB connection wrapper as non-reusable so close() physically closes it."""
    marker = getattr(conn, "mark_non_reusable", None)
    if callable(marker):
        marker()


class _PooledDBConnection:
    """Wrapper returning fully-reset healthy DB connections to _DBConnectionPool on close()."""

    def __init__(
        self,
        pool: "_DBConnectionPool",
        key: Tuple[str, str, str],
        engine: str,
        raw_conn: Any,
    ) -> None:
        object.__setattr__(self, "_pool", pool)
        object.__setattr__(self, "_key", key)
        object.__setattr__(self, "_engine", engine)
        object.__setattr__(self, "_raw", raw_conn)
        object.__setattr__(self, "_released", False)
        object.__setattr__(self, "_poisoned", False)

    def mark_non_reusable(self) -> None:
        """Prevent this connection from returning to the pool on close()."""
        object.__setattr__(self, "_poisoned", True)

    @property
    def autocommit(self) -> Any:
        return self._raw.autocommit

    @autocommit.setter
    def autocommit(self, value: Any) -> None:
        if self._engine == "mysql" and callable(getattr(self._raw, "autocommit", None)):
            self._raw.autocommit(value)
        else:
            self._raw.autocommit = value

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)

    def __setattr__(self, name: str, value: Any) -> None:
        if name in ("_pool", "_key", "_engine", "_raw", "_released", "_poisoned"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._raw, name, value)

    def __enter__(self) -> "_PooledDBConnection":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        if exc_type is not None:
            try:
                self._raw.rollback()
            except Exception:
                self.mark_non_reusable()
        self.close()
        return False

    def close(self) -> None:
        if self._released:
            return
        object.__setattr__(self, "_released", True)
        if self._poisoned:
            _DBConnectionPool._safe_physical_close(self._raw)
            return
        self._pool.release(self._key, self._engine, self._raw)


class _DBConnectionPool:
    """Bounded, thread-safe, TTL-aware DB connection pool keyed by target + credential hash."""

    def __init__(
        self,
        *,
        max_idle_per_key: int = 4,
        max_keys: int = 16,
        idle_ttl_seconds: float = 120.0,
        health_check_after_seconds: float = 5.0,
    ) -> None:
        self.max_idle_per_key = max_idle_per_key
        self.max_keys = max_keys
        self.idle_ttl_seconds = idle_ttl_seconds
        self.health_check_after_seconds = health_check_after_seconds
        self._lock = threading.Lock()
        self._buckets: "collections.OrderedDict[Tuple[str, str, str], List[Tuple[Any, float]]]" = (
            collections.OrderedDict()
        )

    @staticmethod
    def _safe_physical_close(raw_conn: Any) -> None:
        try:
            raw_conn.close()
        except Exception:
            pass

    @staticmethod
    def _is_alive(engine: str, raw_conn: Any) -> bool:
        if engine == "postgres":
            return not bool(getattr(raw_conn, "closed", 1))
        return bool(getattr(raw_conn, "open", False))

    @staticmethod
    def _reset_for_pool(engine: str, raw_conn: Any) -> bool:
        """Perform a full driver-specific session reset; return False to force physical close.

        - PostgreSQL: rollback any open transaction, switch to autocommit=True, execute
          ``DISCARD ALL;`` (drops temp tables, prepared statements, session GUCs/vars,
          LISTEN/UNLISTEN, advisory locks, cached plans), then restore
          ``readonly=False, autocommit=False``.
        - MySQL/MariaDB: requires a driver-level ``reset_connection()`` (COM_RESET_CONNECTION).
          PyMySQL 2.2.8 does not expose ``reset_connection()``, so connections are physically
          closed instead of risking cross-request session-state leakage.
        """
        try:
            if not _DBConnectionPool._is_alive(engine, raw_conn):
                return False
            if engine == "postgres":
                if not getattr(raw_conn, "autocommit", False):
                    raw_conn.rollback()
                # DISCARD ALL cannot execute inside a transaction block.
                if callable(getattr(raw_conn, "set_session", None)):
                    raw_conn.set_session(readonly=False, autocommit=True)
                else:
                    raw_conn.autocommit = True
                cur = raw_conn.cursor()
                try:
                    cur.execute("DISCARD ALL;")
                    # DISCARD ALL runs SET SESSION AUTHORIZATION DEFAULT + RESET ALL, but does
                    # not run RESET ROLE; explicitly restore any ALTER ROLE/DATABASE SET ROLE default.
                    cur.execute("RESET ROLE;")
                finally:
                    cur.close()
                if callable(getattr(raw_conn, "set_session", None)):
                    raw_conn.set_session(readonly=False, autocommit=False)
                else:
                    raw_conn.autocommit = False
                return True

            reset_fn = getattr(raw_conn, "reset_connection", None)
            if not callable(reset_fn):
                # Cannot guarantee full MySQL session reset -> fail closed and close physically.
                return False
            raw_conn.rollback()
            reset_fn()
            if callable(getattr(raw_conn, "autocommit", None)):
                raw_conn.autocommit(True)
            return True
        except Exception:
            return False

    def _health_check(self, engine: str, raw_conn: Any, idle_seconds: float) -> bool:
        if not self._is_alive(engine, raw_conn):
            return False
        if idle_seconds < self.health_check_after_seconds:
            return True
        try:
            if engine == "mysql":
                raw_conn.ping(reconnect=False)
            else:
                cur = raw_conn.cursor()
                try:
                    cur.execute("SELECT 1")
                    cur.fetchone()
                finally:
                    cur.close()
                if not getattr(raw_conn, "autocommit", False):
                    raw_conn.rollback()
            return True
        except Exception:
            return False

    def acquire(
        self,
        key: Tuple[str, str, str],
        engine: str,
        factory: Any,
    ) -> Any:
        if not _pool_enabled():
            return factory()

        now = _time.monotonic()
        candidates: List[Tuple[Any, float]] = []
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket:
                self._buckets.move_to_end(key)
                while bucket:
                    candidates.append(bucket.pop())
                if not bucket:
                    self._buckets.pop(key, None)

        # Health-check outside lock; keep unused healthy entries if we pick one.
        chosen: Any = None
        unused_healthy: List[Tuple[Any, float]] = []
        for raw_conn, last_used in candidates:
            idle_age = now - last_used
            if idle_age > self.idle_ttl_seconds:
                self._safe_physical_close(raw_conn)
                continue
            if chosen is None:
                if self._health_check(engine, raw_conn, idle_age):
                    chosen = raw_conn
                else:
                    self._safe_physical_close(raw_conn)
            else:
                unused_healthy.append((raw_conn, last_used))

        if unused_healthy:
            with self._lock:
                bucket = self._buckets.setdefault(key, [])
                for entry in unused_healthy:
                    if len(bucket) < self.max_idle_per_key:
                        bucket.append(entry)
                    else:
                        self._safe_physical_close(entry[0])
                self._buckets.move_to_end(key)

        if chosen is None:
            chosen = factory()
        return _PooledDBConnection(self, key, engine, chosen)

    def release(self, key: Tuple[str, str, str], engine: str, raw_conn: Any) -> None:
        if not _pool_enabled() or not self._reset_for_pool(engine, raw_conn):
            self._safe_physical_close(raw_conn)
            return

        to_close: List[Any] = []
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                while len(self._buckets) >= self.max_keys:
                    _, evicted = self._buckets.popitem(last=False)
                    to_close.extend(conn for conn, _ in evicted)
                bucket = []
                self._buckets[key] = bucket
            if len(bucket) < self.max_idle_per_key:
                bucket.append((raw_conn, _time.monotonic()))
                self._buckets.move_to_end(key)
            else:
                to_close.append(raw_conn)

        for dead in to_close:
            self._safe_physical_close(dead)

    def evict_matching(self, target_substring: Optional[str] = None) -> int:
        evicted_conns: List[Any] = []
        with self._lock:
            if target_substring is None:
                for bucket in self._buckets.values():
                    evicted_conns.extend(conn for conn, _ in bucket)
                self._buckets.clear()
            else:
                needle = target_substring.lower()
                for key in list(self._buckets.keys()):
                    if needle in key[1].lower():
                        evicted_conns.extend(conn for conn, _ in self._buckets.pop(key))
        for conn in evicted_conns:
            self._safe_physical_close(conn)
        return len(evicted_conns)

    def close_all(self) -> None:
        self.evict_matching(None)

    def stats(self) -> Dict[str, int]:
        with self._lock:
            return {
                "keys": len(self._buckets),
                "idle_connections": sum(len(b) for b in self._buckets.values()),
            }


_DB_POOL = _DBConnectionPool()
atexit.register(_DB_POOL.close_all)


def _get_pg_client(info: Dict[str, Any], dbname: Optional[str] = None):
    if not psycopg2:
        raise RuntimeError("PostgreSQL driver (psycopg2) is not available or blocked by system policy.")
    url = info["url"]
    if dbname:
        u = urlparse(url)
        url = f"{u.scheme}://{u.netloc}/{dbname}"
    key = _pool_key_pg(url)
    return _DB_POOL.acquire(key, "postgres", lambda: psycopg2.connect(url, cursor_factory=RealDictCursor))


def _get_mysql_client(info: Dict[str, Any], dbname: Optional[str] = None):
    if not pymysql or DictCursor is None:
        raise RuntimeError("MySQL driver (pymysql) is not available.")
    # Explicitly guarantee CLIENT.MULTI_STATEMENTS is never enabled to enforce driver-level prevention
    client_flag = 0
    if hasattr(pymysql, "constants") and hasattr(pymysql.constants, "CLIENT"):
        client_flag = getattr(pymysql.constants.CLIENT, "MULTI_RESULTS", 0)  # type: ignore[implicit-import]
    target_db = dbname or info["database"]
    key = _pool_key_mysql(info, target_db)
    return _DB_POOL.acquire(
        key,
        "mysql",
        lambda: pymysql.connect(
            host=info["host"],
            port=info["port"],
            user=info["user"],
            password=info["password"],
            database=target_db,
            cursorclass=DictCursor,  # type: ignore[arg-type]
            autocommit=True,
            client_flag=client_flag,
        ),
    )


def _resolve_pg_table(cur, table_name: str, schema: Optional[str] = None) -> Dict[str, Any]:
    t = table_name.strip()
    s = schema.strip() if schema else None

    if "." in t:
        parts = t.split(".", 1)
        s = parts[0].strip("\"`'")
        t = parts[1].strip("\"`'")

    if s and s.lower() != "public":
        cur.execute(
            "SELECT table_schema, table_name FROM information_schema.tables WHERE (table_schema = %s OR table_schema ILIKE %s) AND (table_name = %s OR table_name ILIKE %s) LIMIT 1",
            (s, s, t, t),
        )
        row = _fetch_one(cur)
        if row:
            return {"schema": row["table_schema"], "table": row["table_name"]}
        return {"schema": s, "table": t, "notFound": True}

    # Try public
    cur.execute(
        "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema = 'public' AND (table_name = %s OR table_name ILIKE %s) LIMIT 1",
        (t, t),
    )
    row = _fetch_one(cur)
    if row:
        return {"schema": "public", "table": row["table_name"]}

    # Search all non-system
    cur.execute(
        "SELECT table_schema, table_name FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema', 'pg_toast') AND (table_name = %s OR table_name ILIKE %s) ORDER BY (table_name = %s) DESC",
        (t, t, t),
    )
    rows = _fetch_all(cur)
    if rows:
        return {
            "schema": rows[0]["table_schema"],
            "table": rows[0]["table_name"],
            "note": f"Auto-resolved '{t}' to schema '{rows[0]['table_schema']}'.",
        }

    return {"schema": s or "public", "table": t, "notFound": True}


PII_COLUMN_PATTERN = re.compile(
    r"^(.*_)?(password|passwd|secret|hash|salt|token|auth|api_key|private_key|card_number|credit_card|cvv|cvc|ssn|pin|access_token)(_.*)?$",
    re.IGNORECASE,
)


def _truncate_cell(val: Any, max_chars: int = 500, is_sensitive: bool = False) -> Any:
    """Truncate massive strings or raw binary data and serialize rich DB types (Decimal, UUID, datetime). Masks PII if flagged."""
    if is_sensitive and val is not None:
        return "[REDACTED_SENSITIVE]"
    if val is None:
        return None
    if isinstance(val, (bytes, bytearray, memoryview)):
        return f"<binary data: {len(val)} bytes>"
    if isinstance(val, decimal.Decimal):
        return float(val) if val.is_finite() else str(val)
    if isinstance(val, (datetime, date, time)):
        return val.isoformat()
    if isinstance(val, uuid.UUID):
        return str(val)
    if isinstance(val, (set, tuple)):
        return [_truncate_cell(x, max_chars, is_sensitive) for x in val]
    if isinstance(val, dict):
        return {k: _truncate_cell(v, max_chars, is_sensitive) for k, v in val.items()}
    if isinstance(val, str):
        if len(val) > max_chars:
            return val[:max_chars] + f"... [truncated {len(val) - max_chars} chars]"
        return val
    return val


def _truncate_row(row: Any, max_chars: int = 500, mask_sensitive: bool = False) -> Dict[str, Any]:
    """Truncate all values in a single row dictionary, optionally masking PII / sensitive credentials."""
    res = {}
    if isinstance(row, dict):
        for k, v in row.items():
            is_sens = mask_sensitive and bool(PII_COLUMN_PATTERN.match(k))
            res[k] = _truncate_cell(v, max_chars, is_sensitive=is_sens)
    elif hasattr(row, "_asdict"):
        for k, v in row._asdict().items():
            is_sens = mask_sensitive and bool(PII_COLUMN_PATTERN.match(k))
            res[k] = _truncate_cell(v, max_chars, is_sensitive=is_sens)
    return res


def _preview_before_image(before_image: Dict[str, Any]) -> Dict[str, Any]:
    preview = {
        key: value
        for key, value in before_image.items()
        if key not in ("column_types", "snapshot_encoding")
    }
    preview["rows"] = [_truncate_row(row, 2000) for row in before_image.get("rows", [])]
    preview_children = {}
    for table, child_data in before_image.get("cascaded_children", {}).items():
        preview_child = {
            key: value for key, value in child_data.items() if key != "column_types"
        }
        preview_child["rows"] = [_truncate_row(row, 2000) for row in child_data.get("rows", [])]
        preview_children[table] = preview_child
    preview["cascaded_children"] = preview_children
    return preview


def _disambiguate_columns(col_names: List[str]) -> Tuple[List[str], List[str]]:
    """
    Ensure every column name is unique by appending __2, __3, etc. to duplicate names.
    Returns (unique_column_names, list_of_duplicated_originals).
    """
    counts: Dict[str, int] = {}
    unique_cols: List[str] = []
    duplicates: List[str] = []
    for c in col_names:
        c_str = c if c is not None else "col"
        counts[c_str] = counts.get(c_str, 0) + 1
        if counts[c_str] == 1:
            unique_cols.append(c_str)
        else:
            if c_str not in duplicates:
                duplicates.append(c_str)
            unique_cols.append(f"{c_str}__{counts[c_str]}")
    return unique_cols, duplicates


def _fetch_rows_safe(
    cur: Any, limit: int, max_cell_chars: int = 2000
) -> Tuple[List[Dict[str, Any]], bool, List[str], List[str]]:
    """
    Fetch up to limit + 1 rows from cursor using tuple extraction to guarantee
    that duplicate column names (e.g. from SQL JOINs) are never collapsed or silently overwritten.
    Returns (cleaned_rows, has_more, unique_columns, duplicate_columns).
    """
    col_names = [col[0] for col in cur.description] if cur.description else []
    unique_cols, duplicates = _disambiguate_columns(col_names)
    fetched = cur.fetchmany(limit + 1)
    has_more = len(fetched) > limit
    display_rows = fetched[:limit]

    cleaned_rows = []
    for r in display_rows:
        if isinstance(r, dict):
            row_dict = r
        else:
            row_dict = dict(zip(unique_cols, r))
        cleaned_rows.append(_truncate_row(row_dict, max_cell_chars))

    return cleaned_rows, has_more, unique_cols, duplicates


def _fetch_rows_for_snapshot(
    cur: Any, limit: int
) -> Tuple[List[Dict[str, Any]], bool, List[str], Dict[str, Optional[int]]]:
    """Fetch before-image rows without display truncation or value coercion."""
    description = cur.description or []
    col_names = [col[0] for col in description]
    unique_cols, _ = _disambiguate_columns(col_names)
    column_types = {
        column: description[index][1]
        if len(description[index]) > 1 and isinstance(description[index][1], int)
        else None
        for index, column in enumerate(unique_cols)
    }
    fetched = cur.fetchmany(limit + 1)
    has_more = len(fetched) > limit
    rows = []
    for row in fetched[:limit]:
        if isinstance(row, dict):
            if any(column not in row for column in unique_cols):
                raise ValueError("Database snapshot row does not match its column description.")
            row_dict = {column: row[column] for column in unique_cols}
        else:
            if len(row) != len(unique_cols):
                raise ValueError("Database snapshot row does not match its column description.")
            row_dict = dict(zip(unique_cols, row))
        rows.append(row_dict)
    return rows, has_more, unique_cols, column_types


# ==========================================
# MCP TOOLS
# ==========================================


@mcp.tool()
def list_connections() -> Dict[str, Any]:
    """List all configured database connections (PostgreSQL & MySQL) and indicate the active connection."""
    conns = []
    for k, v in _RAW_CONFIG.items():
        try:
            if k in _CONNECTION_REGISTRY:
                info: Dict[str, Any] = _CONNECTION_REGISTRY[k]
            else:
                url = v if isinstance(v, str) else v.get("url", "")
                info = _hydrate_conn_info(v, k, url)
                _CONNECTION_REGISTRY[k] = info

            conns.append(
                {
                    "name": k,
                    "engine": info.get("engine", "unknown"),
                    "host": info.get("host", ""),
                    "port": info.get("port", ""),
                    "database": info.get("database", ""),
                    "mode": info.get("mode", "read_write"),
                    "env": info.get("env", "dev"),
                    "description": info.get("description", ""),
                    "isActive": k == _ACTIVE_CONNECTION,
                    "status": "connected",
                }
            )
        except Exception as e:
            conns.append({"name": k, "isActive": k == _ACTIVE_CONNECTION, "status": "unreachable", "error": str(e)})
    return {"activeConnection": _ACTIVE_CONNECTION, "totalConnections": len(conns), "connections": conns}


@mcp.tool()
def test_connection(connection: Optional[str] = None, server: Optional[str] = None, timeout: int = 3) -> Dict[str, Any]:
    """
    Test live connectivity and latency to a configured database connection or server.

    Args:
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server alias.
        timeout: Socket connection timeout in seconds (default: 3).
    """
    info: Optional[Dict[str, Any]] = None
    import time

    target = _resolve_conn(connection, server)
    try:
        info = _get_connection(target)
    except Exception as e:
        return {
            "success": False,
            "connected": False,
            "error": str(e),
            "message": f"Connection '{target}' could not be resolved.",
        }

    t0 = time.time()
    try:
        if info["engine"] == "postgres":
            if not psycopg2:
                raise RuntimeError("PostgreSQL driver (psycopg2) is not available.")
            conn = psycopg2.connect(info["url"], connect_timeout=timeout)
            with conn.cursor() as cur:
                cur.execute("SELECT version();")
                res = cur.fetchone()
                ver = res[0] if res else "unknown"
            conn.close()
        else:
            if not pymysql:
                raise RuntimeError("MySQL driver (pymysql) is not available.")
            conn = pymysql.connect(
                host=info["host"],
                port=info["port"],
                user=info["user"],
                password=info["password"],
                database=info["database"] or None,
                connect_timeout=timeout,
            )
            with conn.cursor() as cur:
                cur.execute("SELECT version();")
                res = cur.fetchone()
                ver = res[0] if res else "unknown"
            conn.close()

        latency_ms = round((time.time() - t0) * 1000, 2)
        return {
            "success": True,
            "connected": True,
            "name": info.get("name"),
            "engine": info["engine"],
            "host": info["host"],
            "port": info["port"],
            "database": info["database"],
            "latencyMs": latency_ms,
            "serverVersion": ver,
            "message": f"Successfully connected to {info['engine']} database '{info['database']}' on {info['host']}:{info['port']} ({latency_ms}ms).",
        }
    except Exception as e:
        latency_ms = round((time.time() - t0) * 1000, 2)
        return {
            "success": False,
            "connected": False,
            "name": info.get("name"),
            "engine": info["engine"],
            "host": info["host"],
            "port": info["port"],
            "latencyMs": latency_ms,
            "error": str(e),
            "message": f"Failed to connect to {info['engine']} on {info['host']}:{info['port']} after {latency_ms}ms: {e}",
        }


@mcp.tool()
def remove_connection(name: str) -> Dict[str, Any]:
    """Remove a configured database connection alias."""
    info: Optional[Dict[str, Any]] = None
    global _ACTIVE_CONNECTION
    norm_name = _normalize_connection_param(name)
    if not norm_name:
        return {"error": True, "message": "Please specify a connection name to remove."}

    matched_key = None
    for k in list(_RAW_CONFIG.keys()):
        if k.lower() == norm_name.lower():
            matched_key = k
            break

    if not matched_key:
        return {"error": True, "message": f"Connection '{name}' not found. Configured: {list(_RAW_CONFIG.keys())}"}

    _RAW_CONFIG.pop(matched_key, None)
    _CONNECTION_REGISTRY.pop(matched_key, None)
    _DB_POOL.close_all()

    # Clean up from db_connections.json if present
    try:
        data = _load_db_config_data()
        if "connections" in data and isinstance(data["connections"], dict):
            data["connections"].pop(matched_key, None)
        else:
            data.pop(matched_key, None)
        if data.get("default") == matched_key or data.get("active_connection") == matched_key:
            new_active = next(iter(_RAW_CONFIG.keys()), None)
            data["default"] = new_active
            data["active_connection"] = new_active
        _save_db_config_data(data)
    except Exception:
        pass

    if _ACTIVE_CONNECTION == matched_key:
        _ACTIVE_CONNECTION = next(iter(_RAW_CONFIG.keys()), None)
        if _ACTIVE_CONNECTION:
            _save_active_connection(_ACTIVE_CONNECTION)

    return {
        "success": True,
        "message": f"Connection '{matched_key}' removed successfully.",
        "activeConnection": _ACTIVE_CONNECTION,
        "remainingConnections": list(_RAW_CONFIG.keys()),
    }


@mcp.tool()
def use_database(
    database: Optional[str] = None,
    server: Optional[str] = None,
    connection: Optional[str] = None,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Switch the active database connection (persisted in memory and configuration across calls
    until changed, or overridden per session via manage_context(type='db_connection')).
    Supports connection aliases (e.g. 'app_db', 'production'), database names, or sibling
    databases on the active/specified server. Subsequent database tools inherit this connection
    automatically when connection/server is omitted.

    Args:
        database: Database name to connect to, or registered connection/server alias.
        server: Optional server or connection alias (e.g. 'app_db', 'localhost') to locate sibling database on.
        connection: Optional alias for server/connection name.
        name: Optional alias for database or connection name.
    """
    info: Optional[Dict[str, Any]] = None
    global _ACTIVE_CONNECTION
    target = (
        _normalize_connection_param(database)
        or _normalize_connection_param(connection)
        or _normalize_connection_param(name)
        or _normalize_connection_param(server)
    )
    base_server = _normalize_connection_param(server) or _normalize_connection_param(connection)

    if not target and not base_server:
        return {
            "error": True,
            "message": f"Please specify a database name or connection alias. Available connections: {list(_RAW_CONFIG.keys())}",
        }

    if not target:
        target = base_server

    # 1. Check if target directly matches a registered connection name (case-insensitive)
    for k in list(_RAW_CONFIG.keys()):
        if target and k.lower() == target.lower():
            try:
                info = _get_connection(k)
                _ACTIVE_CONNECTION = info["name"]
                if _ACTIVE_CONNECTION:
                    _save_active_connection(_ACTIVE_CONNECTION)
                return {
                    "success": True,
                    "message": f"Active connection switched to '{_ACTIVE_CONNECTION}' ({info['engine']} on {info['host']}:{info['port']}/{info['database']}). Connection alias: '{_ACTIVE_CONNECTION}', Database: '{info['database']}'.",
                    "activeConnection": _ACTIVE_CONNECTION,
                    "engine": info["engine"],
                    "database": info["database"],
                    "host": info["host"],
                    "port": info["port"],
                }
            except Exception as e:
                return _format_db_error(e)

    # 2. Check if target matches a database name inside one of the registered connections
    for k, v in list(_RAW_CONFIG.items()):
        try:
            url = v if isinstance(v, str) else v.get("url", "")
            p_info = _parse_url(url)
            if target and (p_info.get("database") or "").lower() == target.lower():
                info = _get_connection(k)
                _ACTIVE_CONNECTION = info["name"]
                if _ACTIVE_CONNECTION:
                    _save_active_connection(_ACTIVE_CONNECTION)
                return {
                    "success": True,
                    "message": f"Active connection switched to '{_ACTIVE_CONNECTION}' ({info['engine']} on {info['host']}:{info['port']}/{info['database']}). Connection alias: '{_ACTIVE_CONNECTION}', Database: '{info['database']}'.",
                    "activeConnection": _ACTIVE_CONNECTION,
                    "engine": info["engine"],
                    "database": info["database"],
                    "host": info["host"],
                    "port": info["port"],
                }
        except Exception:
            pass

    # 3. Derive sibling database on specified server or active connection
    base_name = base_server or _ACTIVE_CONNECTION
    if not base_name:
        return {
            "error": True,
            "message": f"No active connection available to derive sibling database '{target}' from. Please specify server/connection parameter. Available: {list(_RAW_CONFIG.keys())}",
        }

    try:
        base_info = _get_connection(base_name)
    except Exception as e:
        return _format_db_error(e)

    u = urlparse(base_info["url"])
    new_url = f"{u.scheme}://{u.netloc}/{target}"
    info = _parse_url(new_url)
    info["name"] = target
    info["url"] = new_url

    # Verify connectivity before registering
    try:
        if info["engine"] == "postgres":
            if not psycopg2:
                raise RuntimeError("PostgreSQL driver (psycopg2) is not available.")
            conn = psycopg2.connect(new_url, connect_timeout=3)
            conn.close()
        else:
            if not pymysql:
                raise RuntimeError("MySQL driver (pymysql) is not available.")
            conn = pymysql.connect(
                host=info["host"],
                port=info["port"],
                user=info["user"],
                password=info["password"],
                database=info["database"],
                connect_timeout=3,
            )
            conn.close()
    except Exception as e:
        return _format_db_error(e, info["engine"])

    if target:
        _CONNECTION_REGISTRY[target] = info
        _RAW_CONFIG[target] = new_url
        _ACTIVE_CONNECTION = target
        _save_active_connection(target)

    return {
        "success": True,
        "message": f"Active connection switched to '{_ACTIVE_CONNECTION}' ({info['engine']} on {info['host']}:{info['port']}/{info['database']}). Connection alias: '{_ACTIVE_CONNECTION}', Database: '{info['database']}'.",
        "activeConnection": _ACTIVE_CONNECTION,
        "engine": info["engine"],
        "database": info["database"],
        "host": info["host"],
        "port": info["port"],
    }


@mcp.tool()
def list_databases(connection: Optional[str] = None, server: Optional[str] = None) -> Dict[str, Any]:
    """List all databases available on the active (or specified) server instance."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT datname, pg_size_pretty(pg_database_size(datname)) AS size FROM pg_database WHERE datistemplate = false AND datname NOT IN ('cloudsqladmin') ORDER BY datname;"
                    )
                    rows = _fetch_all(cur)
                    return {
                        "server": f"{info['host']}:{info['port']}",
                        "engine": "postgres",
                        "currentDatabase": info["database"],
                        "databasesCount": len(rows),
                        "databases": rows,
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute("SHOW DATABASES;")
                    rows = [r.get("Database", next(iter(r.values()))) for r in _fetch_all(cur)]
                    return {
                        "server": f"{info['host']}:{info['port']}",
                        "engine": "mysql",
                        "currentDatabase": info["database"],
                        "databasesCount": len(rows),
                        "databases": rows,
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def list_schemas(connection: Optional[str] = None, server: Optional[str] = None) -> Dict[str, Any]:
    """List all user schemas with table count and disk size (PostgreSQL) or current database table summary (MySQL)."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    sql = """
                    SELECT
                        n.nspname AS schema_name,
                        count(CASE WHEN c.relkind IN ('r', 'p') THEN 1 END)::int AS table_count,
                        count(CASE WHEN c.relkind IN ('v', 'm') THEN 1 END)::int AS view_count,
                        pg_size_pretty(COALESCE(sum(pg_total_relation_size(c.oid)), 0)) AS total_size
                    FROM pg_namespace n
                    LEFT JOIN pg_class c ON c.relnamespace = n.oid AND c.relkind IN ('r', 'p', 'v', 'm')
                    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')
                      AND n.nspname NOT LIKE 'pg_temp_%'
                    GROUP BY n.nspname
                    ORDER BY n.nspname;
                    """
                    cur.execute(sql)
                    rows = _fetch_all(cur)
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "schemaCount": len(rows),
                        "schemas": rows,
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT table_schema AS schema_name, count(*) AS table_count, ROUND(SUM(data_length + index_length)/1024/1024, 2) AS total_size_mb FROM information_schema.tables WHERE table_schema = DATABASE() GROUP BY table_schema;"
                    )
                    rows = _fetch_all(cur)
                    return {"connection": info["name"], "database": info["database"], "schemas": rows}
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def describe_table(
    tableName: Optional[str] = None,
    table: Optional[str] = None,
    table_name: Optional[str] = None,
    schema: Optional[str] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Deep inspection of a table: column types, defaults, nullability, PKs, inbound/outbound FKs, indexes, and sizes.
    Accepts 'table', 'table_name', or 'tableName'.
    """
    target_table = tableName or table or table_name
    if not target_table:
        return {"error": True, "message": "Missing table parameter. Please specify 'table' or 'tableName'."}
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    resolved = _resolve_pg_table(cur, target_table, schema)
                    if resolved.get("notFound"):
                        return {
                            "error": True,
                            "code": "42P01",
                            "message": f"Table '{tableName}' not found in schema '{resolved['schema']}' or any user schema.",
                            "suggestion": f"Use list_schemas or search_schema(searchTerm='{tableName}') to verify table and schema names.",
                        }

                    s = resolved["schema"]
                    t = resolved["table"]

                    cur.execute(
                        "SELECT column_name, data_type, character_maximum_length, is_nullable, column_default FROM information_schema.columns WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                        (s, t),
                    )
                    cols = _fetch_all(cur)

                    cur.execute(
                        "SELECT kcu.column_name FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s AND tc.table_name = %s",
                        (s, t),
                    )
                    pks = [r["column_name"] for r in _fetch_all(cur)]

                    cur.execute(
                        """
                    SELECT kcu.column_name, ccu.table_schema AS referenced_schema, ccu.table_name AS referenced_table, ccu.column_name AS referenced_column, rc.update_rule, rc.delete_rule, tc.constraint_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                    JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                    JOIN information_schema.referential_constraints rc ON rc.constraint_name = tc.constraint_name
                    WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = %s AND tc.table_name = %s
                    """,
                        (s, t),
                    )
                    out_fks = _fetch_all(cur)

                    cur.execute(
                        """
                    SELECT i.indexname AS index_name, i.indexdef AS definition, pg_size_pretty(pg_relation_size(to_regclass(quote_ident(i.schemaname) || '.' || quote_ident(i.indexname)))) AS index_size, s.idx_scan AS index_scans
                    FROM pg_indexes i
                    LEFT JOIN pg_stat_user_indexes s ON s.schemaname = i.schemaname AND s.relname = i.tablename AND s.indexrelname = i.indexname
                    WHERE i.schemaname = %s AND i.tablename = %s
                    ORDER BY i.indexname
                    """,
                        (s, t),
                    )
                    indexes = _fetch_all(cur)

                    cur.execute(
                        "SELECT c.reltuples::bigint AS estimated_rows, pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = %s",
                        (s, t),
                    )
                    stats = _fetch_one(cur) or {}

                    # Inbound Foreign Keys (child tables referencing this table)
                    inbound_fks = []
                    try:
                        table_reg = f'\"{s}\".\"{t}\"'
                        cur.execute(
                            """
                            SELECT conrelid::regclass::text AS child_table,
                                   conname AS constraint_name,
                                   pg_get_constraintdef(oid) AS definition,
                                   CASE confdeltype
                                       WHEN 'c' THEN 'CASCADE'
                                       WHEN 'n' THEN 'SET NULL'
                                       WHEN 'r' THEN 'RESTRICT'
                                       WHEN 'a' THEN 'NO ACTION'
                                       ELSE confdeltype::text
                                   END AS on_delete,
                                   CASE confupdtype
                                       WHEN 'c' THEN 'CASCADE'
                                       WHEN 'n' THEN 'SET NULL'
                                       WHEN 'r' THEN 'RESTRICT'
                                       WHEN 'a' THEN 'NO ACTION'
                                       ELSE confupdtype::text
                                   END AS on_update
                            FROM pg_constraint
                            WHERE contype = 'f' AND confrelid = %s::regclass;
                            """,
                            (table_reg,),
                        )
                        inbound_fks = _fetch_all(cur)
                    except Exception:
                        pass

                    # Potential unconstrained references (orphan risk check)
                    unconstrained_candidates = []
                    try:
                        candidate_cols = [f"{t}_id"]
                        if t.endswith("ies") and len(t) > 3:
                            candidate_cols.append(f"{t[:-3]}y_id")
                        elif t.endswith("es") and len(t) > 4:
                            candidate_cols.append(f"{t[:-2]}_id")
                        elif t.endswith("s") and len(t) > 3:
                            candidate_cols.append(f"{t[:-1]}_id")
                        candidate_cols = list(dict.fromkeys(candidate_cols))

                        cur.execute(
                            """
                            SELECT table_name, column_name, data_type
                            FROM information_schema.columns
                            WHERE table_schema = %s
                              AND table_name != %s
                              AND column_name = ANY(%s)
                            ORDER BY table_name;
                            """,
                            (s, t, candidate_cols),
                        )
                        cand_rows = _fetch_all(cur)
                        known_children = {
                            str(r.get("child_table", "")).split(".")[-1].strip('"')
                            for r in inbound_fks
                        }
                        for r in cand_rows:
                            tbl = r.get("table_name", "")
                            if tbl not in known_children:
                                unconstrained_candidates.append({
                                    "table": tbl,
                                    "column": r.get("column_name", ""),
                                    "data_type": r.get("data_type", ""),
                                    "warning": (
                                        f"Column '{r.get('column_name')}' matches target entity ID pattern "
                                        "but has NO foreign key constraint. Rows may become orphaned upon delete."
                                    ),
                                })
                    except Exception:
                        pass

                    res_desc: Dict[str, Any] = {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": t,
                        "schema": s,
                        "resolutionNote": resolved.get("note"),
                        "estimatedRows": stats.get("estimated_rows", 0),
                        "totalSize": stats.get("total_size", "unknown"),
                        "columns": cols,
                        "primaryKeys": pks,
                        "foreignKeys": out_fks,
                        "referencedBy": inbound_fks,
                        "indexes": indexes,
                    }
                    if unconstrained_candidates:
                        res_desc["unconstrainedCandidateReferences"] = unconstrained_candidates
                    return res_desc
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    quoted_table = _quote_mysql_ident(target_table)
                    cur.execute(f"SHOW FULL COLUMNS FROM {quoted_table};")
                    cols = _fetch_all(cur)
                    cur.execute(f"SHOW INDEX FROM {quoted_table};")
                    indexes = _fetch_all(cur)
                    cur.execute(
                        "SELECT table_rows AS estimated_rows, ROUND((data_length + index_length) / 1024, 2) AS total_size_kb FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = %s",
                        (target_table,),
                    )
                    t_info = _fetch_one(cur) or {}
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": tableName,
                        "estimatedRows": t_info.get("estimated_rows", 0),
                        "totalSizeKb": t_info.get("total_size_kb", 0),
                        "columns": cols,
                        "indexes": indexes,
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine, target_table)


@mcp.tool()
def get_table_ddl(
    tableName: Optional[str] = None,
    table: Optional[str] = None,
    table_name: Optional[str] = None,
    schema: Optional[str] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Reconstruct and return the complete, ground-truth CREATE TABLE DDL statement for a table.
    Includes all column types, defaults, nullability, primary keys, foreign keys (with ON DELETE/ON UPDATE actions),
    unique/check constraints, and separate table indexes. Accepts 'table', 'table_name', or 'tableName'.

    Args:
        tableName: Name of the table (or alias 'table' / 'table_name').
        table: Alias for tableName.
        table_name: Alias for tableName.
        schema: Optional schema name (defaults to 'public' or auto-resolves in PostgreSQL).
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    target_table = tableName or table or table_name
    if not target_table:
        return {"error": True, "message": "Missing table parameter. Please specify 'table' or 'tableName'."}
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    resolved = _resolve_pg_table(cur, target_table, schema)
                    if resolved.get("notFound"):
                        return {
                            "error": True,
                            "code": "42P01",
                            "message": f"Table '{tableName}' not found in schema '{resolved['schema']}' or any user schema.",
                        }
                    s = resolved["schema"]
                    t = resolved["table"]

                    # Columns
                    cur.execute(
                        """
                    SELECT
                        column_name,
                        data_type,
                        udt_name,
                        character_maximum_length,
                        numeric_precision,
                        numeric_scale,
                        is_nullable,
                        column_default
                    FROM information_schema.columns
                    WHERE table_schema = %s AND table_name = %s
                    ORDER BY ordinal_position;
                    """,
                        (s, t),
                    )
                    cols = _fetch_all(cur)
                    if not cols:
                        return {"error": True, "message": f"Table '{s}.{t}' has no columns."}

                    col_defs = []
                    for c in cols:
                        c_name = c["column_name"]
                        d_type = c["data_type"]
                        udt = c["udt_name"]
                        char_len = c["character_maximum_length"]
                        num_prec = c["numeric_precision"]
                        num_scale = c["numeric_scale"]
                        nullable = c["is_nullable"] == "YES"
                        default = c["column_default"]

                        if d_type == "character varying":
                            type_str = f"varchar({char_len})" if char_len else "varchar"
                        elif d_type == "character":
                            type_str = f"char({char_len})" if char_len else "char"
                        elif d_type == "numeric":
                            if num_prec and num_scale:
                                type_str = f"numeric({num_prec},{num_scale})"
                            elif num_prec:
                                type_str = f"numeric({num_prec})"
                            else:
                                type_str = "numeric"
                        elif d_type == "USER-DEFINED":
                            type_str = udt
                        elif d_type == "ARRAY":
                            type_str = f"{udt.lstrip('_')}[]"
                        else:
                            type_str = d_type

                        parts = [f'"{c_name}" {type_str}']
                        if not nullable:
                            parts.append("NOT NULL")
                        if default:
                            parts.append(f"DEFAULT {default}")
                        col_defs.append("    " + " ".join(parts))

                    # Constraints (PK, Unique, Check, FK)
                    cur.execute(
                        """
                    SELECT
                        con.conname AS constraint_name,
                        con.contype AS constraint_type,
                        pg_get_constraintdef(con.oid, true) AS definition
                    FROM pg_constraint con
                    JOIN pg_class rel ON rel.oid = con.conrelid
                    JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                    WHERE nsp.nspname = %s AND rel.relname = %s
                    ORDER BY con.contype, con.conname;
                    """,
                        (s, t),
                    )
                    constraints = _fetch_all(cur)

                    for con in constraints:
                        con_name = con["constraint_name"]
                        con_def = con["definition"]
                        col_defs.append(f'    CONSTRAINT "{con_name}" {con_def}')

                    body = ",\n".join(col_defs)
                    ddl = f'CREATE TABLE "{s}"."{t}" (\n{body}\n);'

                    # Indexes (excluding those already generated by PK/UQ constraints)
                    cur.execute(
                        """
                    SELECT indexname, indexdef
                    FROM pg_indexes
                    WHERE schemaname = %s AND tablename = %s
                      AND indexname NOT IN (
                          SELECT conname FROM pg_constraint con
                          JOIN pg_class rel ON rel.oid = con.conrelid
                          JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                          WHERE nsp.nspname = %s AND rel.relname = %s AND con.contype IN ('p', 'u')
                      )
                    ORDER BY indexname;
                    """,
                        (s, t, s, t),
                    )
                    idx_rows = _fetch_all(cur)
                    indexes = [r["indexdef"] + ";" for r in idx_rows]
                    if indexes:
                        full_ddl = ddl + "\n\n-- Indexes\n" + "\n".join(indexes)
                    else:
                        full_ddl = ddl

                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "schema": s,
                        "table": t,
                        "engine": "postgres",
                        "ddl": full_ddl,
                        "indexesCount": len(indexes),
                        "constraintsCount": len(constraints),
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(f"SHOW CREATE TABLE {_quote_mysql_ident(target_table)};")
                    row = _fetch_one(cur)
                    ddl = row.get("Create Table") or row.get("CREATE TABLE") or str(row)
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": tableName,
                        "engine": "mysql",
                        "ddl": ddl + ";",
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine, target_table)


@mcp.tool()
def schema_overview(
    schema: Optional[str] = "public",
    connection: Optional[str] = None,
    server: Optional[str] = None,
    max_tables: int = 60,
) -> Dict[str, Any]:
    """
    High-level architecture map of tables, column summaries, estimated row counts, and disk sizes.
    Capped to prevent context window bloat in large enterprise databases.

    Args:
        schema: Target schema name or 'all' (PostgreSQL). Default 'public'.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
        max_tables: Maximum number of tables to detail (default 60, max 150).
    """
    info: Optional[Dict[str, Any]] = None
    safe_max = min(max(1, max_tables), 150)
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    is_all = (schema or "public").lower() == "all"
                    sql = """
                    SELECT n.nspname AS schema, c.relname AS table_name, c.reltuples::bigint AS estimated_rows, pg_size_pretty(pg_total_relation_size(c.oid)) AS total_size
                    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind IN ('r', 'p')
                    """
                    params = []
                    if is_all:
                        sql += " AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast') AND n.nspname NOT LIKE 'pg_temp_%'"
                    else:
                        sql += " AND n.nspname = %s"
                        params.append(schema or "public")
                    sql += " ORDER BY n.nspname, c.relname;"
                    if params:
                        cur.execute(sql, tuple(params))
                    else:
                        cur.execute(sql)
                    rows = _fetch_all(cur)

                    has_more = len(rows) > safe_max
                    display_rows = rows[:safe_max]

                    res: Dict[str, Any] = {
                        "connection": info["name"],
                        "database": info["database"],
                        "totalTableCount": len(rows),
                        "returnedTableCount": len(display_rows),
                        "limitReached": has_more,
                        "tables": display_rows,
                    }
                    if has_more:
                        res["notice"] = (
                            f"... [TRUNCATED: Showing first {safe_max} of {len(rows)} tables. "
                            f"Specify a specific schema, or use search_schema/describe_table for targeted inspection] ..."
                        )
                    return res
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT table_name, table_rows AS estimated_rows, ROUND((data_length + index_length) / 1024, 2) AS total_size_kb FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name;"
                    )
                    rows = _fetch_all(cur)

                    has_more = len(rows) > safe_max
                    display_rows = rows[:safe_max]

                    res: Dict[str, Any] = {
                        "connection": info["name"],
                        "database": info["database"],
                        "totalTableCount": len(rows),
                        "returnedTableCount": len(display_rows),
                        "limitReached": has_more,
                        "tables": display_rows,
                    }
                    if has_more:
                        res["notice"] = (
                            f"... [TRUNCATED: Showing first {safe_max} of {len(rows)} tables. "
                            f"Use search_schema or describe_table for targeted inspection] ..."
                        )
                    return res
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def compact_schema_overview(
    schema: Optional[str] = "public",
    connection: Optional[str] = None,
    server: Optional[str] = None,
    max_tables: int = 80,
) -> Dict[str, Any]:
    """
    Token-optimized compact schema overview returning ultra-concise 1-line table definitions.
    Example: '• props_management.materials (id: uuid PK, material_number: varchar UQ, department_id: uuid FK->departments)'
    Condenses 50+ enterprise tables into <1000 tokens to protect context windows.

    Args:
        schema: Target schema name or 'all' (PostgreSQL, default: 'public').
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
        max_tables: Maximum number of tables to include (default: 80, max 150).
    """
    info: Optional[Dict[str, Any]] = None
    safe_max = min(max(1, max_tables), 150)
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    is_all = (schema or "public").lower() == "all"
                    sql = """
                    SELECT n.nspname AS schema, c.relname AS table_name
                    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relkind IN ('r', 'p')
                    """
                    params = []
                    if is_all:
                        sql += " AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast') AND n.nspname NOT LIKE 'pg_temp_%'"
                    else:
                        sql += " AND n.nspname = %s"
                        params.append(schema or "public")
                    sql += " ORDER BY n.nspname, c.relname;"
                    if params:
                        cur.execute(sql, tuple(params))
                    else:
                        cur.execute(sql)
                    tables = _fetch_all(cur)

                    display_tables = tables[:safe_max]
                    compact_lines = []

                    for tbl in display_tables:
                        s_name = tbl["schema"]
                        t_name = tbl["table_name"]
                        cur.execute(
                            """
                        SELECT
                            c.column_name,
                            c.data_type,
                            c.udt_name,
                            (SELECT con.contype
                             FROM pg_constraint con
                             JOIN pg_class rel ON rel.oid = con.conrelid
                             JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = ANY(con.conkey)
                             JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                             WHERE nsp.nspname = %s AND rel.relname = %s AND att.attname = c.column_name
                             LIMIT 1) AS constraint_type,
                            (SELECT pg_get_constraintdef(con.oid)
                             FROM pg_constraint con
                             JOIN pg_class rel ON rel.oid = con.conrelid
                             JOIN pg_attribute att ON att.attrelid = rel.oid AND att.attnum = ANY(con.conkey)
                             JOIN pg_namespace nsp ON nsp.oid = rel.relnamespace
                             WHERE nsp.nspname = %s AND rel.relname = %s AND att.attname = c.column_name AND con.contype = 'f'
                             LIMIT 1) AS fk_def
                        FROM information_schema.columns c
                        WHERE c.table_schema = %s AND c.table_name = %s
                        ORDER BY c.ordinal_position;
                        """,
                            (s_name, t_name, s_name, t_name, s_name, t_name),
                        )
                        cols = _fetch_all(cur)

                        parts = []
                        for col in cols:
                            c_name = col["column_name"]
                            c_type = col["udt_name"] if col["data_type"] == "USER-DEFINED" else col["data_type"]
                            ctype = col.get("constraint_type")
                            tag = ""
                            if ctype == "p":
                                tag = " PK"
                            elif ctype == "u":
                                tag = " UQ"
                            elif ctype == "f":
                                fk = col.get("fk_def") or ""
                                m = re.search(r"REFERENCES\s+([^\s\(]+)", fk, re.IGNORECASE)
                                ref_target = m.group(1).replace('"', "") if m else "FK"
                                tag = f" FK->{ref_target}"
                            parts.append(f"{c_name}: {c_type}{tag}")

                        compact_lines.append(f"• {s_name}.{t_name} (" + ", ".join(parts) + ")")

                    has_more = len(tables) > safe_max
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "totalTables": len(tables),
                        "returnedTables": len(compact_lines),
                        "truncated": has_more,
                        "compactSummary": compact_lines,
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema = DATABASE() ORDER BY table_name;"
                    )
                    tables = [r.get("table_name") or r.get("TABLE_NAME") for r in _fetch_all(cur)]

                    display_tables = tables[:safe_max]
                    compact_lines = []

                    for t_name in display_tables:
                        cur.execute(f"DESCRIBE {_quote_mysql_ident(str(t_name))};")
                        cols = _fetch_all(cur)
                        parts = []
                        for col in cols:
                            f = col.get("Field") or col.get("field")
                            t = col.get("Type") or col.get("type")
                            k = col.get("Key") or col.get("key")
                            tag = ""
                            if k == "PRI":
                                tag = " PK"
                            elif k == "UNI":
                                tag = " UQ"
                            elif k == "MUL":
                                tag = " IDX"
                            parts.append(f"{f}: {t}{tag}")
                        compact_lines.append(f"• {t_name} (" + ", ".join(parts) + ")")

                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "totalTables": len(tables),
                        "returnedTables": len(compact_lines),
                        "truncated": len(tables) > safe_max,
                        "compactSummary": compact_lines,
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def get_table_sample(
    tableName: Optional[str] = None,
    table: Optional[str] = None,
    table_name: Optional[str] = None,
    limit: int = 5,
    schema: Optional[str] = None,
    mask_sensitive: bool = True,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Fetch sample rows from a table along with column metadata and row count estimate.
    Automatically masks PII and credentials (passwords, tokens, keys) unless mask_sensitive=False.
    Accepts 'table', 'table_name', or 'tableName'.

    Args:
        tableName: Name of the table to sample (or alias 'table' / 'table_name').
        table: Alias for tableName.
        table_name: Alias for tableName.
        limit: Number of sample rows to retrieve (default 5, max 100).
        schema: Optional schema name (PostgreSQL).
        mask_sensitive: Whether to redact sensitive columns like passwords, secrets, and tokens (default True).
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    target_table = tableName or table or table_name
    if not target_table:
        return {"error": True, "message": "Missing table parameter. Please specify 'table' or 'tableName'."}
    info: Optional[Dict[str, Any]] = None
    lim = min(max(limit, 1), 100)
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    resolved = _resolve_pg_table(cur, target_table, schema)
                    s = resolved["schema"]
                    t = resolved["table"]
                    cur.execute(f'SELECT * FROM "{s}"."{t}" LIMIT %s;', (lim,))
                    rows = _fetch_all(cur)
                    cleaned_rows = [_truncate_row(r, mask_sensitive=mask_sensitive) for r in rows]
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": t,
                        "schema": s,
                        "maskedSensitiveData": mask_sensitive,
                        "sampleCount": len(cleaned_rows),
                        "sampleRows": cleaned_rows,
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(f"SELECT * FROM {_quote_mysql_ident(target_table)} LIMIT %s;", (lim,))
                    rows = _fetch_all(cur)
                    cleaned_rows = [_truncate_row(r, mask_sensitive=mask_sensitive) for r in rows]
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": tableName,
                        "maskedSensitiveData": mask_sensitive,
                        "sampleCount": len(cleaned_rows),
                        "sampleRows": cleaned_rows,
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine, target_table)


@mcp.tool()
def search_schema(
    search_term: Optional[str] = None,
    searchTerm: Optional[str] = None,
    query: Optional[str] = None,
    schema: Optional[str] = "all",
    max_results: int = 50,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Search across tables and column names for a keyword with safety limits to protect context window.
    Accepts both snake_case ('search_term') and camelCase ('searchTerm'), or 'query'.
    """
    term = search_term or searchTerm or query
    if not term:
        return {"error": True, "message": "Missing search term. Please specify 'search_term' or 'searchTerm'."}
    info: Optional[Dict[str, Any]] = None
    safe_max = min(max(1, max_results), 100)
    pat = f"%{term}%"
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    is_all = (schema or "all").lower() == "all"
                    cond = (
                        "table_schema NOT IN ('pg_catalog', 'information_schema', 'pg_toast')"
                        if is_all
                        else "table_schema = %s"
                    )
                    sql = f"""
                    SELECT 'column' AS match_type, table_schema, table_name, column_name AS match_name, data_type AS details
                    FROM information_schema.columns WHERE {cond} AND (column_name ILIKE %s OR table_name ILIKE %s)
                    UNION ALL
                    SELECT 'table' AS match_type, table_schema, table_name, table_name AS match_name, table_type AS details
                    FROM information_schema.tables WHERE {cond} AND table_name ILIKE %s
                    ORDER BY table_schema, table_name
                    LIMIT {safe_max + 1};
                    """
                    params = [pat, pat, pat] if is_all else [schema, pat, pat, schema, pat]
                    cur.execute(sql, tuple(params))
                    rows = _fetch_all(cur)
                    has_more = len(rows) > safe_max
                    display_rows = rows[:safe_max]
                    res: Dict[str, Any] = {
                        "connection": info["name"],
                        "matchesCount": len(display_rows),
                        "has_more": has_more,
                        "matches": display_rows,
                    }
                    if has_more:
                        res["notice"] = (
                            f"... [TRUNCATED: Showing first {safe_max} schema matches. "
                            f"Narrow your search term to see more specific results] ..."
                        )
                    return res
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    sql = f"""
                    SELECT 'column' AS match_type, table_schema, table_name, column_name AS match_name, data_type AS details
                    FROM information_schema.columns WHERE table_schema = DATABASE() AND (column_name LIKE %s OR table_name LIKE %s)
                    UNION ALL
                    SELECT 'table' AS match_type, table_schema, table_name, table_name AS match_name, table_type AS details
                    FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name LIKE %s
                    ORDER BY table_name
                    LIMIT {safe_max + 1};
                    """
                    cur.execute(sql, (pat, pat, pat))
                    rows = _fetch_all(cur)
                    has_more = len(rows) > safe_max
                    display_rows = rows[:safe_max]
                    res: Dict[str, Any] = {
                        "connection": info["name"],
                        "matchesCount": len(display_rows),
                        "has_more": has_more,
                        "matches": display_rows,
                    }
                    if has_more:
                        res["notice"] = (
                            f"... [TRUNCATED: Showing first {safe_max} schema matches. "
                            f"Narrow your search term to see more specific results] ..."
                        )
                    return res
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


def _validate_readonly_sql(sql: str) -> Tuple[bool, Optional[str]]:
    """
    Strictly validate that a SQL string is a non-mutating, read-only query.
    Protects against:
    - Multi-statement execution (semicolons separating queries)
    - CTE-based mutations (e.g. WITH ... UPDATE / DELETE / INSERT)
    - File export clauses (INTO OUTFILE, INTO DUMPFILE)
    - User/session variable mutations (INTO @var)
    - Row/table locking clauses (FOR UPDATE, LOCK IN SHARE MODE, FOR SHARE)
    - Comment-based command obfuscation (/* ... */, -- ..., # ...)
    - MySQL conditional execution comments (/*! ... */)
    - PostgreSQL and MySQL filesystem read/export side-effect functions (pg_read_file, load_file, lo_export)
    """
    if not sql or not sql.strip():
        return False, "Query cannot be empty."

    # 0. Reject MySQL conditional execution comments (/*! ... */)
    # MySQL executes code inside /*! ... */, which bypasses naive comment-stripping validators.
    if re.search(r"/\*!", sql):
        return False, "Permission Denied: MySQL conditional execution comments (/*! ... */) are strictly forbidden in read_query."

    # 1. State machine to mask string literals ('...', "...", `...`, $$...$$) and strip comments
    chars = []
    i = 0
    n = len(sql)
    in_quote = None

    while i < n:
        c = sql[i]
        if in_quote:
            # Backslash escape inside string literals (single or double quote)
            if in_quote in ("'", '"') and c == "\\" and i + 1 < n:
                chars.append("  ")
                i += 2
                continue
            if c == in_quote:
                # Doubled quote escape (e.g. '' or "")
                if i + 1 < n and sql[i + 1] == in_quote:
                    chars.append("  ")
                    i += 2
                    continue
                in_quote = None
                chars.append(" ")
                i += 1
                continue
            chars.append(" ")
            i += 1
        elif c in ("'", '"', "`"):
            in_quote = c
            chars.append(" ")
            i += 1
        elif c == "$":
            # Check for PostgreSQL dollar quotes ($$ or $tag$)
            m = re.match(r"^\$([a-zA-Z0-9_]*)\$", sql[i:])
            if m:
                tag = m.group(0)
                j = sql.find(tag, i + len(tag))
                if j == -1:
                    return False, f"Syntax Error: Unclosed dollar-quoted string ({tag}) in query."
                total_len = (j + len(tag)) - i
                chars.append(" " * total_len)
                i = j + len(tag)
                continue
            chars.append(c)
            i += 1
        elif c == "/" and i + 1 < n and sql[i + 1] == "*":
            j = sql.find("*/", i + 2)
            if j == -1:
                return False, "Syntax Error: Unclosed block comment (/* ... */) in query."
            chars.append(" " * (j + 2 - i))
            i = j + 2
        elif c == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i + 2)
            if j == -1:
                chars.append(" " * (n - i))
                break
            chars.append(" " * (j - i))
            i = j
        elif c == "#":
            j = sql.find("\n", i + 1)
            if j == -1:
                chars.append(" " * (n - i))
                break
            chars.append(" " * (j - i))
            i = j
        else:
            chars.append(c)
            i += 1

    if in_quote is not None:
        return False, f"Syntax Error: Unclosed quote ({in_quote}) or identifier in query."

    clean = "".join(chars).strip()
    if not clean:
        return False, "Query contains only comments or whitespace."

    # 2. Check for multiple statements (semicolon followed by non-whitespace)
    statements = [s.strip() for s in clean.split(";") if s.strip()]
    if len(statements) > 1:
        return False, "Multiple statements are strictly forbidden in read_query. Found multiple statement delimiters."

    single_stmt = statements[0]
    tokens = [t.upper() for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", single_stmt)]
    if not tokens:
        return False, "No valid SQL statement found."

    first_word = tokens[0]
    allowed_first_words = {"SELECT", "WITH", "EXPLAIN", "SHOW", "DESCRIBE", "DESC"}
    if first_word not in allowed_first_words:
        return False, (
            f"Permission Denied: read_query permits only SELECT, WITH, EXPLAIN, SHOW, and DESCRIBE queries. "
            f"Found: '{first_word}'. Use execute_query for data mutations."
        )

    # 3. Forbid locking clauses: FOR UPDATE, LOCK IN SHARE MODE, FOR SHARE
    upper_stmt = single_stmt.upper()
    if re.search(r"\bFOR\s+(?:UPDATE|SHARE)\b", upper_stmt) or re.search(r"\bLOCK\s+IN\s+SHARE\s+MODE\b", upper_stmt):
        return False, "Permission Denied: Row or table locking clauses (FOR UPDATE / FOR SHARE / LOCK IN SHARE MODE) are forbidden in read_query."

    # 4. Forbid mutating, DDL, DCL, file export/import keywords, and dangerous side-effect functions
    disallowed_keywords = {
        # Mutating DML / DDL / DCL
        "UPDATE", "DELETE", "INSERT", "REPLACE", "DROP", "CREATE", "ALTER",
        "TRUNCATE", "GRANT", "REVOKE", "SET", "CALL", "EXEC", "EXECUTE",
        "RENAME",
        # File exports, imports, and writes
        "OUTFILE", "DUMPFILE", "INTO", "COPY",
        # Dangerous side-effect / filesystem read/write functions
        "LOAD_FILE", "PG_READ_FILE", "PG_READ_BINARY_FILE", "PG_LS_DIR",
        "PG_STAT_FILE", "LO_EXPORT", "LO_IMPORT", "LO_GET", "LO_PUT",
        "DBLINK", "DBLINK_EXEC",
        # Locking & Admin / DoS functions executable via SELECT
        "GET_LOCK", "RELEASE_LOCK", "RELEASE_ALL_LOCKS",
        "PG_ADVISORY_LOCK", "PG_ADVISORY_XACT_LOCK", "PG_TRY_ADVISORY_LOCK",
        "PG_TERMINATE_BACKEND", "PG_CANCEL_BACKEND", "PG_RELOAD_CONF", "PG_ROTATE_LOGFILE",
        "PG_SLEEP", "SLEEP",
    }
    found_disallowed = set(tokens).intersection(disallowed_keywords)
    if found_disallowed:
        return False, (
            f"Permission Denied: read_query strictly forbids mutating, DDL, or file export keywords: "
            f"{sorted(found_disallowed)}. Use execute_query for data mutations."
        )

    return True, None


@mcp.tool()
def read_query(
    sql: str,
    params: Optional[List[Any]] = None,
    limit: int = 50,
    max_cell_chars: int = 2000,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Safely execute a read-only SELECT query inside a read-only transaction with automatic rollback and token-safe pagination.
    Forwards native PostgreSQL / MySQL error diagnostics directly upon error.

    Args:
        sql: SELECT SQL query.
        params: Optional query parameters.
        limit: Max rows to return (default 50, max 200).
        max_cell_chars: Max characters per cell (default 2000, increase up to 50000 for large string_agg/JSON values).
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    valid, val_err = _validate_readonly_sql(sql)
    if not valid:
        return {
            "error": True,
            "message": val_err,
        }

    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown", sql)

    safe_limit = min(max(1, limit), 200)

    if info["engine"] == "postgres":
        try:
            conn = _get_pg_client(info)
        except Exception as e:
            return _format_db_error(e, "postgres", sql)

        try:
            conn.set_session(readonly=True, autocommit=False)
            import psycopg2.extensions as ext
            with conn.cursor(cursor_factory=ext.cursor) as cur:
                # Issue #4 fix: NEVER pass empty tuple () to avoid psycopg2 parsing % in LIKE '%...' as %s placeholder
                if params:
                    cur.execute(sql, tuple(params))
                else:
                    cur.execute(sql)

                cleaned_rows, has_more, unique_cols, duplicates = _fetch_rows_safe(cur, safe_limit, max_cell_chars)

                result: Dict[str, Any] = {
                    "connection": info["name"],
                    "database": info["database"],
                    "returned_rows": len(cleaned_rows),
                    "has_more": has_more,
                    "columns": unique_cols,
                    "rows": cleaned_rows,
                }
                if duplicates:
                    result["warning"] = (
                        f"Duplicate column names detected in query result: {duplicates}. "
                        "Renamed duplicates with numeric suffix (e.g. '__2') to prevent silent data loss."
                    )
                if has_more:
                    result["notice"] = (
                        f"... [TRUNCATED: Showing first {safe_limit} rows. Additional rows omitted to protect "
                        f"context window. Use SQL LIMIT / OFFSET or WHERE clauses to query specific subsets] ..."
                    )
                return result
        except Exception as e:
            return _format_db_error(e, "postgres", sql)
        finally:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()
    else:
        try:
            conn = _get_mysql_client(info)
        except Exception as e:
            return _format_db_error(e, "mysql", sql)

        try:
            # Roll back any pending implicit transaction first to prevent MySQL OperationalError 1568
            try:
                conn.rollback()
            except Exception:
                pass
            conn.autocommit(False)
            import pymysql.cursors
            with conn.cursor(pymysql.cursors.Cursor) as cur:
                # Establish database-enforced read-only transaction in MySQL 5.6.5+
                try:
                    cur.execute("START TRANSACTION READ ONLY")
                except Exception as e_start:
                    # Fallback for older MySQL / MariaDB variants using next-transaction scope (not SESSION)
                    try:
                        cur.execute("SET TRANSACTION READ ONLY")
                        cur.execute("START TRANSACTION")
                    except Exception as e_fallback:
                        return _format_db_error(
                            RuntimeError(
                                f"Failed to establish read-only transaction: {e_start}; "
                                f"fallback 'SET TRANSACTION READ ONLY' also failed: {e_fallback}"
                            ),
                            "mysql",
                            sql,
                        )

                if params:
                    cur.execute(sql, tuple(params))
                else:
                    cur.execute(sql)

                cleaned_rows, has_more, unique_cols, duplicates = _fetch_rows_safe(cur, safe_limit, max_cell_chars)

                result: Dict[str, Any] = {
                    "connection": info["name"],
                    "database": info["database"],
                    "returned_rows": len(cleaned_rows),
                    "has_more": has_more,
                    "columns": unique_cols,
                    "rows": cleaned_rows,
                }
                if duplicates:
                    result["warning"] = (
                        f"Duplicate column names detected in query result: {duplicates}. "
                        "Renamed duplicates with numeric suffix (e.g. '__2') to prevent silent data loss."
                    )
                if has_more:
                    result["notice"] = (
                        f"... [TRUNCATED: Showing first {safe_limit} rows. Additional rows omitted to protect "
                        f"context window. Use SQL LIMIT / OFFSET or WHERE clauses to query specific subsets] ..."
                    )
                return result
        except Exception as e:
            return _format_db_error(e, "mysql", sql)
        finally:
            try:
                conn.rollback()
            except Exception:
                pass
            conn.close()


@mcp.tool()
def execute_query(
    sql: str,
    params: Optional[List[Any]] = None,
    dry_run: bool = False,
    dryRun: Optional[bool] = None,
    confirm: bool = False,
    allow_unfiltered: bool = False,
    allowUnfiltered: Optional[bool] = None,
    allow_destructive_ddl: bool = False,
    allowDestructiveDdl: Optional[bool] = None,
    accept_no_undo: bool = False,
    acceptNoUndo: Optional[bool] = None,
    lock_timeout_ms: Optional[int] = None,
    lockTimeoutMs: Optional[int] = None,
    statement_timeout_ms: Optional[int] = None,
    statementTimeoutMs: Optional[int] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Execute INSERT, UPDATE, DELETE, or DDL statement(s).
    Supports transactional multi-statement batch execution with statement-by-statement progress,
    exact line/statement failure diagnostics, dry_run rollback support with before-image row preview,
    safety guardrails against naked updates/deletes and destructive DDL, and statement audit logging with undo support.

    Safety Guards:
    - Connections configured as mode='read_only' automatically block all write statements.
    - Connections flagged with env='prod' require explicit confirm=True for non-dry-run writes.
    - Naked UPDATE or DELETE statements without a WHERE clause and TRUNCATE require allow_unfiltered=True.
    - Destructive DDL (DROP COLUMN/TABLE/SCHEMA/DATABASE, TRUNCATE, DO/dynamic SQL) fails closed unless allow_destructive_ddl=True.
    - Destructive or non-rollbackable DDL is validated without executing against the target DB when dry_run=True.

    Args:
        sql: SQL statement or semicolon-separated batch (e.g. CREATE TABLE ...; ALTER TABLE ...;).
        params: Optional parameter list for single statements (e.g. [123, "active"]).
        dry_run: If True, simulates DML in a rolled-back transaction or validates destructive/non-rollbackable DDL without executing (default False).
        dryRun: CamelCase alias for dry_run.
        confirm: Must be True to execute live non-dry-run writes on 'prod' environment connections.
        allow_unfiltered: Set to True to intentionally permit table-wide UPDATE/DELETE without WHERE or TRUNCATE.
        allowUnfiltered: CamelCase alias for allow_unfiltered.
        allow_destructive_ddl: Set to True to intentionally permit destructive DDL (DROP COLUMN/TABLE/SCHEMA/DATABASE, TRUNCATE, DO/dynamic SQL).
        allowDestructiveDdl: CamelCase alias for allow_destructive_ddl.
        accept_no_undo: Explicitly accept a live mutation that cannot be reversed through undo_query.
        acceptNoUndo: CamelCase alias for accept_no_undo.
        lock_timeout_ms: Lock acquisition timeout in milliseconds for DDL (default 5000ms for DDL).
        lockTimeoutMs: CamelCase alias for lock_timeout_ms.
        statement_timeout_ms: Statement execution timeout in milliseconds (PostgreSQL only; default 30000ms for PostgreSQL DDL).
        statementTimeoutMs: CamelCase alias for statement_timeout_ms.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    effective_dry_run = dry_run or (dryRun is True)
    effective_allow_unfiltered = allow_unfiltered or (allowUnfiltered is True)
    effective_allow_destructive_ddl = allow_destructive_ddl or (allowDestructiveDdl is True)
    effective_accept_no_undo = accept_no_undo or (acceptNoUndo is True)
    raw_lock_ms = lock_timeout_ms if lock_timeout_ms is not None else lockTimeoutMs
    raw_stmt_ms = statement_timeout_ms if statement_timeout_ms is not None else statementTimeoutMs
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown", sql)

    conn_name = info.get("name", "unknown")
    conn_mode = info.get("mode", "read_write")
    conn_env = info.get("env", "dev")

    # Check global/workspace config overrides if set to read_only or safe_writes toggled
    try:
        from mcp_win_stdio.core.config import get_effective_mode, is_safe_writes_enabled
        effective_cfg_mode = get_effective_mode()
        if effective_cfg_mode == "read_only":
            conn_mode = "read_only"
        cfg_safe_writes = is_safe_writes_enabled()
    except Exception:
        cfg_safe_writes = True

    # 1. Read-only guard
    if conn_mode == "read_only":
        return {
            "error": True,
            "isError": True,
            "message": f"Connection '{conn_name}' is configured as read-only (mode='read_only'). Writes are blocked. Update mode to 'read_write' using edit_connection or 'mws config set mode read_write' to allow writes.",
            "connection": conn_name,
            "mode": conn_mode,
        }

    statements = _split_sql_statements(sql)
    if not statements:
        return {"error": True, "message": "SQL statement string is empty."}

    # 2. Policy guardrail checks across statements (naked writes & truncate protection)
    for stmt_check in statements:
        p_check = _parse_modifying_statement(stmt_check, info.get("engine"))
        if p_check and p_check.get("operation") in ("UNVERIFIED_MUTATION", "UNVERIFIED_CTE_MUTATION"):
            p_err = _check_write_policy(p_check, allow_unfiltered=effective_allow_unfiltered)
            return {
                "error": True,
                "isError": True,
                "message": p_err,
                "connection": conn_name,
                "statement": stmt_check,
                "undoSupported": False,
                "undoNotice": "Mutation parsing is unsupported or ambiguous; no complete before-image can be guaranteed.",
            }
        if cfg_safe_writes:
            p_err = _check_write_policy(p_check, allow_unfiltered=effective_allow_unfiltered)
            if p_err:
                return {
                    "error": True,
                    "isError": True,
                    "message": p_err,
                    "connection": conn_name,
                    "statement": stmt_check,
                }

    # 3. Destructive & non-rollbackable DDL classification
    destructive_hits: List[Tuple[str, Dict[str, str]]] = []
    has_ddl = False
    for stmt_check in statements:
        if _is_ddl_statement(stmt_check):
            has_ddl = True
        d_info = _classify_destructive_ddl(stmt_check)
        if d_info is not None:
            has_ddl = True
            destructive_hits.append((stmt_check, d_info))

    # Never execute destructive DDL or MySQL DDL (which implicitly commits) on dry_run=True
    if effective_dry_run and (destructive_hits or (info.get("engine") == "mysql" and has_ddl)):
        audit_problem = _record_noncommitting_audit(
            conn_name,
            sql,
            -1,
            "DRY RUN VALIDATED (NOT EXECUTED)",
            undo_protection="not_applicable",
        )
        validated = {
            "connection": conn_name,
            "dryRun": True,
            "executed": False,
            "status": "VALIDATED (NOT EXECUTED)",
            "undoSupported": False,
            "destructiveOperations": [
                {"statement": s, "kind": d["kind"], "impact": d["impact"]} for s, d in destructive_hits
            ],
            "undoNotice": (
                "Destructive or non-rollbackable DDL is validated without executing against the target database "
                "during dry_run=True (MySQL DDL implicitly commits, PostgreSQL DROP DATABASE cannot run inside a "
                "transaction, and live DDL acquires exclusive locks). This operation is not recoverable through "
                "undo_query; recovery once committed requires a suitable backup or other recovery mechanism."
            ),
        }
        if audit_problem:
            validated.update(audit_problem)
        return validated

    # Fail closed on live destructive/ambiguous DDL unless allow_destructive_ddl=True
    if cfg_safe_writes and not effective_dry_run and destructive_hits and not effective_allow_destructive_ddl:
        first_stmt, first_d = destructive_hits[0]
        return {
            "error": True,
            "isError": True,
            "destructiveDdlKind": first_d["kind"],
            "undoSupported": False,
            "connection": conn_name,
            "statement": first_stmt,
            "message": (
                f"Safety Guardrail ({first_d['kind']}): {first_d['impact']} "
                "This operation is not recoverable through undo_query; once committed, recovery requires a suitable "
                "backup or other recovery mechanism. Validate with dry_run=True and ensure a verified backup exists, "
                "then pass allow_destructive_ddl=True to confirm execution."
            ),
        }

    eff_lock_ms: Optional[int] = raw_lock_ms if raw_lock_ms is not None else (5000 if has_ddl else None)
    eff_stmt_ms: Optional[int] = (
        raw_stmt_ms if raw_stmt_ms is not None else (30000 if (has_ddl and info.get("engine") == "postgres") else None)
    )

    if len(statements) > 1 and any(d["kind"] == "DROP_DATABASE" for _, d in destructive_hits):
        return {
            "error": True,
            "isError": True,
            "destructiveDdlKind": "DROP_DATABASE",
            "connection": conn_name,
            "message": "DROP DATABASE cannot run inside a multi-statement transaction batch; execute it as a single statement.",
        }

    batch_mutations_without_undo = (
        [
            stmt
            for stmt in statements
            if (parsed := _parse_modifying_statement(stmt, info.get("engine")))
            and parsed.get("operation")
            in ("UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION")
        ]
        if len(statements) > 1
        else []
    )
    if batch_mutations_without_undo and not effective_dry_run and not effective_accept_no_undo:
        return {
            "error": True,
            "isError": True,
            "connection": conn_name,
            "undoSupported": False,
            "undoNotice": (
                "Multi-statement batches do not capture per-statement before-images and cannot be reversed "
                "through undo_query."
            ),
            "message": (
                "Mutation batch blocked before execution because undo protection is unavailable. "
                "Review the reason and pass accept_no_undo=True to explicitly accept an irreversible batch."
            ),
        }

    # =========================================================================
    # SINGLE STATEMENT EXECUTION
    # =========================================================================
    if len(statements) == 1:
        # Preserve the caller's original statement text (including a trailing
        # semicolon) for execution and audit correlation. The split form is
        # still used for parsing and policy checks.
        single_sql = sql.strip()
        parsed_single = _parse_modifying_statement(single_sql, info.get("engine"))
        if info["engine"] == "postgres":
            try:
                conn = _get_pg_client(info)
            except Exception as e:
                return _format_db_error(e, "postgres", single_sql)

            is_drop_db = any(d["kind"] == "DROP_DATABASE" for _, d in destructive_hits)
            if is_drop_db:
                conn.autocommit = True

            implicit_audit_id = None
            implicit_protection = "not_applicable"
            try:
                with conn.cursor() as cur:
                    set_scope = "SET" if is_drop_db else "SET LOCAL"
                    if eff_lock_ms is not None and eff_lock_ms > 0:
                        cur.execute(f"{set_scope} lock_timeout = '{eff_lock_ms}ms';")
                    if eff_stmt_ms is not None and eff_stmt_ms > 0:
                        cur.execute(f"{set_scope} statement_timeout = '{eff_stmt_ms}ms';")

                    before_img = None
                    if parsed_single and parsed_single.get("operation") in (
                        "UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION"
                    ):
                        before_img = _capture_before_image(cur, parsed_single, "postgres")
                        undo_supported = bool(before_img and before_img.get("undo_supported", True))
                        undo_reason = (
                            (before_img or {}).get("capture_error")
                            or (before_img or {}).get("cascade_capture_error")
                            or "A complete before-image is not available for this mutation."
                        )
                        if not effective_dry_run and not undo_supported and not effective_accept_no_undo:
                            conn.rollback()
                            return {
                                "error": True,
                                "isError": True,
                                "connection": info["name"],
                                "undoSupported": False,
                                "undoNotice": undo_reason,
                                "message": (
                                    "Mutation blocked before execution because undo protection is unavailable. "
                                    "Review the reason and pass accept_no_undo=True to explicitly accept an "
                                    "irreversible mutation."
                                ),
                            }

                    implicit_commit = is_drop_db
                    implicit_audit_id = None
                    implicit_protection = "not_applicable"
                    if implicit_commit and not effective_dry_run:
                        try:
                            implicit_audit_id, implicit_protection = _persist_pending_mutation_audit(
                                connection=info["name"],
                                sql=single_sql,
                                rows_affected=-1,
                                status="PENDING",
                                before_image=before_img,
                                accept_no_undo=effective_accept_no_undo,
                                engine="postgres",
                            )
                        except AuditPersistenceError as audit_exc:
                            try:
                                conn.rollback()
                            except Exception:
                                pass
                            return _audit_persistence_failure_response(audit_exc, info["name"])

                    if params:
                        cur.execute(single_sql, tuple(params))
                    else:
                        cur.execute(single_sql)

                    rowcount = cur.rowcount
                    status = cur.statusmessage or "SUCCESS"
                    returned_rows = None
                    cols_ret = None
                    dups_ret = None
                    if cur.description:
                        try:
                            returned_rows, _, cols_ret, dups_ret = _fetch_rows_safe(cur, 100, 2000)
                        except Exception:
                            pass

                    if effective_dry_run:
                        conn.rollback()
                        audit_problem = _record_noncommitting_audit(
                            info["name"],
                            single_sql,
                            rowcount,
                            f"{status} (ROLLED BACK)",
                            before_image=before_img,
                            undo_protection=_undo_protection_for(
                                before_img, effective_accept_no_undo, "postgres"
                            ),
                        )
                        res_obj = {
                            "connection": info["name"],
                            "dryRun": True,
                            "status": "SUCCESS (ROLLED BACK)",
                            "rowCount": rowcount,
                            "statusMessage": status,
                        }
                        if parsed_single and parsed_single.get("operation") in (
                            "UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION"
                        ):
                            res_obj["undoSupported"] = bool(before_img and before_img.get("undo_supported", True))
                            if not res_obj["undoSupported"]:
                                res_obj["undoNotice"] = (
                                    (before_img or {}).get("capture_error")
                                    or (before_img or {}).get("cascade_capture_error")
                                    or "A complete before-image is not available for this mutation."
                                )
                        if parsed_single and parsed_single.get("operation") in ("UPDATE", "DELETE"):
                            res_obj["matchedRows"] = rowcount
                        if before_img:
                            res_obj["beforeImage"] = _preview_before_image(before_img)
                        if returned_rows is not None:
                            res_obj["returned_rows"] = returned_rows
                        if cols_ret:
                            res_obj["columns"] = cols_ret
                        if dups_ret:
                            res_obj["warning"] = f"Duplicate column names in RETURNING clause: {dups_ret}."
                        if audit_problem:
                            res_obj.update(audit_problem)
                        return res_obj
                    else:
                        try:
                            if implicit_commit:
                                audit_result = _finish_mutation_audit(
                                    audit_id=implicit_audit_id or _new_audit_id(),
                                    connection=info["name"],
                                    sql=single_sql,
                                    rows_affected=rowcount,
                                    status=status,
                                    protection=implicit_protection,
                                    before_image=before_img,
                                )
                            else:
                                audit_result = _commit_with_required_audit(
                                    connection=info["name"],
                                    sql=single_sql,
                                    rows_affected=rowcount,
                                    status=status,
                                    before_image=before_img,
                                    accept_no_undo=effective_accept_no_undo,
                                    engine="postgres",
                                    commit=conn.commit,
                                    rollback=conn.rollback,
                                )
                        except AuditPersistenceError as audit_exc:
                            return _audit_persistence_failure_response(audit_exc, info["name"])
                        except CommitOutcomeUnknownError as unknown_exc:
                            return _commit_outcome_unknown_response(unknown_exc, info["name"])
                        res_obj = {
                            "connection": info["name"],
                            "status": status,
                            "rowCount": rowcount,
                        }
                        if eff_lock_ms is not None and eff_lock_ms > 0:
                            res_obj["lockTimeoutMs"] = eff_lock_ms
                        if eff_stmt_ms is not None and eff_stmt_ms > 0:
                            res_obj["statementTimeoutMs"] = eff_stmt_ms
                        if parsed_single and parsed_single.get("operation") in ("UPDATE", "DELETE"):
                            res_obj["matchedRows"] = rowcount
                        if destructive_hits:
                            res_obj["undoSupported"] = False
                            res_obj["undoNotice"] = (
                                "Before-image snapshot is not captured for DDL or TRUNCATE statements. "
                                "This operation is not recoverable through undo_query; recovery requires a suitable "
                                "backup or other recovery mechanism."
                            )
                        elif parsed_single and parsed_single.get("operation") in (
                            "UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION"
                        ):
                            if before_img and before_img.get("undo_supported", True) and (before_img.get("rows") or before_img.get("cascaded_children")):
                                res_obj["undoSupported"] = True
                                res_obj["beforeImageSummary"] = {
                                    "operation": before_img.get("operation"),
                                    "table": before_img.get("table"),
                                    "rowsAffected": len(before_img.get("rows", [])),
                                    "cascadedTables": list(before_img.get("cascaded_children", {}).keys()),
                                }
                            else:
                                res_obj["undoSupported"] = False
                                res_obj["undoNotice"] = (
                                    (before_img or {}).get("capture_error")
                                    or (before_img or {}).get("cascade_capture_error")
                                    or "Before-image snapshot is not available for this mutation. "
                                    "Operation is not reversible via undo_query."
                                )
                        if returned_rows is not None:
                            res_obj["returned_rows"] = returned_rows
                        if cols_ret:
                            res_obj["columns"] = cols_ret
                        if dups_ret:
                            res_obj["warning"] = f"Duplicate column names in RETURNING clause: {dups_ret}."
                        return _apply_durable_audit(res_obj, audit_result)
            except AuditPersistenceError as audit_exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                return _audit_persistence_failure_response(audit_exc, info["name"])
            except Exception as e:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if implicit_audit_id:
                    try:
                        _mark_audit_failed(
                            implicit_audit_id, info["name"], single_sql, "FAILED", implicit_protection
                        )
                    except AuditPersistenceError:
                        pass
                return _format_db_error(e, "postgres", single_sql)
            finally:
                if is_drop_db:
                    try:
                        with conn.cursor() as cur_reset:
                            cur_reset.execute("RESET lock_timeout; RESET statement_timeout;")
                    except Exception:
                        pass
                conn.close()
        else:
            try:
                conn = _get_mysql_client(info)
            except Exception as e:
                return _format_db_error(e, "mysql", single_sql)

            prev_lock_wait: Optional[int] = None
            applied_lock_sec: Optional[int] = None
            lock_wait_modified = False
            mysql_audit_id = None
            mysql_protection = "not_applicable"
            try:
                with conn.cursor() as cur:
                    if eff_lock_ms is not None and eff_lock_ms > 0:
                        applied_lock_sec = max(1, (eff_lock_ms + 999) // 1000)
                        try:
                            cur.execute("SELECT @@SESSION.lock_wait_timeout AS val;")
                            row_lw = cur.fetchone()
                            if isinstance(row_lw, dict):
                                prev_lock_wait = int(row_lw["val"])
                            elif row_lw is not None:  # type: ignore[redundant-condition]
                                prev_lock_wait = int(row_lw[0])
                        except Exception:
                            prev_lock_wait = None
                        cur.execute(f"SET SESSION lock_wait_timeout = {applied_lock_sec};")
                        lock_wait_modified = True
                    cur.execute("START TRANSACTION;")
                    before_img = None
                    if parsed_single and parsed_single.get("operation") in (
                        "UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION"
                    ):
                        before_img = _capture_before_image(cur, parsed_single, "mysql")
                        undo_supported = bool(before_img and before_img.get("undo_supported", True))
                        undo_reason = (
                            (before_img or {}).get("capture_error")
                            or (before_img or {}).get("cascade_capture_error")
                            or "A complete before-image is not available for this mutation."
                        )
                        if not effective_dry_run and not undo_supported and not effective_accept_no_undo:
                            conn.rollback()
                            return {
                                "error": True,
                                "isError": True,
                                "connection": info["name"],
                                "undoSupported": False,
                                "undoNotice": undo_reason,
                                "message": (
                                    "Mutation blocked before execution because undo protection is unavailable. "
                                    "Review the reason and pass accept_no_undo=True to explicitly accept an "
                                    "irreversible mutation."
                                ),
                            }

                    mysql_implicit = bool(destructive_hits) or _is_mysql_implicit_commit_statement(single_sql)
                    if mysql_implicit and not effective_dry_run:
                        try:
                            mysql_audit_id, mysql_protection = _persist_pending_mutation_audit(
                                connection=info["name"],
                                sql=single_sql,
                                rows_affected=-1,
                                status="PENDING",
                                before_image=before_img,
                                accept_no_undo=effective_accept_no_undo,
                                engine="mysql",
                            )
                        except AuditPersistenceError as audit_exc:
                            try:
                                conn.rollback()
                            except Exception:
                                pass
                            return _audit_persistence_failure_response(audit_exc, info["name"])

                    if params:
                        cur.execute(single_sql, tuple(params))
                    else:
                        cur.execute(single_sql)

                    rowcount = cur.rowcount
                    matched_rows, changed_rows = _extract_mysql_matched_changed_rows(cur, conn)
                    status = "SUCCESS (ROLLED BACK)" if effective_dry_run else "SUCCESS"
                    if effective_dry_run:
                        cur.execute("ROLLBACK;")
                        audit_problem = _record_noncommitting_audit(
                            info["name"],
                            single_sql,
                            rowcount,
                            status,
                            before_image=before_img,
                            undo_protection=_undo_protection_for(
                                before_img, effective_accept_no_undo, "mysql"
                            ),
                        )
                        res_obj = {
                            "connection": info["name"],
                            "dryRun": True,
                            "status": status,
                            "rowCount": rowcount,
                        }
                        if matched_rows is not None:
                            res_obj["matchedRows"] = matched_rows
                        if changed_rows is not None:
                            res_obj["changedRows"] = changed_rows
                        if matched_rows is not None:
                            if matched_rows > 0 and changed_rows == 0:
                                res_obj["note"] = f"{matched_rows} row(s) matched WHERE clause; 0 changed (values already matched existing data)."
                            elif matched_rows == 0:
                                res_obj["note"] = "0 rows matched WHERE clause."
                        if before_img:
                            res_obj["beforeImage"] = _preview_before_image(before_img)
                        if audit_problem:
                            res_obj.update(audit_problem)
                        return res_obj
                    else:
                        try:
                            if mysql_implicit:
                                audit_result = _finish_mutation_audit(
                                    audit_id=mysql_audit_id or _new_audit_id(),
                                    connection=info["name"],
                                    sql=single_sql,
                                    rows_affected=rowcount,
                                    status=status,
                                    protection=mysql_protection,
                                    before_image=before_img,
                                )
                            else:
                                audit_result = _commit_with_required_audit(
                                    connection=info["name"],
                                    sql=single_sql,
                                    rows_affected=rowcount,
                                    status=status,
                                    before_image=before_img,
                                    accept_no_undo=effective_accept_no_undo,
                                    engine="mysql",
                                    commit=lambda: cur.execute("COMMIT;"),
                                    rollback=lambda: cur.execute("ROLLBACK;"),
                                )
                        except AuditPersistenceError as audit_exc:
                            return _audit_persistence_failure_response(audit_exc, info["name"])
                        except CommitOutcomeUnknownError as unknown_exc:
                            return _commit_outcome_unknown_response(unknown_exc, info["name"])
                        res_obj = {
                            "connection": info["name"],
                            "status": "SUCCESS",
                            "rowCount": rowcount,
                        }
                        if matched_rows is not None:
                            res_obj["matchedRows"] = matched_rows
                        if changed_rows is not None:
                            res_obj["changedRows"] = changed_rows
                        if matched_rows is not None:
                            if matched_rows > 0 and changed_rows == 0:
                                res_obj["note"] = f"{matched_rows} row(s) matched WHERE clause; 0 changed (values already matched existing data)."
                            elif matched_rows == 0:
                                res_obj["note"] = "0 rows matched WHERE clause."
                        if applied_lock_sec is not None:
                            res_obj["lockTimeoutSeconds"] = applied_lock_sec
                            res_obj["lockTimeoutNote"] = (
                                "MySQL lock_wait_timeout applies per metadata lock attempt; "
                                "statement_timeout is not supported for MySQL DDL."
                            )
                        if destructive_hits:
                            res_obj["undoSupported"] = False
                            res_obj["undoNotice"] = (
                                "Before-image snapshot is not captured for DDL or TRUNCATE statements. "
                                "This operation is not recoverable through undo_query; recovery requires a suitable "
                                "backup or other recovery mechanism."
                            )
                        elif parsed_single and parsed_single.get("operation") in (
                            "UPDATE", "DELETE", "DATA_MODIFYING_CTE", "UNVERIFIED_CTE_MUTATION", "UNVERIFIED_MUTATION"
                        ):
                            if before_img and before_img.get("undo_supported", True) and before_img.get("rows"):
                                res_obj["undoSupported"] = True
                                res_obj["beforeImageSummary"] = {
                                    "operation": before_img.get("operation"),
                                    "table": before_img.get("table"),
                                    "rowsAffected": len(before_img.get("rows", [])),
                                }
                            else:
                                res_obj["undoSupported"] = False
                                res_obj["undoNotice"] = (
                                    (before_img or {}).get("capture_error")
                                    or (before_img or {}).get("cascade_capture_error")
                                    or "Before-image snapshot is not available for this mutation. "
                                    "Operation is not reversible via undo_query."
                                )
                        return _apply_durable_audit(res_obj, audit_result)
            except AuditPersistenceError as audit_exc:
                try:
                    conn.rollback()
                except Exception:
                    pass
                return _audit_persistence_failure_response(audit_exc, info["name"])
            except Exception as e:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if mysql_audit_id:
                    try:
                        _mark_audit_failed(
                            mysql_audit_id, info["name"], single_sql, "FAILED", mysql_protection
                        )
                    except AuditPersistenceError:
                        pass
                return _format_db_error(e, "mysql", single_sql)
            finally:
                if lock_wait_modified:
                    if prev_lock_wait is None:
                        _mark_conn_non_reusable(conn)
                    else:
                        try:
                            with conn.cursor() as cur_restore:
                                cur_restore.execute(f"SET SESSION lock_wait_timeout = {prev_lock_wait};")
                        except Exception:
                            _mark_conn_non_reusable(conn)
                conn.close()

    # =========================================================================
    # MULTI-STATEMENT BATCH EXECUTION (Transactional with progress reporting)
    # =========================================================================
    if info["engine"] == "postgres":
        try:
            conn = _get_pg_client(info)
        except Exception as e:
            return _format_db_error(e, "postgres", sql)

        executed_statements = []
        total_rows_affected = 0
        try:
            with conn.cursor() as cur:
                if eff_lock_ms is not None and eff_lock_ms > 0:
                    cur.execute(f"SET LOCAL lock_timeout = '{eff_lock_ms}ms';")
                if eff_stmt_ms is not None and eff_stmt_ms > 0:
                    cur.execute(f"SET LOCAL statement_timeout = '{eff_stmt_ms}ms';")
                for idx, stmt in enumerate(statements):
                    try:
                        cur.execute(stmt)
                        rc = cur.rowcount if cur.rowcount != -1 else 0
                        total_rows_affected += rc
                        executed_statements.append(
                            {
                                "statement_index": idx + 1,
                                "snippet": stmt[:80] + ("..." if len(stmt) > 80 else ""),
                                "status": cur.statusmessage or "OK",
                                "rows_affected": rc,
                            }
                        )
                    except Exception as stmt_err:
                        conn.rollback()
                        err_res = _format_db_error(stmt_err, "postgres", stmt, statement_idx=idx + 1)
                        err_res["batch_execution_failed"] = True
                        err_res["total_statements"] = len(statements)
                        err_res["successful_statements_count"] = idx
                        err_res["executed_statements"] = executed_statements
                        err_res["failed_statement"] = stmt
                        return err_res

                if effective_dry_run:
                    conn.rollback()
                    batch_protection = (
                        "accepted_no_undo"
                        if (batch_mutations_without_undo and effective_accept_no_undo)
                        else "not_applicable"
                    )
                    audit_problem = _record_noncommitting_audit(
                        info["name"],
                        f"BATCH: {len(statements)} statements",
                        total_rows_affected,
                        "BATCH SUCCESS (ROLLED BACK)",
                        undo_protection=batch_protection,
                    )
                    batch_dry_run_res: Dict[str, Any] = {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "BATCH SUCCESS (ROLLED BACK)",
                        "total_statements": len(statements),
                        "total_rows_affected": total_rows_affected,
                        "executed_statements": executed_statements,
                    }
                    if batch_mutations_without_undo:
                        batch_dry_run_res["undoSupported"] = False
                        batch_dry_run_res["undoNotice"] = (
                            "Multi-statement batches do not capture per-statement before-images and cannot be "
                            "reversed through undo_query."
                        )
                    if audit_problem:
                        batch_dry_run_res.update(audit_problem)
                    return batch_dry_run_res
                else:
                    try:
                        audit_result = _commit_with_required_audit(
                            connection=info["name"],
                            sql=f"BATCH: {len(statements)} statements",
                            rows_affected=total_rows_affected,
                            status="BATCH SUCCESS",
                            before_image=None,
                            accept_no_undo=effective_accept_no_undo,
                            engine="postgres",
                            commit=conn.commit,
                            rollback=conn.rollback,
                        )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    batch_res: Dict[str, Any] = {
                        "connection": info["name"],
                        "dryRun": False,
                        "status": "BATCH SUCCESS",
                        "total_statements": len(statements),
                        "total_rows_affected": total_rows_affected,
                        "executed_statements": executed_statements,
                    }
                    if eff_lock_ms is not None and eff_lock_ms > 0:
                        batch_res["lockTimeoutMs"] = eff_lock_ms
                    if eff_stmt_ms is not None and eff_stmt_ms > 0:
                        batch_res["statementTimeoutMs"] = eff_stmt_ms
                    if destructive_hits:
                        batch_res["undoSupported"] = False
                        batch_res["undoNotice"] = (
                            "Before-image snapshot is not captured for DDL or TRUNCATE statements. "
                            "This operation is not recoverable through undo_query; recovery requires a suitable "
                            "backup or other recovery mechanism."
                        )
                    elif batch_mutations_without_undo:
                        batch_res["undoSupported"] = False
                        batch_res["undoNotice"] = (
                            "Multi-statement batches do not capture per-statement before-images and cannot be "
                            "reversed through undo_query."
                        )
                    return _apply_durable_audit(batch_res, audit_result)
        finally:
            conn.close()
    else:
        try:
            conn = _get_mysql_client(info)
        except Exception as e:
            return _format_db_error(e, "mysql", sql)

        executed_statements = []
        total_rows_affected = 0
        prev_batch_lock_wait: Optional[int] = None
        applied_batch_lock_sec: Optional[int] = None
        batch_lock_wait_modified = False
        try:
            with conn.cursor() as cur:
                if eff_lock_ms is not None and eff_lock_ms > 0:
                    applied_batch_lock_sec = max(1, (eff_lock_ms + 999) // 1000)
                    try:
                        cur.execute("SELECT @@SESSION.lock_wait_timeout AS val;")
                        row_lw = cur.fetchone()
                        if isinstance(row_lw, dict):
                            prev_batch_lock_wait = int(row_lw["val"])
                        elif row_lw is not None:  # type: ignore[redundant-condition]
                            prev_batch_lock_wait = int(row_lw[0])
                    except Exception:
                        prev_batch_lock_wait = None
                    cur.execute(f"SET SESSION lock_wait_timeout = {applied_batch_lock_sec};")
                    batch_lock_wait_modified = True
                cur.execute("START TRANSACTION;")
                mysql_batch_implicit = bool(destructive_hits) or any(
                    _is_mysql_implicit_commit_statement(s) for s in statements
                )
                mysql_batch_audit_id: Optional[str] = None
                mysql_batch_protection = "accepted_no_undo" if effective_accept_no_undo else "not_applicable"
                if mysql_batch_implicit and not effective_dry_run:
                    try:
                        mysql_batch_audit_id, mysql_batch_protection = _persist_pending_mutation_audit(
                            connection=info["name"],
                            sql=f"BATCH: {len(statements)} statements",
                            rows_affected=-1,
                            status="PENDING",
                            before_image=None,
                            accept_no_undo=effective_accept_no_undo,
                            engine="mysql",
                        )
                    except AuditPersistenceError as audit_exc:
                        try:
                            cur.execute("ROLLBACK;")
                        except Exception:
                            pass
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                implicit_commit_seen = False
                for idx, stmt in enumerate(statements):
                    stmt_can_implicit_commit = _is_mysql_implicit_commit_statement(stmt)
                    try:
                        cur.execute(stmt)
                        if stmt_can_implicit_commit:
                            implicit_commit_seen = True
                        rc = cur.rowcount if cur.rowcount != -1 else 0
                        matched_rc, changed_rc = _extract_mysql_matched_changed_rows(cur, conn)
                        total_rows_affected += rc
                        stmt_record = {
                            "statement_index": idx + 1,
                            "snippet": stmt[:80] + ("..." if len(stmt) > 80 else ""),
                            "status": "OK",
                            "rows_affected": rc,
                        }
                        if matched_rc is not None:
                            stmt_record["matched_rows"] = matched_rc
                        if changed_rc is not None:
                            stmt_record["changed_rows"] = changed_rc
                        executed_statements.append(stmt_record)
                    except Exception as stmt_err:
                        partial_commit_possible = implicit_commit_seen or (stmt_can_implicit_commit and idx > 0)
                        try:
                            cur.execute("ROLLBACK;")
                        except Exception:
                            pass
                        err_res = _format_db_error(stmt_err, "mysql", stmt, statement_idx=idx + 1)
                        err_res["batch_execution_failed"] = True
                        err_res["total_statements"] = len(statements)
                        err_res["successful_statements_count"] = idx
                        err_res["executed_statements"] = executed_statements
                        err_res["failed_statement"] = stmt
                        if partial_commit_possible:
                            if mysql_batch_audit_id:
                                try:
                                    _mark_audit_partial(
                                        mysql_batch_audit_id,
                                        info["name"],
                                        f"BATCH: {len(statements)} statements",
                                        "BATCH PARTIAL (IMPLICIT COMMIT)",
                                        mysql_batch_protection,
                                    )
                                except AuditPersistenceError:
                                    pass
                            err_res["partialCommitPossible"] = True
                            err_res["committed"] = None
                            err_res["undoSupported"] = False
                            err_res["auditId"] = mysql_batch_audit_id
                            err_res["auditPhase"] = "partial"
                            err_res["mutationOutcome"] = "partial_commit_possible"
                            err_res["auditComplete"] = False
                            err_res["auditDurable"] = bool(mysql_batch_audit_id)
                            err_res["rollbackWarning"] = (
                                "Earlier statements in this MySQL batch may have implicitly committed and "
                                "cannot be rolled back. Reconcile the database state before retrying."
                            )
                        else:
                            if mysql_batch_audit_id:
                                try:
                                    _mark_audit_failed(
                                        mysql_batch_audit_id,
                                        info["name"],
                                        f"BATCH: {len(statements)} statements",
                                        "BATCH FAILED",
                                        mysql_batch_protection,
                                    )
                                except AuditPersistenceError:
                                    pass
                        return err_res

                if effective_dry_run:
                    cur.execute("ROLLBACK;")
                    batch_protection = (
                        "accepted_no_undo"
                        if (batch_mutations_without_undo and effective_accept_no_undo)
                        else "not_applicable"
                    )
                    audit_problem = _record_noncommitting_audit(
                        info["name"],
                        f"BATCH: {len(statements)} statements",
                        total_rows_affected,
                        "BATCH SUCCESS (ROLLED BACK)",
                        undo_protection=batch_protection,
                    )
                    batch_mysql_dry_run_res: Dict[str, Any] = {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "BATCH SUCCESS (ROLLED BACK)",
                        "total_statements": len(statements),
                        "total_rows_affected": total_rows_affected,
                        "executed_statements": executed_statements,
                    }
                    if batch_mutations_without_undo:
                        batch_mysql_dry_run_res["undoSupported"] = False
                        batch_mysql_dry_run_res["undoNotice"] = (
                            "Multi-statement batches do not capture per-statement before-images and cannot be "
                            "reversed through undo_query."
                        )
                    if audit_problem:
                        batch_mysql_dry_run_res.update(audit_problem)
                    return batch_mysql_dry_run_res
                else:
                    try:
                        if mysql_batch_implicit:
                            eff_batch_audit_id = mysql_batch_audit_id or _new_audit_id()
                            try:
                                cur.execute("COMMIT;")
                            except Exception as commit_exc:
                                try:
                                    cur.execute("ROLLBACK;")
                                except Exception:
                                    pass
                                try:
                                    _mark_audit_unknown(
                                        eff_batch_audit_id,
                                        info["name"],
                                        f"BATCH: {len(statements)} statements",
                                        "COMMIT OUTCOME UNKNOWN",
                                        mysql_batch_protection,
                                        outcome="commit_outcome_unknown",
                                    )
                                except AuditPersistenceError:
                                    pass
                                return _commit_outcome_unknown_response(
                                    CommitOutcomeUnknownError(
                                        str(commit_exc),
                                        audit_id=eff_batch_audit_id,
                                        protection=mysql_batch_protection,
                                        original_error=commit_exc,
                                    ),
                                    info["name"],
                                )
                            audit_result = _finish_mutation_audit(
                                audit_id=eff_batch_audit_id,
                                connection=info["name"],
                                sql=f"BATCH: {len(statements)} statements",
                                rows_affected=total_rows_affected,
                                status="BATCH SUCCESS",
                                protection=mysql_batch_protection,
                                before_image=None,
                            )
                        else:
                            audit_result = _commit_with_required_audit(
                                connection=info["name"],
                                sql=f"BATCH: {len(statements)} statements",
                                rows_affected=total_rows_affected,
                                status="BATCH SUCCESS",
                                before_image=None,
                                accept_no_undo=effective_accept_no_undo,
                                engine="mysql",
                                commit=lambda: cur.execute("COMMIT;"),
                                rollback=lambda: cur.execute("ROLLBACK;"),
                            )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    batch_mysql_res: Dict[str, Any] = {
                        "connection": info["name"],
                        "dryRun": False,
                        "status": "BATCH SUCCESS",
                        "total_statements": len(statements),
                        "total_rows_affected": total_rows_affected,
                        "executed_statements": executed_statements,
                    }
                    if applied_batch_lock_sec is not None:
                        batch_mysql_res["lockTimeoutSeconds"] = applied_batch_lock_sec
                        batch_mysql_res["lockTimeoutNote"] = (
                            "MySQL lock_wait_timeout applies per metadata lock attempt; "
                            "statement_timeout is not supported for MySQL DDL."
                        )
                    if destructive_hits:
                        batch_mysql_res["undoSupported"] = False
                        batch_mysql_res["undoNotice"] = (
                            "Before-image snapshot is not captured for DDL or TRUNCATE statements. "
                            "This operation is not recoverable through undo_query; recovery requires a suitable "
                            "backup or other recovery mechanism."
                        )
                    elif batch_mutations_without_undo:
                        batch_mysql_res["undoSupported"] = False
                        batch_mysql_res["undoNotice"] = (
                            "Multi-statement batches do not capture per-statement before-images and cannot be "
                            "reversed through undo_query."
                        )
                    return _apply_durable_audit(batch_mysql_res, audit_result)
        finally:
            if batch_lock_wait_modified:
                if prev_batch_lock_wait is None:
                    _mark_conn_non_reusable(conn)
                else:
                    try:
                        with conn.cursor() as cur_restore:
                            cur_restore.execute(f"SET SESSION lock_wait_timeout = {prev_batch_lock_wait};")
                    except Exception:
                        _mark_conn_non_reusable(conn)
            conn.close()


_MAX_SQL_FILE_BYTES = 10 * 1024 * 1024  # 10 MB safety cap for in-memory SQL script execution


@mcp.tool()
def execute_sql_file(
    file_path: str,
    dry_run: bool = False,
    dryRun: Optional[bool] = None,
    confirm: bool = False,
    allow_unfiltered: bool = False,
    allowUnfiltered: Optional[bool] = None,
    allow_destructive_ddl: bool = False,
    allowDestructiveDdl: Optional[bool] = None,
    lock_timeout_ms: Optional[int] = None,
    lockTimeoutMs: Optional[int] = None,
    statement_timeout_ms: Optional[int] = None,
    statementTimeoutMs: Optional[int] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
    encoding: str = "utf-8",
) -> Dict[str, Any]:
    """
    Execute a .sql migration or script file directly from disk without loading its SQL into LLM context.
    Reads the file in Python with a bounded 10 MB read and delegates to execute_query's transactional
    multi-statement batch engine, inheriting all safety guardrails (read_only, prod confirm=True,
    dry_run, destructive DDL checks, lock/statement timeouts, and audit logging).

    Security Note: Reads any .sql file accessible to the MWS process; intended for local/authorized
    coding-agent workflows where filesystem access is scoped to the host user.

    Args:
        file_path: Path to the .sql file to execute (must have a .sql extension, max 10 MB).
        dry_run: If True, simulates DML in a rolled-back transaction or validates DDL without executing (default False).
        dryRun: CamelCase alias for dry_run.
        confirm: Must be True to execute live non-dry-run writes on 'prod' environment connections.
        allow_unfiltered: Set to True to intentionally permit table-wide UPDATE/DELETE without WHERE or TRUNCATE.
        allowUnfiltered: CamelCase alias for allow_unfiltered.
        allow_destructive_ddl: Set to True to intentionally permit destructive DDL (DROP, TRUNCATE, DO/dynamic SQL).
        allowDestructiveDdl: CamelCase alias for allow_destructive_ddl.
        lock_timeout_ms: Lock acquisition timeout in milliseconds for DDL.
        lockTimeoutMs: CamelCase alias for lock_timeout_ms.
        statement_timeout_ms: Statement execution timeout in milliseconds (PostgreSQL only).
        statementTimeoutMs: CamelCase alias for statement_timeout_ms.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Alias for connection.
        encoding: File text encoding (default 'utf-8').
    """
    raw_path = (file_path or "").strip()
    if not raw_path:
        return {"error": True, "isError": True, "message": "file_path must be a non-empty path to a .sql file."}

    target = Path(raw_path).expanduser()
    if target.suffix.lower() != ".sql":
        return {
            "error": True,
            "isError": True,
            "message": f"Invalid file extension '{target.suffix or '(none)'}': execute_sql_file only accepts .sql files.",
        }
    if not target.exists():
        return {"error": True, "isError": True, "message": f"SQL file not found: {target}"}
    if not target.is_file():
        return {"error": True, "isError": True, "message": f"Path is not a file: {target}"}

    # Single bounded binary read (limit + 1 byte) avoids stat-then-read TOCTOU races
    try:
        with target.open("rb") as f:
            raw_bytes = f.read(_MAX_SQL_FILE_BYTES + 1)
    except Exception as e:
        return {"error": True, "isError": True, "message": f"Failed to read SQL file '{target}': {e}"}

    if len(raw_bytes) > _MAX_SQL_FILE_BYTES:
        return {
            "error": True,
            "isError": True,
            "message": (
                f"SQL file '{target.name}' exceeds the {_MAX_SQL_FILE_BYTES} byte (10 MB) "
                "limit for execute_sql_file. Use restore_database for large database dumps."
            ),
        }

    try:
        sql_text = raw_bytes.decode(encoding)
    except Exception as e:
        return {"error": True, "isError": True, "message": f"Failed to decode SQL file '{target}' as {encoding}: {e}"}

    if not sql_text.strip():
        return {"error": True, "isError": True, "message": f"SQL file is empty: {target}"}

    # Capture file metadata before executing so post-commit file removal cannot fail the response
    resolved_path = str(target.resolve())
    file_bytes = len(raw_bytes)

    res = execute_query(
        sql=sql_text,
        dry_run=dry_run,
        dryRun=dryRun,
        confirm=confirm,
        allow_unfiltered=allow_unfiltered,
        allowUnfiltered=allowUnfiltered,
        allow_destructive_ddl=allow_destructive_ddl,
        allowDestructiveDdl=allowDestructiveDdl,
        lock_timeout_ms=lock_timeout_ms,
        lockTimeoutMs=lockTimeoutMs,
        statement_timeout_ms=statement_timeout_ms,
        statementTimeoutMs=statementTimeoutMs,
        connection=connection,
        server=server,
    )
    if isinstance(res, dict):
        if res.get("error") is True and not res.get("isError"):
            res["isError"] = True
        res["file_path"] = resolved_path
        res["file_bytes"] = file_bytes
    return res


def _finalize_undo_commit_response(undo_res: Dict[str, Any], audit_result: Dict[str, Any]) -> Dict[str, Any]:
    """Attach durable-audit status to an undo response without overwriting the undone target auditId."""
    undo_res["undoAuditId"] = audit_result.get("auditId")
    undo_res["auditPhase"] = audit_result.get("auditPhase")
    undo_res["auditComplete"] = audit_result.get("auditComplete")
    undo_res["auditDurable"] = audit_result.get("auditDurable")
    undo_res["committed"] = audit_result.get("committed", True)
    if not audit_result.get("auditComplete"):
        undo_res["error"] = True
        undo_res["isError"] = True
        undo_res["success"] = False
        undo_res["undoSupported"] = False
        undo_res["auditPhase"] = "pending"
        undo_res["auditError"] = audit_result.get("auditError")
        undo_res["message"] = audit_result.get("message")
    return undo_res


def _execute_undo_delete(
    info: Dict[str, Any],
    record: Dict[str, Any],
    table: str,
    rows: List[Dict[str, Any]],
    cascaded: Dict[str, Any],
    dry_run: bool = False,
) -> Dict[str, Any]:
    engine = info["engine"]
    audit_id = record.get("audit_id", "unknown")
    before_image = record.get("before_image", {})
    if engine == "postgres":
        conn = _get_pg_client(info)
        try:
            restored_main_count = 0
            restored_child_counts: Dict[str, int] = {}
            before_image = record.get("before_image", {})
            with conn.cursor() as cur:
                for r in rows:
                    cols = list(r.keys())
                    vals = _snapshot_bind_values(r, before_image.get("column_types"), engine)
                    col_names = ", ".join(f'"{c}"' for c in cols)
                    placeholders = ", ".join(["%s"] * len(cols))
                    insert_sql = f'INSERT INTO {table} ({col_names}) VALUES ({placeholders}) ON CONFLICT DO NOTHING;'
                    cur.execute(insert_sql, tuple(vals))
                    restored_main_count += 1

                for child_tbl, child_data in cascaded.items():
                    c_rows = child_data.get("rows", [])
                    c_count = 0
                    for cr in c_rows:
                        cols = list(cr.keys())
                        vals = _snapshot_bind_values(cr, child_data.get("column_types"), engine)
                        col_names = ", ".join(f'"{c}"' for c in cols)
                        placeholders = ", ".join(["%s"] * len(cols))
                        insert_sql = f'INSERT INTO {child_tbl} ({col_names}) VALUES ({placeholders}) ON CONFLICT DO NOTHING;'
                        cur.execute(insert_sql, tuple(vals))
                        c_count += 1
                    restored_child_counts[child_tbl] = c_count

                if dry_run:
                    conn.rollback()
                    return {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "UNDO SIMULATED (ROLLED BACK)",
                        "auditId": audit_id,
                        "table": table,
                        "operation": "DELETE",
                        "mainRowsRestored": restored_main_count,
                        "cascadedRowsRestored": restored_child_counts,
                        "sampleRestoredRows": rows[:5],
                    }
                else:
                    try:
                        audit_result = _commit_with_required_audit(
                            connection=info["name"],
                            sql=f"UNDO DELETE (audit: {audit_id}) on {table}",
                            rows_affected=restored_main_count,
                            status="UNDO SUCCESS",
                            before_image=None,
                            accept_no_undo=False,
                            engine="postgres",
                            commit=conn.commit,
                            rollback=conn.rollback,
                        )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    return _finalize_undo_commit_response(
                        {
                            "connection": info["name"],
                            "success": True,
                            "status": "UNDO SUCCESS",
                            "auditId": audit_id,
                            "table": table,
                            "operation": "DELETE",
                            "mainRowsRestored": restored_main_count,
                            "cascadedRowsRestored": restored_child_counts,
                        },
                        audit_result,
                    )
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            return _format_db_error(e, "postgres")
        finally:
            conn.close()
    else:
        conn = _get_mysql_client(info)
        try:
            restored_main_count = 0
            before_image = record.get("before_image", {})
            with conn.cursor() as cur:
                cur.execute("START TRANSACTION;")
                for r in rows:
                    cols = list(r.keys())
                    vals = _snapshot_bind_values(r, before_image.get("column_types"), engine)
                    col_names = ", ".join(_quote_mysql_ident(c) for c in cols)
                    placeholders = ", ".join(["%s"] * len(cols))
                    insert_sql = f"INSERT IGNORE INTO {_quote_mysql_table(table)} ({col_names}) VALUES ({placeholders});"
                    cur.execute(insert_sql, tuple(vals))
                    restored_main_count += 1

                if dry_run:
                    cur.execute("ROLLBACK;")
                    return {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "UNDO SIMULATED (ROLLED BACK)",
                        "auditId": audit_id,
                        "table": table,
                        "operation": "DELETE",
                        "mainRowsRestored": restored_main_count,
                        "sampleRestoredRows": rows[:5],
                    }
                else:
                    try:
                        audit_result = _commit_with_required_audit(
                            connection=info["name"],
                            sql=f"UNDO DELETE (audit: {audit_id}) on {table}",
                            rows_affected=restored_main_count,
                            status="UNDO SUCCESS",
                            before_image=None,
                            accept_no_undo=False,
                            engine="mysql",
                            commit=lambda: cur.execute("COMMIT;"),
                            rollback=lambda: cur.execute("ROLLBACK;"),
                        )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    return _finalize_undo_commit_response(
                        {
                            "connection": info["name"],
                            "success": True,
                            "status": "UNDO SUCCESS",
                            "auditId": audit_id,
                            "table": table,
                            "operation": "DELETE",
                            "mainRowsRestored": restored_main_count,
                        },
                        audit_result,
                    )
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            return _format_db_error(e, "mysql")
        finally:
            conn.close()


def _execute_undo_update(
    info: Dict[str, Any],
    record: Dict[str, Any],
    table: str,
    rows: List[Dict[str, Any]],
    dry_run: bool = False,
) -> Dict[str, Any]:
    engine = info["engine"]
    audit_id = record.get("audit_id", "unknown")
    before_image = record.get("before_image", {})
    if engine == "postgres":
        conn = _get_pg_client(info)
        try:
            with conn.cursor() as cur:
                clean_tbl = table.split(".")[-1].strip('"')
                cur.execute(
                    """
                    SELECT kcu.column_name
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu
                      ON tc.constraint_name = kcu.constraint_name
                     AND tc.table_schema = kcu.table_schema
                    WHERE tc.constraint_type = 'PRIMARY KEY'
                      AND tc.table_name = %s;
                    """,
                    (clean_tbl,),
                )
                pk_rows = cur.fetchall()
                pk_cols = [r["column_name"] if isinstance(r, dict) else r[0] for r in pk_rows]
                if not pk_cols and rows and "id" in rows[0]:
                    pk_cols = ["id"]

                restored_count = 0
                for r in rows:
                    bind_values = dict(
                        zip(r.keys(), _snapshot_bind_values(r, before_image.get("column_types"), engine))
                    )
                    if pk_cols and all(pk in r for pk in pk_cols):
                        set_cols = [c for c in r.keys() if c not in pk_cols]
                        set_clause = ", ".join(f'"{c}" = %s' for c in set_cols)
                        where_clause = " AND ".join(f'"{c}" = %s' for c in pk_cols)
                        vals = [bind_values[c] for c in set_cols] + [bind_values[c] for c in pk_cols]
                        cur.execute(f'UPDATE {table} SET {set_clause} WHERE {where_clause};', tuple(vals))
                        restored_count += 1
                    else:
                        all_cols = list(r.keys())
                        set_clause = ", ".join(f'"{c}" = %s' for c in all_cols)
                        where_clause = " AND ".join(f'("{c}" = %s OR ("{c}" IS NULL AND %s IS NULL))' for c in all_cols)
                        where_vals = []
                        for c in all_cols:
                            where_vals.extend([bind_values[c], bind_values[c]])
                        cur.execute(
                            f'UPDATE {table} SET {set_clause} WHERE {where_clause};',
                            tuple([bind_values[c] for c in all_cols] + where_vals),
                        )
                        restored_count += 1

                if dry_run:
                    conn.rollback()
                    return {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "UNDO SIMULATED (ROLLED BACK)",
                        "auditId": audit_id,
                        "table": table,
                        "operation": "UPDATE",
                        "rowsRestored": restored_count,
                        "sampleRestoredRows": rows[:5],
                    }
                else:
                    try:
                        audit_result = _commit_with_required_audit(
                            connection=info["name"],
                            sql=f"UNDO UPDATE (audit: {audit_id}) on {table}",
                            rows_affected=restored_count,
                            status="UNDO SUCCESS",
                            before_image=None,
                            accept_no_undo=False,
                            engine="postgres",
                            commit=conn.commit,
                            rollback=conn.rollback,
                        )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    return _finalize_undo_commit_response(
                        {
                            "connection": info["name"],
                            "success": True,
                            "status": "UNDO SUCCESS",
                            "auditId": audit_id,
                            "table": table,
                            "operation": "UPDATE",
                            "rowsRestored": restored_count,
                        },
                        audit_result,
                    )
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            return _format_db_error(e, "postgres")
        finally:
            conn.close()
    else:
        conn = _get_mysql_client(info)
        try:
            with conn.cursor() as cur:
                cur.execute("START TRANSACTION;")
                quoted_table = _quote_mysql_table(table)
                cur.execute(f"SHOW KEYS FROM {quoted_table} WHERE Key_name = 'PRIMARY';")
                pk_rows = cur.fetchall()
                pk_cols = [r["Column_name"] if isinstance(r, dict) else r[4] for r in pk_rows]
                if not pk_cols and rows and "id" in rows[0]:
                    pk_cols = ["id"]

                restored_count = 0
                for r in rows:
                    bind_values = dict(
                        zip(r.keys(), _snapshot_bind_values(r, before_image.get("column_types"), engine))
                    )
                    if pk_cols and all(pk in r for pk in pk_cols):
                        set_cols = [c for c in r.keys() if c not in pk_cols]
                        set_clause = ", ".join(f"{_quote_mysql_ident(c)} = %s" for c in set_cols)
                        where_clause = " AND ".join(f"{_quote_mysql_ident(str(c))} = %s" for c in pk_cols)
                        vals = [bind_values[c] for c in set_cols] + [bind_values[c] for c in pk_cols]
                        cur.execute(f"UPDATE {quoted_table} SET {set_clause} WHERE {where_clause};", tuple(vals))
                        restored_count += 1

                if dry_run:
                    cur.execute("ROLLBACK;")
                    return {
                        "connection": info["name"],
                        "dryRun": True,
                        "status": "UNDO SIMULATED (ROLLED BACK)",
                        "auditId": audit_id,
                        "table": table,
                        "operation": "UPDATE",
                        "rowsRestored": restored_count,
                    }
                else:
                    try:
                        audit_result = _commit_with_required_audit(
                            connection=info["name"],
                            sql=f"UNDO UPDATE (audit: {audit_id}) on {table}",
                            rows_affected=restored_count,
                            status="UNDO SUCCESS",
                            before_image=None,
                            accept_no_undo=False,
                            engine="mysql",
                            commit=lambda: cur.execute("COMMIT;"),
                            rollback=lambda: cur.execute("ROLLBACK;"),
                        )
                    except AuditPersistenceError as audit_exc:
                        return _audit_persistence_failure_response(audit_exc, info["name"])
                    except CommitOutcomeUnknownError as unknown_exc:
                        return _commit_outcome_unknown_response(unknown_exc, info["name"])
                    return _finalize_undo_commit_response(
                        {
                            "connection": info["name"],
                            "success": True,
                            "status": "UNDO SUCCESS",
                            "auditId": audit_id,
                            "table": table,
                            "operation": "UPDATE",
                            "rowsRestored": restored_count,
                        },
                        audit_result,
                    )
        except Exception as e:
            try:
                conn.rollback()
            except Exception:
                pass
            return _format_db_error(e, "mysql")
        finally:
            conn.close()


@mcp.tool()
def undo_query(
    audit_id: Optional[str] = None,
    auditId: Optional[str] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
    dry_run: bool = False,
    dryRun: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Safely undo the previous mutating SQL statement (UPDATE or DELETE) using captured before-image snapshots.
    Re-inserts deleted records (including cascading child records in topological FK order) or restores pre-update values.

    Args:
        audit_id: Optional specific audit ID (e.g. 'aud_20261103_093120_1a2b'). If omitted, finds the latest undoable write for the connection.
        auditId: CamelCase alias for audit_id.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server alias.
        dry_run: If True, simulates and previews the restoration without committing (default False).
        dryRun: CamelCase alias for dry_run.
    """
    eff_audit_id = audit_id or auditId
    effective_dry_run = dry_run or (dryRun is True)
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    conn_name = info.get("name", "unknown")
    conn_mode = info.get("mode", "read_write")
    if conn_mode == "read_only":
        return {
            "error": True,
            "message": f"Connection '{conn_name}' is read-only (mode='read_only'). Cannot perform undo on read-only connection.",
        }

    audit_file = _audit_file_path()
    if not audit_file.exists():
        return {"error": True, "message": f"No statement audit history found at {audit_file}."}

    matched_record = None
    try:
        with open(audit_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        parsed_records: List[Dict[str, Any]] = []
        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
            except Exception:
                continue
            if isinstance(rec, dict):
                parsed_records.append(rec)

        effective_records = _fold_audit_records(parsed_records)
        for rec in reversed(effective_records):
            if eff_audit_id:
                if rec.get("audit_id") == eff_audit_id:
                    matched_record = rec
                    break
            else:
                if (
                    rec.get("connection") == conn_name
                    and _audit_record_undo_block(rec) is None
                    and not rec.get("dry_run")
                    and isinstance(rec.get("before_image"), dict)
                    and rec["before_image"].get("undo_supported", True) is not False
                    and rec["before_image"].get("snapshot_encoding") == _SNAPSHOT_ENCODING
                    and rec.get("status") in ("SUCCESS", "OK")
                    and not rec.get("undone")
                ):
                    matched_record = rec
                    break
    except Exception as e:
        return {"error": True, "message": f"Failed to read audit log: {e}"}

    if not matched_record:
        if eff_audit_id:
            return {"error": True, "message": f"No audit record found with audit_id='{eff_audit_id}'."}
        return {
            "error": True,
            "message": f"No undoable mutation record with before-image snapshot found for connection '{conn_name}'.",
        }

    block_reason = _audit_record_undo_block(matched_record)
    if block_reason:
        return {
            "error": True,
            "undoSupported": False,
            "auditId": matched_record.get("audit_id"),
            "auditPhase": matched_record.get("audit_phase"),
            "message": block_reason,
        }

    raw_before_image = matched_record.get("before_image")
    if not isinstance(raw_before_image, dict):
        return {
            "error": True,
            "undoSupported": False,
            "message": f"Audit record '{matched_record.get('audit_id')}' has no valid before-image object.",
        }
    try:
        before_image = _decode_before_image(raw_before_image)
    except (TypeError, ValueError, decimal.InvalidOperation) as decode_error:
        return {
            "error": True,
            "undoSupported": False,
            "message": f"Audit record '{matched_record.get('audit_id')}' has an invalid before-image encoding: {decode_error}",
        }
    if not before_image:
        return {
            "error": True,
            "message": f"Audit record '{matched_record.get('audit_id')}' does not have a before-image snapshot to restore.",
        }
    matched_record["before_image"] = before_image
    if before_image.get("undo_supported", True) is False:
        reason = (
            before_image.get("capture_error")
            or before_image.get("cascade_capture_error")
            or "The recorded before-image is incomplete or unavailable."
        )
        return {
            "error": True,
            "undoSupported": False,
            "message": f"Audit record '{matched_record.get('audit_id')}' cannot be undone: {reason}",
        }
    if before_image.get("snapshot_encoding") != _SNAPSHOT_ENCODING:
        return {
            "error": True,
            "undoSupported": False,
            "message": (
                f"Audit record '{matched_record.get('audit_id')}' predates lossless snapshot encoding; "
                "its values cannot be guaranteed to match the original database values."
            ),
        }

    op = before_image.get("operation")
    table = before_image.get("table")
    if not isinstance(table, str) or not table:
        return {"error": True, "message": "Audit record is missing a valid target table name."}
    rows = before_image.get("rows", [])
    cascaded = before_image.get("cascaded_children", {})

    if not rows and not cascaded:
        return {
            "success": True,
            "message": f"Audit record '{matched_record.get('audit_id')}' affected 0 rows; nothing to restore.",
            "audit_id": matched_record.get("audit_id"),
        }

    if op == "DELETE":
        return _execute_undo_delete(info, matched_record, table, rows, cascaded, dry_run=effective_dry_run)
    elif op == "UPDATE":
        return _execute_undo_update(info, matched_record, table, rows, dry_run=effective_dry_run)
    else:
        return {
            "error": True,
            "message": f"Operation '{op}' cannot be automatically undone. Supported operations: DELETE, UPDATE.",
        }


@mcp.tool()
def get_audit_log(
    limit: int = 20,
    connection: Optional[str] = None,
    server: Optional[str] = None,
    include_snapshots: bool = False,
    includeSnapshots: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Retrieve recent database statement execution history and audit records.
    Displays executed statements, timestamps, status, rows affected, and available audit_ids for undo.

    Args:
        limit: Maximum number of audit records to return (default 20).
        connection: Optional filter by connection alias.
        server: Optional alias for connection.
        include_snapshots: If True, includes full before-image row data in records (default False).
        includeSnapshots: CamelCase alias for include_snapshots.
    """
    eff_include = include_snapshots or (includeSnapshots is True)
    audit_file = _audit_file_path()
    if not audit_file.exists():
        return {"audit_records": [], "count": 0, "file": str(audit_file)}

    target_conn = _resolve_conn(connection, server) if (connection or server) else None
    records = []
    try:
        with open(audit_file, "r", encoding="utf-8") as f:
            lines = f.readlines()
        parsed_records: List[Dict[str, Any]] = []
        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue
            try:
                rec = json.loads(line_str)
            except Exception:
                continue
            if isinstance(rec, dict):
                parsed_records.append(rec)

        for rec in reversed(_fold_audit_records(parsed_records)):
            if target_conn and rec.get("connection", "").lower() != target_conn.lower():
                continue

            if eff_include and "before_image" in rec:
                try:
                    rec["before_image"] = _preview_before_image(
                        _decode_before_image(rec["before_image"])
                    )
                except Exception:
                    pass
            elif not eff_include and "before_image" in rec:
                bi = rec["before_image"]
                if isinstance(bi, dict):
                    rec["before_image_summary"] = {
                        "operation": bi.get("operation"),
                        "table": bi.get("table"),
                        "rows_count": len(bi.get("rows", [])),
                        "cascaded_tables": list(bi.get("cascaded_children", {}).keys()),
                    }
                del rec["before_image"]

            records.append(rec)
            if len(records) >= limit:
                break

        return {
            "audit_records": records,
            "count": len(records),
            "file": str(audit_file),
        }
    except Exception as e:
        return {"error": True, "message": f"Failed to read audit log: {e}"}


@mcp.tool()
def explain_query(
    sql: str, analyze: bool = True, connection: Optional[str] = None, server: Optional[str] = None
) -> Dict[str, Any]:
    """Run EXPLAIN on a SQL statement to inspect execution plan and costs."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown", sql)

    if info["engine"] == "postgres":
        try:
            conn = _get_pg_client(info)
        except Exception as e:
            return _format_db_error(e, "postgres", sql)

        try:
            with conn.cursor() as cur:
                exp = (
                    f"EXPLAIN (ANALYZE, BUFFERS, COSTS, VERBOSE, FORMAT JSON) {sql}"
                    if analyze
                    else f"EXPLAIN (COSTS, VERBOSE, FORMAT JSON) {sql}"
                )
                cur.execute(exp)
                res = _fetch_one(cur)
                return {"connection": info["name"], "plan": res[list(res.keys())[0]]}
        except Exception as e:
            return _format_db_error(e, "postgres", sql)
        finally:
            conn.close()
    else:
        try:
            conn = _get_mysql_client(info)
        except Exception as e:
            return _format_db_error(e, "mysql", sql)

        try:
            with conn.cursor() as cur:
                cur.execute(f"EXPLAIN FORMAT=JSON {sql}")
                res = _fetch_one(cur)
                return {"connection": info["name"], "plan": res}
        except Exception as e:
            return _format_db_error(e, "mysql", sql)
        finally:
            conn.close()


@mcp.tool()
def get_database_stats(connection: Optional[str] = None, server: Optional[str] = None) -> Dict[str, Any]:
    """Get database metrics: database size, active connections vs max_connections, cache hit ratio, schema sizes, and engine version."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    sql = """
                    SELECT
                        current_database() AS database_name,
                        pg_size_pretty(pg_database_size(current_database())) AS database_size,
                        (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS active_connections,
                        (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections,
                        (SELECT round(100.0 * sum(blks_hit) / nullif(sum(blks_hit + blks_read), 0), 2) FROM pg_stat_database WHERE datname = current_database()) AS cache_hit_ratio_percent,
                        (SELECT pg_is_in_recovery()) AS is_replica,
                        (SELECT stats_reset FROM pg_stat_database WHERE datname = current_database()) AS stats_reset,
                        version() AS postgres_version;
                    """
                    cur.execute(sql)
                    stats = _fetch_one(cur) or {}

                    # Fetch non-system schema sizes
                    cur.execute("""
                        SELECT nspname AS schema_name,
                               pg_size_pretty(sum(pg_total_relation_size(c.oid))) AS total_size
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid = c.relnamespace
                        WHERE nspname NOT IN ('pg_catalog', 'information_schema')
                          AND nspname NOT LIKE 'pg_temp%'
                        GROUP BY nspname
                        ORDER BY sum(pg_total_relation_size(c.oid)) DESC;
                    """)
                    schema_sizes = _fetch_all(cur)
                    stats["schema_sizes"] = schema_sizes

                    return {"connection": info["name"], "database": info["database"], "stats": stats}
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT ROUND(SUM(data_length + index_length) / 1024 / 1024, 2) AS db_size_mb FROM information_schema.tables WHERE table_schema = DATABASE();"
                    )
                    size_res = _fetch_one(cur) or {}
                    cur.execute("SELECT VERSION() as version;")
                    ver_res = _fetch_one(cur) or {}
                    cur.execute("SHOW STATUS LIKE 'Threads_connected';")
                    threads = _fetch_one(cur) or {}
                    cur.execute("SHOW VARIABLES LIKE 'max_connections';")
                    max_conn = _fetch_one(cur) or {}
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "stats": {
                            "database": info["database"],
                            "sizeMb": size_res.get("db_size_mb", 0),
                            "active_connections": threads.get("Value"),
                            "max_connections": max_conn.get("Value"),
                            "version": ver_res.get("version"),
                        },
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def add_connection(
    name: str,
    url: str,
    type: Optional[str] = None,
    setActive: Optional[bool] = None,
    set_active: Optional[bool] = None,
    test_connect: bool = True,
    mode: str = "read_write",
    env: str = "dev",
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Dynamically add a new PostgreSQL or MySQL connection at runtime.

    Args:
        name: Unique alias for this connection (e.g. 'prod_pg', 'local_dev').
        url: Database URL (postgresql://user:pass@host:5432/db).
        type: Optional engine override ('postgres' or 'mysql').
        setActive: Set as default active connection.
        test_connect: Verify connectivity upon registration.
        mode: Access mode: 'read_only' (blocks writes) or 'read_write' (default).
        env: Target environment: 'prod', 'staging', or 'dev' (default). 'prod' requires confirm=True on writes.
        description: Human-readable note or host mapping (e.g. 'Postgres on prod-primary').
    """
    info: Optional[Dict[str, Any]] = None
    global _ACTIVE_CONNECTION
    try:
        clean_mode = (mode or "read_write").strip().lower()
        if clean_mode not in ("read_only", "read_write"):
            return {"error": True, "message": f"Invalid mode '{mode}'. Must be 'read_only' or 'read_write'."}
        clean_env = (env or "dev").strip().lower()
        clean_desc = (description or "").strip()

        entry_data: Union[str, Dict[str, Any]]
        if clean_mode == "read_write" and clean_env == "dev" and not clean_desc:
            entry_data = url
        else:
            entry_data = {
                "url": url,
                "mode": clean_mode,
                "env": clean_env,
                "description": clean_desc,
            }

        info = _hydrate_conn_info(entry_data, name, url)
        if type:
            info["engine"] = type.lower()

        warning = None
        if test_connect:
            try:
                if info["engine"] == "postgres":
                    if psycopg2:
                        conn = psycopg2.connect(url, connect_timeout=2)
                        conn.close()
                else:
                    if pymysql:
                        conn = pymysql.connect(
                            host=info["host"],
                            port=info["port"],
                            user=info["user"],
                            password=info["password"],
                            database=info["database"],
                            connect_timeout=2,
                        )
                        conn.close()
            except Exception as e:
                warning = f"Could not connect immediately ({e}). Connection configuration was saved."

        _CONNECTION_REGISTRY[name] = info
        _RAW_CONFIG[name] = entry_data
        _save_connection(name, entry_data)
        is_active = True if (setActive is None and set_active is None) else bool(setActive if setActive is not None else set_active)
        if is_active:
            _ACTIVE_CONNECTION = name
            _save_active_connection(_ACTIVE_CONNECTION)

        res: Dict[str, Any] = {
            "success": True,
            "message": f"Connection '{name}' ({info['engine']}) registered successfully.",
            "mode": clean_mode,
            "env": clean_env,
            "description": clean_desc,
            "isActive": _ACTIVE_CONNECTION == name,
        }
        if warning:
            res["warning"] = warning
        return res
    except Exception as e:
        return _format_db_error(e)


@mcp.tool()
def edit_connection(
    name: str,
    new_url: Optional[str] = None,
    new_name: Optional[str] = None,
    type: Optional[str] = None,
    setActive: Optional[bool] = None,
    set_active: Optional[bool] = None,
    test_connect: bool = True,
    mode: Optional[str] = None,
    env: Optional[str] = None,
    description: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Dynamically update an existing database connection's URL, credentials, or alias name at runtime.
    Persists updates to ~/.mcp-win-stdio/db_connections.json.

    Args:
        name: Existing connection alias name to update (e.g. 'dev', 'staging').
        new_url: Optional new PostgreSQL or MySQL connection string (e.g. 'postgresql://user:pass@host:5432/db').
        new_name: Optional new alias name if renaming the connection.
        type: Optional engine type override ('postgres' or 'mysql').
        setActive: If True, sets this connection as the active sticky database default.
        test_connect: If True, verifies connection reachability (default True).
    """
    global _ACTIVE_CONNECTION
    norm_name = _normalize_connection_param(name)
    if not norm_name:
        return {"error": True, "message": "Please specify a connection name to edit."}

    matched_key = None
    for k in list(_RAW_CONFIG.keys()):
        if k.lower() == norm_name.lower():
            matched_key = k
            break

    if not matched_key:
        return {"error": True, "message": f"Connection '{name}' not found. Configured connections: {list(_RAW_CONFIG.keys())}"}

    current_val = _RAW_CONFIG[matched_key]
    current_url = current_val if isinstance(current_val, str) else current_val.get("url", "")
    target_url = new_url.strip() if new_url and new_url.strip() else current_url
    target_name = new_name.strip() if new_name and new_name.strip() else matched_key

    # Check for name collision if renaming
    if target_name.lower() != matched_key.lower():
        if any(k.lower() == target_name.lower() for k in _RAW_CONFIG if k.lower() != matched_key.lower()):
            return {"error": True, "message": f"Cannot rename to '{target_name}': a connection with that alias already exists."}

    # Validate target URL
    try:
        info = _parse_url(target_url)
        if type:
            info["engine"] = type.lower()
        info["name"] = target_name
        info["url"] = target_url

        warning = None
        if new_url and new_url.strip() and test_connect:
            try:
                if info["engine"] == "postgres":
                    if psycopg2:
                        conn = psycopg2.connect(target_url, connect_timeout=2)
                        conn.close()
                else:
                    if pymysql:
                        conn = pymysql.connect(
                            host=info["host"],
                            port=info["port"],
                            user=info["user"],
                            password=info["password"],
                            database=info["database"],
                            connect_timeout=2,
                        )
                        conn.close()
            except Exception as e:
                warning = f"Could not connect immediately ({e}). Connection configuration was saved."
    except Exception as e:
        return {
            "error": True,
            "message": f"Invalid database connection URL: {e}",
            "hint": "Check the connection URL format, e.g. postgresql://user:pass@host:5432/dbname",
        }

    # Remove old key from cache and config if renamed
    if target_name != matched_key:
        _RAW_CONFIG.pop(matched_key, None)
        _CONNECTION_REGISTRY.pop(matched_key, None)
        _DB_POOL.close_all()
        data = _load_db_config_data()
        if "connections" in data and isinstance(data["connections"], dict):
            data["connections"].pop(matched_key, None)
        _save_db_config_data(data)

    curr_mode = current_val.get("mode", "read_write") if isinstance(current_val, dict) else "read_write"
    curr_env = current_val.get("env", "dev") if isinstance(current_val, dict) else "dev"
    curr_desc = current_val.get("description", "") if isinstance(current_val, dict) else ""

    target_mode = mode.strip().lower() if mode else curr_mode
    target_env = env.strip().lower() if env else curr_env
    target_desc = description.strip() if description is not None else curr_desc

    entry_data: Union[str, Dict[str, Any]]
    if target_mode == "read_write" and target_env == "dev" and not target_desc:
        entry_data = target_url
    else:
        entry_data = {
            "url": target_url,
            "mode": target_mode,
            "env": target_env,
            "description": target_desc,
        }

    info["mode"] = target_mode
    info["env"] = target_env
    info["description"] = target_desc

    _RAW_CONFIG[target_name] = entry_data
    _CONNECTION_REGISTRY[target_name] = info
    _save_connection(target_name, entry_data)

    effective_set_active = setActive if setActive is not None else set_active
    if effective_set_active or (effective_set_active is None and _ACTIVE_CONNECTION == matched_key):
        _ACTIVE_CONNECTION = target_name
        _save_active_connection(target_name)

    res: Dict[str, Any] = {
        "success": True,
        "message": f"Connection '{target_name}' ({info['engine']}) updated successfully.",
        "name": target_name,
        "engine": info["engine"],
        "host": info["host"],
        "port": info["port"],
        "database": info["database"],
        "isActive": _ACTIVE_CONNECTION == target_name,
    }
    if warning:
        res["warning"] = warning
    return res


# ==========================================
# DBA & DATABASE MANAGEMENT TOOLS
# ==========================================


@mcp.tool()
def create_database(
    database: str,
    server: Optional[str] = None,
    connection: Optional[str] = None,
    encoding: Optional[str] = None,
    template: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a new database on the active (or specified) PostgreSQL or MySQL server instance."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            admin_conn = _get_pg_client(info, dbname="postgres")
            admin_conn.autocommit = True
            db_esc = database.replace('"', '""')
            try:
                with admin_conn.cursor() as cur:
                    sql = f'CREATE DATABASE "{db_esc}"'
                    if template:
                        tpl_esc = template.replace('"', '""')
                        sql += f' TEMPLATE "{tpl_esc}"'
                    if encoding:
                        sql += f" ENCODING '{encoding}'"
                    cur.execute(sql)
            finally:
                admin_conn.close()

            u = urlparse(info["url"])
            new_url = f"{u.scheme}://{u.netloc}/{database}"
            _RAW_CONFIG[database] = new_url
            return {
                "success": True,
                "message": f"Database '{database}' successfully created on PostgreSQL server ({info['host']}:{info['port']}).",
                "database": database,
                "engine": "postgres",
            }
        else:
            conn = _get_mysql_client(info)
            db_quoted = _quote_mysql_ident(database)
            try:
                with conn.cursor() as cur:
                    sql = f"CREATE DATABASE IF NOT EXISTS {db_quoted}"
                    if encoding:
                        enc_clean = encoding.strip()
                        if not _MYSQL_CHARSET_RE.match(enc_clean):
                            raise ValueError(
                                f"Invalid MySQL character set {encoding!r}: must match ^[A-Za-z0-9_]+$."
                            )
                        sql += f" CHARACTER SET {enc_clean}"
                    cur.execute(sql)
            finally:
                conn.close()

            u = urlparse(info["url"])
            new_url = f"{u.scheme}://{u.netloc}/{database}"
            _RAW_CONFIG[database] = new_url
            return {
                "success": True,
                "message": f"Database '{database}' successfully created on MySQL server ({info['host']}:{info['port']}).",
                "database": database,
                "engine": "mysql",
            }
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def drop_database(
    database: str,
    confirm_name: Optional[str] = None,
    confirmName: Optional[str] = None,
    confirm: Optional[str] = None,
    force: bool = False,
    server: Optional[str] = None,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    """Safely drop a database. Requires exact 'confirm_name' matching the database name. Supports 'force' to kill active connections."""
    info: Optional[Dict[str, Any]] = None
    global _ACTIVE_CONNECTION
    protected = {
        "postgres",
        "template0",
        "template1",
        "mysql",
        "information_schema",
        "performance_schema",
        "sys",
        "cloudsqladmin",
    }
    if database.lower() in protected:
        return {"error": True, "message": f"Forbidden: Cannot drop protected system database '{database}'."}

    effective_confirm = confirm_name or confirmName or confirm
    if effective_confirm != database:
        return {
            "error": True,
            "message": f"Safety Confirmation Failed: 'confirm_name' ({effective_confirm}) does not match 'database' ({database}). You must pass confirm_name='{database}' to explicitly confirm deletion.",
        }

    try:
        info = _get_connection(_resolve_conn(connection, server))
        if database in _CONNECTION_REGISTRY:
            del _CONNECTION_REGISTRY[database]
        _RAW_CONFIG.pop(database, None)
        _DB_POOL.evict_matching(f"/{database}")
        if _ACTIVE_CONNECTION == database:
            _ACTIVE_CONNECTION = next(iter(_RAW_CONFIG.keys()), None)
            if _ACTIVE_CONNECTION:
                _save_active_connection(_ACTIVE_CONNECTION)

        if info["engine"] == "postgres":
            admin_conn = _get_pg_client(info, dbname="postgres")
            admin_conn.autocommit = True
            db_esc = database.replace('"', '""')
            try:
                with admin_conn.cursor() as cur:
                    if force:
                        cur.execute(
                            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                            (database,),
                        )
                        cur.execute(f'DROP DATABASE IF EXISTS "{db_esc}" WITH (FORCE);')
                    else:
                        cur.execute(f'DROP DATABASE "{db_esc}";')
            finally:
                admin_conn.close()

            return {
                "success": True,
                "message": f"Database '{database}' successfully dropped on PostgreSQL server ({info['host']}:{info['port']}).",
                "activeConnectionNow": _ACTIVE_CONNECTION,
            }
        else:
            conn = _get_mysql_client(info)
            db_quoted = _quote_mysql_ident(database)
            try:
                with conn.cursor() as cur:
                    cur.execute(f"DROP DATABASE IF EXISTS {db_quoted};")
            finally:
                conn.close()

            return {
                "success": True,
                "message": f"Database '{database}' successfully dropped on MySQL server ({info['host']}:{info['port']}).",
                "activeConnectionNow": _ACTIVE_CONNECTION,
            }
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def clone_database(
    sourceDatabase: Optional[str] = None,
    targetDatabase: Optional[str] = None,
    source_database: Optional[str] = None,
    target_database: Optional[str] = None,
    source: Optional[str] = None,
    target: Optional[str] = None,
    server: Optional[str] = None,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    """Instantly clone an entire database (schema, tables, indexes, data). Uses native template cloning in PostgreSQL."""
    src = source_database or sourceDatabase or source
    tgt = target_database or targetDatabase or target
    if not src or not tgt:
        return {"error": True, "message": "Both source and target database names must be provided (e.g. source_database='src', target_database='tgt')."}
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            admin_conn = _get_pg_client(info, dbname="postgres")
            admin_conn.autocommit = True
            src_esc = src.replace('"', '""')
            tgt_esc = tgt.replace('"', '""')
            try:
                with admin_conn.cursor() as cur:
                    try:
                        cur.execute(f'ALTER DATABASE "{src_esc}" WITH ALLOW_CONNECTIONS = false;')
                    except Exception:
                        pass
                    cur.execute(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                        (src,),
                    )
                    cur.execute(f'CREATE DATABASE "{tgt_esc}" WITH TEMPLATE "{src_esc}";')
            finally:
                try:
                    with admin_conn.cursor() as cur:
                        cur.execute(f'ALTER DATABASE "{src_esc}" WITH ALLOW_CONNECTIONS = true;')
                except Exception:
                    pass
                admin_conn.close()

            u = urlparse(info["url"])
            new_url = f"{u.scheme}://{u.netloc}/{tgt}"
            _RAW_CONFIG[tgt] = new_url
            return {
                "success": True,
                "message": f"Database '{src}' cloned to '{tgt}' successfully via native template cloning.",
                "source": src,
                "target": tgt,
            }
        else:
            if not sourceDatabase or not targetDatabase:
                return {"error": True, "message": "sourceDatabase and targetDatabase are required."}
            conn = _get_mysql_client(info)
            src_quoted = _quote_mysql_ident(sourceDatabase)
            tgt_quoted = _quote_mysql_ident(targetDatabase)
            try:
                with conn.cursor() as cur:
                    cur.execute(f"CREATE DATABASE IF NOT EXISTS {tgt_quoted};")
                    cur.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema = %s;", (sourceDatabase,)
                    )
                    tables = [r.get("table_name", next(iter(r.values()))) for r in _fetch_all(cur)]
                    for t in tables:
                        t_quoted = _quote_mysql_ident(str(t))
                        cur.execute(f"CREATE TABLE {tgt_quoted}.{t_quoted} LIKE {src_quoted}.{t_quoted};")
                        cur.execute(f"INSERT INTO {tgt_quoted}.{t_quoted} SELECT * FROM {src_quoted}.{t_quoted};")
            finally:
                conn.close()

            u = urlparse(info["url"])
            new_url = f"{u.scheme}://{u.netloc}/{targetDatabase}"
            _RAW_CONFIG[targetDatabase] = new_url
            return {
                "success": True,
                "message": f"Database '{sourceDatabase}' cloned to '{targetDatabase}' successfully ({len(tables)} tables copied).",
                "source": sourceDatabase,
                "target": targetDatabase,
            }
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def terminate_connections(
    database: str, server: Optional[str] = None, connection: Optional[str] = None
) -> Dict[str, Any]:
    """Kill active client connections or hanging locks on a specific database."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            admin_conn = _get_pg_client(info, dbname="postgres")
            admin_conn.autocommit = True
            try:
                with admin_conn.cursor() as cur:
                    cur.execute(
                        "SELECT pid, usename, client_addr, application_name, pg_terminate_backend(pid) as terminated FROM pg_stat_activity WHERE datname = %s AND pid <> pg_backend_pid();",
                        (database,),
                    )
                    res = _fetch_all(cur)
                    return {"database": database, "terminatedCount": len(res), "sessions": res}
            finally:
                admin_conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT ID, USER, HOST, DB, COMMAND, TIME, STATE FROM information_schema.processlist WHERE DB = %s;",
                        (database,),
                    )
                    processes = _fetch_all(cur)
                    killed = 0
                    for p in processes:
                        try:
                            cur.execute(f"KILL {p['ID']};")
                            killed += 1
                        except Exception:
                            pass
                    return {"database": database, "terminatedCount": killed, "processes": processes}
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def list_active_queries(
    database: Optional[str] = None, server: Optional[str] = None, connection: Optional[str] = None
) -> Dict[str, Any]:
    """Inspect currently executing queries, lock waits, and execution durations."""
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    sql = "SELECT pid, datname, usename, client_addr, application_name, state, to_char(now() - query_start, 'HH24:MI:SS') AS duration, query, wait_event_type, wait_event FROM pg_stat_activity WHERE state <> 'idle' AND pid <> pg_backend_pid()"
                    params = []
                    if database:
                        sql += " AND datname = %s"
                        params.append(database)
                    sql += " ORDER BY query_start ASC;"
                    if params:
                        cur.execute(sql, tuple(params))
                    else:
                        cur.execute(sql)
                    rows = _fetch_all(cur)
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "activeQueryCount": len(rows),
                        "queries": rows,
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT ID as pid, USER as usename, HOST as client_addr, DB as datname, COMMAND as state, TIME as duration_seconds, INFO as query FROM information_schema.processlist WHERE COMMAND <> 'Sleep' ORDER BY TIME DESC;"
                    )
                    rows = _fetch_all(cur)
                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "activeQueryCount": len(rows),
                        "queries": rows,
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


def _detect_mysql_variant(version_str: str) -> str:
    """Detect whether a MySQL-family server is MariaDB or MySQL from VERSION()."""
    if version_str and "mariadb" in version_str.lower():
        return "mariadb"
    return "mysql"


def _create_mysql_option_file(password: Optional[str]) -> Optional[str]:
    """Write MySQL client password to a restricted temp option file (never argv)."""
    if not password:
        return None
    fd, path = tempfile.mkstemp(prefix="mws_mysql_", suffix=".cnf")
    try:
        escaped = password.replace("\\", "\\\\").replace('"', '\\"')
        content = f'[client]\npassword="{escaped}"\n'
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return path
    except Exception:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def _detect_dump_format(fpath: Path, requested: Optional[str] = None) -> str:
    """Detect PostgreSQL dump format from explicit flag, directory layout, or magic bytes."""
    if requested:
        norm = requested.strip().lower()
        if norm in ("plain", "sql", "fp"):
            return "plain"
        if norm in ("custom", "fc", "archive"):
            return "custom"
        if norm in ("directory", "dir", "fd"):
            return "directory"
    if fpath.is_dir():
        return "directory"
    if fpath.exists() and fpath.is_file():
        try:
            with open(fpath, "rb") as f:
                header = f.read(5)
            if header == b"PGDMP":
                return "custom"
        except OSError:
            pass
    return "plain"


@mcp.tool()
def backup_capabilities(
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Report detected backup/restore capabilities, native CLI tools, supported formats,
    and driver fallback availability without running any backup or modifying data.
    """
    tools = {
        name: shutil.which(name)
        for name in ("pg_dump", "pg_restore", "psql", "mysqldump", "mysql")
    }
    capabilities: Dict[str, Any] = {
        "native_tools": {k: {"available": v is not None, "path": v} for k, v in tools.items()},
        "engines": {
            "postgres": {
                "supported_formats": ["plain", "custom", "directory"],
                "native_dump_available": tools["pg_dump"] is not None,
                "native_restore_plain_available": tools["psql"] is not None,
                "native_restore_archive_available": tools["pg_restore"] is not None,
                "driver_fallback": False,
            },
            "mysql": {
                "supported_formats": ["sql"],
                "native_dump_available": tools["mysqldump"] is not None,
                "native_restore_available": tools["mysql"] is not None,
                "driver_fallback": False,
                "credential_handling": "defaults-extra-file (no password on argv)",
            },
            "sqlite": {
                "supported_formats": ["sqlite"],
                "native_dump_available": True,
                "driver_fallback": True,
                "notes": "Uses Python sqlite3 online backup API (no external CLI required).",
            },
        },
    }
    if connection or server:
        try:
            info = _get_connection(_resolve_conn(connection, server))
            capabilities["connection"] = info.get("name")
            capabilities["engine"] = info.get("engine")
            capabilities["database"] = info.get("database")
        except Exception as e:
            capabilities["connection_error"] = str(e)
    return capabilities


@mcp.tool()
def dump_database(
    database: Optional[str] = None,
    output_path: Optional[str] = None,
    outputPath: Optional[str] = None,
    schema_only: Optional[bool] = None,
    schemaOnly: Optional[bool] = None,
    format: Optional[str] = None,
    strategy: str = "auto",
    server: Optional[str] = None,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Export a database snapshot using native pg_dump/mysqldump or SQLite online backup API.
    Supports PostgreSQL formats: 'plain' (-Fp), 'custom' (-Fc), and 'directory' (-Fd).
    Accepts both snake_case ('output_path', 'schema_only') and camelCase ('outputPath', 'schemaOnly').
    """
    effective_out = output_path or outputPath
    effective_schema_only = schema_only if schema_only is not None else bool(schemaOnly)
    effective_strategy = (strategy or "auto").strip().lower()
    if effective_strategy not in ("auto", "native", "driver"):
        return {"error": True, "message": f"Invalid strategy '{strategy}'. Use 'auto', 'native', or 'driver'."}

    info: Optional[Dict[str, Any]] = None
    opt_file: Optional[str] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        target_db = database or info["database"]
        engine = info["engine"]

        backup_dir = Path.home() / ".gemini" / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        schema_tag = "schema_" if effective_schema_only else ""

        if engine == "sqlite":
            if effective_strategy == "native":
                return {"error": True, "message": "SQLite backup uses the built-in sqlite3 online backup API (strategy='auto' or 'driver')."}
            out_file = Path(effective_out) if effective_out else backup_dir / f"{Path(str(target_db)).stem}_{schema_tag}{ts}.sqlite"
            src_conn = sqlite3.connect(str(info.get("path") or target_db))
            dst_conn = sqlite3.connect(str(out_file))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
            size_kb = round(out_file.stat().st_size / 1024, 2)
            return {
                "success": True,
                "message": f"SQLite database '{target_db}' backed up to '{out_file}'.",
                "outputPath": str(out_file),
                "output_path": str(out_file),
                "sizeKb": size_kb,
                "schemaOnly": effective_schema_only,
                "schema_only": effective_schema_only,
                "format": "sqlite",
                "strategy": "driver",
            }

        if engine == "postgres":
            pg_dump = shutil.which("pg_dump")
            if not pg_dump or effective_strategy == "driver":
                return {
                    "error": True,
                    "message": "pg_dump CLI is required for PostgreSQL backups (driver fallback is not supported).",
                    "native_tool_available": pg_dump is not None,
                    "strategy": effective_strategy,
                }

            fmt = (format or "plain").strip().lower()
            if fmt in ("plain", "sql", "fp"):
                pg_fmt_flag, norm_fmt, ext = "p", "plain", ".sql"
            elif fmt in ("custom", "fc", "archive"):
                pg_fmt_flag, norm_fmt, ext = "c", "custom", ".dump"
            elif fmt in ("directory", "dir", "fd"):
                pg_fmt_flag, norm_fmt, ext = "d", "directory", ""
            else:
                return {"error": True, "message": f"Unsupported PostgreSQL format '{format}'. Use 'plain', 'custom', or 'directory'."}

            out_file = (
                Path(effective_out)
                if effective_out
                else backup_dir / f"{target_db}_{schema_tag}{ts}{ext}"
            )
            cmd = [
                pg_dump,
                "-h",
                str(info["host"]),
                "-p",
                str(info["port"]),
                "-U",
                str(info["user"]),
                "-d",
                target_db,
                f"-F{pg_fmt_flag}",
                "-f",
                str(out_file),
            ]
            if effective_schema_only:
                cmd.append("--schema-only")

            env = os.environ.copy()
            if info.get("password"):
                env["PGPASSWORD"] = str(info["password"])

            res = subprocess.run(cmd, env=env, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"pg_dump failed: {res.stderr}")

            if out_file.is_dir():
                total_bytes = sum(p.stat().st_size for p in out_file.rglob("*") if p.is_file())
            else:
                total_bytes = out_file.stat().st_size
            size_kb = round(total_bytes / 1024, 2)
            return {
                "success": True,
                "message": f"PostgreSQL database '{target_db}' successfully dumped to '{out_file}' ({norm_fmt}).",
                "outputPath": str(out_file),
                "output_path": str(out_file),
                "sizeKb": size_kb,
                "schemaOnly": effective_schema_only,
                "schema_only": effective_schema_only,
                "format": norm_fmt,
                "strategy": "native",
            }
        else:
            mysqldump = shutil.which("mysqldump")
            if not mysqldump or effective_strategy == "driver":
                return {
                    "error": True,
                    "message": "mysqldump CLI is required for MySQL/MariaDB backups (driver fallback is not supported).",
                    "native_tool_available": mysqldump is not None,
                    "strategy": effective_strategy,
                }
            out_file = (
                Path(effective_out)
                if effective_out
                else backup_dir / f"{target_db}_{schema_tag}{ts}.sql"
            )
            opt_file = _create_mysql_option_file(info.get("password"))
            cmd = [mysqldump]
            if opt_file:
                cmd.append(f"--defaults-extra-file={opt_file}")
            cmd.extend([
                "-h",
                str(info["host"]),
                "-P",
                str(info["port"]),
                "-u",
                str(info["user"]),
                target_db,
                "-r",
                str(out_file),
            ])
            if effective_schema_only:
                cmd.append("--no-data")

            res = subprocess.run(cmd, capture_output=True, text=True)
            if res.returncode != 0:
                raise RuntimeError(f"mysqldump failed: {res.stderr}")

            size_kb = round(out_file.stat().st_size / 1024, 2)
            return {
                "success": True,
                "message": f"MySQL/MariaDB database '{target_db}' successfully dumped to '{out_file}'.",
                "outputPath": str(out_file),
                "output_path": str(out_file),
                "sizeKb": size_kb,
                "schemaOnly": effective_schema_only,
                "schema_only": effective_schema_only,
                "format": "sql",
                "strategy": "native",
            }
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)
    finally:
        if opt_file:
            try:
                os.unlink(opt_file)
            except OSError:
                pass


@mcp.tool()
def restore_database(
    database: str,
    dump_file_path: Optional[str] = None,
    dumpFilePath: Optional[str] = None,
    file_path: Optional[str] = None,
    format: Optional[str] = None,
    server: Optional[str] = None,
    connection: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Restore a database from a dump file/directory using psql, pg_restore, or mysql.
    Detects PostgreSQL archive formats (plain SQL vs custom -Fc / directory -Fd) automatically.
    Uses a protected temp option file for MySQL/MariaDB credentials (no password on argv).
    """
    effective_dump = dump_file_path or dumpFilePath or file_path
    if not effective_dump:
        return {"error": True, "message": "Missing dump file path. Please specify 'dump_file_path' or 'dumpFilePath'."}
    info: Optional[Dict[str, Any]] = None
    opt_file: Optional[str] = None
    fpath = Path(effective_dump)
    if not fpath.exists():
        return {"error": True, "message": f"Dump file not found: {effective_dump}"}

    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            detected_fmt = _detect_dump_format(fpath, format)
            env = os.environ.copy()
            if info.get("password"):
                env["PGPASSWORD"] = str(info["password"])

            if detected_fmt in ("custom", "directory"):
                pg_restore = shutil.which("pg_restore")
                if not pg_restore:
                    return {"error": True, "message": f"pg_restore CLI is required to restore PostgreSQL '{detected_fmt}' archive."}
                cmd = [
                    pg_restore,
                    "-h",
                    str(info["host"]),
                    "-p",
                    str(info["port"]),
                    "-U",
                    str(info["user"]),
                    "-d",
                    database,
                    str(fpath),
                ]
                res = subprocess.run(cmd, env=env, capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError(f"pg_restore failed: {res.stderr}")
            else:
                psql = shutil.which("psql")
                if not psql:
                    return {"error": True, "message": "psql CLI is required to restore plain SQL dumps."}
                cmd = [
                    psql,
                    "-h",
                    str(info["host"]),
                    "-p",
                    str(info["port"]),
                    "-U",
                    str(info["user"]),
                    "-d",
                    database,
                    "-f",
                    str(fpath),
                ]
                res = subprocess.run(cmd, env=env, capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError(f"psql restore failed: {res.stderr}")

            return {
                "success": True,
                "message": f"PostgreSQL database '{database}' successfully restored from '{effective_dump}' ({detected_fmt}).",
                "dumpFilePath": str(fpath),
                "dump_file_path": str(fpath),
                "format": detected_fmt,
            }
        else:
            mysql_cli = shutil.which("mysql")
            if not mysql_cli:
                return {"error": True, "message": "mysql CLI is required to restore MySQL/MariaDB dumps."}
            opt_file = _create_mysql_option_file(info.get("password"))
            cmd = [mysql_cli]
            if opt_file:
                cmd.append(f"--defaults-extra-file={opt_file}")
            cmd.extend([
                "-h",
                str(info["host"]),
                "-P",
                str(info["port"]),
                "-u",
                str(info["user"]),
                database,
            ])

            with open(fpath, "r", encoding="utf-8", errors="replace") as dump_in:
                res = subprocess.run(cmd, stdin=dump_in, capture_output=True, text=True)

            if res.returncode != 0:
                raise RuntimeError(f"mysql restore failed: {res.stderr}")

            return {
                "success": True,
                "message": f"MySQL/MariaDB database '{database}' successfully restored from '{effective_dump}'.",
                "dumpFilePath": str(fpath),
                "dump_file_path": str(fpath),
                "format": "sql",
            }
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)
    finally:
        if opt_file:
            try:
                os.unlink(opt_file)
            except OSError:
                pass


# ==========================================================
# 6. ADVANCED DATABASE INDEX & SCHEMA AUDITING TOOLS
# ==========================================================


@mcp.tool()
def analyze_table_indexes(
    tableName: Optional[str] = None,
    table: Optional[str] = None,
    table_name: Optional[str] = None,
    schema: Optional[str] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Perform deep index analysis on a database table.
    Identifies defined indexes, primary keys, unindexed foreign keys
    (unindexed FKs cause full table scans during joins and cascaded deletes),
    and unused indexes. Accepts 'table', 'table_name', or 'tableName'.

    Args:
        tableName: Name of the table (or alias 'table' / 'table_name').
        table: Alias for tableName.
        table_name: Alias for tableName.
        schema: Target schema (Postgres). If None, auto-resolved.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    target_table = tableName or table or table_name
    if not target_table:
        return {"error": True, "message": "Missing table parameter. Please specify 'table' or 'tableName'."}
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    resolved = _resolve_pg_table(cur, target_table, schema)
                    s = resolved["schema"]
                    t = resolved["table"]

                    # 1. Fetch Foreign Keys
                    cur.execute(
                        """
                    SELECT kcu.column_name, tc.constraint_name, ccu.table_name AS referenced_table, ccu.column_name AS referenced_column
                    FROM information_schema.table_constraints tc
                    JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                    JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                    WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = %s AND tc.table_name = %s
                    """,
                        (s, t),
                    )
                    fks = _fetch_all(cur)

                    # 2. Fetch Indexes with sizes and scan counts
                    cur.execute(
                        """
                    SELECT
                        i.relname AS index_name,
                        pg_get_indexdef(i.oid) AS definition,
                        ix.indisprimary AS is_primary,
                        ix.indisunique AS is_unique,
                        pg_size_pretty(pg_relation_size(i.oid)) AS index_size,
                        COALESCE(s.idx_scan, 0) AS index_scans
                    FROM pg_class t
                    JOIN pg_index ix ON t.oid = ix.indrelid
                    JOIN pg_class i ON i.oid = ix.indexrelid
                    JOIN pg_namespace n ON n.oid = t.relnamespace
                    LEFT JOIN pg_stat_user_indexes s ON s.indexrelid = i.oid
                    WHERE n.nspname = %s AND t.relname = %s
                    ORDER BY i.relname
                    """,
                        (s, t),
                    )
                    indexes = _fetch_all(cur)

                    # Extract indexed leading columns
                    indexed_cols = set()
                    for idx in indexes:
                        defn = idx["definition"]
                        m = re.search(r"\((.+?)\)", defn)
                        if m:
                            cols_in_idx = [c.strip().strip('"') for c in m.group(1).split(",")]
                            if cols_in_idx:
                                indexed_cols.add(cols_in_idx[0])

                    missing_fk_indexes = []
                    for fk in fks:
                        col = fk["column_name"]
                        if col not in indexed_cols:
                            missing_fk_indexes.append(
                                {
                                    "column": col,
                                    "constraint": fk["constraint_name"],
                                    "referenced_table": fk["referenced_table"],
                                    "recommended_sql": f'CREATE INDEX idx_{t}_{col} ON "{s}"."{t}" ("{col}");',
                                }
                            )

                    unused_indexes = [
                        idx["index_name"] for idx in indexes if not idx["is_primary"] and idx["index_scans"] == 0
                    ]

                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "schema": s,
                        "table": t,
                        "total_indexes": len(indexes),
                        "indexes": indexes,
                        "missing_fk_indexes": missing_fk_indexes,
                        "unused_indexes": unused_indexes,
                        "status": "warning" if missing_fk_indexes else "healthy",
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    quoted_table = _quote_mysql_ident(target_table)
                    cur.execute(f"SHOW INDEX FROM {quoted_table};")
                    raw_indexes = _fetch_all(cur)

                    cur.execute(
                        """
                    SELECT COLUMN_NAME, CONSTRAINT_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
                    FROM information_schema.KEY_COLUMN_USAGE
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND REFERENCED_TABLE_NAME IS NOT NULL
                    """,
                        (target_table,),
                    )
                    fks = _fetch_all(cur)

                    indexed_leading_cols = {
                        idx["Column_name"]
                        for idx in raw_indexes
                        if idx.get("Seq_in_index") == 1 and "Column_name" in idx
                    }

                    missing_fk = []
                    for fk in fks:
                        col = fk.get("COLUMN_NAME") or fk.get("column_name")
                        if col and col not in indexed_leading_cols:
                            missing_fk.append(
                                {
                                    "column": col,
                                    "constraint": fk.get("CONSTRAINT_NAME") or fk.get("constraint_name"),
                                    "referenced_table": fk.get("REFERENCED_TABLE_NAME")
                                    or fk.get("referenced_table_name"),
                                    "recommended_sql": (
                                        "CREATE INDEX "
                                        + _quote_mysql_ident(f"idx_{target_table}_{col}")
                                        + f" ON {_quote_mysql_ident(target_table)} ({_quote_mysql_ident(str(col))});"
                                    ),
                                }
                            )

                    return {
                        "connection": info["name"],
                        "database": info["database"],
                        "table": tableName,
                        "total_indexes": len(raw_indexes),
                        "indexes": raw_indexes,
                        "missing_fk_indexes": missing_fk,
                        "status": "warning" if missing_fk else "healthy",
                    }
            finally:
                conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        return _format_db_error(e, engine)


@mcp.tool()
def compare_schemas(
    source_connection: Optional[str] = None,
    target_connection: Optional[str] = None,
    schema: Optional[str] = "public",
    source_server: Optional[str] = None,
    target_server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Compare table structures, missing tables, missing columns, and data type discrepancies between two database connections.
    Ideal for detecting environment drift (e.g. dev vs staging vs prod).

    Args:
        source_connection: Baseline source connection or server name.
        target_connection: Target connection or server name to compare against.
        schema: Target schema name (PostgreSQL, default: 'public').
        source_server: Optional alias for source_connection.
        target_server: Optional alias for target_connection.
    """
    info: Optional[Dict[str, Any]] = None
    src_name = _resolve_conn(source_connection, source_server)
    tgt_name = _resolve_conn(target_connection, target_server)
    if not src_name or not tgt_name:
        return {
            "error": True,
            "message": "Both source_connection (or source_server) and target_connection (or target_server) must be specified.",
        }

    try:

        def _fetch_table_cols(conn_name: str) -> Dict[str, Dict[str, str]]:
            inf = _get_connection(conn_name)
            tbl_map: Dict[str, Dict[str, str]] = {}
            if inf["engine"] == "postgres":
                cn = _get_pg_client(inf)
                try:
                    with cn.cursor() as cur:
                        cur.execute(
                            """
                        SELECT table_name, column_name, data_type, is_nullable
                        FROM information_schema.columns
                        WHERE table_schema = %s
                        ORDER BY table_name, ordinal_position
                        """,
                            (schema or "public",),
                        )
                        for r in _fetch_all(cur):
                            tbl = r["table_name"]
                            tbl_map.setdefault(tbl, {})[r["column_name"]] = (
                                f"{r['data_type']} ({'NULL' if r['is_nullable'] == 'YES' else 'NOT NULL'})"
                            )
                finally:
                    cn.close()
            else:
                cn = _get_mysql_client(inf)
                try:
                    with cn.cursor() as cur:
                        cur.execute("""
                        SELECT table_name, column_name, column_type, is_nullable
                        FROM information_schema.columns
                        WHERE table_schema = DATABASE()
                        ORDER BY table_name, ordinal_position
                        """)
                        for r in _fetch_all(cur):
                            t_name = r.get("TABLE_NAME") or r.get("table_name")
                            c_name = r.get("COLUMN_NAME") or r.get("column_name")
                            c_type = r.get("COLUMN_TYPE") or r.get("column_type")
                            null_s = r.get("IS_NULLABLE") or r.get("is_nullable")
                            tbl_map.setdefault(t_name, {})[c_name] = (
                                f"{c_type} ({'NULL' if null_s == 'YES' else 'NOT NULL'})"
                            )
                finally:
                    cn.close()
            return tbl_map

        source_tables = _fetch_table_cols(src_name)
        target_tables = _fetch_table_cols(tgt_name)

        s_set = set(source_tables.keys())
        t_set = set(target_tables.keys())

        missing_in_target = sorted(list(s_set - t_set))
        extra_in_target = sorted(list(t_set - s_set))
        common_tables = sorted(list(s_set & t_set))

        discrepancies = []
        for tbl in common_tables:
            s_cols = source_tables[tbl]
            t_cols = target_tables[tbl]

            s_col_set = set(s_cols.keys())
            t_col_set = set(t_cols.keys())

            missing_cols = sorted(list(s_col_set - t_col_set))
            extra_cols = sorted(list(t_col_set - s_col_set))
            type_mismatches = []

            for c in s_col_set & t_col_set:
                if s_cols[c] != t_cols[c]:
                    type_mismatches.append({"column": c, "source_type": s_cols[c], "target_type": t_cols[c]})

            if missing_cols or extra_cols or type_mismatches:
                discrepancies.append(
                    {
                        "table": tbl,
                        "missing_columns_in_target": missing_cols,
                        "extra_columns_in_target": extra_cols,
                        "type_mismatches": type_mismatches,
                    }
                )

        # Generate migration SQL to bring target up to source
        migration_sql: List[str] = []
        sch = schema or "public"

        for tbl in missing_in_target:
            migration_sql.append(f"-- Table '{tbl}' exists in source but not in target")
            cols_ddl = ", ".join(f"{col} {typ.split(' (')[0]}" for col, typ in source_tables[tbl].items())
            migration_sql.append(f"CREATE TABLE {sch}.{tbl} ({cols_ddl});")

        for disc in discrepancies:
            tbl = disc["table"]
            for col in disc["missing_columns_in_target"]:
                raw_type = source_tables[tbl][col].split(" (")[0]
                nullable = "NOT NULL" if "NOT NULL" in source_tables[tbl][col] else ""
                migration_sql.append(f"ALTER TABLE {sch}.{tbl} ADD COLUMN {col} {raw_type} {nullable}".strip() + ";")
            for mm in disc["type_mismatches"]:
                src_type = mm["source_type"].split(" (")[0]
                migration_sql.append(
                    f"-- Type mismatch on {tbl}.{mm['column']}: "
                    f"source={src_type}, target={mm['target_type'].split(' (')[0]}"
                )
                migration_sql.append(f"ALTER TABLE {sch}.{tbl} ALTER COLUMN {mm['column']} TYPE {src_type};")

        return {
            "source_connection": src_name,
            "target_connection": tgt_name,
            "identical": not (missing_in_target or extra_in_target or discrepancies),
            "tables_only_in_source": missing_in_target,
            "tables_only_in_target": extra_in_target,
            "common_tables_count": len(common_tables),
            "discrepancies_count": len(discrepancies),
            "table_discrepancies": discrepancies,
            "migration_sql": migration_sql,
            "migration_sql_hint": (
                "Apply migration_sql statements to bring the target schema up to source."
                if migration_sql
                else "Schemas are identical — no migration needed."
            ),
        }
    except Exception as e:
        return _format_db_error(e)


def _audit_mysql_mariadb_health(
    info: Dict[str, Any],
    schema: Optional[str] = None,
    mode: str = "quick",
) -> Dict[str, Any]:
    """Read-only health audit adapter for MySQL and MariaDB connections."""
    target_schema = schema.strip() if schema and schema.strip().lower() not in ("*", "all") else info["database"]
    audit_mode = (mode or "quick").strip().lower()
    checks: List[Dict[str, Any]] = []
    skipped_checks: List[Dict[str, Any]] = []
    unindexed_fks: List[Dict[str, Any]] = []
    tables_without_pk: List[Dict[str, Any]] = []
    fragmented_tables: List[Dict[str, Any]] = []
    non_innodb_tables: List[Dict[str, Any]] = []

    conn = _get_mysql_client(info)
    try:
        with conn.cursor() as cur:
            # 1. Server variant & version
            cur.execute("SELECT VERSION() AS version, DATABASE() AS current_db;")
            ver_row = _fetch_one(cur) or {}
            version_str = str(ver_row.get("version") or "unknown")
            variant = _detect_mysql_variant(version_str)
            checks.append({
                "id": "connectivity",
                "category": "availability",
                "status": "ok",
                "severity": "info",
                "evidence": {"server_variant": variant, "version": version_str, "database": target_schema},
            })

            # 2. Server-wide connection utilization
            try:
                cur.execute("SHOW GLOBAL STATUS LIKE 'Threads_connected';")
                tc_row = _fetch_one(cur) or {}
                cur.execute("SHOW VARIABLES LIKE 'max_connections';")
                mc_row = _fetch_one(cur) or {}
                active_conns = int(tc_row.get("Value", 0) or 0)
                max_conns = int(mc_row.get("Value", 0) or 0)
                pct = round((active_conns / max_conns) * 100, 1) if max_conns > 0 else 0.0
                checks.append({
                    "id": "connections",
                    "category": "capacity",
                    "scope": "server_wide",
                    "status": "warning" if pct >= 80 else "ok",
                    "severity": "warning" if pct >= 80 else "info",
                    "evidence": {
                        "active_connections": active_conns,
                        "max_connections": max_conns,
                        "utilization_pct": pct,
                    },
                })
            except Exception as e:
                skipped_checks.append({
                    "id": "connections",
                    "status": "permission_denied" if "denied" in str(e).lower() else "not_available",
                    "reason": str(e),
                })

            # 3. Database storage & capacity
            cur.execute(
                """
                SELECT
                    COALESCE(SUM(data_length + index_length), 0) AS total_bytes,
                    COUNT(*) AS table_count
                FROM information_schema.tables
                WHERE table_schema = %s AND table_type = 'BASE TABLE';
                """,
                (target_schema,),
            )
            size_row = _fetch_one(cur) or {}
            total_bytes = int(size_row.get("total_bytes") or 0)
            table_count = int(size_row.get("table_count") or 0)
            checks.append({
                "id": "storage_capacity",
                "category": "capacity",
                "status": "ok",
                "severity": "info",
                "evidence": {
                    "database": target_schema,
                    "table_count": table_count,
                    "total_mb": round(total_bytes / (1024 * 1024), 2),
                },
            })

            # 4. Unindexed foreign keys
            cur.execute(
                """
                SELECT
                    kcu.TABLE_SCHEMA AS table_schema,
                    kcu.TABLE_NAME AS table_name,
                    kcu.COLUMN_NAME AS column_name,
                    kcu.REFERENCED_TABLE_NAME AS referenced_table,
                    kcu.REFERENCED_COLUMN_NAME AS referenced_column
                FROM information_schema.KEY_COLUMN_USAGE kcu
                WHERE kcu.TABLE_SCHEMA = %s
                  AND kcu.REFERENCED_TABLE_NAME IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM information_schema.STATISTICS s
                      WHERE s.TABLE_SCHEMA = kcu.TABLE_SCHEMA
                        AND s.TABLE_NAME = kcu.TABLE_NAME
                        AND s.COLUMN_NAME = kcu.COLUMN_NAME
                        AND s.SEQ_IN_INDEX = 1
                  )
                ORDER BY kcu.TABLE_NAME, kcu.COLUMN_NAME;
                """,
                (target_schema,),
            )
            for r in _fetch_all(cur):
                idx_name = f"idx_{r['table_name']}_{r['column_name']}"
                unindexed_fks.append({
                    "schema": r["table_schema"],
                    "table": r["table_name"],
                    "column": r["column_name"],
                    "references": f"{r['referenced_table']}.{r['referenced_column']}",
                    "fix": (
                        f"CREATE INDEX {_quote_mysql_ident(idx_name)} "
                        f"ON {_quote_mysql_ident(str(r['table_schema']))}.{_quote_mysql_ident(str(r['table_name']))} "
                        f"({_quote_mysql_ident(str(r['column_name']))});"
                    ),
                })
            checks.append({
                "id": "unindexed_foreign_keys",
                "category": "indexes",
                "status": "warning" if unindexed_fks else "ok",
                "severity": "warning" if unindexed_fks else "info",
                "evidence": {"count": len(unindexed_fks)},
            })

            # 5. Tables without primary keys
            cur.execute(
                """
                SELECT t.TABLE_NAME AS table_name
                FROM information_schema.TABLES t
                LEFT JOIN information_schema.TABLE_CONSTRAINTS tc
                    ON tc.TABLE_SCHEMA = t.TABLE_SCHEMA
                    AND tc.TABLE_NAME = t.TABLE_NAME
                    AND tc.CONSTRAINT_TYPE = 'PRIMARY KEY'
                WHERE t.TABLE_SCHEMA = %s
                  AND t.TABLE_TYPE = 'BASE TABLE'
                  AND tc.CONSTRAINT_NAME IS NULL
                ORDER BY t.TABLE_NAME;
                """,
                (target_schema,),
            )
            tables_without_pk = [{"table": r["table_name"]} for r in _fetch_all(cur)]
            checks.append({
                "id": "primary_keys",
                "category": "integrity",
                "status": "warning" if tables_without_pk else "ok",
                "severity": "warning" if tables_without_pk else "info",
                "evidence": {"tables_without_pk": len(tables_without_pk)},
            })

            # 6. Deep mode checks
            if audit_mode == "deep":
                cur.execute(
                    """
                    SELECT TABLE_NAME AS table_name, ENGINE AS engine, DATA_LENGTH AS data_length, DATA_FREE AS data_free
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
                    ORDER BY DATA_FREE DESC;
                    """,
                    (target_schema,),
                )
                for r in _fetch_all(cur):
                    eng = str(r.get("engine") or "")
                    if eng and eng.lower() != "innodb":
                        non_innodb_tables.append({"table": r["table_name"], "engine": eng})
                    data_len = int(r.get("data_length") or 0)
                    data_free = int(r.get("data_free") or 0)
                    if data_len > 0 and data_free > 0 and (data_free / (data_len + data_free)) > 0.25:
                        fragmented_tables.append({
                            "table": r["table_name"],
                            "data_free_mb": round(data_free / (1024 * 1024), 2),
                            "fragmentation_pct": round((data_free / (data_len + data_free)) * 100, 1),
                        })
                checks.append({
                    "id": "storage_engines",
                    "category": "maintenance",
                    "status": "warning" if non_innodb_tables else "ok",
                    "severity": "warning" if non_innodb_tables else "info",
                    "evidence": {"non_innodb_count": len(non_innodb_tables)},
                })
                checks.append({
                    "id": "table_fragmentation",
                    "category": "maintenance",
                    "status": "warning" if fragmented_tables else "ok",
                    "severity": "warning" if fragmented_tables else "info",
                    "evidence": {"fragmented_count": len(fragmented_tables)},
                })
                # Optional performance_schema probe
                try:
                    cur.execute("SHOW VARIABLES LIKE 'performance_schema';")
                    ps_row = _fetch_one(cur) or {}
                    ps_val = str(ps_row.get("Value") or "").upper()
                    if ps_val != "ON":
                        skipped_checks.append({
                            "id": "performance_schema",
                            "status": "not_available",
                            "reason": "performance_schema is disabled on this server.",
                        })
                    else:
                        checks.append({
                            "id": "performance_schema",
                            "category": "performance",
                            "status": "ok",
                            "severity": "info",
                            "evidence": {"enabled": True},
                        })
                except Exception as e:
                    skipped_checks.append({
                        "id": "performance_schema",
                        "status": "permission_denied" if "denied" in str(e).lower() else "not_available",
                        "reason": str(e),
                    })
    finally:
        try:
            conn.close()
        except Exception:
            pass

    has_warnings = any(c["status"] == "warning" for c in checks)
    return {
        "connection": info["name"],
        "engine": "mysql",
        "server_variant": variant,
        "version": version_str,
        "database": target_schema,
        "audited_schema": target_schema,
        "mode": audit_mode,
        "overall_status": "warnings_found" if has_warnings else "healthy",
        "read_only": True,
        "checks": checks,
        "skipped_checks": skipped_checks,
        "summary": {
            "checks_run": len(checks),
            "checks_skipped": len(skipped_checks),
            "unindexed_foreign_keys": len(unindexed_fks),
            "tables_without_pk": len(tables_without_pk),
            "non_innodb_tables": len(non_innodb_tables),
            "fragmented_tables": len(fragmented_tables),
        },
        "unindexed_foreign_keys": unindexed_fks,
        "tables_without_pk": tables_without_pk,
        "non_innodb_tables": non_innodb_tables,
        "fragmented_tables": fragmented_tables,
    }


@mcp.tool()
def audit_database_health(
    schema: Optional[str] = None,
    detail: bool = False,
    mode: str = "quick",
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Read-only database health audit for PostgreSQL, MySQL, and MariaDB.
    PostgreSQL returns unindexed foreign keys, unused indexes, and bloated tables.
    MySQL/MariaDB detects the server variant and runs privilege-aware checks in 'quick' or 'deep' mode.

    Args:
        schema:     Schema/database to audit. Default None (or '*'/'all') audits all non-system schemas (PostgreSQL) or active DB (MySQL/MariaDB).
        detail:     If True, returns full list of all unused indexes (PostgreSQL). Default False caps at top 15 by size.
        mode:       Audit depth: 'quick' (default) or 'deep'.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context).
        server:     Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    current_step: str = "initializing"
    try:
        info = _get_connection(_resolve_conn(connection, server))
        if info["engine"] == "mysql":
            current_step = "mysql_mariadb_audit"
            return _audit_mysql_mariadb_health(info, schema=schema, mode=mode)
        if info["engine"] != "postgres":
            return {"error": f"audit_database_health does not support engine '{info['engine']}'."}

        conn = _get_pg_client(info)
        try:
            with conn.cursor() as cur:
                # ── 0. Discover Non-System Schemas & Database Stats Reset ─────────────
                current_step = "querying_schemas_and_stats"
                cur.execute("""
                    SELECT nspname FROM pg_namespace
                    WHERE nspname NOT IN ('pg_catalog', 'information_schema')
                      AND nspname NOT LIKE 'pg_temp%'
                      AND nspname NOT LIKE 'pg_toast%'
                    ORDER BY nspname;
                """)
                user_schemas = [r["nspname"] for r in _fetch_all(cur)]

                cur.execute("""
                    SELECT stats_reset, to_char(now() - stats_reset, 'DD "days" HH24 "hours"') AS stats_age
                    FROM pg_stat_database WHERE datname = current_database();
                """)
                stat_reset_row = _fetch_one(cur) or {}
                stats_reset_dt = stat_reset_row.get("stats_reset")
                stats_age = stat_reset_row.get("stats_age")

                is_all_schemas = not schema or schema.strip().lower() in ("*", "all")
                if is_all_schemas:
                    sch_filter = "AND kcu.table_schema NOT IN ('pg_catalog', 'information_schema', 'pg_toast')"
                    sch_filter_idx = "AND schemaname NOT IN ('pg_catalog', 'information_schema', 'pg_toast')"
                    params_fk: Tuple[Any, ...] = ()
                    params_idx: Tuple[Any, ...] = ()
                else:
                    sch_filter = "AND kcu.table_schema = %s"
                    sch_filter_idx = "AND schemaname = %s"
                    params_fk = (schema.strip(),)
                    params_idx = (schema.strip(),)

                # ── 1. Unindexed Foreign Keys ─────────────────────────────────────────
                current_step = "querying_unindexed_foreign_keys"
                fk_query = f"""
                    SELECT
                        kcu.table_schema,
                        kcu.table_name,
                        kcu.column_name,
                        ccu.table_name  AS references_table,
                        ccu.column_name AS references_column
                    FROM information_schema.key_column_usage kcu
                    JOIN information_schema.referential_constraints rc
                        ON kcu.constraint_name = rc.constraint_name
                        AND kcu.constraint_schema = rc.constraint_schema
                    JOIN information_schema.constraint_column_usage ccu
                        ON rc.unique_constraint_name = ccu.constraint_name
                    WHERE NOT EXISTS (
                        SELECT 1 FROM pg_index pi
                        JOIN pg_class pc ON pc.oid = pi.indrelid
                        JOIN pg_attribute pa ON pa.attrelid = pc.oid AND pa.attnum = ANY(pi.indkey)
                        JOIN pg_namespace pn ON pn.oid = pc.relnamespace
                        WHERE pc.relname = kcu.table_name
                          AND pn.nspname  = kcu.table_schema
                          AND pa.attname  = kcu.column_name
                    )
                    {sch_filter}
                    ORDER BY kcu.table_schema, kcu.table_name, kcu.column_name
                """
                if params_fk:
                    cur.execute(fk_query, params_fk)
                else:
                    cur.execute(fk_query)

                unindexed_fks = [
                    {
                        "schema": r["table_schema"],
                        "table": r["table_name"],
                        "column": r["column_name"],
                        "references": f"{r['references_table']}.{r['references_column']}",
                        "fix": f"CREATE INDEX ON {r['table_schema']}.{r['table_name']}({r['column_name']});",
                    }
                    for r in _fetch_all(cur)
                ]

                # ── 2. Unused Indexes (Filter Out Unique & Constraints) ──────────────
                current_step = "querying_unused_indexes"
                idx_query = f"""
                    SELECT
                        psi.schemaname,
                        psi.relname      AS table_name,
                        psi.indexrelname AS index_name,
                        psi.idx_scan,
                        pg_relation_size(psi.indexrelid) AS raw_bytes,
                        pg_size_pretty(pg_relation_size(psi.indexrelid)) AS index_size
                    FROM pg_stat_user_indexes psi
                    JOIN pg_index pgi ON pgi.indexrelid = psi.indexrelid
                    WHERE psi.idx_scan = 0
                      AND NOT pgi.indisunique
                      AND NOT pgi.indisprimary
                      AND right(psi.indexrelname, 5) != '_pkey'
                      AND NOT EXISTS (
                          SELECT 1 FROM pg_constraint pc
                          WHERE pc.conindid = psi.indexrelid
                      )
                    {sch_filter_idx}
                    ORDER BY pg_relation_size(psi.indexrelid) DESC
                """
                if params_idx:
                    cur.execute(idx_query, params_idx)
                else:
                    cur.execute(idx_query)

                raw_unused = _fetch_all(cur)
                total_unused_count = len(raw_unused)
                total_wasted_bytes = sum(r.get("raw_bytes", 0) for r in raw_unused)

                # Group count by schema and table
                table_counts: Dict[str, int] = {}
                schema_counts: Dict[str, int] = {}
                for r in raw_unused:
                    s_name = r["schemaname"]
                    tbl = f"{s_name}.{r['table_name']}"
                    table_counts[tbl] = table_counts.get(tbl, 0) + 1
                    schema_counts[s_name] = schema_counts.get(s_name, 0) + 1

                # Format findings
                all_unused_formatted = [
                    {
                        "schema": r["schemaname"],
                        "table": r["table_name"],
                        "index": r["index_name"],
                        "scans": r["idx_scan"],
                        "size": r["index_size"],
                        "fix": f"DROP INDEX CONCURRENTLY {r['schemaname']}.{r['index_name']};",
                    }
                    for r in raw_unused
                ]

                # Cap output unless detail=True
                capped = False
                if len(all_unused_formatted) > 15 and not detail:
                    unused_indexes = all_unused_formatted[:15]
                    capped = True
                else:
                    unused_indexes = all_unused_formatted

                # ── 3. Bloated Tables ────────────────────────────────────────────────
                current_step = "querying_bloated_tables"
                bloat_query = f"""
                    SELECT
                        schemaname,
                        relname                                          AS table_name,
                        n_live_tup,
                        n_dead_tup,
                        CASE WHEN n_live_tup + n_dead_tup = 0 THEN 0
                             ELSE ROUND(100.0 * n_dead_tup / (n_live_tup + n_dead_tup), 1)
                        END                                              AS dead_pct,
                        pg_size_pretty(pg_total_relation_size(relid))    AS table_size,
                        last_autovacuum,
                        last_vacuum
                    FROM pg_stat_user_tables
                    WHERE n_dead_tup > 0
                      AND (n_live_tup + n_dead_tup) > 0
                      AND (100.0 * n_dead_tup / (n_live_tup + n_dead_tup)) > 20
                    {sch_filter_idx}
                    ORDER BY dead_pct DESC
                """
                if params_idx:
                    cur.execute(bloat_query, params_idx)
                else:
                    cur.execute(bloat_query)

                bloated_tables = [
                    {
                        "schema": r["schemaname"],
                        "table": r["table_name"],
                        "live_rows": r["n_live_tup"],
                        "dead_rows": r["n_dead_tup"],
                        "dead_pct": float(r["dead_pct"]),
                        "size": r["table_size"],
                        "last_autovacuum": str(r["last_autovacuum"]) if r["last_autovacuum"] else None,
                        "last_vacuum": str(r["last_vacuum"]) if r["last_vacuum"] else None,
                        "fix": f"VACUUM ANALYZE {r['schemaname']}.{r['table_name']};",
                    }
                    for r in _fetch_all(cur)
                ]

                overall = "healthy"
                if unindexed_fks or total_unused_count > 0 or bloated_tables:
                    overall = "warnings_found"

                other_schemas = [s for s in user_schemas if s != schema] if not is_all_schemas else []

                result: Dict[str, Any] = {
                    "connection": info["name"],
                    "database": info["database"],
                    "audited_schema": "all" if is_all_schemas else schema,
                    "available_user_schemas": user_schemas,
                    "overall_status": overall,
                    "stats_reset": str(stats_reset_dt) if stats_reset_dt else None,
                    "stats_age": stats_age,
                    "summary": {
                        "unindexed_foreign_keys": len(unindexed_fks),
                        "unused_indexes_total": total_unused_count,
                        "unused_indexes_by_schema": schema_counts if is_all_schemas else None,
                        "unused_indexes_by_table": table_counts,
                        "bloated_tables": len(bloated_tables),
                    },
                    "unindexed_foreign_keys": unindexed_fks,
                    "unused_indexes": unused_indexes,
                    "bloated_tables": bloated_tables,
                }
                if result["summary"]["unused_indexes_by_schema"] is None:
                    del result["summary"]["unused_indexes_by_schema"]

                if capped:
                    result["notice"] = (
                        f"Showing top 15 of {total_unused_count} unused indexes to prevent context bloat. "
                        "Pass detail=True to inspect all."
                    )

                if other_schemas:
                    result["schema_notice"] = (
                        f"Audited schema '{schema}'. Found other user schemas in database: {other_schemas}. "
                        "Omit schema or pass schema='all' to audit all user schemas."
                    )

                if overall == "warnings_found":
                    result["hint"] = "Each finding includes a 'fix' field with the recommended SQL statement. Primary keys and unique constraints are automatically excluded."
                else:
                    result["hint"] = "No health issues detected in the audited schema."

                return result
        finally:
            conn.close()
    except Exception as e:
        engine = info.get("engine", "unknown") if (info is not None) else "unknown"
        err = _format_db_error(e, engine)
        err["failing_step"] = current_step
        import traceback
        err["traceback"] = traceback.format_exc().strip()
        return err


def _clean_mermaid_type(data_type: str) -> str:
    dt = (data_type or "").lower().strip()
    if "char" in dt or "text" in dt:
        return "string"
    if "int" in dt or "serial" in dt:
        return "int"
    if any(k in dt for k in ("numeric", "decimal", "real", "double", "float")):
        return "float"
    if "bool" in dt:
        return "boolean"
    if any(k in dt for k in ("date", "time", "timestamp")):
        return "datetime"
    if "uuid" in dt:
        return "uuid"
    if "json" in dt:
        return "json"
    clean = re.sub(r"[^a-zA-Z0-9_]", "_", dt)
    return clean or "string"


def _serialize_db_val(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (datetime, date, time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, bytes):
        return v.hex()
    return v


@mcp.tool()
def generate_erd(
    schema: Optional[str] = None,
    tables: Optional[List[str]] = None,
    include_columns: bool = True,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Generate an Entity-Relationship Diagram (ERD) in GitHub/Mermaid markdown syntax.
    Extracts all tables, columns, primary keys, and foreign key relationships directly
    from database catalog metadata.

    Args:
        schema: Target schema (PostgreSQL) or database (MySQL). If None, uses active/public schema.
        tables: Optional list of table names to filter ERD scope (e.g. ['materials', 'props_inventory']).
        include_columns: If True, includes column definitions with PK/FK annotations inside table blocks.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    try:
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    target_schema = schema.strip() if schema else "public"
                    cur.execute(
                        """
                        SELECT 
                            tc.table_schema, 
                            tc.table_name, 
                            kcu.column_name, 
                            ccu.table_schema AS foreign_table_schema,
                            ccu.table_name AS foreign_table_name,
                            ccu.column_name AS foreign_column_name,
                            tc.constraint_name
                        FROM information_schema.table_constraints tc
                        JOIN information_schema.key_column_usage kcu
                          ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                        JOIN information_schema.constraint_column_usage ccu
                          ON ccu.constraint_name = tc.constraint_name AND ccu.table_schema = tc.table_schema
                        WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = %s
                    """,
                        (target_schema,),
                    )
                    fks = _fetch_all(cur)

                    cur.execute(
                        """
                        SELECT c.table_schema, c.table_name, c.column_name, c.data_type,
                               CASE WHEN pk.column_name IS NOT NULL THEN TRUE ELSE FALSE END as is_pk
                        FROM information_schema.columns c
                        LEFT JOIN (
                            SELECT tc.table_schema, tc.table_name, kcu.column_name
                            FROM information_schema.table_constraints tc
                            JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                            WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s
                        ) pk ON pk.table_schema = c.table_schema AND pk.table_name = c.table_name AND pk.column_name = c.column_name
                        WHERE c.table_schema = %s
                        ORDER BY c.table_name, c.ordinal_position;
                    """,
                        (target_schema, target_schema),
                    )
                    all_cols = _fetch_all(cur)
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    target_schema = schema.strip() if schema else info["database"]
                    cur.execute(
                        """
                        SELECT 
                            TABLE_SCHEMA as table_schema,
                            TABLE_NAME as table_name,
                            COLUMN_NAME as column_name,
                            REFERENCED_TABLE_SCHEMA as foreign_table_schema,
                            REFERENCED_TABLE_NAME as foreign_table_name,
                            REFERENCED_COLUMN_NAME as foreign_column_name,
                            CONSTRAINT_NAME as constraint_name
                        FROM information_schema.KEY_COLUMN_USAGE
                        WHERE REFERENCED_TABLE_NAME IS NOT NULL AND TABLE_SCHEMA = %s
                    """,
                        (target_schema,),
                    )
                    fks = _fetch_all(cur)

                    cur.execute(
                        """
                        SELECT c.TABLE_SCHEMA as table_schema, c.TABLE_NAME as table_name, c.COLUMN_NAME as column_name, c.DATA_TYPE as data_type,
                               CASE WHEN c.COLUMN_KEY = 'PRI' THEN 1 ELSE 0 END as is_pk
                        FROM information_schema.COLUMNS c
                        WHERE c.TABLE_SCHEMA = %s
                        ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION
                    """,
                        (target_schema,),
                    )
                    all_cols = _fetch_all(cur)
            finally:
                conn.close()

        table_filter_set = set(t.lower() for t in tables) if tables else None

        filtered_fks = []
        for fk in fks:
            p = fk["foreign_table_name"]
            c = fk["table_name"]
            if table_filter_set and (p.lower() not in table_filter_set and c.lower() not in table_filter_set):
                continue
            filtered_fks.append(fk)

        table_cols_map = {}
        for col in all_cols:
            t = col["table_name"]
            if table_filter_set and t.lower() not in table_filter_set:
                continue
            table_cols_map.setdefault(t, []).append(col)

        mermaid_lines = ["erDiagram"]
        seen_rels = set()
        for fk in filtered_fks:
            p = fk["foreign_table_name"]
            c = fk["table_name"]
            col = fk["column_name"]
            rel_key = (p, c, col)
            if rel_key not in seen_rels:
                seen_rels.add(rel_key)
                mermaid_lines.append(f'    {p} ||--o{{ {c} : "{col}"')

        fk_cols_per_table = set((fk["table_name"], fk["column_name"]) for fk in fks)

        if include_columns:
            for t_name, c_list in table_cols_map.items():
                mermaid_lines.append(f"    {t_name} {{")
                for col in c_list:
                    c_type = _clean_mermaid_type(col["data_type"])
                    c_name = col["column_name"]
                    markers = []
                    if col.get("is_pk"):
                        markers.append("PK")
                    if (t_name, c_name) in fk_cols_per_table:
                        markers.append("FK")
                    marker_str = f" {' '.join(markers)}" if markers else ""
                    mermaid_lines.append(f"        {c_type} {c_name}{marker_str}")
                mermaid_lines.append("    }")

        mermaid_str = "\n".join(mermaid_lines)
        return {
            "connection": info["name"],
            "engine": info["engine"],
            "schema": target_schema,
            "tables_count": len(table_cols_map),
            "foreign_keys_count": len(filtered_fks),
            "mermaid": mermaid_str,
            "markdown": f"```mermaid\n{mermaid_str}\n```",
        }
    except Exception as e:
        return _format_db_error(e, info.get("engine", "unknown"))


@mcp.tool()
def diff_data(
    table1: str,
    table2: Optional[str] = None,
    key_columns: Optional[List[str]] = None,
    schema1: Optional[str] = None,
    schema2: Optional[str] = None,
    connection1: Optional[str] = None,
    connection2: Optional[str] = None,
    max_differences: int = 100,
) -> Dict[str, Any]:
    """
    Compare row data between two tables (or across schemas/connections).
    Identifies rows only in source, rows only in target, and rows with modified values
    with column-by-column diffs.

    Args:
        table1: Source table name (e.g. 'materials').
        table2: Target table name. If omitted, defaults to table1 (useful for comparing across schemas/connections).
        key_columns: Primary key or unique identifier columns for matching rows. Auto-detected if omitted.
        schema1: Schema for table1 (Postgres).
        schema2: Schema for table2 (defaults to schema1 if omitted).
        connection1: Source connection name/alias.
        connection2: Target connection name/alias (defaults to connection1).
        max_differences: Maximum number of differing rows to return in details (default: 100).
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info1 = _get_connection(_resolve_conn(connection1, None))
        info2 = _get_connection(_resolve_conn(connection2 or connection1, None))
    except Exception as e:
        return _format_db_error(e, "unknown")

    t1_name = table1.strip()
    raw_t2 = table2 or table1
    t2_name = raw_t2.strip() if raw_t2 is not None else ""
    s1_name = schema1.strip() if schema1 is not None else None
    raw_s2 = schema2 or schema1
    s2_name = raw_s2.strip() if raw_s2 is not None else None

    # Fetch data from source table
    rows1 = []
    pks1 = []
    try:
        if info1["engine"] == "postgres":
            conn1 = _get_pg_client(info1)
            try:
                with conn1.cursor() as cur1:
                    res1 = _resolve_pg_table(cur1, t1_name, s1_name)
                    s1 = res1["schema"]
                    t1 = res1["table"]
                    if not key_columns:
                        cur1.execute(
                            """
                            SELECT kcu.column_name
                            FROM information_schema.table_constraints tc
                            JOIN information_schema.key_column_usage kcu ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema
                            WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = %s AND tc.table_name = %s
                        """,
                            (s1, t1),
                        )
                        pks1 = [r["column_name"] for r in cast(List[Dict[str, Any]], cur1.fetchall())]
                    cur1.execute(f'SELECT * FROM "{s1}"."{t1}" LIMIT 50000;')
                    rows1 = cast(List[Dict[str, Any]], cur1.fetchall())
            finally:
                conn1.close()
        else:
            conn1 = _get_mysql_client(info1)
            try:
                with conn1.cursor() as cur1:
                    s1 = s1_name or info1["database"]
                    t1 = t1_name
                    t1_quoted = _quote_mysql_ident(t1)
                    if not key_columns:
                        cur1.execute(f"SHOW KEYS FROM {t1_quoted} WHERE Key_name = 'PRIMARY'")
                        pks1 = [r["Column_name"] for r in cast(List[Dict[str, Any]], _fetch_all(cur1))]
                    cur1.execute(f"SELECT * FROM {t1_quoted} LIMIT 50000;")
                    rows1 = cast(List[Dict[str, Any]], _fetch_all(cur1))
            finally:
                conn1.close()
    except Exception as e:
        return _format_db_error(e, info1.get("engine", "unknown"), f"Querying {table1}")

    # Fetch data from target table
    rows2 = []
    try:
        if info2["engine"] == "postgres":
            conn2 = _get_pg_client(info2)
            try:
                with conn2.cursor() as cur2:
                    res2 = _resolve_pg_table(cur2, t2_name, s2_name)
                    s2 = res2["schema"]
                    t2 = res2["table"]
                    cur2.execute(f'SELECT * FROM "{s2}"."{t2}" LIMIT 50000;')
                    rows2 = cast(List[Dict[str, Any]], cur2.fetchall())
            finally:
                conn2.close()
        else:
            conn2 = _get_mysql_client(info2)
            try:
                with conn2.cursor() as cur2:
                    s2 = s2_name or info2["database"]
                    t2 = t2_name
                    cur2.execute(f"SELECT * FROM {_quote_mysql_ident(t2)} LIMIT 50000;")
                    rows2 = cast(List[Dict[str, Any]], cur2.fetchall())
            finally:
                conn2.close()
    except Exception as e:
        return _format_db_error(e, info2.get("engine", "unknown"), f"Querying {table2}")

    resolved_keys = key_columns or pks1
    if not resolved_keys:
        return {
            "error": True,
            "message": f"Table '{table1}' has no primary key. Please specify 'key_columns' explicitly for comparison.",
        }

    # Index by key
    map1 = {tuple(str(_serialize_db_val(r.get(k))) for k in resolved_keys): r for r in rows1}
    map2 = {tuple(str(_serialize_db_val(r.get(k))) for k in resolved_keys): r for r in rows2}

    keys1 = set(map1.keys())
    keys2 = set(map2.keys())

    missing_in_target_keys = keys1 - keys2
    missing_in_source_keys = keys2 - keys1
    common_keys = keys1 & keys2

    missing_in_target = [
        {k: _serialize_db_val(v) for k, v in map1[k].items()} for k in list(missing_in_target_keys)[:max_differences]
    ]
    missing_in_source = [
        {k: _serialize_db_val(v) for k, v in map2[k].items()} for k in list(missing_in_source_keys)[:max_differences]
    ]

    modified_rows = []
    identical_count = 0

    for k in common_keys:
        r1 = map1[k]
        r2 = map2[k]
        diffs = {}
        all_cols = set(list(r1.keys()) + list(r2.keys()))
        for col in all_cols:
            v1 = _serialize_db_val(r1.get(col))
            v2 = _serialize_db_val(r2.get(col))
            if v1 != v2:
                diffs[col] = {"source": v1, "target": v2}
        if diffs:
            if len(modified_rows) < max_differences:
                modified_rows.append({"key": list(k), "differences": diffs})
        else:
            identical_count += 1

    return {
        "source": f"{info1['name']}:{s1}.{t1}",
        "target": f"{info2['name']}:{s2}.{t2}",
        "key_columns": resolved_keys,
        "total_source_rows": len(rows1),
        "total_target_rows": len(rows2),
        "identical_rows_count": identical_count,
        "modified_rows_count": len(common_keys) - identical_count,
        "missing_in_target_count": len(missing_in_target_keys),
        "missing_in_source_count": len(missing_in_source_keys),
        "modified_rows_sample": modified_rows,
        "missing_in_target_sample": missing_in_target,
        "missing_in_source_sample": missing_in_source,
    }


@mcp.tool()
def list_slow_queries(
    limit: int = 20, min_duration_ms: float = 100.0, connection: Optional[str] = None, server: Optional[str] = None
) -> Dict[str, Any]:
    """
    Inspect slow database queries using pg_stat_statements / pg_stat_activity (PostgreSQL)
    or performance_schema / processlist (MySQL).

    Args:
        limit: Maximum number of slow queries to return (default: 20).
        min_duration_ms: Minimum execution time threshold in milliseconds (default: 100.0).
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    try:
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    has_pg_stat = False
                    try:
                        cur.execute("SELECT 1 FROM pg_extension WHERE extname = 'pg_stat_statements';")
                        has_pg_stat = bool(_fetch_one(cur))
                    except Exception:
                        pass

                    if has_pg_stat:
                        cur.execute(
                            """
                            SELECT 
                                query, 
                                calls, 
                                round(total_exec_time::numeric, 2) AS total_time_ms,
                                round(mean_exec_time::numeric, 2) AS mean_time_ms,
                                round(max_exec_time::numeric, 2) AS max_time_ms,
                                rows AS total_rows
                            FROM pg_stat_statements
                            WHERE mean_exec_time >= %s
                            ORDER BY total_exec_time DESC
                            LIMIT %s;
                        """,
                            (min_duration_ms, limit),
                        )
                        queries = _fetch_all(cur)
                        return {
                            "connection": info["name"],
                            "engine": "postgres",
                            "source": "pg_stat_statements",
                            "queries_count": len(queries),
                            "slow_queries": [
                                {
                                    "query": q["query"],
                                    "calls": q["calls"],
                                    "total_time_ms": float(q["total_time_ms"]),
                                    "mean_time_ms": float(q["mean_time_ms"]),
                                    "max_time_ms": float(q["max_time_ms"]),
                                    "rows": q["total_rows"],
                                }
                                for q in queries
                            ],
                        }
                    else:
                        cur.execute(
                            """
                            SELECT 
                                pid, 
                                usename, 
                                application_name, 
                                client_addr, 
                                state, 
                                round(extract(epoch from (now() - query_start)) * 1000) AS duration_ms, 
                                query
                            FROM pg_stat_activity
                            WHERE state != 'idle' 
                              AND pid != pg_backend_pid()
                              AND query NOT ILIKE '%%pg_stat_activity%%'
                            ORDER BY query_start ASC
                            LIMIT %s;
                        """,
                            (limit,),
                        )
                        queries = _fetch_all(cur)
                        return {
                            "connection": info["name"],
                            "engine": "postgres",
                            "source": "pg_stat_activity (active long-running)",
                            "pg_stat_statements_installed": False,
                            "hint": "Install pg_stat_statements extension (CREATE EXTENSION IF NOT EXISTS pg_stat_statements) for historical aggregated query statistics.",
                            "queries_count": len(queries),
                            "active_queries": [
                                {
                                    "pid": q["pid"],
                                    "user": q["usename"],
                                    "application": q["application_name"],
                                    "duration_ms": float(q["duration_ms"]) if q["duration_ms"] else 0,
                                    "state": q["state"],
                                    "query": q["query"],
                                }
                                for q in queries
                            ],
                        }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    try:
                        cur.execute(
                            """
                            SELECT 
                                DIGEST_TEXT AS query, 
                                COUNT_STAR AS calls, 
                                ROUND(SUM_TIMER_WAIT / 1000000000, 2) AS total_time_ms,
                                ROUND(AVG_TIMER_WAIT / 1000000000, 2) AS mean_time_ms,
                                ROUND(MAX_TIMER_WAIT / 1000000000, 2) AS max_time_ms,
                                SUM_ROWS_EXAMINED AS total_rows
                            FROM performance_schema.events_statements_summary_by_digest
                            WHERE (AVG_TIMER_WAIT / 1000000000) >= %s
                            ORDER BY SUM_TIMER_WAIT DESC
                            LIMIT %s;
                        """,
                            (min_duration_ms, limit),
                        )
                        queries = _fetch_all(cur)
                        return {
                            "connection": info["name"],
                            "engine": "mysql",
                            "source": "performance_schema",
                            "queries_count": len(queries),
                            "slow_queries": queries,
                        }
                    except Exception:
                        cur.execute("SHOW FULL PROCESSLIST;")
                        procs = _fetch_all(cur)
                        return {
                            "connection": info["name"],
                            "engine": "mysql",
                            "source": "processlist",
                            "queries_count": len(procs),
                            "active_queries": procs,
                        }
            finally:
                conn.close()
    except Exception as e:
        return _format_db_error(e, info.get("engine", "unknown"))


@mcp.tool()
def get_locks(connection: Optional[str] = None, server: Optional[str] = None) -> Dict[str, Any]:
    """
    Inspect active database locks and query blocking dependency trees.
    Reveals hanging transactions, blocking PIDs, locked tables, and lock wait times.

    Args:
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    try:
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    cur.execute("""
                        SELECT
                            blocked_locks.pid     AS blocked_pid,
                            blocked_activity.usename  AS blocked_user,
                            blocking_locks.pid    AS blocking_pid,
                            blocking_activity.usename AS blocking_user,
                            blocked_activity.query    AS blocked_statement,
                            blocking_activity.query   AS blocking_statement,
                            round(extract(epoch from (now() - blocked_activity.query_start)) * 1000) AS blocked_duration_ms
                        FROM pg_catalog.pg_locks blocked_locks
                        JOIN pg_catalog.pg_stat_activity blocked_activity ON blocked_activity.pid = blocked_locks.pid
                        JOIN pg_catalog.pg_locks blocking_locks 
                            ON blocking_locks.locktype = blocked_locks.locktype
                            AND blocking_locks.database IS NOT DISTINCT FROM blocked_locks.database
                            AND blocking_locks.relation IS NOT DISTINCT FROM blocked_locks.relation
                            AND blocking_locks.pid != blocked_locks.pid
                        JOIN pg_catalog.pg_stat_activity blocking_activity ON blocking_activity.pid = blocking_locks.pid
                        WHERE NOT blocked_locks.granted;
                    """)
                    blockings = _fetch_all(cur)

                    cur.execute("""
                        SELECT mode, locktype, count(*) as count
                        FROM pg_locks
                        GROUP BY mode, locktype
                        ORDER BY count DESC;
                    """)
                    lock_counts = _fetch_all(cur)

                    return {
                        "connection": info["name"],
                        "engine": "postgres",
                        "status": "blocking_detected" if blockings else "healthy",
                        "blocking_trees_count": len(blockings),
                        "blocking_trees": [
                            {
                                "blocked_pid": b["blocked_pid"],
                                "blocked_user": b["blocked_user"],
                                "blocking_pid": b["blocking_pid"],
                                "blocking_user": b["blocking_user"],
                                "blocked_statement": b["blocked_statement"][:200] if b["blocked_statement"] else None,
                                "blocking_statement": b["blocking_statement"][:200]
                                if b["blocking_statement"]
                                else None,
                                "blocked_duration_ms": float(b["blocked_duration_ms"])
                                if b["blocked_duration_ms"]
                                else 0,
                                "kill_command": f"SELECT pg_terminate_backend({b['blocking_pid']});",
                            }
                            for b in blockings
                        ],
                        "active_locks_summary": [
                            {"lock_type": l["locktype"], "mode": l["mode"], "count": l["count"]} for l in lock_counts
                        ],
                    }
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    try:
                        cur.execute("""
                            SELECT 
                                r.trx_id waiting_trx_id, 
                                r.trx_mysql_thread_id waiting_thread, 
                                r.trx_query waiting_query,
                                b.trx_id blocking_trx_id, 
                                b.trx_mysql_thread_id blocking_thread, 
                                b.trx_query blocking_query
                            FROM performance_schema.data_lock_waits w
                            JOIN performance_schema.data_locks b ON b.ENGINE_LOCK_ID = w.BLOCKING_ENGINE_LOCK_ID
                            JOIN performance_schema.data_locks r ON r.ENGINE_LOCK_ID = w.REQUESTING_ENGINE_LOCK_ID;
                        """)
                        blocks = _fetch_all(cur)
                        return {
                            "connection": info["name"],
                            "engine": "mysql",
                            "blocking_count": len(blocks),
                            "blocking_trees": blocks,
                        }
                    except Exception:
                        return {
                            "connection": info["name"],
                            "engine": "mysql",
                            "blocking_count": 0,
                            "message": "No lock contention detected.",
                        }
            finally:
                conn.close()
    except Exception as e:
        return _format_db_error(e, info.get("engine", "unknown"))


@mcp.tool()
def export_table(
    table_or_query: str,
    output_path: str,
    format: str = "csv",
    is_query: bool = False,
    schema: Optional[str] = None,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Export an entire table or SQL query result directly to a file (CSV, JSON, or TSV) on disk.
    Executes in streaming batches without loading intermediate records into LLM context.

    Args:
        table_or_query: Table name (e.g. 'materials') or raw SQL query if is_query=True.
        output_path: Destination file path (e.g. 'exports/materials.csv').
        format: Export format: 'csv', 'json', or 'tsv' (default: 'csv').
        is_query: Set to True if table_or_query is a custom SQL SELECT statement.
        schema: Optional schema name if exporting a table in PostgreSQL.
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    target_file = Path(output_path).resolve()
    target_file.parent.mkdir(parents=True, exist_ok=True)

    fmt = format.lower().strip()
    if fmt not in ("csv", "json", "tsv"):
        return {"error": True, "message": f"Unsupported format '{format}'. Use 'csv', 'json', or 'tsv'."}

    try:
        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                with conn.cursor() as cur:
                    if is_query:
                        sql = table_or_query
                    else:
                        resolved = _resolve_pg_table(cur, table_or_query, schema)
                        sql = f'SELECT * FROM "{resolved["schema"]}"."{resolved["table"]}";'

                    cur.execute(sql)
                    col_names = [d[0] for d in cur.description] if cur.description else []

                    rows_count = 0
                    if fmt == "json":
                        with open(target_file, "w", encoding="utf-8") as f:
                            f.write("[\n")
                            first = True
                            while True:
                                batch = cur.fetchmany(2000)
                                if not batch:
                                    break
                                for row in batch:
                                    rows_count += 1
                                    d = {c: _serialize_db_val(row[c]) for c in col_names}
                                    if not first:
                                        f.write(",\n")
                                    f.write("  " + json.dumps(d))
                                    first = False
                            f.write("\n]\n")
                    else:
                        delim = "\t" if fmt == "tsv" else ","
                        with open(target_file, "w", newline="", encoding="utf-8") as f:
                            writer = csv.writer(f, delimiter=delim)
                            writer.writerow(col_names)
                            while True:
                                batch = cur.fetchmany(2000)
                                if not batch:
                                    break
                                for row in batch:
                                    rows_count += 1
                                    writer.writerow([_serialize_db_val(row[c]) for c in col_names])
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                with conn.cursor() as cur:
                    sql = table_or_query if is_query else f"SELECT * FROM {_quote_mysql_table(table_or_query)};"
                    cur.execute(sql)
                    col_names = [d[0] for d in cur.description] if cur.description else []

                    rows_count = 0
                    if fmt == "json":
                        with open(target_file, "w", encoding="utf-8") as f:
                            f.write("[\n")
                            first = True
                            while True:
                                batch = cur.fetchmany(2000)
                                if not batch:
                                    break
                                for row in batch:
                                    rows_count += 1
                                    d = {c: _serialize_db_val(row[c]) for c in col_names}
                                    if not first:
                                        f.write(",\n")
                                    f.write("  " + json.dumps(d))
                                    first = False
                            f.write("\n]\n")
                    else:
                        delim = "\t" if fmt == "tsv" else ","
                        with open(target_file, "w", newline="", encoding="utf-8") as f:
                            writer = csv.writer(f, delimiter=delim)
                            writer.writerow(col_names)
                            while True:
                                batch = cur.fetchmany(2000)
                                if not batch:
                                    break
                                for row in batch:
                                    rows_count += 1
                                    writer.writerow([_serialize_db_val(row[c]) for c in col_names])
            finally:
                conn.close()

        return {
            "status": "success",
            "output_path": str(target_file),
            "rows_exported": rows_count,
            "columns": col_names,
            "file_size_bytes": target_file.stat().st_size,
        }
    except Exception as e:
        return _format_db_error(e, info.get("engine", "unknown") if (info is not None) else "unknown", table_or_query)


@mcp.tool()
def import_csv(
    table_name: str,
    csv_path: str,
    delimiter: str = ",",
    schema: Optional[str] = None,
    if_exists: str = "append",
    on_conflict: str = "error",
    batch_size: int = 1000,
    dry_run: bool = False,
    connection: Optional[str] = None,
    server: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Bulk import a CSV file directly into a database table with batching and transaction safety.
    Supports dry-run validation (checks all rows against constraints, then safely rolls back).

    Args:
        table_name: Destination database table name.
        csv_path: Path to the source CSV file.
        delimiter: CSV delimiter character (default: ',').
        schema: Target schema name (PostgreSQL).
        if_exists: 'append' to insert rows, or 'truncate' to clear table before inserting.
        on_conflict: 'error' (fail on unique constraint violation) or 'ignore' (skip conflicting rows).
        batch_size: Batch size for chunked INSERT execution (default: 1000).
        dry_run: If True, executes the entire insert inside a transaction and rolls back (validates syntax & constraints).
        connection: Optional database connection alias or URL. Omit to use the active connection from use_database (or session manage_context); passing a value overrides it for this call only without changing the active connection.
        server: Optional server or connection alias.
    """
    info: Optional[Dict[str, Any]] = None
    try:
        info = _get_connection(_resolve_conn(connection, server))
    except Exception as e:
        return _format_db_error(e, "unknown")

    src_file = Path(csv_path).resolve()
    if not src_file.exists():
        return {"error": True, "message": f"CSV file not found: {csv_path}"}

    try:
        with open(src_file, "r", encoding="utf-8") as f:
            reader = csv.reader(f, delimiter=delimiter)
            headers = next(reader, None)
            if not headers:
                return {"error": True, "message": "CSV file is empty or missing headers."}
            rows = [r for r in reader if any(r)]

        if not rows:
            return {"status": "success", "message": "CSV contained headers but no data rows.", "rows_inserted": 0}

        quoted_cols = ", ".join(f'"{h.strip()}"' for h in headers)

        if info["engine"] == "postgres":
            conn = _get_pg_client(info)
            try:
                conn.autocommit = False
                with conn.cursor() as cur:
                    resolved = _resolve_pg_table(cur, table_name, schema)
                    full_tbl = f'"{resolved["schema"]}"."{resolved["table"]}"'

                    if if_exists.lower() == "truncate" and not dry_run:
                        cur.execute(f"TRUNCATE TABLE {full_tbl} CASCADE;")

                    placeholders = ", ".join(["%s"] * len(headers))
                    conflict_clause = " ON CONFLICT DO NOTHING" if on_conflict.lower() == "ignore" else ""
                    insert_sql = f"INSERT INTO {full_tbl} ({quoted_cols}) VALUES ({placeholders}){conflict_clause}"

                    cleaned_rows = [
                        [None if (val is None or (isinstance(val, str) and val.strip() == "")) else val for val in row]
                        for row in rows
                    ]

                    from psycopg2.extras import execute_batch

                    execute_batch(cur, insert_sql, cleaned_rows, page_size=batch_size)

                    if dry_run:
                        conn.rollback()
                        return {
                            "status": "dry_run_success",
                            "message": f"Dry-run simulation succeeded! {len(cleaned_rows)} rows validated against table {full_tbl} constraints without committing.",
                            "table": full_tbl,
                            "rows_validated": len(cleaned_rows),
                            "columns": headers,
                            "dry_run": True,
                        }
                    else:
                        conn.commit()
                        return {
                            "status": "success",
                            "message": f"Successfully inserted {len(cleaned_rows)} rows into {full_tbl}.",
                            "table": full_tbl,
                            "rows_inserted": len(cleaned_rows),
                            "columns": headers,
                            "dry_run": False,
                        }
            except Exception as e:
                conn.rollback()
                return _format_db_error(e, "postgres", f"INSERT INTO {table_name}")
            finally:
                conn.close()
        else:
            conn = _get_mysql_client(info)
            try:
                conn.autocommit(False)
                with conn.cursor() as cur:
                    t = table_name.strip()
                    t_quoted = _quote_mysql_table(t)
                    if if_exists.lower() == "truncate" and not dry_run:
                        cur.execute(f"TRUNCATE TABLE {t_quoted};")

                    mysql_cols = ", ".join(_quote_mysql_ident(h.strip()) for h in headers)
                    placeholders = ", ".join(["%s"] * len(headers))
                    verb = "INSERT IGNORE INTO" if on_conflict.lower() == "ignore" else "INSERT INTO"
                    insert_sql = f"{verb} {t_quoted} ({mysql_cols}) VALUES ({placeholders})"

                    cleaned_rows = [
                        [None if (val is None or (isinstance(val, str) and val.strip() == "")) else val for val in row]
                        for row in rows
                    ]

                    cur.executemany(insert_sql, cleaned_rows)

                    if dry_run:
                        conn.rollback()
                        return {
                            "status": "dry_run_success",
                            "message": f"Dry-run simulation succeeded! {len(cleaned_rows)} rows validated without committing.",
                            "table": t,
                            "rows_validated": len(cleaned_rows),
                            "columns": headers,
                            "dry_run": True,
                        }
                    else:
                        conn.commit()
                        return {
                            "status": "success",
                            "message": f"Successfully inserted {len(cleaned_rows)} rows into `{t}`.",
                            "table": t,
                            "rows_inserted": len(cleaned_rows),
                            "columns": headers,
                            "dry_run": False,
                        }
            except Exception as e:
                conn.rollback()
                return _format_db_error(e, "mysql", f"INSERT INTO {table_name}")
            finally:
                conn.close()
    except Exception as e:
        return _format_db_error(e, info.get("engine", "unknown"))


def main():
    mcp.run()


if __name__ == "__main__":
    main()
