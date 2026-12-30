"""
Strict read-only SQL authorization and database-boundary enforcement for excel-db.

Enforces read-only access in two layers:
1. Pre-flight SQL lexer/token validation (strips comments/literals, blocks multi-statements,
   CTE mutations, DDL/DML/DCL, ATTACH/DETACH, PRAGMA, extension loading, file I/O, locking,
   and enforces a default-deny function execution allowlist per dialect).
2. Database-engine execution-boundary enforcement:
   - SQLite: PRAGMA query_only = ON + sqlite3.set_authorizer allowlist (fail-closed)
   - PostgreSQL: SET TRANSACTION READ ONLY + verify SHOW transaction_read_only == 'on'
   - MySQL / MariaDB: START TRANSACTION READ ONLY (fallback SET TRANSACTION READ ONLY)
   - Unknown dialects: fail closed (PermissionError)

Function Execution Policy (default-deny):
- SQLite: only bare function names in _SQLITE_ALLOWED_FUNCTIONS; all schema-qualified
  and custom/unlisted functions are rejected at both pre-flight and sqlite3.set_authorizer.
- PostgreSQL: requires canonical `pg_catalog.<fn>` qualification for ALL callable
  functions in _POSTGRES_ALLOWED_FUNCTIONS (unqualified calls such as `count(*)` are
  rejected to prevent search_path / overload-resolution attacks, while SQL grammar
  constructs such as COALESCE/NULLIF/GREATEST/LEAST/CAST/EXTRACT/SUBSTRING/TRIM/POSITION
  remain unqualified). All non-pg_catalog schemas (e.g. public.*), 3-part names, and
  custom/unlisted functions are rejected.
- MySQL / MariaDB: only bare function names in _MYSQL_ALLOWED_FUNCTIONS; all
  schema-qualified and custom/unlisted functions are rejected.
- Unspecified/unknown dialect in pre-flight validation: only bare function names in the
  strict intersection of all three allowlists.

PostgreSQL Type, Operator & search_path Policy:
- Cast types (`CAST(expr AS type)` and `expr::type`) and typed string literals
  (`<type> 'value'`) must be on _POSTGRES_ALLOWED_CAST_TYPES (optionally qualified
  with `pg_catalog.` only). User-defined, schema-qualified (non-pg_catalog), quoted
  non-canonical/multi-word, and `reg*` OID-lookup types are rejected.
- PostgreSQL identifier case-folding is enforced accurately: unquoted identifiers fold
  to lowercase (`INT4`, `PG_CATALOG.COUNT`), while quoted identifiers are
  case-sensitive and must exactly match canonical lowercase built-ins (e.g. `"int4"`,
  `"pg_catalog"."count"`; `"INT4"`, `"PG_CATALOG"`, `"COUNT"` are rejected).
- `OPERATOR(...)` and non-standard symbolic operators are rejected.
- At execution time, _enforce_pg_safe_search_path() sets a transaction-local
  `search_path` with `pg_catalog` strictly first (preserving existing non-catalog
  table schemas after `pg_catalog`, with `pg_temp` last) via `pg_catalog.set_config`,
  and verifies `pg_catalog.current_schemas(true)[1] == 'pg_catalog'`.
- Note: `SET TRANSACTION READ ONLY` alone does NOT prevent function, type, or
  operator resolution attacks.

Compatibility notes & defense in depth:
- PostgreSQL queries calling built-in functions (e.g. `count(*)`, `sum(x)`,
  `date_trunc(...)`) must qualify them as `pg_catalog.count(*)`, `pg_catalog.sum(x)`,
  `pg_catalog.date_trunc(...)`. Unqualified table names (`FROM items`) continue to
  work via the preserved table schemas in the transaction-local `search_path`.
- Custom user-defined functions, types, operators, extension functions, and
  non-catalog schema-qualified functions are intentionally blocked by default.
- For environments that require custom read-only database functions, enforce least
  privilege at the database server as defense in depth using a dedicated read-only role
  with explicit SELECT grants and restricted function EXECUTE privileges.
"""

import re
import sqlite3
from dataclasses import dataclass
from typing import Any, List, Optional, Set, Tuple

import pandas as pd
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

_ALLOWED_SQLITE_FIRST_WORDS: Set[str] = {"SELECT", "WITH", "EXPLAIN", "VALUES"}
_ALLOWED_SERVER_FIRST_WORDS: Set[str] = {"SELECT", "WITH", "EXPLAIN", "VALUES", "SHOW", "DESCRIBE", "DESC"}

_DISALLOWED_KEYWORDS: Set[str] = {
    # Mutating DML / DDL / DCL / Transaction control
    "UPDATE",
    "DELETE",
    "INSERT",
    "REPLACE",
    "UPSERT",
    "MERGE",
    "DROP",
    "CREATE",
    "ALTER",
    "TRUNCATE",
    "GRANT",
    "REVOKE",
    "SET",
    "CALL",
    "EXEC",
    "EXECUTE",
    "RENAME",
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SAVEPOINT",
    "RELEASE",
    # SQLite / database attachment & maintenance
    "ATTACH",
    "DETACH",
    "PRAGMA",
    "VACUUM",
    "REINDEX",
    "ANALYZE",
    # File exports, imports, and writes
    "OUTFILE",
    "DUMPFILE",
    "INTO",
    "COPY",
    "LOAD",
    "IMPORT",
    "EXPORT",
}

# Explicit dangerous/side-effect function names checked on ALL function calls
# (unquoted, quoted, mixed-case, whitespace/comment-separated, or schema-qualified).
_DISALLOWED_FUNCTIONS: Set[str] = {
    # SQLite filesystem / extension / dynamic execution
    "load_extension",
    "fts3_tokenizer",
    "readfile",
    "writefile",
    "edit",
    "sqlar_compress",
    "sqlar_uncompress",
    "sqlite_compileoption_get",
    "sqlite_compileoption_used",
    "sqlite_source_id",
    "eval",
    # PostgreSQL filesystem / large objects / XML export / remote / config / sequences / sleep / locks / admin
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_ls_logdir",
    "pg_ls_waldir",
    "pg_ls_tmpdir",
    "pg_ls_archive_statusdir",
    "pg_stat_file",
    "pg_sleep",
    "pg_sleep_for",
    "pg_sleep_until",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "pg_reload_conf",
    "pg_rotate_logfile",
    "pg_switch_wal",
    "pg_create_restore_point",
    "pg_export_snapshot",
    "pg_advisory_lock",
    "pg_advisory_lock_shared",
    "pg_advisory_xact_lock",
    "pg_advisory_xact_lock_shared",
    "pg_try_advisory_lock",
    "pg_try_advisory_lock_shared",
    "pg_try_advisory_xact_lock",
    "pg_try_advisory_xact_lock_shared",
    "pg_advisory_unlock",
    "pg_advisory_unlock_all",
    "lo_export",
    "lo_import",
    "lo_get",
    "lo_put",
    "lo_creat",
    "lo_create",
    "lo_unlink",
    "lo_open",
    "lo_write",
    "lo_from_bytea",
    "dblink",
    "dblink_exec",
    "dblink_connect",
    "dblink_connect_u",
    "dblink_open",
    "dblink_send_query",
    "query_to_xml",
    "query_to_xmlschema",
    "query_to_xml_and_xmlschema",
    "table_to_xml",
    "table_to_xmlschema",
    "table_to_xml_and_xmlschema",
    "database_to_xml",
    "database_to_xmlschema",
    "database_to_xml_and_xmlschema",
    "schema_to_xml",
    "schema_to_xmlschema",
    "schema_to_xml_and_xmlschema",
    "set_config",
    "nextval",
    "setval",
    "currval",
    "lastval",
    # MySQL filesystem / locking / sleep / UDF
    "load_file",
    "get_lock",
    "release_lock",
    "release_all_locks",
    "is_free_lock",
    "is_used_lock",
    "sleep",
    "benchmark",
    "sys_exec",
    "sys_eval",
    "sys_get",
}

