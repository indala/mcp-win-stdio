"""Adversarial security tests for Group 2: SEC-03 (isolated Python) and SEC-04 (read-only SQL)."""

import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from sqlalchemy import create_engine

from mcp_win_stdio.core.config import CURRENT_PERMISSION_MODE
from mcp_win_stdio.excel_db import auditor, engine, sandbox, sql_guard, stream


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_sqlite_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "test.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, note TEXT, created_at TEXT, updated_at TEXT, price REAL)"
        )
        conn.execute(
            "INSERT INTO items VALUES (1, 'Widget', 'DELETE FROM items; -- safe literal', '2026-01-01', '2026-01-02', 10.5)"
        )
        conn.execute(
            "INSERT INTO items VALUES (2, 'Gadget', 'DROP TABLE items', '2026-01-03', '2026-01-04', 25.0)"
        )
        conn.commit()
    finally:
        conn.close()
    return db_path


def _make_template_xlsx(tmp_path: Path) -> Path:
    tpl = tmp_path / "template.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["Header"])
    wb.save(tpl)
    return tpl


# ---------------------------------------------------------------------------
# SEC-04: Read-only SQL pre-flight validator adversarial tests
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "bad_sql",
    [
        "",
        "   -- just a comment",
        "SELECT 1\x00; DROP TABLE items",
        "INSERT INTO items VALUES (3, 'x', '', '', '', 1.0)",
        "UPDATE items SET price = 0",
        "DELETE FROM items WHERE id = 1",
        "DROP TABLE items",
        "CREATE TABLE evil (a INT)",
        "ALTER TABLE items ADD COLUMN x INT",
        "TRUNCATE TABLE items",
        "REPLACE INTO items VALUES (1, 'a', '', '', '', 0)",
        "WITH x AS (SELECT 1) DELETE FROM items",
        "WITH x AS (SELECT 1) INSERT INTO items VALUES (9, 'z', '', '', '', 1)",
        "SELECT 1; DELETE FROM items",
        "SELECT 1; ATTACH DATABASE ':memory:' AS other",
        "ATTACH DATABASE '/tmp/evil.db' AS evil",
        "DETACH DATABASE main",
        "PRAGMA writable_schema = ON",
        "PRAGMA table_info(items)",
        "VACUUM",
        "REINDEX",
        "SELECT load_extension('evil.dll')",
        "SELECT fts3_tokenizer('simple')",
        "SELECT pg_read_file('/etc/passwd')",
        "SELECT load_file('/etc/passwd')",
        "SELECT lo_export(1234, '/tmp/out')",
        "SELECT dblink_exec('host=evil', 'DROP TABLE x')",
        "SELECT /*!50000 1 */",
        "SELECT * FROM items FOR UPDATE",
        "SELECT * FROM items FOR SHARE",
        "SELECT * FROM items LOCK IN SHARE MODE",
        "SELECT * INTO OUTFILE '/tmp/dump.csv' FROM items",
        "SELECT 'unclosed",
        "SELECT /* unclosed comment",
        "SELECT $$unclosed dollar quote",
        "SELECT pg_sleep(10)",
        "SELECT sleep(10)",
        # Quoted, bracketed, backticked, comment-separated, and schema-qualified function bypasses
        'SELECT "pg_sleep"(0)',
        'SELECT "pg_read_file"(\'/etc/passwd\')',
        'SELECT "load_extension"(\'x\')',
        "SELECT readfile('/etc/passwd')",
        "SELECT writefile('/tmp/x', x'00')",
        'SELECT "readfile"(\'/etc/passwd\')',
        'SELECT "writefile"(\'/tmp/x\', x\'00\')',
        "SELECT `pg_read_file`('/etc/passwd')",
        "SELECT [pg_sleep](0)",
        "SELECT [load_extension]('x')",
        'SELECT "PG_READ_FILE" /* comment */ (\'/etc/passwd\')',
        'SELECT pg_catalog."pg_read_file"(\'/etc/passwd\')',
        'SELECT "pg_catalog"."pg_sleep"(0)',
        'SELECT pg_catalog . /* bypass */ "pg_ls_dir"(\'.\')',
        "SELECT main.load_extension('x')",
        "SELECT main.\"writefile\"('/tmp/x', x'00')",
        "SELECT `mysql`.`load_file`('/etc/passwd')",
        'SELECT "lo_export"(1234, \'/tmp/out\')',
        'SELECT "dblink_exec"(\'host=evil\', \'SELECT 1\')',
        'SELECT "set_config"(\'search_path\', \'evil\', false)',
        'SELECT "nextval"(\'my_seq\')',
        'SELECT "query_to_xml"(\'SELECT 1\', true, false, \'\')',
    ],
)
def test_sql_guard_rejects_adversarial_queries(bad_sql):
    ok, err = sql_guard.validate_readonly_sql(bad_sql, dialect="sqlite")
    assert not ok, f"Expected SQL to be rejected: {bad_sql!r}"
    assert err


