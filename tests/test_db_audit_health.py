"""
Unit tests for PostgreSQL audit_database_health improvements.
"""

from unittest.mock import MagicMock, patch


def test_audit_database_health_defaults_to_all_schemas():
    """Verify that audit_database_health defaults to None (audits all schemas)."""
    from mcp_win_stdio.db.server import audit_database_health

    fake_conn_info = {
        "engine": "postgres",
        "name": "mock_pg",
        "database": "mock_db",
        "url": "postgresql://user:pass@localhost:5432/mock_db",
    }

    mock_cur = MagicMock()
    mock_cur.__enter__.return_value = mock_cur
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    # Mock cursor responses
    # Query 0: schemas
    # Query 0b: stats_reset
    # Query 1: unindexed FKs
    # Query 2: unused indexes
    # Query 3: bloated tables
    mock_cur.fetchall.side_effect = [
        [{"nspname": "public"}, {"nspname": "auth"}, {"nspname": "props_management"}],
        [],  # FKs
        [
            {
                "schemaname": "public",
                "table_name": "users",
                "index_name": "idx_users_email",
                "idx_scan": 0,
                "raw_bytes": 16384,
                "index_size": "16 kB",
            }
        ],  # Unused indexes
        [],  # Bloated tables
    ]
    mock_cur.fetchone.return_value = {"stats_reset": None, "stats_age": None}

    with (
        patch("mcp_win_stdio.db.server._get_connection", return_value=fake_conn_info),
        patch("mcp_win_stdio.db.server._get_pg_client", return_value=mock_conn),
    ):
        res = audit_database_health(connection="mock_pg")

        assert res["audited_schema"] == "all"
        assert res["available_user_schemas"] == ["public", "auth", "props_management"]
        assert res["summary"]["unused_indexes_total"] == 1
        assert res["summary"]["unused_indexes_by_schema"] == {"public": 1}
        assert "idx_users_email" in res["unused_indexes"][0]["index"]


def test_audit_database_health_error_includes_traceback_and_step():
    """Verify that unexpected exceptions capture failing_step and traceback."""
    from mcp_win_stdio.db.server import audit_database_health

    fake_conn_info = {
        "engine": "postgres",
        "name": "mock_pg",
        "database": "mock_db",
        "url": "postgresql://user:pass@localhost:5432/mock_db",
    }

    mock_conn = MagicMock()
    mock_conn.cursor.side_effect = IndexError("tuple index out of range")

    with (
        patch("mcp_win_stdio.db.server._get_connection", return_value=fake_conn_info),
        patch("mcp_win_stdio.db.server._get_pg_client", return_value=mock_conn),
    ):
        res = audit_database_health(connection="mock_pg")

        assert res["error"] is True
        assert res["error_type"] == "IndexError"
        assert "tuple index out of range" in res["message"]
        assert "failing_step" in res
        assert "traceback" in res


def test_audit_database_health_mariadb_quick_and_deep():
    """Verify MariaDB variant detection, server-wide connection scope, and deep checks."""
    from mcp_win_stdio.db.server import audit_database_health

    fake_conn_info = {
        "engine": "mysql",
        "name": "ijitest",
        "database": "test_db",
        "host": "localhost",
        "port": 3306,
        "user": "root",
        "password": "",
    }

    mock_cur = MagicMock()
    mock_cur.__enter__.return_value = mock_cur
    mock_conn = MagicMock()
    mock_conn.cursor.return_value = mock_cur

    mock_cur.fetchone.side_effect = [
        {"version": "12.3.4-MariaDB-log", "current_db": "test_db"},
        {"Value": "110"},
        {"Value": "2000"},
        {"total_bytes": 3544187, "table_count": 5},
    ]
    mock_cur.fetchall.side_effect = [
        [{"table_schema": "test_db", "table_name": "orders", "column_name": "user_id", "referenced_table": "users", "referenced_column": "id"}],
        [],  # tables without pk
    ]

    with (
        patch("mcp_win_stdio.db.server._get_connection", return_value=fake_conn_info),
        patch("mcp_win_stdio.db.server._get_mysql_client", return_value=mock_conn),
    ):
        res = audit_database_health(connection="ijitest", mode="quick")

    assert res["server_variant"] == "mariadb"
    assert res["version"] == "12.3.4-MariaDB-log"
    assert res["read_only"] is True
    assert res["overall_status"] == "warnings_found"
    assert res["summary"]["unindexed_foreign_keys"] == 1
    conn_check = next(c for c in res["checks"] if c["id"] == "connections")
    assert conn_check["scope"] == "server_wide"
    assert conn_check["evidence"]["active_connections"] == 110


def test_dump_database_mysql_schema_only_and_no_password_in_argv(tmp_path):
    """Verify schema_only (snake_case) is honored and MySQL password is NOT passed via -p."""
    from mcp_win_stdio.db.server import dump_database

    out_file = tmp_path / "schema.sql"
    fake_conn_info = {
        "engine": "mysql",
        "name": "mock_mysql",
        "database": "app_db",
        "host": "127.0.0.1",
        "port": 3306,
        "user": "app",
        "password": "SUPER_SECRET_PASSWORD",
    }

    captured = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = list(cmd)
        out_file.write_text("-- dump", encoding="utf-8")
        r = MagicMock()
        r.returncode = 0
        r.stderr = ""
        return r

    with (
        patch("mcp_win_stdio.db.server._get_connection", return_value=fake_conn_info),
        patch("mcp_win_stdio.db.server.shutil.which", return_value="/usr/bin/mysqldump"),
        patch("mcp_win_stdio.db.server.subprocess.run", side_effect=fake_run),
    ):
        res = dump_database(connection="mock_mysql", output_path=str(out_file), schema_only=True)

    assert res["success"] is True
    assert res["schema_only"] is True
    assert res["schemaOnly"] is True
    assert "--no-data" in captured["cmd"]
    assert all("SUPER_SECRET_PASSWORD" not in arg for arg in captured["cmd"])
    assert any(arg.startswith("--defaults-extra-file=") for arg in captured["cmd"])


def test_dump_database_sqlite_backup(tmp_path):
    """Verify SQLite online backup API works without external CLI tools."""
    import sqlite3

    from mcp_win_stdio.db.server import dump_database

    src_db = tmp_path / "src.sqlite"
    dst_db = tmp_path / "backup.sqlite"
    c = sqlite3.connect(src_db)
    c.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)")
    c.execute("INSERT INTO t (name) VALUES ('hello')")
    c.commit()
    c.close()

    fake_conn_info = {"engine": "sqlite", "name": "local_sq", "database": str(src_db), "path": str(src_db)}
    with patch("mcp_win_stdio.db.server._get_connection", return_value=fake_conn_info):
        res = dump_database(connection="local_sq", output_path=str(dst_db))

    assert res["success"] is True
    assert res["format"] == "sqlite"
    assert res["strategy"] == "driver"
    verify = sqlite3.connect(dst_db)
    assert verify.execute("SELECT name FROM t").fetchone()[0] == "hello"
    verify.close()