_DISALLOWED_FUNCTION_PREFIXES: Tuple[str, ...] = (
    "pg_read_",
    "pg_ls_",
    "pg_write_",
    "pg_advisory_",
    "pg_try_advisory_",
    "pg_sleep",
    "pg_terminate_",
    "pg_cancel_",
    "pg_reload_",
    "pg_rotate_",
    "pg_create_",
    "pg_drop_",
    "pg_switch_",
    "pg_execute_",
    "pg_copy_",
    "lo_",
    "dblink",
)

# Conservative SQLite safe-function allowlist enforced by sqlite3.set_authorizer.
# Any function NOT listed here (including load_extension, readfile, writefile,
# fts3_tokenizer, or any custom registered Python UDF) is denied at the DB boundary.
_SQLITE_ALLOWED_FUNCTIONS: Set[str] = {
    # Aggregates
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "total",
    "group_concat",
    "string_agg",
    # Scalar, string, comparison, and math
    "abs",
    "round",
    "coalesce",
    "ifnull",
    "nullif",
    "iif",
    "typeof",
    "length",
    "octet_length",
    "lower",
    "upper",
    "substr",
    "substring",
    "trim",
    "ltrim",
    "rtrim",
    "replace",
    "instr",
    "printf",
    "format",
    "hex",
    "unhex",
    "unicode",
    "char",
    "quote",
    "glob",
    "like",
    "likely",
    "unlikely",
    "likelihood",
    "concat",
    "concat_ws",
    "sign",
    "mod",
    "pow",
    "power",
    "sqrt",
    "ceil",
    "ceiling",
    "floor",
    "trunc",
    "ln",
    "log",
    "log2",
    "log10",
    "exp",
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "pi",
    "radians",
    "degrees",
    "zeroblob",
    # Date / time
    "date",
    "time",
    "datetime",
    "julianday",
    "unixepoch",
    "strftime",
    "timediff",
    # Window functions
    "row_number",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "nth_value",
    # Read-only JSON helpers & operators
    "json",
    "json_array",
    "json_array_length",
    "json_extract",
    "json_object",
    "json_type",
    "json_valid",
    "json_quote",
    "json_group_array",
    "json_group_object",
    "json_each",
    "json_tree",
    "->",
    "->>",
}

# Conservative PostgreSQL safe built-in function allowlist (default-deny).
# Intentionally excludes filesystem, advisory-lock, sleep, backend-control,
# large-object, dblink, XML-export, config/session, sequence, and custom functions.
_POSTGRES_ALLOWED_FUNCTIONS: Set[str] = {
    # Aggregates & statistical
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "bool_and",
    "bool_or",
    "every",
    "bit_and",
    "bit_or",
    "bit_xor",
    "string_agg",
    "array_agg",
    "json_agg",
    "jsonb_agg",
    "json_object_agg",
    "jsonb_object_agg",
    "stddev",
    "stddev_pop",
    "stddev_samp",
    "variance",
    "var_pop",
    "var_samp",
    "covar_pop",
    "covar_samp",
    "corr",
    "percentile_cont",
    "percentile_disc",
    "mode",
    "range_agg",
    "range_intersect_agg",
    # Window functions
    "row_number",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "nth_value",
    # Conditional, comparison, and type conversion
    "coalesce",
    "nullif",
    "greatest",
    "least",
    "to_char",
    "to_date",
    "to_number",
    "to_timestamp",
    # Math
    "abs",
    "cbrt",
    "ceil",
    "ceiling",
    "degrees",
    "div",
    "exp",
    "floor",
    "gcd",
    "lcm",
    "ln",
    "log",
    "log10",
    "mod",
    "pi",
    "pow",
    "power",
    "radians",
    "round",
    "scale",
    "sign",
    "sqrt",
    "trunc",
    "width_bucket",
    "sin",
    "cos",
    "tan",
    "asin",
    "acos",
    "atan",
    "atan2",
    "sinh",
    "cosh",
    "tanh",
    # String
    "ascii",
    "bit_length",
    "btrim",
    "char_length",
    "character_length",
    "chr",
    "concat",
    "concat_ws",
    "format",
    "initcap",
    "left",
    "length",
    "lower",
    "lpad",
    "ltrim",
    "md5",
    "octet_length",
    "overlay",
    "position",
    "repeat",
    "replace",
    "reverse",
    "right",
    "rpad",
    "rtrim",
    "split_part",
    "starts_with",
    "strpos",
    "substr",
    "substring",
    "translate",
    "trim",
    "upper",
    "quote_literal",
    "quote_nullable",
    "encode",
    "decode",
    "regexp_match",
    "regexp_matches",
    "regexp_replace",
    "regexp_split_to_array",
    "regexp_split_to_table",
    "regexp_count",
    "regexp_instr",
    "regexp_like",
    "regexp_substr",
    # Date / time
    "age",
    "clock_timestamp",
    "date_bin",
    "date_part",
    "date_trunc",
    "isfinite",
    "justify_days",
    "justify_hours",
    "justify_interval",
    "make_date",
    "make_interval",
    "make_time",
    "make_timestamp",
    "make_timestamptz",
    "now",
    "statement_timestamp",
    "transaction_timestamp",
    "to_hex",
    # Arrays
    "array_append",
    "array_cat",
    "array_dims",
    "array_length",
    "array_lower",
    "array_ndims",
    "array_position",
    "array_positions",
    "array_prepend",
    "array_remove",
    "array_replace",
    "array_to_string",
    "array_upper",
    "cardinality",
    "string_to_array",
    "unnest",
    "generate_series",
    # JSON / JSONB (pure read-only inspection & shaping)
    "to_json",
    "to_jsonb",
    "json_array_length",
    "jsonb_array_length",
    "json_each",
    "jsonb_each",
    "json_each_text",
    "jsonb_each_text",
    "json_extract_path",
    "jsonb_extract_path",
    "json_extract_path_text",
    "jsonb_extract_path_text",
    "json_object_keys",
    "jsonb_object_keys",
    "json_typeof",
    "jsonb_typeof",
    "json_build_array",
    "jsonb_build_array",
    "json_build_object",
    "jsonb_build_object",
    "json_array_elements",
    "jsonb_array_elements",
    "json_array_elements_text",
    "jsonb_array_elements_text",
    "json_pretty",
    "jsonb_pretty",
    "json_strip_nulls",
    "jsonb_strip_nulls",
    "jsonb_path_exists",
    "jsonb_path_match",
    "jsonb_path_query",
    "jsonb_path_query_array",
    "jsonb_path_query_first",
    "row_to_json",
}