@pytest.mark.parametrize(
    "good_sql",
    [
        "SELECT id, name, created_at, updated_at, price FROM items",
        'SELECT id, "name", "price" FROM items',
        'SELECT id, "update" FROM items',  # quoted column name, NOT a keyword or function call
        "SELECT id, name FROM items WHERE note = 'DELETE FROM items; -- safe literal';",
        "SELECT /* inline comment */ name FROM items WHERE note = 'DROP TABLE items'",
        "SELECT id, name, COALESCE(UPPER(name), 'N/A') AS label, ROUND(price * 1.1, 2) AS gross FROM items",
        "SELECT id, name, ROW_NUMBER() OVER (ORDER BY price DESC) AS rn FROM items",
        "WITH cte AS (SELECT id, price FROM items WHERE price > 10) SELECT * FROM cte",
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 3) SELECT x FROM cnt",
        "VALUES (1, 'a'), (2, 'b')",
        "SELECT id, price FROM items -- trailing comment\nWHERE id = 1",
    ],
)
def test_sql_guard_allows_legitimate_readonly_queries(good_sql):
    ok, err = sql_guard.validate_readonly_sql(good_sql, dialect="sqlite")
    assert ok, f"Expected SQL to be allowed ({good_sql!r}), got: {err}"


@pytest.mark.parametrize(
    "bad_sql",
    [
        # Arbitrary / custom / unknown functions (default-deny)
        "SELECT custom_evil()",
        "SELECT public.custom_evil()",
        'SELECT "public"."custom_evil"()',
        'SELECT "custom_evil"()',
        "SELECT custom_evil /* comment */ ()",
        "SELECT my_schema.safe_name()",
        # Non-catalog schema-qualified calls, even for allowlisted names
        "SELECT public.count(*)",
        'SELECT "public"."count"(*)',
        "SELECT other_db.pg_catalog.count(*)",
        # Dangerous functions inside pg_catalog (unquoted and quoted)
        "SELECT pg_catalog.pg_sleep(0)",
        'SELECT "pg_catalog"."pg_read_file"(\'/etc/passwd\')',
        "SELECT pg_catalog.pg_ls_dir('.')",
        # Unicode escape / alternate quoting bypass attempts
        'SELECT U&"pg_sleep"(0)',
        'SELECT U&"custom\\005fevil"()',
        # Quoted or schema-qualified syntax keyword bypasses
        'SELECT "exists"(1)',
        'SELECT "values"(1)',
        'SELECT "cast"(1)',
        "SELECT public.exists(1)",
        # Unlisted session/backend/network info helpers
        "SELECT current_setting('data_directory')",
        "SELECT pg_backend_pid()",
        "SELECT pg_notify('ch', 'msg')",
        "SELECT inet_server_addr()",
        # CTE header exemption must NOT leak into CTE body or outer SELECT
        "WITH evil(x) AS (SELECT evil(1)) SELECT * FROM evil",
        "WITH cte(x) AS (SELECT 1) SELECT cte(x) FROM cte",
        # Bare type name outside AS / :: cast context
        "SELECT numeric(1)",
        # Blocker 1: PostgreSQL custom-type, schema-qualified, quoted, and reg* casts
        "SELECT CAST(1 AS public.evil_type)",
        "SELECT 1::public.evil_type",
        "SELECT 1::evil_type",
        "SELECT CAST(1 AS evil_type)",
        'SELECT 1::"Evil_Type"',
        'SELECT CAST(1 AS "Evil_Type")',
        'SELECT CAST(1 AS "public"."evil_type")',
        'SELECT 1::"public"."evil_type"',
        'SELECT 1::"pg_catalog"."evil_type"',
        "SELECT CAST(1 AS public.int4)",
        "SELECT 1::public.int4",
        'SELECT 1::"public"."int4"',
        "SELECT 1::other.pg_catalog.int4",
        "SELECT 1::public.evil_type[]",
        "SELECT CAST(1 AS regclass)",
        "SELECT 'pg_class'::regclass",
        "SELECT 1::regproc",
        "SELECT CAST(1 AS int4 evil_extra)",
        "SELECT CAST(1 AS numeric(pg_sleep(0)))",
        # Blocker 1: Typed string literals invoking custom type input functions
        "SELECT public.evil_type 'payload'",
        "SELECT evil_type 'payload'",
        'SELECT "evil_type" \'payload\'',
        "SELECT pg_catalog.regclass 'pg_class'",
        "SELECT public.date '2026-01-01'",
        # Blocker 1: Custom operators & OPERATOR(...) syntax
        "SELECT 1 OPERATOR(public.+) 2",
        "SELECT 1 OPERATOR(pg_catalog.+) 2",
        "SELECT 1 @@@ 2",
        "SELECT 1 #@# 2",
        "SELECT 1 ~~~ 2",
        "SELECT 1 <==> 2",
        # Blocker 2: Unqualified PostgreSQL function calls rejected (must use pg_catalog.*)
        "SELECT count(*) FROM items",
        "SELECT sum(price) FROM items",
        "SELECT date_trunc('month', created_at) FROM items",
        'SELECT "coalesce"(price, 0) FROM items',
        "SELECT public.coalesce(price, 0) FROM items",
        # Case-sensitive quoted PostgreSQL identifiers (uppercase / mixed-case / whitespace / multi-word)
        'SELECT 1::"INT4"',
        'SELECT 1::"Int4"',
        'SELECT 1::" int4 "',
        'SELECT CAST(1 AS "INT4")',
        'SELECT CAST(1 AS "Numeric")',
        'SELECT "DATE" \'2026-01-01\'',
        'SELECT "Date" \'2026-01-01\'',
        'SELECT "PG_CATALOG"."date" \'2026-01-01\'',
        'SELECT "Pg_Catalog".date \'2026-01-01\'',
        'SELECT pg_catalog."DATE" \'2026-01-01\'',
        'SELECT 1::"PG_CATALOG"."int4"',
        'SELECT 1::"Pg_Catalog".int4',
        'SELECT CAST(1 AS "PG_CATALOG"."int4")',
        'SELECT CAST(1 AS pg_catalog."INT4")',
        'SELECT 1::pg_catalog."INT4"',
        'SELECT pg_catalog."COUNT"(*) FROM items',
        'SELECT pg_catalog."Count"(*) FROM items',
        'SELECT "PG_CATALOG"."count"(*) FROM items',
        'SELECT "Pg_Catalog".count(*) FROM items',
        'SELECT " pg_catalog "."count"(*) FROM items',
        'SELECT pg_catalog." count "(*) FROM items',
        # Quoted multi-word type names are NOT equivalent to unquoted SQL multi-word types
        'SELECT 1::"double precision"',
        'SELECT CAST(1 AS "double precision")',
        'SELECT 1::"character varying"',
        'SELECT CAST(1 AS "character varying")',
        'SELECT 1::"timestamp with time zone"',
        'SELECT "time with time zone" \'12:00:00\'',
    ],
)
def test_sql_guard_postgresql_blocks_arbitrary_and_schema_qualified_functions(bad_sql):
    ok, err = sql_guard.validate_readonly_sql(bad_sql, dialect="postgresql")
    assert not ok, f"Expected PostgreSQL SQL to be rejected: {bad_sql!r}"
    assert err


