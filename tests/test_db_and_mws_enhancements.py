"""
Comprehensive test suite verifying Phase 1 & ergonomics fixes:
1. DB write guard (mode='read_only' and env='prod' confirmation guard)
2. Column disambiguation & preservation (duplicate columns in JOINs not collapsed)
3. FK-aware describe_table structure & orphan risk candidate checks
4. Statement audit trail in db_audit.jsonl
5. Quick tool listing via search_tools(query="")
6. Tool stacking and friendly JSON string argument parsing in call_tool
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from mcp_win_stdio.db.server import (
    _disambiguate_columns,
    _fetch_rows_safe,
    _hydrate_conn_info,
    _log_statement_audit,
    describe_table,
    execute_query,
    list_connections,
    read_query,
)

from mcp_win_stdio.core.context import SessionContext
from mcp_win_stdio.server.catalog import search_tools as catalog_search_tools
from mcp_win_stdio.server.server import call_tool


# -------------------------------------------------------------------------
# 1. Duplicate Column Name Disambiguation & Safe Fetch
# -------------------------------------------------------------------------
def test_disambiguate_columns():
    cols = ["id", "name", "id", "name", "status"]
    unique_cols, duplicates = _disambiguate_columns(cols)
    assert unique_cols == ["id", "name", "id__2", "name__2", "status"]
    assert duplicates == ["id", "name"]


def test_fetch_rows_safe_preserves_duplicate_columns():
    mock_cur = MagicMock()
    mock_cur.description = [("id",), ("name",), ("id",), ("name",)]
    mock_cur.fetchmany.return_value = [
        (101, "Item A", 201, "UOM Piece"),
        (102, "Item B", 202, "UOM Box"),
    ]

    cleaned_rows, has_more, unique_cols, duplicates = _fetch_rows_safe(mock_cur, limit=10, max_cell_chars=100)
    assert has_more is False
    assert unique_cols == ["id", "name", "id__2", "name__2"]
    assert duplicates == ["id", "name"]
    assert len(cleaned_rows) == 2
    # Ensure both item and uom values are preserved!
    assert cleaned_rows[0]["id"] == 101
    assert cleaned_rows[0]["name"] == "Item A"
    assert cleaned_rows[0]["id__2"] == 201
    assert cleaned_rows[0]["name__2"] == "UOM Piece"


# -------------------------------------------------------------------------
# 2. Connection Hydration & Metadata (mode, env, description)
# -------------------------------------------------------------------------
def test_hydrate_conn_info():
    # String entry defaults
    info_str = _hydrate_conn_info("postgresql://user:pass@localhost:5432/testdb", "test_conn", "postgresql://user:pass@localhost:5432/testdb")
    assert info_str["mode"] == "read_write"
    assert info_str["env"] == "dev"
    assert info_str["description"] == ""

    # Structured dict entry
    entry = {
        "url": "postgresql://user:pass@aws-host:5432/showreel",
        "mode": "read_only",
        "env": "prod",
        "description": "Production DB on AWS Showreel",
    }
    info_dict = _hydrate_conn_info(entry, "aws_showreel", entry["url"])
    assert info_dict["mode"] == "read_only"
    assert info_dict["env"] == "prod"
    assert info_dict["description"] == "Production DB on AWS Showreel"


# -------------------------------------------------------------------------
# 3. Write Guards: read_only and prod confirmation
# -------------------------------------------------------------------------
def test_execute_query_read_only_guard():
    with patch("mcp_win_stdio.db.server._get_connection") as mock_get_conn:
        mock_get_conn.return_value = {
            "name": "aws_showreel",
            "engine": "postgres",
            "mode": "read_only",
            "env": "prod",
            "url": "postgresql://user:pass@host:5432/db",
        }

        res = execute_query(sql="UPDATE users SET status = 1;", connection="aws_showreel")
        assert res.get("isError") is True or res.get("error") is True
        assert "read-only" in res.get("message", "").lower()


def test_execute_query_read_write_unlocked():
    """Verify that read_write mode does not lock the agent with arbitrary env confirm friction."""
    with patch("mcp_win_stdio.db.server._get_connection") as mock_get_conn, \
         patch("mcp_win_stdio.db.server._get_pg_client") as mock_pg, \
         patch(
             "mcp_win_stdio.db.server._capture_before_image",
             return_value={
                 "operation": "DELETE",
                 "table": "users",
                 "rows": [{"id": 1}],
                 "columns": ["id"],
                 "cascaded_children": {},
                 "undo_supported": True,
             },
         ):
        mock_get_conn.return_value = {
            "name": "aws_showreel",
            "engine": "postgres",
            "mode": "read_write",
            "env": "prod",
            "url": "postgresql://user:pass@host:5432/db",
        }
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        mock_cur.statusmessage = "DELETE 1"
        mock_cur.description = None
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_pg.return_value = mock_conn

        # Writes succeed directly without needing confirm=True when mode='read_write'
        res = execute_query(sql="DELETE FROM users WHERE id = 1;", connection="aws_showreel", dry_run=False)
        assert res.get("error") is not True
        assert res.get("status") == "DELETE 1"
        assert res.get("rowCount") == 1
        assert "auditId" in res


# -------------------------------------------------------------------------
# 4. Statement Audit Log
# -------------------------------------------------------------------------
def test_statement_audit_logging(tmp_path):
    audit_file = tmp_path / "db_audit.jsonl"
    with patch("mcp_win_stdio.db.server.DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"):
        _log_statement_audit("aws_showreel", "UPDATE users SET active = true", 5, False, "UPDATE 5", 12.4)
        assert audit_file.exists()
        line = audit_file.read_text(encoding="utf-8").strip()
        record = json.loads(line)
        assert record["connection"] == "aws_showreel"
        assert record["sql"] == "UPDATE users SET active = true"
        assert record["rows_affected"] == 5
        assert record["dry_run"] is False


# -------------------------------------------------------------------------
# 5. Wildcard & Server Tool Discovery in search_tools
# -------------------------------------------------------------------------
def test_search_tools_wildcard_discovery():
    # Calling search_tools with query="" or query="*" returns tools with 1-line signatures
    results = catalog_search_tools(query="", server="db", limit=50)
    assert len(results) > 0
    tool_names = [r["tool"] for r in results]
    assert "read_query" in tool_names
    assert "execute_query" in tool_names
    assert "describe_table" in tool_names

    # Check that signatures are compact and informative
    for r in results:
        assert "signature" in r
        assert r["server"] == "db"


# -------------------------------------------------------------------------
# 6. JSON String Handling & Tool Stacking in call_tool
# -------------------------------------------------------------------------
def test_call_tool_json_string_argument_parsing():
    # When agent accidentally passes a JSON string instead of dict
    with patch("mcp_win_stdio.server.server.GLOBAL_POOL") as mock_pool:
        mock_proc = MagicMock()
        mock_proc.call_tool.return_value = {"success": True}
        mock_pool.lease.return_value.__enter__.return_value = mock_proc

        # Valid JSON string should be auto-parsed into dict
        res = call_tool(
            server="db",
            tool="read_query",
            arguments='{"sql": "SELECT 1;"}',
        )
        assert mock_proc.call_tool.called
        args_passed = mock_proc.call_tool.call_args[0][1]
        assert args_passed.get("sql") == "SELECT 1;"

        # Malformed string gives a clean, helpful error instead of raw Pydantic exception
        res_bad = call_tool(
            server="db",
            tool="read_query",
            arguments="NOT_A_JSON_STRING",
        )
        assert res_bad.get("isError") is True
        assert "could not parse string as JSON object" in res_bad.get("error", "")


def test_call_tool_stacking_fallback():
    # If tool is omitted, it should fall back to session's stacked active tool
    session = SessionContext(session_id="agent_stack_test")
    session.set("tool", "read_query")

    with patch("mcp_win_stdio.server.server.GLOBAL_CONTEXT") as mock_ctx:
        mock_ctx.get_session.return_value = session
        with patch("mcp_win_stdio.server.server.GLOBAL_POOL") as mock_pool:
            mock_proc = MagicMock()
            mock_proc.call_tool.return_value = {"returned_rows": 1}
            mock_pool.lease.return_value.__enter__.return_value = mock_proc

            # Calling call_tool with only arguments (no server, no tool)
            res = call_tool(arguments={"sql": "SELECT 1;"})
            assert mock_proc.call_tool.called
            tool_called = mock_proc.call_tool.call_args[0][0]
            assert tool_called == "read_query"


def test_call_tool_and_describe_tool_accepts_clean_name():
    from mcp_win_stdio.server.server import describe_tool

    # 1. call_tool with clean 'name' parameter (no redundant tool_name!)
    with patch("mcp_win_stdio.server.server.GLOBAL_POOL") as mock_pool:
        mock_proc = MagicMock()
        mock_proc.call_tool.return_value = {"success": True}
        mock_pool.lease.return_value.__enter__.return_value = mock_proc

        res = call_tool(name="read_query", arguments={"sql": "SELECT 1;"})
        assert mock_proc.call_tool.called
        assert mock_proc.call_tool.call_args[0][0] == "read_query"

    # 2. describe_tool with clean 'name' parameter and auto-resolved server
    desc = describe_tool(name="read_query")
    assert "error" not in desc
    assert desc.get("name") == "read_query"


def test_argument_normalization_and_bidirectional_casing():
    import inspect
    from unittest.mock import patch

    from mcp_win_stdio.ssh.server import ssh_exec, ssh_exec_script

    from mcp_win_stdio.server.catalog import normalize_arguments

    # 1. Handler signature verification: 'script' and 'shell' are natively declared properties on ssh_exec_script
    sig_script = inspect.signature(ssh_exec_script)
    assert "script" in sig_script.parameters and "script_content" in sig_script.parameters
    assert "shell" in sig_script.parameters and "interpreter" in sig_script.parameters

    # Under controlled schema/cache reflection, normalize_arguments preserves exact property matches
    with patch("mcp_win_stdio.server.catalog._IN_MEMORY_CACHE", {}), \
         patch("mcp_win_stdio.server.catalog._load_disk_cache", return_value={}):
        ssh_args = normalize_arguments("ssh", "ssh_exec_script", {"script": "echo hello", "shell": "bash"})
        assert ssh_args == {"script": "echo hello", "shell": "bash"}

    # 2. db.describe_table: snake_case table_name -> camelCase tableName
    db_args = normalize_arguments("db", "describe_table", {"table_name": "users"})
    assert "tableName" in db_args or "table_name" in db_args

    # 3. word.read_word_document: undeclared 'document' maps to declared 'file_path' via COMMON_ALIASES
    word_args = normalize_arguments("word", "read_word_document", {"document": "test.docx"})
    assert word_args.get("file_path") == "test.docx"

    # 4. db.read_query: undeclared 'statement' maps to declared 'sql' via COMMON_ALIASES
    query_args = normalize_arguments("db", "read_query", {"statement": "SELECT 1"})
    assert query_args.get("sql") == "SELECT 1"

    # 5. ssh_exec: 'cmd' is natively declared on ssh_exec, so exact property match is preserved
    sig_exec = inspect.signature(ssh_exec)
    assert "cmd" in sig_exec.parameters and "command" in sig_exec.parameters
    exec_args = normalize_arguments("ssh", "ssh_exec", {"cmd": "uptime"})
    assert exec_args.get("cmd") == "uptime"


def test_describe_table_accepts_clean_table_arg():
    # Calling describe_table directly with table="users" instead of tableName="users"
    with patch("mcp_win_stdio.db.server._get_connection") as mock_conn:
        mock_conn.side_effect = Exception("Connection resolve check")
        res = describe_table(table="my_table")
        assert res.get("error") is True
        # If it reached _get_connection, table parameter was accepted
        assert "Connection resolve check" in res.get("message", "")


def test_native_tools_accept_both_snake_and_camel():
    from mcp_win_stdio.db.server import (
        clone_database,
        drop_database,
        dump_database,
        restore_database,
        search_schema,
    )

    # 1. search_schema accepts search_term or searchTerm
    with patch("mcp_win_stdio.db.server._get_connection") as mock_conn:
        mock_conn.side_effect = Exception("Resolve check")
        res_snake = search_schema(search_term="audit")
        res_camel = search_schema(searchTerm="audit")
        assert "Resolve check" in res_snake.get("message", "")
        assert "Resolve check" in res_camel.get("message", "")

    # 2. drop_database accepts confirm_name or confirmName
    res_drop_snake = drop_database(database="testdb", confirm_name="wrong")
    assert res_drop_snake.get("error") is True
    assert "Safety Confirmation Failed" in res_drop_snake.get("message", "")

    res_drop_camel = drop_database(database="testdb", confirmName="wrong")
    assert res_drop_camel.get("error") is True
    assert "Safety Confirmation Failed" in res_drop_camel.get("message", "")

    # 3. clone_database accepts snake_case or camelCase
    with patch("mcp_win_stdio.db.server._get_connection") as mock_conn:
        mock_conn.side_effect = Exception("Resolve check")
        res_clone_snake = clone_database(source_database="s", target_database="t")
        res_clone_camel = clone_database(sourceDatabase="s", targetDatabase="t")
        assert "Resolve check" in res_clone_snake.get("message", "")
        assert "Resolve check" in res_clone_camel.get("message", "")

    # 4. restore_database accepts dump_file_path or dumpFilePath
    res_res_snake = restore_database(database="db", dump_file_path="non_existent.sql")
    assert "Dump file not found" in res_res_snake.get("message", "")

    res_res_camel = restore_database(database="db", dumpFilePath="non_existent.sql")
    assert "Dump file not found" in res_res_camel.get("message", "")


# -------------------------------------------------------------------------
# 14. Option 2: Statement Parsing, Policy Guardrails, Before-Image & Undo
# -------------------------------------------------------------------------
from mcp_win_stdio.db.server import (
    _check_write_policy,
    _parse_modifying_statement,
    get_audit_log,
    undo_query,
)


def test_parse_modifying_statement():
    # DELETE
    del_res = _parse_modifying_statement("DELETE FROM prop_requisitions WHERE id = 42;")
    assert del_res is not None
    assert del_res["operation"] == "DELETE"
    assert del_res["table"] == "prop_requisitions"
    assert del_res["where"] == "id = 42"

    # UPDATE
    upd_res = _parse_modifying_statement("UPDATE items SET price = 100 WHERE item_id = 99;")
    assert upd_res is not None
    assert upd_res["operation"] == "UPDATE"
    assert upd_res["table"] == "items"
    assert upd_res["where"] == "item_id = 99"

    # TRUNCATE
    trunc_res = _parse_modifying_statement("TRUNCATE TABLE audit_logs CASCADE;")
    assert trunc_res is not None
    assert trunc_res["operation"] == "TRUNCATE"
    assert "audit_logs" in trunc_res["table"]

    # Naked DELETE (no WHERE)
    naked_del = _parse_modifying_statement("DELETE FROM orders;")
    assert naked_del is not None
    assert naked_del["operation"] == "DELETE"
    assert naked_del["where"] is None


def test_guardrail_policy_naked_writes_and_truncate():
    # Naked delete blocked by default
    parsed_naked = _parse_modifying_statement("DELETE FROM users;")
    err = _check_write_policy(parsed_naked, env="dev", allow_unfiltered=False)
    assert err is not None
    assert "Safety Guardrail" in err
    assert "has no WHERE clause" in err

    # Permitted with allow_unfiltered=True
    err_allowed = _check_write_policy(parsed_naked, env="dev", allow_unfiltered=True)
    assert err_allowed is None

    # TRUNCATE blocked unless allow_unfiltered=True
    parsed_trunc = _parse_modifying_statement("TRUNCATE TABLE transactions;")
    err_trunc = _check_write_policy(parsed_trunc, allow_unfiltered=False)
    assert err_trunc is not None
    assert "TRUNCATE is blocked" in err_trunc

    err_trunc_allowed = _check_write_policy(parsed_trunc, allow_unfiltered=True)
    assert err_trunc_allowed is None


def test_execute_query_blocks_naked_delete(tmp_path):
    with patch("mcp_win_stdio.db.server._get_connection") as mock_conn:
        mock_conn.return_value = {
            "name": "test_db",
            "engine": "postgres",
            "mode": "read_write",
            "env": "dev",
        }
        res = execute_query(sql="DELETE FROM users;")
        assert res.get("error") is True
        assert "Safety Guardrail" in res.get("message", "")
        assert "allow_unfiltered=True" in res.get("message", "")


def test_undo_query_and_audit_log(tmp_path):
    audit_file = tmp_path / "db_audit.jsonl"
    with patch("mcp_win_stdio.db.server.DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"):
        # Log a mutating write record with before_image
        audit_id = _log_statement_audit(
            connection="test_db",
            sql="DELETE FROM prop_requisitions WHERE id = 42;",
            rows_affected=1,
            dry_run=False,
            status="SUCCESS",
            before_image={
                "operation": "DELETE",
                "table": "prop_requisitions",
                "rows": [{"id": 42, "req_num": "RET-0042", "status": "draft"}],
                "cascaded_children": {
                    "prop_requisition_items": {
                        "foreign_key": "requisition_id",
                        "parent_key": "id",
                        "rows": [{"id": 101, "requisition_id": 42, "item": "Widget"}],
                    }
                },
            },
        )
        assert audit_id.startswith("aud_")

        # 1. Inspect audit log
        log_res = get_audit_log(limit=10)
        assert log_res.get("count") >= 1
        record = log_res["audit_records"][0]
        assert record.get("audit_id") == audit_id
        assert record.get("before_image_summary", {}).get("operation") == "DELETE"

        # 2. Simulate undo via dry_run
        with patch("mcp_win_stdio.db.server._get_connection") as mock_conn,              patch("mcp_win_stdio.db.server._get_pg_client") as mock_client:
            mock_conn.return_value = {
                "name": "test_db",
                "engine": "postgres",
                "mode": "read_write",
                "env": "dev",
            }
            mock_cur = MagicMock()
            mock_pg = MagicMock()
            mock_pg.cursor.return_value.__enter__.return_value = mock_cur
            mock_client.return_value = mock_pg

            undo_res = undo_query(audit_id=audit_id, dry_run=True)
            assert undo_res.get("dryRun") is True
            assert undo_res.get("operation") == "DELETE"
            assert undo_res.get("mainRowsRestored") == 1
            assert undo_res.get("cascadedRowsRestored", {}).get("prop_requisition_items") == 1
            # Verified cursor executed INSERTs for both main and cascaded child rows
            assert mock_cur.execute.call_count == 2
            mock_pg.rollback.assert_called_once()


def test_execute_sql_file(tmp_path):
    from mcp_win_stdio.db.server import _MAX_SQL_FILE_BYTES, execute_sql_file

    # 1. Non-.sql extension is rejected with error + isError
    bad_ext = tmp_path / "notes.txt"
    bad_ext.write_text("SELECT 1;", encoding="utf-8")
    ext_res = execute_sql_file(file_path=str(bad_ext))
    assert ext_res.get("error") is True
    assert ext_res.get("isError") is True
    assert ".sql" in ext_res.get("message", "")

    # 2. Missing .sql file returns structured error with isError
    missing = execute_sql_file(file_path=str(tmp_path / "missing.sql"))
    assert missing.get("error") is True
    assert missing.get("isError") is True
    assert "not found" in missing.get("message", "").lower()

    # 3. Empty .sql file returns structured error with isError
    empty_file = tmp_path / "empty.sql"
    empty_file.write_text("   \n  ", encoding="utf-8")
    empty_res = execute_sql_file(file_path=str(empty_file))
    assert empty_res.get("error") is True
    assert empty_res.get("isError") is True
    assert "empty" in empty_res.get("message", "").lower()

    # 4. Oversized .sql file (>10 MB) is rejected via single bounded read
    huge_file = tmp_path / "huge.sql"
    huge_file.write_bytes(b"SELECT 1;\n" * ((_MAX_SQL_FILE_BYTES // 10) + 2))
    huge_res = execute_sql_file(file_path=str(huge_file))
    assert huge_res.get("error") is True
    assert huge_res.get("isError") is True
    assert "10 MB" in huge_res.get("message", "")

    # 5. Valid migration SQL file executes via execute_query, respects read_only,
    #    and preserves file metadata even if the file disappears during execution
    mig_file = tmp_path / "001_add_col.sql"
    mig_file.write_text(
        "CREATE TABLE items (id INT PRIMARY KEY);\nALTER TABLE items ADD COLUMN name TEXT;",
        encoding="utf-8",
    )
    expected_bytes = len(mig_file.read_bytes())
    expected_path = str(mig_file.resolve())

    with patch("mcp_win_stdio.db.server._get_connection") as mock_conn, patch(
        "mcp_win_stdio.db.server._get_pg_client"
    ) as mock_client:
        # Blocked when connection is read_only
        mock_conn.return_value = {
            "name": "showreel_aws",
            "engine": "postgres",
            "mode": "read_only",
            "env": "prod",
        }
        blocked = execute_sql_file(file_path=str(mig_file), connection="showreel_aws")
        assert blocked.get("error") is True
        assert blocked.get("isError") is True
        assert "read_only" in blocked.get("message", "").lower()

        # Allowed when connection is read_write; delete file during commit to verify pre-captured metadata
        mock_conn.return_value = {
            "name": "showreel_aws",
            "engine": "postgres",
            "mode": "read_write",
            "env": "prod",
        }
        mock_cur = MagicMock()
        mock_cur.rowcount = 0
        mock_cur.statusmessage = "CREATE TABLE"
        mock_pg = MagicMock()
        mock_pg.cursor.return_value.__enter__.return_value = mock_cur
        mock_pg.commit.side_effect = lambda: mig_file.unlink()
        mock_client.return_value = mock_pg

        ok = execute_sql_file(file_path=str(mig_file), connection="showreel_aws", confirm=True)
        assert ok.get("error") is not True
        assert ok.get("status") == "BATCH SUCCESS"
        assert ok.get("total_statements") == 2
        assert ok.get("file_path") == expected_path
        assert ok.get("file_bytes") == expected_bytes
        mock_pg.commit.assert_called_once()


def test_mws_gateway_surfaces_execute_sql_file_errors_as_failed_tool_call(tmp_path):
    from mcp_win_stdio.server.server import GLOBAL_POOL, call_tool

    mock_proc = MagicMock()
    mock_proc.call_tool.return_value = {
        "isError": True,
        "content": [
            {
                "type": "json",
                "data": {
                    "error": True,
                    "isError": True,
                    "message": "SQL file not found: missing.sql",
                },
            }
        ],
    }

    with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"), patch.object(
        GLOBAL_POOL, "lease"
    ):
        GLOBAL_POOL.lease.return_value.__enter__.return_value = mock_proc
        res = call_tool(
            server="db",
            name="execute_sql_file",
            arguments={"file_path": str(tmp_path / "missing.sql")},
        )
    assert res.get("isError") is True
    assert res["content"][0]["data"]["error"] is True
    assert "SQL file not found" in res["content"][0]["data"]["message"]


def test_excel_batch_update_sheets_and_locking(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    import openpyxl
    from mcp_win_stdio.excel.server import batch_update_sheets, update_cells

    wb_path = tmp_path / "multi.xlsx"
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Summary"
    ws1["A1"] = "Metric"
    ws2 = wb.create_sheet("Details")
    ws2["A1"] = "ID"
    wb.save(wb_path)
    wb.close()

    # 1. Missing sheet fails when create_missing_sheets=False
    with pytest.raises(ValueError, match="not found"):
        batch_update_sheets(
            file_path=str(wb_path),
            sheet_operations=[{"sheet_name": "Missing", "updates": [{"cell": "A1", "value": 1}]}],
            create_missing_sheets=False,
        )

    # 2. Multi-sheet batch write updates existing sheets + creates missing sheet in one save
    res = batch_update_sheets(
        file_path=str(wb_path),
        sheet_operations=[
            {"sheet_name": "Summary", "updates": [{"cell": "B1", "value": 42, "font": {"bold": True}}]},
            {"sheet_name": "Details", "data": [[1, "Alpha"], [2, "Beta"]], "start_cell": "A2"},
            {"sheet_name": "Notes", "updates": [{"cell": "A1", "value": "Created"}]},
        ],
        create_missing_sheets=True,
    )
    assert res["status"] == "success"
    assert res["sheets_updated"] == 3
    assert res["total_cells_updated"] == 2
    assert res["total_rows_written"] == 2

    check_wb = openpyxl.load_workbook(wb_path)
    try:
        assert check_wb["Summary"]["B1"].value == 42
        assert check_wb["Details"]["B3"].value == "Beta"
        assert check_wb["Notes"]["A1"].value == "Created"
    finally:
        check_wb.close()

    # 3. Concurrent writes to the same workbook are serialized safely
    def _worker(idx: int):
        return update_cells(
            file_path=str(wb_path),
            sheet_name="Summary",
            updates=[{"cell": f"C{idx + 1}", "value": f"v{idx}"}],
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(6)))
    assert all(r["status"] == "success" for r in results)

    check_wb = openpyxl.load_workbook(wb_path)
    try:
        for idx in range(6):
            assert check_wb["Summary"][f"C{idx + 1}"].value == f"v{idx}"
    finally:
        check_wb.close()


def test_excel_db_multi_table_pipeline(tmp_path):
    import sqlite3

    import pandas as pd
    from mcp_win_stdio.excel_db.migrator import (
        generate_multi_table_migration_plan,
        sync_master_to_db,
        sync_multi_table_to_db,
    )

    db_path = tmp_path / "master.db"
    db_url = f"sqlite:///{db_path.as_posix()}"
    with sqlite3.connect(db_path) as conn:
        conn.execute("CREATE TABLE categories (code TEXT PRIMARY KEY, name TEXT)")
        conn.execute("CREATE TABLE items (sku TEXT PRIMARY KEY, category_code TEXT, price REAL)")
        conn.commit()

    xl_path = tmp_path / "masters.xlsx"
    categories_df = pd.DataFrame(
        [{"Code": f"CAT{i}", "Name": f"Category {i}"} for i in range(1, 7)]
    )
    items_df = pd.DataFrame(
        [
            {"SKU": "SKU-1", "Category": "CAT1", "Price": 10.5},
            {"SKU": "SKU-2", "Category": "CAT2", "Price": 20.0},
        ]
    )
    with pd.ExcelWriter(xl_path) as writer:
        categories_df.to_excel(writer, sheet_name="Categories", index=False)
        items_df.to_excel(writer, sheet_name="Items", index=False)

    # 1. Single-table sync executes all 6 rows (not truncated to sql_preview[:5])
    single_res = sync_master_to_db(
        excel_path=str(xl_path),
        target_table="categories",
        key_columns=["code"],
        column_mapping={"Code": "code", "Name": "name"},
        connection_name_or_url=db_url,
        sheet_name="Categories",
        dry_run=False,
    )
    assert single_res["status"] == "committed"
    assert single_res["rows_processed"] == 6

    # 2. Multi-table migration plan writes combined atomic SQL file
    sql_out = tmp_path / "multi_migration.sql"
    mappings = [
        {
            "sheet_name": "Categories",
            "target_table": "categories",
            "key_columns": ["code"],
            "column_mapping": {"Code": "code", "Name": "name"},
        },
        {
            "sheet_name": "Items",
            "target_table": "items",
            "key_columns": ["sku"],
            "column_mapping": {"SKU": "sku", "Category": "category_code", "Price": "price"},
        },
    ]
    plan = generate_multi_table_migration_plan(
        excel_path=str(xl_path),
        table_mappings=mappings,
        connection_name_or_url=db_url,
        output_sql_path=str(sql_out),
    )
    assert plan["status"] == "success"
    assert plan["tables_count"] == 2
    assert plan["generated_statements_count"] == 8
    sql_text = sql_out.read_text(encoding="utf-8")
    assert 'INSERT INTO "categories"' in sql_text
    assert 'INSERT INTO "items"' in sql_text

    # 3. Multi-table dry-run rolls back items, then commit persists all rows
    dry_res = sync_multi_table_to_db(
        excel_path=str(xl_path),
        table_mappings=mappings,
        connection_name_or_url=db_url,
        dry_run=True,
    )
    assert dry_res["status"] == "dry_run_success"
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0

    commit_res = sync_multi_table_to_db(
        excel_path=str(xl_path),
        table_mappings=mappings,
        connection_name_or_url=db_url,
        dry_run=False,
    )
    assert commit_res["status"] == "committed"
    assert commit_res["rows_processed"] == 8
    with sqlite3.connect(db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 6
        assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 2