# Conservative MySQL / MariaDB safe built-in function allowlist (default-deny).
# Intentionally excludes load_file, get_lock/release_lock, sleep, benchmark,
# sys_exec/sys_eval/sys_get, connection/user info helpers, and custom UDFs.
_MYSQL_ALLOWED_FUNCTIONS: Set[str] = {
    # Aggregates
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "group_concat",
    "bit_and",
    "bit_or",
    "bit_xor",
    "std",
    "stddev",
    "stddev_pop",
    "stddev_samp",
    "variance",
    "var_pop",
    "var_samp",
    "json_arrayagg",
    "json_objectagg",
    # Window functions
    "row_number",
    "rank",
    "dense_rank",
    "percent_rank",
    "cume_dist",
    "ntile",
    "lag",
    "lead",
    "first_value",
    "last_value",
    "nth_value",
    # Conditional, comparison, and conversion
    "coalesce",
    "ifnull",
    "nullif",
    "if",
    "greatest",
    "least",
    "convert",
    "format",
    # Math
    "abs",
    "acos",
    "asin",
    "atan",
    "atan2",
    "ceil",
    "ceiling",
    "cos",
    "cot",
    "degrees",
    "exp",
    "floor",
    "ln",
    "log",
    "log2",
    "log10",
    "mod",
    "pi",
    "pow",
    "power",
    "radians",
    "round",
    "sign",
    "sin",
    "sqrt",
    "tan",
    "truncate",
    # String
    "ascii",
    "bit_length",
    "char",
    "char_length",
    "character_length",
    "concat",
    "concat_ws",
    "elt",
    "field",
    "find_in_set",
    "hex",
    "unhex",
    "instr",
    "lcase",
    "left",
    "length",
    "locate",
    "lower",
    "lpad",
    "ltrim",
    "mid",
    "octet_length",
    "ord",
    "position",
    "repeat",
    "replace",
    "reverse",
    "right",
    "rpad",
    "rtrim",
    "space",
    "strcmp",
    "substr",
    "substring",
    "substring_index",
    "trim",
    "ucase",
    "upper",
    "regexp_like",
    "regexp_instr",
    "regexp_replace",
    "regexp_substr",
    # Date / time
    "adddate",
    "addtime",
    "curdate",
    "current_date",
    "current_time",
    "current_timestamp",
    "curtime",
    "date",
    "date_add",
    "date_format",
    "date_sub",
    "datediff",
    "day",
    "dayname",
    "dayofmonth",
    "dayofweek",
    "dayofyear",
    "from_days",
    "from_unixtime",
    "hour",
    "last_day",
    "makedate",
    "maketime",
    "microsecond",
    "minute",
    "month",
    "monthname",
    "now",
    "period_add",
    "period_diff",
    "quarter",
    "sec_to_time",
    "second",
    "str_to_date",
    "subdate",
    "subtime",
    "time",
    "time_format",
    "time_to_sec",
    "timediff",
    "timestamp",
    "timestampadd",
    "timestampdiff",
    "to_days",
    "to_seconds",
    "unix_timestamp",
    "utc_date",
    "utc_time",
    "utc_timestamp",
    "week",
    "weekday",
    "weekofyear",
    "year",
    "yearweek",
    # JSON (read-only helpers)
    "json_array",
    "json_object",
    "json_extract",
    "json_unquote",
    "json_contains",
    "json_contains_path",
    "json_depth",
    "json_keys",
    "json_length",
    "json_pretty",
    "json_quote",
    "json_search",
    "json_type",
    "json_valid",
    "json_value",
}

_INTERSECTION_ALLOWED_FUNCTIONS: Set[str] = (
    _SQLITE_ALLOWED_FUNCTIONS & _POSTGRES_ALLOWED_FUNCTIONS & _MYSQL_ALLOWED_FUNCTIONS
)

# Unquoted SQL syntax keywords that may legitimately precede '(' without invoking a function.
# Quoted forms (e.g. "exists"(1), "values"(1)) and dotted forms (e.g. public.exists(1))
# are NEVER exempted and must pass the dialect function allowlist.
_SQL_SYNTAX_KEYWORDS_BEFORE_LPAREN: Set[str] = {
    "ALL",
    "AND",
    "ANY",
    "AS",
    "BETWEEN",
    "CASE",
    "CAST",
    "CUBE",
    "ELSE",
    "ESCAPE",
    "EXCEPT",
    "EXISTS",
    "EXPLAIN",
    "EXTRACT",
    "FILTER",
    "FROM",
    "GROUP",
    "HAVING",
    "ILIKE",
    "IN",
    "INTERSECT",
    "JOIN",
    "LATERAL",
    "LIKE",
    "NOT",
    "ON",
    "OR",
    "OVER",
    "OVERLAY",
    "PARTITION",
    "POSITION",
    "ROLLUP",
    "SELECT",
    "SETS",
    "SIMILAR",
    "SOME",
    "SUBSTRING",
    "THEN",
    "TRIM",
    "UNION",
    "USING",
    "VALUES",
    "WHEN",
    "WHERE",
    "WITH",
}

# Unquoted SQL type names permitted with modifier parentheses strictly after AS or '::'
# (e.g. CAST(x AS NUMERIC(10, 2)), x::varchar(50), CAST(x AS CHARACTER VARYING(50))).
_SQL_TYPE_NAMES_WITH_ARGS: Set[str] = {
    "BINARY",
    "BIT",
    "CHAR",
    "CHARACTER",
    "DATETIME",
    "DEC",
    "DECFLOAT",
    "DECIMAL",
    "DOUBLE",
    "FIXED",
    "FLOAT",
    "INTERVAL",
    "NCHAR",
    "NUMERIC",
    "NVARCHAR",
    "TIME",
    "TIMESTAMP",
    "TIMESTAMPTZ",
    "TIMETZ",
    "VARBINARY",
    "VARBIT",
    "VARCHAR",
    "VARYING",
}

# Unquoted PostgreSQL SQL grammar constructs that look like function calls but are
# parsed directly in gram.y (NOT pg_proc lookups) and cannot be schema-qualified.
_POSTGRES_SYNTAX_CONSTRUCTS_BEFORE_LPAREN: Set[str] = {
    "COALESCE",
    "GREATEST",
    "LEAST",
    "NULLIF",
}

# Explicit allowlist of safe PostgreSQL built-in cast / typed-literal types.
# Intentionally excludes user-defined types, domain/extension types, xml, and
# reg* OID-lookup types (regclass, regproc, regtype, regoper, regrole, etc.).
_POSTGRES_ALLOWED_CAST_TYPES: Set[str] = {
    # Numeric
    "bigint",
    "int8",
    "integer",
    "int",
    "int4",
    "smallint",
    "int2",
    "decimal",
    "numeric",
    "real",
    "float4",
    "double precision",
    "float8",
    "float",
    # Boolean
    "boolean",
    "bool",
    # Character
    "char",
    "char varying",
    "character",
    "character varying",
    "varchar",
    "bpchar",
    "text",
    "name",
    # Binary
    "bytea",
    # Bit strings
    "bit",
    "bit varying",
    "varbit",
    # Date / time
    "date",
    "time",
    "timetz",
    "time with time zone",
    "time without time zone",
    "timestamp",
    "timestamptz",
    "timestamp with time zone",
    "timestamp without time zone",
    "interval",
    # Structured / identifier
    "json",
    "jsonb",
    "uuid",
}

# Single-token PostgreSQL built-in types (multi-word SQL syntax such as
# "double precision" or "timestamp with time zone" is NEVER valid when quoted).
_POSTGRES_ALLOWED_SINGLE_CAST_TYPES: Set[str] = {
    t for t in _POSTGRES_ALLOWED_CAST_TYPES if " " not in t
}

# Unquoted SQL keywords that may legitimately precede a single-quoted string literal
# in PostgreSQL without forming a `<type> 'value'` typed-literal cast.
_POSTGRES_KEYWORDS_BEFORE_LITERAL: Set[str] = {
    "AND",
    "AS",
    "AT",
    "B",
    "BETWEEN",
    "BOTH",
    "BY",
    "CASE",
    "COLLATE",
    "E",
    "ELSE",
    "END",
    "ESCAPE",
    "FILTER",
    "FOR",
    "FROM",
    "HAVING",
    "ILIKE",
    "IN",
    "IS",
    "LEADING",
    "LIKE",
    "N",
    "NOT",
    "ON",
    "OR",
    "SELECT",
    "SIMILAR",
    "THEN",
    "TO",
    "TRAILING",
    "USING",
    "VALUES",
    "WHEN",
    "WHERE",
    "ZONE",
    "X",
}