@pytest.mark.parametrize(
    "good_sql",
    [
        "SELECT pg_catalog.count(*), pg_catalog.sum(price), pg_catalog.round(pg_catalog.avg(price), 2) FROM items",
        "SELECT PG_CATALOG.COUNT(*), Pg_Catalog.Sum(price) FROM items",
        "SELECT pg_catalog.date_trunc('month', created_at), pg_catalog.to_char(created_at, 'YYYY-MM'), pg_catalog.string_agg(name, ', ') FROM items",
        'SELECT "pg_catalog"."sum"(price), pg_catalog."count"(*) FROM items',
        "SELECT COALESCE(CAST(price AS NUMERIC(10, 2)), 0) FROM items",
        "SELECT NULLIF(price, 0), GREATEST(price, 1), LEAST(price, 100) FROM items",
        "SELECT price::varchar(50), price::numeric(10, 2), price::double precision, price::INT4 FROM items",
        'SELECT CAST(1 AS INT4), CAST(1 AS "int4"), 1::"int4", 1::pg_catalog.int4, 1::"pg_catalog"."int4", CAST(1 AS PG_CATALOG.INT4) FROM items',
        'SELECT "date" \'2026-01-01\', "pg_catalog"."date" \'2026-01-01\', PG_CATALOG.DATE \'2026-01-01\' FROM items',
        "SELECT CAST(name AS CHARACTER VARYING(50)) FROM items",
        "SELECT CAST(created_at AS TIMESTAMP(6) WITH TIME ZONE) FROM items",
        "SELECT created_at::timestamp with time zone, payload::jsonb, tags::text[] FROM items",
        "SELECT DATE '2026-01-01', created_at + INTERVAL '7 days', pg_catalog.date '2026-01-01' FROM items",
        "SELECT EXTRACT(YEAR FROM created_at) FROM items",
        "SELECT SUBSTRING(name FROM 1 FOR 3), TRIM(BOTH ' ' FROM name), POSITION('a' IN name) FROM items",
        "SELECT pg_catalog.count(*) FILTER (WHERE price > 10), pg_catalog.row_number() OVER (ORDER BY price DESC) FROM items",
        "WITH cte(id, total) AS (SELECT id, price FROM items) SELECT id, total FROM cte",
        "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM cnt WHERE x < 3) SELECT x FROM cnt",
        'SELECT id, "custom_evil" FROM items WHERE EXISTS (SELECT 1 FROM other WHERE other.id = items.id)',
        "SELECT id FROM my_schema.items WHERE id IN (1, 2, 3)",
        "SELECT id FROM items WHERE id = ANY(ARRAY[1, 2])",
        "SELECT id FROM items WHERE id=-1 OR id = 1 + -2",
        "SELECT payload->'a'->>'b' FROM items",
    ],
)
def test_sql_guard_postgresql_allows_legitimate_analytical_queries(good_sql):
    ok, err = sql_guard.validate_readonly_sql(good_sql, dialect="postgresql")
    assert ok, f"Expected PostgreSQL SQL to be allowed ({good_sql!r}), got: {err}"