# Built-in PostgreSQL symbolic operators permitted in read-only queries.
# Arbitrary custom symbolic operators (e.g. @@@, #@# , ~~~, <==>) are rejected.
_POSTGRES_ALLOWED_OPERATORS: Set[str] = {
    "+",
    "-",
    "*",
    "/",
    "%",
    "^",
    "=",
    "<>",
    "!=",
    "<",
    ">",
    "<=",
    ">=",
    "||",
    "->",
    "->>",
    "#>",
    "#>>",
    "@>",
    "<@",
    "&&",
    "~",
    "~*",
    "!~",
    "!~*",
    "?",
    "?|",
    "?&",
    "::",
    ":=",
    "=>",
}

_POSTGRES_OP_CHARS: Set[str] = set("+-*/<>=~!@#%^&|`?")
_POSTGRES_CUSTOM_OP_TRIGGER_CHARS: Set[str] = set("~!@#^&|`?%")

# SQLite authorizer action codes permitted for read-only analytical queries.
_SQLITE_SELECT = getattr(sqlite3, "SQLITE_SELECT", 21)
_SQLITE_READ = getattr(sqlite3, "SQLITE_READ", 20)
_SQLITE_FUNCTION = getattr(sqlite3, "SQLITE_FUNCTION", 31)
_SQLITE_RECURSIVE = getattr(sqlite3, "SQLITE_RECURSIVE", 33)
_SQLITE_OK = getattr(sqlite3, "SQLITE_OK", 0)
_SQLITE_DENY = getattr(sqlite3, "SQLITE_DENY", 1)


@dataclass(frozen=True)
class _SqlToken:
    kind: str  # "WORD", "IDENT", "LPAREN", "DOT", "SEMI", "OTHER"
    value: str
    quoted: bool = False
    start: int = -1
    end: int = -1


class ReadOnlySQLViolation(PermissionError):
    """Raised when a SQL query violates the read-only execution contract."""


def _normalize_dialect_name(dialect: Optional[str]) -> str:
    raw = (dialect or "").lower().strip()
    if raw in ("postgres", "postgresql", "psycopg2", "psycopg"):
        return "postgresql"
    if raw in ("mysql", "mariadb", "pymysql"):
        return "mysql"
    if raw in ("sqlite", "sqlite3", "pysqlite"):
        return "sqlite"
    return raw


def _get_allowed_functions_for_dialect(norm_dialect: str) -> Set[str]:
    """Return the default-deny function allowlist for a normalized SQL dialect."""
    if norm_dialect == "sqlite":
        return _SQLITE_ALLOWED_FUNCTIONS
    if norm_dialect == "postgresql":
        return _POSTGRES_ALLOWED_FUNCTIONS
    if norm_dialect == "mysql":
        return _MYSQL_ALLOWED_FUNCTIONS
    return _INTERSECTION_ALLOWED_FUNCTIONS


def _find_matching_rparen(stmt: List[_SqlToken], lparen_idx: int) -> Optional[int]:
    """Return the index of the matching ')' token for stmt[lparen_idx], or None if unbalanced."""
    depth = 0
    for idx in range(lparen_idx, len(stmt)):
        tok = stmt[idx]
        if tok.kind == "LPAREN":
            depth += 1
        elif tok.kind == "OTHER" and tok.value == ")":
            depth -= 1
            if depth == 0:
                return idx
    return None


def _find_cte_column_list_indices(stmt: List[_SqlToken]) -> Set[int]:
    """
    Identify exact token indices of CTE names followed by a column list header
    in a leading WITH [RECURSIVE] clause, e.g. `WITH cte(a, b) AS (...)`.
    Does NOT exempt anything inside CTE bodies or the main SELECT statement.
    """
    exempt: Set[int] = set()
    if not stmt or stmt[0].kind != "WORD" or stmt[0].value.upper() != "WITH":
        return exempt

    pos = 1
    if pos < len(stmt) and stmt[pos].kind == "WORD" and stmt[pos].value.upper() == "RECURSIVE":
        pos += 1

    while pos < len(stmt):
        name_tok = stmt[pos]
        if name_tok.kind not in ("WORD", "IDENT"):
            break
        name_idx = pos
        pos += 1

        # Optional column list: cte(col1, col2, ...)
        if pos < len(stmt) and stmt[pos].kind == "LPAREN":
            close_idx = _find_matching_rparen(stmt, pos)
            if close_idx is None:
                break
            exempt.add(name_idx)
            pos = close_idx + 1

        if pos >= len(stmt) or stmt[pos].kind != "WORD" or stmt[pos].value.upper() != "AS":
            break
        pos += 1

        # Optional PostgreSQL materialization hint: [NOT] MATERIALIZED
        if pos < len(stmt) and stmt[pos].kind == "WORD" and stmt[pos].value.upper() == "NOT":
            pos += 1
        if pos < len(stmt) and stmt[pos].kind == "WORD" and stmt[pos].value.upper() == "MATERIALIZED":
            pos += 1

        if pos >= len(stmt) or stmt[pos].kind != "LPAREN":
            break
        body_close = _find_matching_rparen(stmt, pos)
        if body_close is None:
            break
        pos = body_close + 1

        if pos < len(stmt) and stmt[pos].kind == "OTHER" and stmt[pos].value == ",":
            pos += 1
            continue
        break

    return exempt


def _is_type_modifier_context(stmt: List[_SqlToken], idx: int) -> bool:
    """
    Return True when stmt[idx] is an unquoted standard SQL type name with modifier
    parentheses in a CAST target (`AS NUMERIC(10, 2)`), PostgreSQL cast (`::varchar(50)`),
    or `CHARACTER VARYING(50)` / `CHAR VARYING(50)` / `BIT VARYING(50)`.
    """
    tok = stmt[idx]
    if tok.kind != "WORD" or tok.quoted:
        return False
    up = tok.value.upper()
    if up not in _SQL_TYPE_NAMES_WITH_ARGS:
        return False
    if idx >= 1 and stmt[idx - 1].kind == "WORD" and not stmt[idx - 1].quoted:
        prev_up = stmt[idx - 1].value.upper()
        if prev_up == "AS":
            return True
        if up == "VARYING" and prev_up in ("CHARACTER", "CHAR", "BIT"):
            return True
    if (
        idx >= 2
        and stmt[idx - 1].kind == "OTHER"
        and stmt[idx - 1].value == ":"
        and stmt[idx - 2].kind == "OTHER"
        and stmt[idx - 2].value == ":"
    ):
        return True
    return False


def _normalize_pg_ident(tok: _SqlToken) -> str:
    """
    Normalize a PostgreSQL identifier using PostgreSQL's case-folding rules:
    - Unquoted identifiers fold to lowercase.
    - Quoted identifiers are case-sensitive and preserved verbatim (no strip/lower).
    """
    return tok.value if tok.quoted else tok.value.lower()