def test_postgresql_unqualified_function_error_guides_canonical_qualification():
    ok, err = sql_guard.validate_readonly_sql("SELECT count(*) FROM items", dialect="postgresql")
    assert not ok
    assert "pg_catalog.count" in err
    assert "search_path" in err


def test_postgresql_search_path_enforced_transaction_local_and_verified(monkeypatch):
    """Blocker 2: transaction-local search_path pins pg_catalog first, preserves table schemas, puts pg_temp last."""
    executed = []
    rolled_back = []

    class FakeResult:
        def __init__(self, value):
            self._value = value

        def scalar(self):
            return self._value

    class FakeTx:
        def rollback(self):
            rolled_back.append(True)

    class FakeConn:
        def in_transaction(self):
            return False

        def begin(self):
            return FakeTx()

        def exec_driver_sql(self, sql):
            executed.append(("driver", sql, None))
            if "SHOW transaction_read_only" in sql:
                return FakeResult("on")
            if "current_schemas(false)" in sql:
                return FakeResult(["evil", "public", 'my "odd" schema', "pg_catalog", "pg_temp_7"])
            if "current_schemas(true)" in sql:
                return FakeResult(["pg_catalog", "evil", "public", 'my "odd" schema', "pg_temp_7"])
            return FakeResult(None)

        def execute(self, stmt, params=None):
            executed.append(("exec", str(stmt), params))
            return FakeResult(None)

    monkeypatch.setattr(
        sql_guard.pd,
        "read_sql_query",
        lambda q, conn: (executed.append(("query", str(q), None)), pd.DataFrame({"cnt": [2]}))[1],
    )

    df = sql_guard._execute_readonly_sqlalchemy_conn(FakeConn(), "SELECT pg_catalog.count(*) AS cnt FROM items", "postgresql")
    assert list(df["cnt"]) == [2]
    assert rolled_back == [True]

    set_cfg_calls = [c for c in executed if "set_config" in c[1]]
    assert len(set_cfg_calls) == 1
    assert "pg_catalog.set_config('search_path', :safe_path, true)" in set_cfg_calls[0][1]
    assert set_cfg_calls[0][2]["safe_path"] == 'pg_catalog, "evil", "public", "my ""odd"" schema", pg_temp'


def test_postgresql_search_path_verification_fails_closed():
    """Blocker 2: if server refuses to put pg_catalog first, query must NEVER execute."""
    query_ran = []
    rolled_back = []

    class FakeResult:
        def __init__(self, value):
            self._value = value

        def scalar(self):
            return self._value

    class FakeTx:
        def rollback(self):
            rolled_back.append(True)

    class UnsafeSearchPathConn:
        def in_transaction(self):
            return False

        def begin(self):
            return FakeTx()

        def exec_driver_sql(self, sql):
            if "SHOW transaction_read_only" in sql:
                return FakeResult("on")
            if "current_schemas(false)" in sql:
                return FakeResult(["evil", "pg_catalog"])
            if "current_schemas(true)" in sql:
                return FakeResult(["evil", "pg_catalog"])
            return FakeResult(None)

        def execute(self, stmt, params=None):
            if "items" in str(stmt):
                query_ran.append(True)
            return FakeResult(None)

    with pytest.raises(sql_guard.ReadOnlySQLViolation, match="search_path"):
        sql_guard._execute_readonly_sqlalchemy_conn(
            UnsafeSearchPathConn(),
            "SELECT pg_catalog.count(*) FROM items",
            "postgresql",
        )
    assert query_ran == []
    assert rolled_back == [True]


@pytest.mark.parametrize(
    "bad_sql",
    [
        "SELECT custom_evil()",
        "SELECT mydb.custom_evil()",
        "SELECT `mydb`.`sleep`(0)",
        "SELECT `mysql`.`count`(*)",
        "SELECT mysql.load_file('/etc/passwd')",
        "SELECT load_file('/etc/passwd')",
        "SELECT benchmark(1000, md5('a'))",
        "SELECT sys_exec('id')",
        "SELECT custom_evil /* comment */ ()",
        'SELECT "exists"(1)',
        "SELECT `exists`(1)",
    ],
)
def test_sql_guard_mysql_blocks_arbitrary_and_schema_qualified_functions(bad_sql):
    ok, err = sql_guard.validate_readonly_sql(bad_sql, dialect="mysql")
    assert not ok, f"Expected MySQL SQL to be rejected: {bad_sql!r}"
    assert err


@pytest.mark.parametrize(
    "good_sql",
    [
        "SELECT COUNT(*), SUM(price), IFNULL(name, 'N/A') FROM items",
        "SELECT CONCAT(name, ':', ROUND(price, 2)), DATE_FORMAT(created_at, '%Y-%m'), YEAR(created_at), GROUP_CONCAT(name) FROM items",
        "SELECT CAST(price AS DECIMAL(10, 2)) FROM items",
        "SELECT id FROM items WHERE id IN (1, 2) AND EXISTS (SELECT 1 FROM other WHERE other.id = items.id)",
    ],
)
def test_sql_guard_mysql_allows_legitimate_analytical_queries(good_sql):
    ok, err = sql_guard.validate_readonly_sql(good_sql, dialect="mysql")
    assert ok, f"Expected MySQL SQL to be allowed ({good_sql!r}), got: {err}"


@pytest.mark.parametrize(
    "bad_sql",
    [
        "SELECT main.count(*)",
        "SELECT custom_evil()",
        'SELECT "custom_evil"()',
        'SELECT "exists"(1)',
    ],
)
def test_sql_guard_sqlite_blocks_schema_qualified_and_custom_functions(bad_sql):
    ok, err = sql_guard.validate_readonly_sql(bad_sql, dialect="sqlite")
    assert not ok, f"Expected SQLite SQL to be rejected: {bad_sql!r}"
    assert err


def test_sql_guard_unspecified_dialect_uses_strict_intersection():
    ok, err = sql_guard.validate_readonly_sql("SELECT COUNT(*), SUM(price) FROM items", dialect=None)
    assert ok, f"Expected intersection function query to be allowed, got: {err}"

    for bad_sql in (
        "SELECT custom_evil()",
        "SELECT pg_catalog.count(*)",
        "SELECT date_trunc('day', created_at)",
    ):
        ok, err = sql_guard.validate_readonly_sql(bad_sql, dialect=None)
        assert not ok, f"Expected unspecified-dialect SQL to be rejected: {bad_sql!r}"
        assert err


def test_sqlite_authorizer_blocks_registered_dangerous_and_custom_udfs(tmp_path):
    """SEC-04: real SQLite authorizer allowlist blocks readfile, writefile, and arbitrary registered Python UDFs."""
    db_path = _make_sqlite_db(tmp_path)
    called = []
    conn = sqlite3.connect(db_path)
    try:
        conn.create_function("readfile", 1, lambda p: (called.append("readfile"), b"SECRET")[1])
        conn.create_function("writefile", 2, lambda p, b: (called.append("writefile"), len(b))[1])
        conn.create_function("custom_evil_udf", 1, lambda x: (called.append("custom_evil_udf"), x)[1])

        # Blocked by execute_readonly_sqlite_df (both pre-flight AND engine authorizer)
        for q in (
            "SELECT readfile('/etc/passwd')",
            'SELECT "readfile"(\'/etc/passwd\')',
            "SELECT writefile('/tmp/x', x'00')",
            'SELECT "writefile"(\'/tmp/x\', x\'00\')',
            "SELECT custom_evil_udf(1)",
            'SELECT "custom_evil_udf"(1)',
        ):
            with pytest.raises(sql_guard.ReadOnlySQLViolation):
                sql_guard.execute_readonly_sqlite_df(conn, q)

        # Blocked even directly by SQLite's authorizer (bypassing pre-flight completely)
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(sql_guard._sqlite_readonly_authorizer)
        try:
            for q in (
                "SELECT readfile('/etc/passwd')",
                "SELECT writefile('/tmp/x', x'00')",
                "SELECT custom_evil_udf(1)",
                "SELECT random()",
            ):
                with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
                    conn.execute(q).fetchall()

            # Legitimate analytical functions still execute cleanly under allowlist
            row = conn.execute(
                "SELECT COUNT(*), ROUND(AVG(price), 2), UPPER(COALESCE(MIN(name), '')), "
                "SUBSTR(created_at, 1, 4), LENGTH(name) FROM items"
            ).fetchone()
            assert row[0] == 2
            assert row[1] == 17.75
            assert row[2] == "GADGET"
            assert row[3] == "2026"
        finally:
            conn.set_authorizer(None)
            conn.execute("PRAGMA query_only = OFF")

        assert called == []
    finally:
        conn.close()