def _parse_pg_cast_type_at(
    stmt: List[_SqlToken],
    start_idx: int,
    modifier_paren_owner_indices: Optional[Set[int]] = None,
) -> Tuple[Optional[str], int]:
    """
    Validate a PostgreSQL type specification starting at stmt[start_idx].
    Allows only _POSTGRES_ALLOWED_CAST_TYPES, optionally qualified with `pg_catalog.`
    only, optional numeric precision/scale modifiers `(...)`, and optional `[]` suffixes.
    Quoted identifiers must exactly match canonical lowercase single-token built-ins.
    Returns (error_message_or_None, next_token_index).
    """
    n = len(stmt)
    if start_idx >= n:
        return "Permission Denied: Missing type name in PostgreSQL cast.", start_idx

    pos = start_idx
    schema_tok: Optional[_SqlToken] = None
    type_tok = stmt[pos]

    if type_tok.kind not in ("WORD", "IDENT"):
        return (
            f"Permission Denied: Invalid cast type token '{type_tok.value}' in PostgreSQL query.",
            pos,
        )

    # Optional schema qualification: <schema>.<type>
    if pos + 1 < n and stmt[pos + 1].kind == "DOT":
        if pos + 2 >= n or stmt[pos + 2].kind not in ("WORD", "IDENT"):
            return (
                f"Permission Denied: Malformed schema-qualified cast type near '{type_tok.value}'.",
                pos,
            )
        if pos + 3 < n and stmt[pos + 3].kind == "DOT":
            return (
                f"Permission Denied: Multi-part qualified cast type '{type_tok.value}.{stmt[pos + 2].value}' "
                "is forbidden in PostgreSQL read-only queries.",
                pos,
            )
        schema_tok = type_tok
        type_tok = stmt[pos + 2]
        pos += 3
        if _normalize_pg_ident(schema_tok) != "pg_catalog":
            return (
                f"Permission Denied: Schema-qualified cast type '{schema_tok.value}.{type_tok.value}' "
                "is not allowed in PostgreSQL read-only queries.",
                start_idx,
            )
    else:
        pos += 1

    canonical = _normalize_pg_ident(type_tok)
    precision_consumed = False

    def _consume_numeric_modifier(cur_pos: int, owner_idx: int) -> Tuple[Optional[str], int]:
        close_idx = _find_matching_rparen(stmt, cur_pos)
        if close_idx is None:
            return "Syntax Error: Unclosed type modifier '(' in PostgreSQL cast.", cur_pos
        for m_tok in stmt[cur_pos + 1 : close_idx]:
            if m_tok.kind != "OTHER" or m_tok.value not in "0123456789,+-":
                return (
                    f"Permission Denied: Invalid type modifier token '{m_tok.value}' in PostgreSQL cast.",
                    cur_pos,
                )
        if modifier_paren_owner_indices is not None:
            modifier_paren_owner_indices.add(owner_idx)
        return None, close_idx + 1

    # Handle multi-word unquoted SQL standard built-in types ONLY when unquoted
    if not type_tok.quoted:
        if canonical == "double" and pos < n and stmt[pos].kind == "WORD" and not stmt[pos].quoted and stmt[pos].value.lower() == "precision":
            canonical = "double precision"
            pos += 1
        elif canonical in ("character", "char", "bit") and pos < n and stmt[pos].kind == "WORD" and not stmt[pos].quoted and stmt[pos].value.lower() == "varying":
            canonical = f"{canonical} varying"
            pos += 1
        elif canonical in ("time", "timestamp"):
            if pos < n and stmt[pos].kind == "LPAREN":
                mod_err, pos = _consume_numeric_modifier(pos, pos - 1)
                if mod_err is not None:
                    return mod_err, pos
                precision_consumed = True
            if (
                pos + 2 < n
                and stmt[pos].kind == "WORD"
                and not stmt[pos].quoted
                and stmt[pos].value.lower() in ("with", "without")
                and stmt[pos + 1].kind == "WORD"
                and not stmt[pos + 1].quoted
                and stmt[pos + 1].value.lower() == "time"
                and stmt[pos + 2].kind == "WORD"
                and not stmt[pos + 2].quoted
                and stmt[pos + 2].value.lower() == "zone"
            ):
                canonical = f"{canonical} {stmt[pos].value.lower()} time zone"
                pos += 3

    display = f"{schema_tok.value}.{canonical}" if schema_tok is not None else canonical
    allowed_set = _POSTGRES_ALLOWED_SINGLE_CAST_TYPES if type_tok.quoted else _POSTGRES_ALLOWED_CAST_TYPES
    if canonical not in allowed_set:
        return (
            f"Permission Denied: Cast type '{display}' is not in the PostgreSQL read-only allowlist.",
            start_idx,
        )

    # Optional precision/scale modifier (e.g. numeric(10, 2), varchar(50))
    if not precision_consumed and pos < n and stmt[pos].kind == "LPAREN":
        owner_idx = pos - 1
        mod_err, pos = _consume_numeric_modifier(pos, owner_idx)
        if mod_err is not None:
            return mod_err, pos

    # Optional array suffixes: [] (lexed as IDENT("") by _tokenize_sql, or OTHER("[")+OTHER("]"))
    while pos < n:
        if stmt[pos].kind == "IDENT" and stmt[pos].value == "" and stmt[pos].quoted:
            pos += 1
        elif (
            pos + 1 < n
            and stmt[pos].kind == "OTHER"
            and stmt[pos].value == "["
            and stmt[pos + 1].kind == "OTHER"
            and stmt[pos + 1].value == "]"
        ):
            pos += 2
        else:
            break

    return None, pos


def _validate_pg_casts_and_literals(stmt: List[_SqlToken]) -> Tuple[Optional[str], Set[int]]:
    """
    Validate all PostgreSQL `CAST(... AS type)`, `expr::type`, and `<type> 'literal'`
    constructs against _POSTGRES_ALLOWED_CAST_TYPES.
    Returns (error_message_or_None, validated_type_modifier_owner_indices).
    """
    modifier_owners: Set[int] = set()
    n = len(stmt)

    # 1. CAST(expr AS type)
    for idx in range(n - 1):
        tok = stmt[idx]
        if (
            tok.kind == "WORD"
            and not tok.quoted
            and tok.value.upper() == "CAST"
            and stmt[idx + 1].kind == "LPAREN"
            and not (idx >= 1 and stmt[idx - 1].kind == "DOT")
        ):
            close_idx = _find_matching_rparen(stmt, idx + 1)
            if close_idx is None:
                return "Syntax Error: Unclosed '(' in CAST expression.", modifier_owners
            depth = 0
            as_indices: List[int] = []
            for j in range(idx + 2, close_idx):
                tj = stmt[j]
                if tj.kind == "LPAREN":
                    depth += 1
                elif tj.kind == "OTHER" and tj.value == ")":
                    depth -= 1
                elif depth == 0 and tj.kind == "WORD" and not tj.quoted and tj.value.upper() == "AS":
                    as_indices.append(j)
            if len(as_indices) != 1:
                return "Permission Denied: Malformed CAST expression in PostgreSQL read-only query.", modifier_owners
            cast_err, end_pos = _parse_pg_cast_type_at(stmt, as_indices[0] + 1, modifier_owners)
            if cast_err is not None:
                return cast_err, modifier_owners
            if end_pos != close_idx:
                return (
                    f"Permission Denied: Unexpected token '{stmt[end_pos].value}' inside CAST target type.",
                    modifier_owners,
                )

    # 2. expr::type
    for idx in range(n - 1):
        if (
            stmt[idx].kind == "OTHER"
            and stmt[idx].value == ":"
            and stmt[idx + 1].kind == "OTHER"
            and stmt[idx + 1].value == ":"
            and stmt[idx].end == stmt[idx + 1].start
        ):
            cast_err, _ = _parse_pg_cast_type_at(stmt, idx + 2, modifier_owners)
            if cast_err is not None:
                return cast_err, modifier_owners

    # 3. Typed string literals: <type> 'value'
    for idx in range(n - 1):
        tok = stmt[idx]
        nxt = stmt[idx + 1]
        if tok.kind in ("WORD", "IDENT") and nxt.kind == "OTHER" and nxt.value == "LITERAL":
            is_qualified = idx >= 2 and stmt[idx - 1].kind == "DOT"
            if is_qualified:
                if stmt[idx - 2].kind not in ("WORD", "IDENT"):
                    return (
                        f"Permission Denied: Malformed typed string literal '{tok.value}' in PostgreSQL query.",
                        modifier_owners,
                    )
                schema_tok = stmt[idx - 2]
                if idx >= 4 and stmt[idx - 3].kind == "DOT":
                    return (
                        f"Permission Denied: Multi-part qualified typed literal '{schema_tok.value}.{tok.value}' "
                        "is forbidden in PostgreSQL read-only queries.",
                        modifier_owners,
                    )
                if _normalize_pg_ident(schema_tok) != "pg_catalog":
                    return (
                        f"Permission Denied: Schema-qualified typed literal '{schema_tok.value}.{tok.value}' "
                        "is not allowed in PostgreSQL read-only queries.",
                        modifier_owners,
                    )
                if _normalize_pg_ident(tok) not in _POSTGRES_ALLOWED_SINGLE_CAST_TYPES:
                    return (
                        f"Permission Denied: Typed literal '{schema_tok.value}.{tok.value}' "
                        "is not in the PostgreSQL read-only type allowlist.",
                        modifier_owners,
                    )
                continue

            if tok.kind == "WORD" and not tok.quoted:
                up = tok.value.upper()
                if up in _POSTGRES_KEYWORDS_BEFORE_LITERAL:
                    continue
                if (
                    up == "PRECISION"
                    and idx >= 1
                    and stmt[idx - 1].kind == "WORD"
                    and not stmt[idx - 1].quoted
                    and stmt[idx - 1].value.upper() == "DOUBLE"
                ):
                    continue

            if _normalize_pg_ident(tok) not in _POSTGRES_ALLOWED_SINGLE_CAST_TYPES:
                return (
                    f"Permission Denied: Typed string literal '{tok.value}' "
                    "is not in the PostgreSQL read-only type allowlist.",
                    modifier_owners,
                )

    return None, modifier_owners