def test_stream_db_to_excel_creates_and_disposes_engine_exactly_once(tmp_path, monkeypatch):
    """Priority 2: stream_db_to_excel must create the SQLAlchemy engine once and dispose it even on failure."""
    created = []
    disposed = []
    real_create_engine = stream.create_engine

    class TrackedEngine:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def dispose(self):
            disposed.append(True)
            return self._inner.dispose()

    def tracked_create(url, *args, **kwargs):
        eng = TrackedEngine(real_create_engine(url, *args, **kwargs))
        created.append(eng)
        return eng

    monkeypatch.setattr(stream, "create_engine", tracked_create)
    db_path = _make_sqlite_db(tmp_path)
    db_url = f"sqlite:///{db_path.as_posix()}"
    out_xlsx = tmp_path / "once.xlsx"

    # Failure path (blocked SQL) still creates exactly 1 engine and disposes it
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        stream.stream_db_to_excel("SELECT \"pg_sleep\"(0)", str(out_xlsx), db_url)
    assert len(created) == 1
    assert len(disposed) == 1

    # Success path also creates exactly 1 engine and disposes it
    created.clear()
    disposed.clear()
    res = stream.stream_db_to_excel("SELECT id, name FROM items", str(out_xlsx), db_url)
    assert res["status"] == "success"
    assert len(created) == 1
    assert len(disposed) == 1


def test_sqlite_authorizer_blocks_bypass_even_if_preflight_disabled(tmp_path):
    """Database-boundary check: SQLite set_authorizer + PRAGMA query_only blocks writes/ATTACH/extensions directly."""
    db_path = _make_sqlite_db(tmp_path)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("PRAGMA query_only = ON")
        conn.set_authorizer(sql_guard._sqlite_readonly_authorizer)

        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("INSERT INTO items VALUES (99, 'bad', '', '', '', 0)")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("DELETE FROM items WHERE id = 1")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("CREATE TABLE pwned (id INT)")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("ATTACH DATABASE ':memory:' AS evil")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("PRAGMA writable_schema = ON")
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("SELECT load_extension('evil')")

        # Legitimate read still succeeds under authorizer + query_only
        rows = conn.execute("SELECT COUNT(*) FROM items").fetchone()
        assert rows[0] == 2
    finally:
        conn.set_authorizer(None)
        conn.close()


def test_unsupported_dialect_fails_closed():
    """Unknown SQL dialects must fail closed rather than executing unguarded."""
    class FakeEngine:
        dialect = type("D", (), {"name": "oracle_custom"})()

    with pytest.raises(sql_guard.ReadOnlySQLViolation, match="not supported"):
        sql_guard.execute_readonly_dataframe(FakeEngine(), "SELECT 1")


def test_excel_db_all_readonly_paths_enforce_sql_guard(tmp_path):
    """SEC-04: verify stream, template, pipeline, engine, and auditor all reject non-readonly SQL."""
    db_path = _make_sqlite_db(tmp_path)
    db_url = f"sqlite:///{db_path.as_posix()}"
    tpl = _make_template_xlsx(tmp_path)
    out_xlsx = tmp_path / "out.xlsx"
    evil_sql = "DELETE FROM items WHERE id = 1"

    # 1. stream_db_to_excel
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        stream.stream_db_to_excel(evil_sql, str(out_xlsx), db_url)

    # 2. stream_db_to_template
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        stream.stream_db_to_template(evil_sql, str(tpl), str(out_xlsx), db_url)

    # 3. py_template_pipeline DB source ingestion
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        stream.py_template_pipeline(
            template_excel_path=str(tpl),
            output_excel_path=str(out_xlsx),
            sources=[{"name": "s", "type": "db", "connection": db_url, "query": evil_sql}],
            python_script="output_tables['t'] = s",
            targets=[{"table_name_in_script": "t", "sheet_name": "Sheet1"}],
        )

    # 4. run_cross_source_query DB source ingestion
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        engine.run_cross_source_query(
            sources=[{"name": "s", "type": "db", "connection": db_url, "query": evil_sql}],
            transformation_sql="SELECT * FROM s",
        )

    # 5. run_cross_source_query transformation_sql (SQLite ATTACH / write)
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        engine.run_cross_source_query(
            sources=[{"name": "s", "type": "db", "connection": db_url, "query": "SELECT * FROM items"}],
            transformation_sql="ATTACH DATABASE ':memory:' AS evil",
        )

    # 6. auditor._load_dataset / reconcile_db_vs_excel
    with pytest.raises(sql_guard.ReadOnlySQLViolation):
        auditor._load_dataset({"type": "db", "connection": db_url, "query": evil_sql})

    # Verify legitimate stream_db_to_excel & cross-source query still work end-to-end
    res = stream.stream_db_to_excel(
        "SELECT id, name, price FROM items WHERE note = 'DROP TABLE items'",
        str(out_xlsx),
        db_url,
    )
    assert res["status"] == "success"
    assert res["rows_streamed"] == 1

    xq = engine.run_cross_source_query(
        sources=[{"name": "s", "type": "db", "connection": db_url, "query": "SELECT id, name, price FROM items"}],
        transformation_sql="WITH hi AS (SELECT * FROM s WHERE price > 15) SELECT name, price FROM hi",
    )
    assert xq["status"] == "success"
    assert xq["result_rows"] == 1

    # Verify DB rows were never altered by any adversarial attempt
    eng = create_engine(db_url)
    try:
        df_check = sql_guard.execute_readonly_dataframe(eng, "SELECT COUNT(*) AS cnt FROM items")
        assert int(df_check["cnt"].iloc[0]) == 2
    finally:
        eng.dispose()


def test_query_unified_sources_blocks_export_targets_in_read_only(tmp_path):
    """SEC-04: query_unified_sources must not write to DB/Excel targets in read_only mode."""
    db_path = _make_sqlite_db(tmp_path)
    db_url = f"sqlite:///{db_path.as_posix()}"
    out_xlsx = tmp_path / "blocked.xlsx"

    tok = CURRENT_PERMISSION_MODE.set("read_only")
    try:
        with pytest.raises(PermissionError, match="read_only"):
            engine.run_cross_source_query(
                sources=[{"name": "s", "type": "db", "connection": db_url, "query": "SELECT id, name FROM items"}],
                transformation_sql="SELECT * FROM s",
                target={"type": "excel", "path": str(out_xlsx)},
            )
        with pytest.raises(PermissionError, match="read_only"):
            engine.run_cross_source_query(
                sources=[{"name": "s", "type": "db", "connection": db_url, "query": "SELECT id, name FROM items"}],
                transformation_sql="SELECT * FROM s",
                target={"type": "db", "connection": db_url, "table": "evil_out"},
            )
    finally:
        CURRENT_PERMISSION_MODE.reset(tok)

    assert not out_xlsx.exists()


# ---------------------------------------------------------------------------
# SEC-03: Isolated Python execution tests
# ---------------------------------------------------------------------------

def test_sandbox_fails_closed_without_in_process_exec(tmp_path, monkeypatch):
    """SEC-03: if no OS-enforced backend is available, execution must fail closed and never exec() in-process."""
    marker = tmp_path / "pwned_marker.txt"
    monkeypatch.setenv("MWS_EXCEL_DB_SANDBOX_BACKEND", "auto")
    monkeypatch.setenv("MWS_EXCEL_DB_SANDBOX_IMAGE", "mws-nonexistent-sandbox-image:never")
    monkeypatch.setattr(
        sandbox,
        "_run_appcontainer_backend",
        lambda work_dir, limits: (_ for _ in ()).throw(sandbox.SandboxUnavailableError("appcontainer unavailable")),
    )

    script = f"open(r'{marker}', 'w').write('IN_PROCESS_EXEC')"
    with pytest.raises(sandbox.SandboxUnavailableError, match="refusing to run python_script in-process"):
        sandbox.run_sandboxed_python_transform(
            loaded_sources={"s": pd.DataFrame({"a": [1, 2]})},
            python_script=script,
            targets=[{"table_name_in_script": "out"}],
        )

    assert not marker.exists()


def test_sandbox_disabled_via_env_flag(monkeypatch):
    """SEC-03: explicit disable flag blocks execution immediately."""
    monkeypatch.setenv("MWS_EXCEL_DB_ALLOW_PYTHON_PIPELINE", "0")
    with pytest.raises(sandbox.SandboxUnavailableError, match="disabled"):
        sandbox.run_sandboxed_python_transform(
            loaded_sources={},
            python_script="output_tables['t'] = pd.DataFrame({'a': [1]})",
            targets=[],
        )