def _validate_pg_operators(stmt: List[_SqlToken]) -> Optional[str]:
    """
    Reject non-standard / potentially user-defined PostgreSQL symbolic operators
    by inspecting contiguous operator-character runs using source offsets.
    Follows PostgreSQL's lexer rule for splitting trailing '+'/'-' when a run
    contains no special trigger characters (~ ! @ # ^ & | ` ? %).
    """
    i = 0
    n = len(stmt)
    while i < n:
        tok = stmt[i]
        if tok.kind == "OTHER" and len(tok.value) == 1 and tok.value in _POSTGRES_OP_CHARS:
            run_chars = [tok.value]
            prev_end = tok.end
            j = i + 1
            while (
                j < n
                and stmt[j].kind == "OTHER"
                and len(stmt[j].value) == 1
                and stmt[j].value in _POSTGRES_OP_CHARS
                and (prev_end != -1 and stmt[j].start == prev_end)
            ):
                run_chars.append(stmt[j].value)
                prev_end = stmt[j].end
                j += 1
            op = "".join(run_chars)
            if op not in _POSTGRES_ALLOWED_OPERATORS:
                # Mirror PostgreSQL's lexer rule for expressions like `a=-1` or `a+-b`.
                has_trigger = any(ch in _POSTGRES_CUSTOM_OP_TRIGGER_CHARS for ch in op)
                trimmed = op
                while not has_trigger and len(trimmed) > 1 and trimmed[-1] in "+-":
                    trimmed = trimmed[:-1]
                    if trimmed in _POSTGRES_ALLOWED_OPERATORS:
                        break
                if trimmed not in _POSTGRES_ALLOWED_OPERATORS:
                    return (
                        f"Permission Denied: Operator '{op}' is not in the PostgreSQL "
                        "read-only operator allowlist."
                    )
            i = j
            continue
        i += 1
    return None


def _validate_function_call(
    stmt: List[_SqlToken],
    idx: int,
    norm_dialect: str,
    allowed_functions: Set[str],
    cte_header_indices: Set[int],
    pg_type_modifier_indices: Optional[Set[int]] = None,
) -> Optional[str]:
    """
    Enforce the default-deny per-dialect function execution policy on stmt[idx]
    when immediately followed by '('. Returns an error string if denied, else None.
    """
    if idx in cte_header_indices:
        return None
    if pg_type_modifier_indices and idx in pg_type_modifier_indices:
        return None

    tok = stmt[idx]
    fn_name = tok.value
    fn_low = fn_name.lower().strip()

    is_qualified = idx >= 2 and stmt[idx - 1].kind == "DOT"
    if is_qualified:
        if stmt[idx - 2].kind not in ("WORD", "IDENT"):
            return f"Permission Denied: Malformed qualified function call '{fn_name}' is forbidden in read-only queries."
        schema_tok = stmt[idx - 2]
        schema_name = schema_tok.value
        schema_check = _normalize_pg_ident(schema_tok) if norm_dialect == "postgresql" else schema_name.lower().strip()
        fn_check = _normalize_pg_ident(tok) if norm_dialect == "postgresql" else fn_low
        # Reject 3+-part qualified calls (e.g. db.schema.fn(...)) unconditionally.
        if idx >= 4 and stmt[idx - 3].kind == "DOT":
            return (
                f"Permission Denied: Multi-part qualified function '{schema_name}.{fn_name}' "
                "is forbidden in read-only queries."
            )
        # Only PostgreSQL's canonical system catalog schema `pg_catalog` is permitted
        # for qualified calls, and the function itself must still be on the allowlist.
        if norm_dialect != "postgresql" or schema_check != "pg_catalog":
            return (
                f"Permission Denied: Schema-qualified function '{schema_name}.{fn_name}' "
                "is not allowed in read-only queries."
            )
        if _is_disallowed_function(fn_low) or fn_check not in allowed_functions:
            return (
                f"Permission Denied: Function '{schema_name}.{fn_name}' "
                f"is not in the read-only allowlist for dialect '{norm_dialect or 'default'}'."
            )
        return None

    # Unquoted, unqualified SQL syntax keywords preceding '(' (e.g. IN (...), EXISTS (...),
    # OVER (...), FILTER (...), EXTRACT(...), CAST(...)) are not function invocations.
    if tok.kind == "WORD" and not tok.quoted:
        up = fn_name.upper()
        if up in _SQL_SYNTAX_KEYWORDS_BEFORE_LPAREN:
            return None
        if norm_dialect == "postgresql" and up in _POSTGRES_SYNTAX_CONSTRUCTS_BEFORE_LPAREN:
            return None

    # PostgreSQL requires canonical `pg_catalog.` qualification for all callable functions
    # to eliminate search_path shadowing and overload-resolution attacks.
    if norm_dialect == "postgresql":
        if not _is_disallowed_function(fn_low) and fn_low in allowed_functions:
            return (
                f"Permission Denied: Unqualified PostgreSQL function '{fn_name}' is forbidden "
                f"to prevent search_path hijacking. Use 'pg_catalog.{fn_low}(...)'."
            )
        return (
            f"Permission Denied: Function '{fn_name}' "
            "is not in the read-only allowlist for dialect 'postgresql'."
        )

    if _is_type_modifier_context(stmt, idx):
        return None

    if _is_disallowed_function(fn_low) or fn_low not in allowed_functions:
        return (
            f"Permission Denied: Function '{fn_name}' "
            f"is not in the read-only allowlist for dialect '{norm_dialect or 'default'}'."
        )
    return None


def _is_disallowed_function(func_name: str) -> bool:
    """Return True if a function identifier matches an explicit denylist or dangerous family prefix."""
    low = func_name.lower().strip()
    if not low:
        return False
    if low in _DISALLOWED_FUNCTIONS:
        return True
    return any(low.startswith(prefix) for prefix in _DISALLOWED_FUNCTION_PREFIXES)


def _sqlite_readonly_authorizer(
    action: int,
    arg1: Optional[str],
    arg2: Optional[str],
    db_name: Optional[str],
    source: Optional[str],
) -> int:
    """Conservative SQLite authorizer allowlist for read-only query execution."""
    if action in (_SQLITE_SELECT, _SQLITE_READ, _SQLITE_RECURSIVE):
        return _SQLITE_OK
    if action == _SQLITE_FUNCTION:
        func_name = (arg2 or arg1 or "").lower().strip()
        if func_name in _SQLITE_ALLOWED_FUNCTIONS:
            return _SQLITE_OK
        return _SQLITE_DENY
    return _SQLITE_DENY