def test_docker_command_enforces_hardened_isolation_flags(tmp_path):
    """SEC-03: verify Docker sandbox command enforces zero network, RO rootfs, no caps, non-root, limits, no env leak."""
    limits = sandbox.SandboxLimits(timeout_seconds=15, memory_limit_mb=256, cpu_cores=0.5, pids_limit=32)
    cmd = sandbox._build_docker_command("docker", "mws_test_c", "python-sandbox:local", tmp_path, limits)

    assert "--rm" in cmd
    assert "--network=none" in cmd
    assert "--read-only" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges:true" in cmd
    assert "--pids-limit=32" in cmd
    assert "--memory=256m" in cmd
    assert "--memory-swap=256m" in cmd
    assert "--cpus=0.5" in cmd
    assert "--user=65534:65534" in cmd
    assert any(flag.startswith("--tmpfs=/tmp:") for flag in cmd)
    assert any(flag.startswith("--mount=type=bind,") and "target=/work,rw" in flag for flag in cmd)
    assert "-I" in cmd


def test_docker_timeout_kills_and_cleans_up_container(tmp_path, monkeypatch):
    """SEC-03: Docker timeout must issue kill + rm -f and raise SandboxTimeoutError."""
    calls = []
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(sandbox, "_docker_image_available", lambda b, img: True)

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == "run":
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=0.1)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(sandbox.subprocess, "run", fake_run)

    with pytest.raises(sandbox.SandboxTimeoutError):
        sandbox._run_docker_backend(tmp_path, sandbox.SandboxLimits(timeout_seconds=0.1), "local:img")

    assert any(c[1] == "kill" for c in calls)
    assert any(c[1] == "rm" and "-f" in c for c in calls)


def test_read_job_outputs_rejects_traversal_and_limits(tmp_path):
    """SEC-03: host output ingestion must reject path traversal, oversize manifests, and table count abuse."""
    (tmp_path / "outputs").mkdir()
    secret = tmp_path / "secret.csv"
    secret.write_text("k\nv\n", encoding="utf-8")

    # Path traversal outside outputs/
    (tmp_path / "output_manifest.json").write_text(
        json.dumps({"status": "ok", "tables": {"evil": "../secret.csv"}}),
        encoding="utf-8",
    )
    with pytest.raises(sandbox.SandboxError, match="traversal|escaped"):
        sandbox._read_job_outputs(tmp_path, sandbox.SandboxLimits())

    # Absolute path rejection
    (tmp_path / "output_manifest.json").write_text(
        json.dumps({"status": "ok", "tables": {"evil": str(secret)}}),
        encoding="utf-8",
    )
    with pytest.raises(sandbox.SandboxError, match="traversal|escaped"):
        sandbox._read_job_outputs(tmp_path, sandbox.SandboxLimits())

    # Table count limit
    (tmp_path / "output_manifest.json").write_text(
        json.dumps({"status": "ok", "tables": {f"t{i}": f"outputs/t{i}.csv" for i in range(5)}}),
        encoding="utf-8",
    )
    with pytest.raises(sandbox.SandboxError, match="too many output tables"):
        sandbox._read_job_outputs(tmp_path, sandbox.SandboxLimits(max_output_tables=2))


def test_win32_hardened_job_object_creation_succeeds():
    """SEC-03: verify Win32 hardened Job Object with process/memory/CPU/UI limits initializes on Windows."""
    if sys.platform != "win32":
        pytest.skip("Windows-only test")
    import ctypes

    handle = sandbox._create_hardened_win32_job(sandbox.SandboxLimits(timeout_seconds=10, memory_limit_mb=256))
    assert handle
    ctypes.windll.kernel32.CloseHandle(handle)


def test_worker_script_runs_legitimate_pandas_transform(tmp_path):
    """Verify the CSV/JSON worker IPC contract executes legitimate pandas/numpy transforms cleanly."""
    limits = sandbox.SandboxLimits(timeout_seconds=10)
    src_df = pd.DataFrame({"item": ["A", "B"], "qty": [2, 5], "price": [10.0, 4.0]})
    script = (
        "s['total'] = s['qty'] * s['price']\n"
        "output_tables['summary'] = s[['item', 'total']]\n"
        "top_level_df = s.copy()\n"
    )
    targets = [
        {"table_name_in_script": "summary"},
        {"table_name_in_script": "top_level_df"},
    ]
    sandbox._stage_job_inputs(tmp_path, {"s": src_df}, script, targets, limits)
    proc = subprocess.run(
        [sys.executable, "-I", str(tmp_path / "_worker.py"), str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    outputs = sandbox._read_job_outputs(tmp_path, limits)
    assert set(outputs.keys()) == {"summary", "top_level_df"}
    assert list(outputs["summary"]["total"]) == [20.0, 20.0]
    assert len(outputs["top_level_df"]) == 2