def _tokenize_sql(sql: str, allow_hash_comments: bool = False) -> Tuple[Optional[List[_SqlToken]], Optional[str]]:
    """
    Tokenize SQL while stripping comments and masking single/dollar-quoted string literals.
    Quoted identifiers ("...", `...`, [...]) are decoded and PRESERVED so quoted or
    schema-qualified dangerous function calls cannot bypass authorization.
    `#` line comments are enabled only for MySQL/MariaDB; in PostgreSQL `#` is an operator.
    """
    tokens: List[_SqlToken] = []
    i = 0
    n = len(sql)

    while i < n:
        c = sql[i]

        # Skip whitespace
        if c.isspace():
            i += 1
            continue

        # Block comments (/* ... */)
        if c == "/" and i + 1 < n and sql[i + 1] == "*":
            j = sql.find("*/", i + 2)
            if j == -1:
                return None, "Syntax Error: Unclosed block comment (/* ... */) in query."
            i = j + 2
            continue

        # Line comments (-- ...)
        if c == "-" and i + 1 < n and sql[i + 1] == "-":
            j = sql.find("\n", i + 2)
            i = n if j == -1 else j + 1
            continue

        # Hash line comments (# ...) — MySQL/MariaDB only (PostgreSQL uses '#' as an operator)
        if allow_hash_comments and c == "#":
            j = sql.find("\n", i + 1)
            i = n if j == -1 else j + 1
            continue

        # Single-quoted string literal (masked — cannot be a function call or keyword)
        if c == "'":
            i += 1
            closed = False
            while i < n:
                ch = sql[i]
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return None, "Syntax Error: Unclosed quote (') in query."
            tokens.append(_SqlToken("OTHER", "LITERAL"))
            continue

        # PostgreSQL dollar-quoted string literal ($tag$...$tag$)
        if c == "$":
            m = re.match(r"^\$([a-zA-Z0-9_]*)\$", sql[i:])
            if m:
                tag = m.group(0)
                j = sql.find(tag, i + len(tag))
                if j == -1:
                    return None, f"Syntax Error: Unclosed dollar-quoted string ({tag}) in query."
                i = j + len(tag)
                tokens.append(_SqlToken("OTHER", "LITERAL"))
                continue

        # Quoted identifiers: "...", `...`, [...] — decode & preserve text!
        if c in ('"', "`", "["):
            end_ch = "]" if c == "[" else c
            i += 1
            buf: List[str] = []
            closed = False
            while i < n:
                ch = sql[i]
                if ch == end_ch:
                    if i + 1 < n and sql[i + 1] == end_ch:
                        buf.append(end_ch)
                        i += 2
                        continue
                    i += 1
                    closed = True
                    break
                buf.append(ch)
                i += 1
            if not closed:
                return None, f"Syntax Error: Unclosed identifier quote ({c}) in query."
            tokens.append(_SqlToken("IDENT", "".join(buf), quoted=True))
            continue

        # Structural punctuation
        if c == "(":
            tokens.append(_SqlToken("LPAREN", "("))
            i += 1
            continue
        if c == ".":
            tokens.append(_SqlToken("DOT", "."))
            i += 1
            continue
        if c == ";":
            tokens.append(_SqlToken("SEMI", ";"))
            i += 1
            continue

        # Unquoted word / keyword / identifier
        if c.isalpha() or c == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            tokens.append(_SqlToken("WORD", sql[i:j], quoted=False))
            i = j
            continue

        tokens.append(_SqlToken("OTHER", c, start=i, end=i + 1))
        i += 1

    return tokens, None


def validate_readonly_sql(sql: str, dialect: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """
    Strictly validate that a SQL string is a single, non-mutating read-only query.

    Protects against:
    - NUL bytes and unclosed quotes/comments
    - MySQL conditional execution comments (/*! ... */)
    - Multiple statements separated by semicolons
    - CTE-based writes (WITH ... INSERT/UPDATE/DELETE/...)
    - DDL, DCL, transaction control, ATTACH/DETACH, PRAGMA, VACUUM, extension loading
    - Dangerous function calls in unquoted, quoted ("...", `...`, [...]), mixed-case,
      comment-separated, or schema-qualified forms
    - File export/import clauses (INTO OUTFILE, INTO DUMPFILE, COPY)
    - Row/table locking clauses (FOR UPDATE, FOR SHARE, LOCK IN SHARE MODE)
    """
    if not isinstance(sql, str) or not sql.strip():
        return False, "Query cannot be empty."

    if "\x00" in sql:
        return False, "Permission Denied: NUL bytes are forbidden in read-only SQL queries."

    if re.search(r"/\*!", sql):
        return (
            False,
            "Permission Denied: MySQL conditional execution comments (/*! ... */) are forbidden in read-only queries.",
        )

    norm_dialect = _normalize_dialect_name(dialect)
    tokens, lex_err = _tokenize_sql(sql, allow_hash_comments=(norm_dialect == "mysql"))
    if lex_err is not None:
        return False, lex_err
    assert tokens is not None

    # Split statements on ';', rejecting multiple non-empty statements.
    statements: List[List[_SqlToken]] = []
    current: List[_SqlToken] = []
    for tok in tokens:
        if tok.kind == "SEMI":
            if current:
                statements.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        statements.append(current)

    if not statements:
        return False, "Query contains only comments or whitespace."
    if len(statements) != 1:
        return False, "Permission Denied: Multiple SQL statements are strictly forbidden in read-only queries."

    stmt = statements[0]
    first_tok = stmt[0]
    if first_tok.kind != "WORD":
        return False, f"Permission Denied: Read-only query must start with an allowed SQL keyword. Found: '{first_tok.value}'."

    allowed_first = (
        _ALLOWED_SQLITE_FIRST_WORDS
        if norm_dialect == "sqlite"
        else (_ALLOWED_SERVER_FIRST_WORDS if norm_dialect in ("postgresql", "mysql") else _ALLOWED_SQLITE_FIRST_WORDS)
    )
    first_word = first_tok.value.upper()
    if first_word not in allowed_first:
        return (
            False,
            f"Permission Denied: Read-only query permits only {sorted(allowed_first)}. Found: '{first_word}'.",
        )

    # Check unquoted SQL keywords for mutating/DDL/attachment/locking constructs.
    upper_words = [t.value.upper() for t in stmt if t.kind == "WORD"]
    found_disallowed_kw = set(upper_words).intersection(_DISALLOWED_KEYWORDS)
    if found_disallowed_kw:
        return (
            False,
            f"Permission Denied: Read-only query forbids mutating, DDL, attachment, or side-effect keywords: {sorted(found_disallowed_kw)}.",
        )

    # Check locking clauses across unquoted word sequences.
    for idx in range(len(upper_words) - 1):
        pair = (upper_words[idx], upper_words[idx + 1])
        if pair in (("FOR", "UPDATE"), ("FOR", "SHARE")):
            return (
                False,
                "Permission Denied: Locking clauses (FOR UPDATE / FOR SHARE / LOCK IN SHARE MODE) are forbidden in read-only queries.",
            )
    for idx in range(len(upper_words) - 3):
        if tuple(upper_words[idx : idx + 4]) in (
            ("FOR", "NO", "KEY", "UPDATE"),
            ("FOR", "KEY", "SHARE"),
            ("LOCK", "IN", "SHARE", "MODE"),
        ):
            return (
                False,
                "Permission Denied: Locking clauses (FOR UPDATE / FOR SHARE / LOCK IN SHARE MODE) are forbidden in read-only queries.",
            )

    # For PostgreSQL, validate all casts (CAST / ::), typed string literals, and
    # symbolic operators before checking callable functions.
    pg_type_modifier_indices: Set[int] = set()
    if norm_dialect == "postgresql":
        cast_err, pg_type_modifier_indices = _validate_pg_casts_and_literals(stmt)
        if cast_err is not None:
            return False, cast_err
        op_err = _validate_pg_operators(stmt)
        if op_err is not None:
            return False, op_err

    # Enforce the default-deny per-dialect function allowlist on ALL function calls
    # (unquoted, quoted, mixed-case, comment-separated, or schema-qualified).
    allowed_functions = _get_allowed_functions_for_dialect(norm_dialect)
    cte_header_indices = _find_cte_column_list_indices(stmt)
    for idx in range(len(stmt) - 1):
        tok = stmt[idx]
        nxt = stmt[idx + 1]
        if tok.kind in ("WORD", "IDENT") and nxt.kind == "LPAREN":
            fn_err = _validate_function_call(
                stmt,
                idx,
                norm_dialect,
                allowed_functions,
                cte_header_indices,
                pg_type_modifier_indices=pg_type_modifier_indices,
            )
            if fn_err is not None:
                return False, fn_err

    return True, None


def _get_raw_sqlite_connection(conn: Connection) -> sqlite3.Connection:
    """Extract the underlying sqlite3.Connection from a SQLAlchemy Connection."""
    sa_dbapi = getattr(conn, "connection", None)
    driver_conn = getattr(sa_dbapi, "driver_connection", None)
    if isinstance(driver_conn, sqlite3.Connection):
        return driver_conn
    legacy_conn = getattr(sa_dbapi, "connection", None)
    if isinstance(legacy_conn, sqlite3.Connection):
        return legacy_conn
    if isinstance(sa_dbapi, sqlite3.Connection):
        return sa_dbapi
    raise ReadOnlySQLViolation(
        "Read-only SQLite boundary could not be established: underlying sqlite3.Connection unavailable."
    )


def execute_readonly_sqlite_df(conn: sqlite3.Connection, sql_query: str) -> pd.DataFrame:
    """
    Execute a read-only SQL query on a raw sqlite3.Connection with engine-enforced protections:
    PRAGMA query_only = ON + strict set_authorizer allowlist + pre-flight SQL validation.
    """
    valid, err = validate_readonly_sql(sql_query, dialect="sqlite")
    if not valid:
        raise ReadOnlySQLViolation(err)

    prev_query_only = None
    try:
        cur = conn.execute("PRAGMA query_only")
        row = cur.fetchone()
        prev_query_only = row[0] if row else 0
        conn.execute("PRAGMA query_only = ON")
        if hasattr(conn, "enable_load_extension"):
            try:
                conn.enable_load_extension(False)
            except Exception:
                pass
    except ReadOnlySQLViolation:
        raise
    except Exception as exc:
        raise ReadOnlySQLViolation(f"Failed to enable SQLite read-only mode (PRAGMA query_only = ON): {exc}") from exc

    try:
        conn.set_authorizer(_sqlite_readonly_authorizer)
        try:
            return pd.read_sql_query(sql_query, conn)
        except (sqlite3.DatabaseError, pd.errors.DatabaseError) as db_exc:
            msg = str(db_exc)
            if "not authorized" in msg.lower() or "readonly" in msg.lower() or "read-only" in msg.lower():
                raise ReadOnlySQLViolation(f"Permission Denied: SQLite read-only boundary blocked query ({msg}).") from db_exc
            raise
    finally:
        try:
            conn.set_authorizer(None)
        except Exception:
            pass
        if prev_query_only is not None and not prev_query_only:
            try:
                conn.execute("PRAGMA query_only = OFF")
            except Exception:
                pass


def _quote_pg_ident(ident: str) -> str:
    """Safely double-quote a PostgreSQL identifier."""
    return '"' + ident.replace('"', '""') + '"'


def _enforce_pg_safe_search_path(conn: Connection) -> str:
    """
    Pin a transaction-local PostgreSQL search_path with `pg_catalog` strictly first,
    preserving any existing non-catalog table schemas after `pg_catalog` and placing
    `pg_temp` last. Uses pg_catalog-qualified calls and verifies the resulting path.
    """
    try:
        current_schemas = conn.exec_driver_sql("SELECT pg_catalog.current_schemas(false)").scalar()
    except Exception:
        current_schemas = None

    safe_entries: List[str] = ["pg_catalog"]
    seen: Set[str] = {"pg_catalog", "pg_temp"}
    if isinstance(current_schemas, (list, tuple)):
        for schema in current_schemas:
            if not isinstance(schema, str) or not schema:
                continue
            low = schema.lower()
            if low in seen or low.startswith("pg_temp") or low.startswith("pg_toast"):
                continue
            seen.add(low)
            safe_entries.append(_quote_pg_ident(schema))
    safe_entries.append("pg_temp")
    safe_path = ", ".join(safe_entries)

    conn.execute(
        text("SELECT pg_catalog.set_config('search_path', :safe_path, true)"),
        {"safe_path": safe_path},
    )

    verified = conn.exec_driver_sql("SELECT pg_catalog.current_schemas(true)").scalar()
    if not isinstance(verified, (list, tuple)) or not verified or verified[0] != "pg_catalog":
        raise ReadOnlySQLViolation(
            f"Failed to verify safe PostgreSQL search_path (current_schemas={verified!r})."
        )
    return safe_path


def _execute_readonly_sqlalchemy_conn(conn: Connection, sql_query: str, dialect_name: str) -> pd.DataFrame:
    """Apply dialect-native read-only enforcement on an active SQLAlchemy connection."""
    norm = _normalize_dialect_name(dialect_name)

    if norm == "sqlite":
        raw_conn = _get_raw_sqlite_connection(conn)
        return execute_readonly_sqlite_df(raw_conn, sql_query)

    if norm == "postgresql":
        # Start an explicit read-only transaction and verify the server enforced it.
        if conn.in_transaction():
            conn.rollback()
        tx = conn.begin()
        try:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            ro_state = conn.exec_driver_sql("SHOW transaction_read_only").scalar()
            if str(ro_state or "").lower().strip() != "on":
                raise ReadOnlySQLViolation(
                    f"Failed to verify PostgreSQL read-only transaction (transaction_read_only={ro_state!r})."
                )
            _enforce_pg_safe_search_path(conn)
            return pd.read_sql_query(text(sql_query), conn)
        finally:
            try:
                tx.rollback()
            except Exception:
                pass

    if norm == "mysql":
        if conn.in_transaction():
            conn.rollback()
        try:
            conn.exec_driver_sql("START TRANSACTION READ ONLY")
        except Exception as start_exc:
            try:
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                conn.exec_driver_sql("START TRANSACTION")
            except Exception as fallback_exc:
                raise ReadOnlySQLViolation(
                    f"Failed to establish MySQL read-only transaction: {start_exc}; fallback failed: {fallback_exc}"
                ) from fallback_exc
        try:
            return pd.read_sql_query(text(sql_query), conn)
        finally:
            try:
                conn.rollback()
            except Exception:
                pass

    raise ReadOnlySQLViolation(
        f"Permission Denied: Read-only execution boundary is not supported for SQL dialect '{dialect_name}'."
    )


def execute_readonly_dataframe(engine: Engine, sql_query: str) -> pd.DataFrame:
    """
    Validate and execute a read-only SQL query against a SQLAlchemy Engine with
    database-enforced read-only isolation and guaranteed rollback.
    """
    dialect_name = _normalize_dialect_name(getattr(getattr(engine, "dialect", None), "name", ""))
    if dialect_name not in ("sqlite", "postgresql", "mysql"):
        raise ReadOnlySQLViolation(
            f"Permission Denied: Read-only execution boundary is not supported for SQL dialect '{dialect_name}'."
        )
    valid, err = validate_readonly_sql(sql_query, dialect=dialect_name)
    if not valid:
        raise ReadOnlySQLViolation(err)

    with engine.connect() as conn:
        return _execute_readonly_sqlalchemy_conn(conn, sql_query, dialect_name)
