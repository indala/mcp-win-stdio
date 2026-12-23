"""
Regression tests for Deep Audit Medium-Severity Remediations (Findings 1-4):
  1. SQL CTE mutations bypassing write guardrails & before-image side-effects.
  2. Child-process stderr pipe draining (MCPProcess & ProcessSupervisor), redaction, and fallback.
  3. Failed discovery results not cached as permanent empty catalogs.
  4. manage_context(action='list_sessions' / 'session_info') caller-only isolation & trusted identity.
"""

import json
import sys
import time
from datetime import UTC
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# ==============================================================================
# Finding 1: SQL CTE Mutations & Before-Image Safety
# ==============================================================================


class TestCteMutationSafeguards:
    def test_cte_unfiltered_delete_blocked_by_default(self):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        sql = "WITH stale AS (SELECT id FROM accounts WHERE old = true) DELETE FROM accounts;"
        parsed = _parse_modifying_statement(sql)
        assert parsed is not None
        assert parsed["operation"] == "DELETE"
        assert parsed["table"] == "accounts"
        assert parsed["where"] is None
        err = _check_write_policy(parsed, allow_unfiltered=False)
        assert err is not None
        assert "WHERE" in err or "allow_unfiltered" in err

    def test_cte_unfiltered_update_blocked_by_default(self):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        sql = "WITH target AS (SELECT id FROM users) UPDATE users SET active = false;"
        parsed = _parse_modifying_statement(sql)
        assert parsed is not None
        assert parsed["operation"] == "UPDATE"
        assert parsed["where"] is None
        err = _check_write_policy(parsed, allow_unfiltered=False)
        assert err is not None

    def test_data_modifying_cte_classified_and_blocked(self):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        sql = (
            "WITH removed AS (DELETE FROM old_rows WHERE id = 1 RETURNING id) "
            "UPDATE accounts SET stale = true WHERE id IN (SELECT id FROM removed);"
        )
        parsed = _parse_modifying_statement(sql)
        assert parsed is not None
        assert parsed["operation"] == "DATA_MODIFYING_CTE"
        err = _check_write_policy(parsed, allow_unfiltered=False)
        assert err is not None
        assert "DATA_MODIFYING_CTE" in err or "allow_unfiltered" in err
        assert _check_write_policy(parsed, allow_unfiltered=True) is None

    def test_capture_before_image_never_executes_for_cte(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        sql = "WITH ids AS (SELECT nextval('seq_x') AS id) DELETE FROM items WHERE id IN (SELECT id FROM ids);"
        parsed = _parse_modifying_statement(sql)
        assert parsed is not None
        mock_cur = MagicMock()
        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None
        assert result is not None
        assert result["undo_supported"] is False
        assert "CTE" in result["capture_error"]
        mock_cur.execute.assert_not_called()

    def test_capture_failure_rolls_back_savepoint_and_returns_reason(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement("UPDATE items SET active = false WHERE id = 1")
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(sql, *args):
            if sql.startswith("SELECT * FROM"):
                raise RuntimeError("snapshot relation alias missing")

        mock_cur.execute.side_effect = execute_side_effect
        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is False
        assert "snapshot relation alias missing" in result["capture_error"]
        executed = [call.args[0] for call in mock_cur.execute.call_args_list]
        assert "SAVEPOINT mws_before_image" in executed
        assert "ROLLBACK TO SAVEPOINT mws_before_image" in executed
        assert "RELEASE SAVEPOINT mws_before_image" in executed

    def test_capture_savepoint_recovery_failure_raises(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement("UPDATE items SET active = false WHERE id = 1")
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(sql, *args):
            if sql.startswith("SELECT * FROM"):
                raise RuntimeError("snapshot failed")
            if sql == "ROLLBACK TO SAVEPOINT mws_before_image":
                raise RuntimeError("savepoint rollback failed")

        mock_cur.execute.side_effect = execute_side_effect
        with pytest.raises(RuntimeError, match="snapshot failed.*savepoint recovery also failed.*savepoint rollback failed"):
            _capture_before_image(mock_cur, parsed, "postgres")

    def test_cascaded_capture_failure_recovers_and_disables_undo(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement("DELETE FROM parent WHERE id = 1")
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(sql, *args):
            if sql.startswith("SELECT * FROM"):
                mock_cur.description = [("id",)]
            elif "FROM pg_constraint" in sql:
                raise RuntimeError("foreign-key catalog unavailable")

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [(1,)]
        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["rows"] == []
        assert result["undo_supported"] is False
        assert "foreign-key catalog unavailable" in result["cascade_capture_error"]
        executed = [call.args[0] for call in mock_cur.execute.call_args_list]
        assert "SAVEPOINT mws_cascaded_before_image" in executed
        assert "ROLLBACK TO SAVEPOINT mws_cascaded_before_image" in executed
        assert "RELEASE SAVEPOINT mws_cascaded_before_image" in executed

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_execute_query_requires_no_undo_acceptance_for_mutating_batch(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory) as mock_get_client,
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
            )

        assert result["error"] is True
        assert result["undoSupported"] is False
        assert "accept_no_undo=True" in result["message"]
        mock_get_client.assert_not_called()

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_unparseable_mutation_cannot_bypass_batch_no_undo_gate(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory) as mock_get_client,
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
            )

        assert result["error"] is True
        assert result["undoSupported"] is False
        assert "Mutation parsing is unsupported or ambiguous" in result["message"]
        mock_get_client.assert_not_called()

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_execute_query_reports_no_undo_for_accepted_mutating_batch(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        mock_cur.statusmessage = "UPDATE 1"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
                accept_no_undo=True,
            )

        assert result["status"] == "BATCH SUCCESS"
        assert result["undoSupported"] is False
        assert "do not capture per-statement before-images" in result["undoNotice"]
        if engine == "postgres":
            mock_conn.commit.assert_called_once()
        else:
            assert "COMMIT;" in [call.args[0] for call in mock_cur.execute.call_args_list]

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_mutating_batch_dry_run_rolls_back_without_commit(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        mock_cur.statusmessage = "UPDATE 1"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
                dry_run=True,
            )

        assert result["dryRun"] is True
        assert result["status"] == "BATCH SUCCESS (ROLLED BACK)"
        assert result["undoSupported"] is False
        assert "do not capture per-statement before-images" in result["undoNotice"]
        if engine == "postgres":
            mock_conn.rollback.assert_called_once()
            mock_conn.commit.assert_not_called()
        else:
            statements_run = [call.args[0] for call in mock_cur.execute.call_args_list]
            assert "ROLLBACK;" in statements_run
            assert "COMMIT;" not in statements_run

    def test_execute_query_blocks_when_before_image_capture_fails(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        mock_cur = MagicMock()
        mock_cur.execute.side_effect = lambda sql, *args: (
            (_ for _ in ()).throw(RuntimeError("snapshot failed"))
            if sql.startswith("SELECT * FROM")
            else None
        )
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1",
                connection="test_pg",
            )

        assert result["error"] is True
        assert "snapshot failed" in result["undoNotice"]
        assert "UPDATE items SET active" not in [call.args[0] for call in mock_cur.execute.call_args_list]

    @pytest.mark.parametrize(("accept_no_undo", "blocked"), [(False, True), (True, False)])
    def test_truncated_snapshot_requires_acceptance_and_reports_no_undo(
        self, tmp_path, accept_no_undo, blocked
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_cur = MagicMock()
        mock_cur.rowcount = 125
        mock_cur.statusmessage = "UPDATE 125"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        truncated_snapshot = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [],
            "columns": [],
            "cascaded_children": {},
            "capture_error": "Before-image snapshot was truncated: more than 100 target rows matched; undo is unavailable.",
            "undo_supported": False,
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=truncated_snapshot),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE active = true",
                connection="test_pg",
                accept_no_undo=accept_no_undo,
            )

        update_calls = [
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if call.args and call.args[0].startswith("UPDATE items")
        ]
        assert bool(result.get("error")) is blocked
        if blocked:
            assert result["undoSupported"] is False
            assert "truncated" in result["undoNotice"]
            assert update_calls == []
        else:
            assert result["undoSupported"] is False
            assert "truncated" in result["undoNotice"]
            assert update_calls == ["UPDATE items SET active = false WHERE active = true"]
            mock_conn.commit.assert_called_once()

    def test_undo_query_rejects_audit_record_with_incomplete_snapshot(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        audit_path = tmp_path / "db_audit.jsonl"
        audit_path.write_text(
            json.dumps(
                {
                    "audit_id": "aud_truncated",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "before_image": {
                        "operation": "UPDATE",
                        "table": "items",
                        "rows": [],
                        "cascaded_children": {},
                        "undo_supported": False,
                        "capture_error": "Snapshot truncated at 100 rows.",
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write"}
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_execute_undo_update") as mock_undo,
        ):
            result = db_server.undo_query(audit_id="aud_truncated", connection="test_pg")

        assert result["error"] is True
        assert result["undoSupported"] is False
        assert "Snapshot truncated" in result["message"]
        mock_undo.assert_not_called()

    def test_execute_query_reports_undo_unsupported_for_cte_mutation(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        mock_cur = MagicMock()
        mock_cur.rowcount = 2
        mock_cur.statusmessage = "DELETE 2"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_connections.json"

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            res = db_server.execute_query(
                sql="WITH target AS (SELECT id FROM items WHERE id = 1) DELETE FROM items WHERE id IN (SELECT id FROM target);",
                connection="test_pg",
            )

        assert res.get("error") is True
        assert res.get("undoSupported") is False
        assert "accept_no_undo=True" in res.get("message", "")

        # Explicit acceptance allows the irreversible CTE mutation to execute.
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            res = db_server.execute_query(
                sql="WITH target AS (SELECT id FROM items WHERE id = 1) DELETE FROM items WHERE id IN (SELECT id FROM target);",
                connection="test_pg",
                accept_no_undo=True,
            )
        assert res.get("status") == "DELETE 2"
        assert res.get("undoSupported") is False
        assert "CTE" in res.get("undoNotice", "")


class TestLosslessBeforeImageSnapshots:
    def test_capture_preserves_long_text_json_null_and_binary_values(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        long_text = "x" * 2501
        large_json = {"payload": "j" * 3000, "nested": [1, None, {"enabled": True}]}
        binary_value = memoryview(b"\x00\x01\xff")
        parsed = _parse_modifying_statement(
            "UPDATE items SET body = 'changed' WHERE id = 1", "postgres"
        )
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(statement, *args):
            if statement.startswith("SELECT * FROM"):
                mock_cur.description = [
                    ("body", 25),
                    ("document", 3802),
                    ("nullable", 25),
                    ("payload", 17),
                ]

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [
            (long_text, large_json, None, binary_value),
        ]

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is True
        assert result["rows"] == [
            {
                "body": long_text,
                "document": large_json,
                "nullable": None,
                "payload": binary_value,
            }
        ]
        assert result["column_types"] == {
            "body": 25,
            "document": 3802,
            "nullable": 25,
            "payload": 17,
        }

    def test_ambiguous_json_null_fails_closed_instead_of_becoming_sql_null(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement(
            "UPDATE items SET document = '{}' WHERE id = 1", "postgres"
        )
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(statement, *args):
            if statement.startswith("SELECT * FROM"):
                mock_cur.description = [("document", 3802)]

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [(None,)]

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is False
        assert result["rows"] == []
        assert "Cannot distinguish SQL NULL from JSON null" in result["capture_error"]

    def test_audit_round_trip_and_undo_query_preserve_snapshot_values(self, tmp_path):
        from datetime import datetime
        from decimal import Decimal

        from mcp_win_stdio.db import server as db_server

        long_text = "t" * 2501
        large_json = {"content": "v" * 3000, "items": [None, 42, {"ok": True}]}
        binary_value = memoryview(b"\x00\x80\xff")
        timestamp = datetime(2026, 12, 8, 12, 30, 45, 123456, tzinfo=UTC)
        snapshot = {
            "operation": "DELETE",
            "table": "items",
            "rows": [
                {
                    "id": 7,
                    "body": long_text,
                    "document": large_json,
                    "nullable": None,
                    "payload": binary_value,
                    "amount": Decimal("12.3400"),
                    "updated_at": timestamp,
                }
            ],
            "columns": ["id", "body", "document", "nullable", "payload", "amount", "updated_at"],
            "column_types": {
                "id": 23,
                "body": 25,
                "document": 3802,
                "nullable": 25,
                "payload": 17,
                "amount": 1700,
                "updated_at": 1184,
            },
            "cascaded_children": {
                "item_notes": {
                    "foreign_key": "item_id",
                    "parent_key": "id",
                    "rows": [
                        {
                            "id": 9,
                            "note": long_text,
                            "document": large_json,
                            "payload": binary_value,
                            "nullable": None,
                        }
                    ],
                    "column_types": {
                        "id": 23,
                        "note": 25,
                        "document": 3802,
                        "payload": 17,
                        "nullable": 25,
                    },
                }
            },
            "undo_supported": True,
        }
        db_connections_file = tmp_path / "db_connections.json"
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", db_connections_file),
            patch.object(db_server, "ensure_workspace_dirs"),
        ):
            audit_id = db_server._log_statement_audit(
                "test_pg", "DELETE FROM items WHERE id = 7", 1, False, "SUCCESS",
                before_image=snapshot,
            )
            audit_record = json.loads((tmp_path / "db_audit.jsonl").read_text(encoding="utf-8").splitlines()[0])
            encoded = audit_record["before_image"]
            assert encoded["snapshot_encoding"] == db_server._SNAPSHOT_ENCODING
            assert encoded["rows"][0]["body"] == ["str", long_text]

            decoded = db_server._decode_before_image(encoded)
            assert decoded["rows"] == snapshot["rows"]
            assert (
                decoded["cascaded_children"]["item_notes"]["rows"]
                == snapshot["cascaded_children"]["item_notes"]["rows"]
            )
            assert type(decoded["rows"][0]["payload"]) is memoryview
            assert type(decoded["rows"][0]["amount"]) is Decimal
            assert type(decoded["rows"][0]["updated_at"]) is datetime

            audit_view = db_server.get_audit_log(limit=1, include_snapshots=True)
            displayed_before_image = audit_view["audit_records"][0]["before_image"]
            assert displayed_before_image["rows"][0]["body"] == (
                f"{long_text[:2000]}... [truncated 501 chars]"
            )
            assert displayed_before_image["rows"][0]["payload"] == "<binary data: 3 bytes>"
            assert "column_types" not in displayed_before_image

            mock_undo = MagicMock(return_value={"success": True})
            with (
                patch.object(
                    db_server, "_get_connection",
                    return_value={"name": "test_pg", "engine": "postgres", "mode": "read_write"},
                ),
                patch.object(db_server, "_execute_undo_delete", mock_undo),
            ):
                result = db_server.undo_query(audit_id=audit_id, connection="test_pg")

        assert result["success"] is True
        mock_undo.assert_called_once()
        assert mock_undo.call_args.args[3] == snapshot["rows"]
        assert mock_undo.call_args.args[4] == snapshot["cascaded_children"]
        assert mock_undo.call_args.args[1]["before_image"]["column_types"]["updated_at"] == 1184

    def test_json_and_binary_values_are_adapted_only_when_binding_for_restore(self):
        from mcp_win_stdio.db.server import _execute_undo_update, _snapshot_bind_values
        from psycopg2.extras import Json

        value = {"large": "z" * 2100}
        binary_value = memoryview(b"\x00\xfe")

        bound_values = _snapshot_bind_values(
            {"document": value, "payload": binary_value},
            {"document": 3802, "payload": 17},
            "postgres",
        )

        assert isinstance(bound_values[0], Json)
        assert bound_values[0].adapted == value
        assert bound_values[1] == b"\x00\xfe"

        mysql_values = _snapshot_bind_values(
            {"document": value, "payload": binary_value},
            {"document": 245, "payload": 252},
            "mysql",
        )
        assert mysql_values == [json.dumps(value, ensure_ascii=False), b"\x00\xfe"]

        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = [{"column_name": "id"}]
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        rows = [{"id": 7, "document": value, "payload": binary_value}]
        record = {
            "audit_id": "aud_json",
            "before_image": {"column_types": {"id": 23, "document": 3802, "payload": 17}},
        }
        with patch("mcp_win_stdio.db.server._get_pg_client", return_value=mock_conn):
            undo_result = _execute_undo_update(
                {"name": "test_pg", "engine": "postgres"}, record, "items", rows, dry_run=True
            )

        update_call = next(
            call for call in mock_cur.execute.call_args_list if call.args[0].startswith("UPDATE items")
        )
        assert isinstance(update_call.args[1][0], Json)
        assert update_call.args[1][0].adapted == value
        assert update_call.args[1][1] == b"\x00\xfe"
        assert undo_result["dryRun"] is True
        mock_conn.rollback.assert_called_once()

    @pytest.mark.parametrize(("accept_no_undo", "blocked"), [(False, True), (True, False)])
    def test_unserializable_snapshot_fails_closed_before_mutation(
        self, tmp_path, accept_no_undo, blocked
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        mock_cur.statusmessage = "UPDATE 1"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        def execute_side_effect(statement, *args):
            if statement.startswith("SELECT * FROM"):
                mock_cur.description = [("id", 23), ("opaque", 25)]
            elif statement.startswith("UPDATE items"):
                mock_cur.description = None

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [(1, object())]
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "ensure_workspace_dirs"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET opaque = 'new' WHERE id = 1",
                connection="test_pg",
                accept_no_undo=accept_no_undo,
            )

        update_calls = [
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if call.args and call.args[0].startswith("UPDATE items")
        ]
        assert bool(result.get("error")) is blocked
        if blocked:
            assert result["undoSupported"] is False
            assert "cannot be serialized safely" in result["undoNotice"]
            assert update_calls == []
        else:
            assert result["undoSupported"] is False
            assert "cannot be serialized safely" in result["undoNotice"]
            assert update_calls == ["UPDATE items SET opaque = 'new' WHERE id = 1"]
            mock_conn.commit.assert_called_once()

    def test_legacy_audit_snapshot_is_not_assumed_lossless(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        audit_path = tmp_path / "db_audit.jsonl"
        audit_path.write_text(
            json.dumps(
                {
                    "audit_id": "aud_legacy",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "before_image": {
                        "operation": "UPDATE",
                        "table": "items",
                        "rows": [{"id": 1, "body": "possibly truncated"}],
                        "cascaded_children": {},
                    },
                }
            )
            + "\n",
            encoding="utf-8",
        )
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(
                db_server, "_get_connection",
                return_value={"name": "test_pg", "engine": "postgres", "mode": "read_write"},
            ),
            patch.object(db_server, "_execute_undo_update") as mock_undo,
        ):
            result = db_server.undo_query(audit_id="aud_legacy", connection="test_pg")

        assert result["undoSupported"] is False
        assert "predates lossless snapshot encoding" in result["message"]
        mock_undo.assert_not_called()


class TestStructuralMutationParsing:
    @pytest.mark.parametrize(
        ("engine", "sql"),
        [
            (
                "postgres",
                "UPDATE items SET note = (SELECT note FROM changes WHERE changes.id = items.id)",
            ),
            (
                "postgres",
                "UPDATE items AS i SET note = (SELECT note FROM changes WHERE changes.id = i.id) "
                "FROM prices AS p",
            ),
            ("postgres", "DELETE FROM items USING stale"),
        ],
    )
    def test_only_top_level_where_satisfies_write_guardrail(self, engine, sql):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        parsed = _parse_modifying_statement(sql, engine)

        assert parsed is not None
        assert parsed["where"] is None
        assert _check_write_policy(parsed, allow_unfiltered=False) is not None

    @pytest.mark.parametrize(
        ("engine", "sql", "expected_from", "expected_where"),
        [
            (
                "postgres",
                "UPDATE items AS i SET note = (SELECT note FROM changes WHERE changes.id = i.id) "
                "FROM prices AS p WHERE i.id = p.item_id",
                "items AS i, prices AS p",
                "i.id = p.item_id",
            ),
            (
                "postgres",
                "DELETE FROM items AS i USING stale AS s WHERE i.id = s.id",
                "items AS i, stale AS s",
                "i.id = s.id",
            ),
            (
                "mysql",
                "UPDATE items AS i JOIN prices AS p ON i.id = p.item_id "
                "SET i.price = p.price WHERE p.active = 1",
                "items AS i JOIN prices AS p ON i.id = p.item_id",
                "p.active = 1",
            ),
            (
                "mysql",
                "DELETE i FROM items AS i JOIN stale AS s ON i.id = s.item_id WHERE s.old = 1",
                "items AS i JOIN stale AS s ON i.id = s.item_id",
                "s.old = 1",
            ),
        ],
    )
    def test_joined_mutation_snapshots_include_outer_filter_and_deduplicate(
        self, engine, sql, expected_from, expected_where
    ):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement(sql, engine)
        assert parsed is not None
        assert parsed["where"] == expected_where
        mock_cur = MagicMock()

        def execute_side_effect(statement, *args):
            if "FROM pg_constraint" in statement:
                mock_cur.fetchall.return_value = []
            elif "FROM pg_index" in statement or "KEY_COLUMN_USAGE" in statement:
                mock_cur.fetchall.return_value = [{"column_name": "id"}]
            elif "JOIN (SELECT DISTINCT " in statement:
                mock_cur.description = [("id",), ("value",)]

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [(1, "before")]
        result = _capture_before_image(mock_cur, parsed, engine)
        assert result is not None

        assert result["undo_supported"] is True
        assert result["rows"] == [{"id": 1, "value": "before"}]
        snapshot_sql = next(
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if "JOIN (SELECT DISTINCT " in call.args[0]
        )
        assert "SELECT i.* FROM" in snapshot_sql or "SELECT items.* FROM" in snapshot_sql
        pk_identifier = "i.`id`" if engine == "mysql" else 'i."id"'
        assert f"SELECT DISTINCT {pk_identifier}" in snapshot_sql
        assert "DISTINCT i.*" not in snapshot_sql and "DISTINCT items.*" not in snapshot_sql
        assert f"FROM {expected_from}" in snapshot_sql
        assert f"WHERE {expected_where}" in snapshot_sql
        assert "LIMIT 101)" in snapshot_sql
        if "changes" in sql:
            assert "changes.id" not in snapshot_sql

    @pytest.mark.parametrize(
        ("operation", "joined"),
        [
            ("UPDATE", False),
            ("DELETE", False),
            ("UPDATE", True),
            ("DELETE", True),
        ],
    )
    def test_truncated_before_image_is_not_undoable(self, operation, joined):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        if joined:
            sql = (
                "UPDATE items AS i SET value = p.value FROM prices AS p WHERE i.id = p.item_id"
                if operation == "UPDATE"
                else "DELETE FROM items AS i USING stale AS s WHERE i.id = s.item_id"
            )
        else:
            sql = (
                "UPDATE items SET value = 2 WHERE active = true"
                if operation == "UPDATE"
                else "DELETE FROM items WHERE active = true"
            )
        parsed = _parse_modifying_statement(sql, "postgres")
        assert parsed is not None
        mock_cur = MagicMock()
        mock_cur.description = [("id",), ("value",)]
        mock_cur.fetchmany.return_value = [(row_id, "before") for row_id in range(101)]
        if joined:
            mock_cur.fetchall.return_value = [{"column_name": "id"}]

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is False
        assert result["rows"] == []
        assert "truncated" in result["capture_error"]
        snapshot_sql = next(
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if call.args[0].startswith("SELECT ")
        )
        assert "LIMIT 101" in snapshot_sql
        executed = [call.args[0] for call in mock_cur.execute.call_args_list]
        assert "ROLLBACK TO SAVEPOINT mws_before_image" in executed
        assert "RELEASE SAVEPOINT mws_before_image" in executed

    def test_update_snapshot_under_limit_is_complete(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement("UPDATE items SET value = 2 WHERE active = true", "postgres")
        assert parsed is not None
        mock_cur = MagicMock()
        mock_cur.description = [("id",), ("value",)]
        mock_cur.fetchmany.return_value = [(row_id, "before") for row_id in range(99)]

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is True
        assert len(result["rows"]) == 99
        snapshot_sql = next(
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if call.args[0].startswith("SELECT ")
        )
        assert "LIMIT 101" in snapshot_sql

    def test_joined_snapshot_uses_only_composite_primary_key_for_distinct(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement(
            'UPDATE "sales"."Line Items" AS "i" SET "value" = "p"."value" '
            'FROM "catalog"."prices" AS "p", "audit"."eligible" AS "e" '
            'WHERE "i"."id" = "p"."item_id" AND "e"."id" = "i"."id"',
            "postgres",
        )
        assert parsed is not None
        mock_cur = MagicMock()

        def execute_side_effect(statement, *args):
            if "FROM pg_index" in statement:
                mock_cur.fetchall.return_value = [
                    {"column_name": "item id"},
                    {"column_name": "line"},
                ]
            elif "JOIN (SELECT DISTINCT " in statement:
                mock_cur.description = [("item id",), ("line",), ("value",), ("metadata",)]

        mock_cur.execute.side_effect = execute_side_effect
        mock_cur.fetchmany.return_value = [(1, 2, 3, {"value": 4})]

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is True
        snapshot_sql = next(
            call.args[0]
            for call in mock_cur.execute.call_args_list
            if "JOIN (SELECT DISTINCT " in call.args[0]
        )
        assert 'SELECT DISTINCT "i"."item id", "i"."line"' in snapshot_sql
        assert '"sales"."Line Items" AS "i"' in snapshot_sql
        assert '"catalog"."prices" AS "p", "audit"."eligible" AS "e"' in snapshot_sql
        assert "DISTINCT \"i\".*" not in snapshot_sql

    @pytest.mark.parametrize(
        ("engine", "sql", "expected_operation"),
        [
            (
                "postgres",
                "UPDATE items AS i SET note = (SELECT note FROM changes WHERE changes.id = i.id) "
                "FROM prices AS p WHERE p.id = i.id",
                "UPDATE",
            ),
            (
                "postgres",
                "UPDATE items AS i SET value = p.value FROM prices AS p, eligible AS e "
                "WHERE p.id = i.id AND e.id = i.id",
                "UPDATE",
            ),
            (
                "postgres",
                "DELETE FROM items AS i USING stale AS s, archived AS a "
                "WHERE i.id = s.id AND a.id = i.id",
                "DELETE",
            ),
            (
                "postgres",
                'UPDATE "sales"."Line Items" AS "i" SET "value" = "p"."value" '
                'FROM "catalog"."prices" AS "p" WHERE "i"."id" = "p"."item_id"',
                "UPDATE",
            ),
            (
                "mysql",
                "DELETE i FROM items AS i JOIN stale AS s ON i.id = s.id WHERE s.old = 1",
                "DELETE",
            ),
            (
                "mysql",
                "UPDATE `store`.`items` AS i JOIN `store`.`prices` AS p ON i.id = p.item_id "
                "SET i.value = p.value WHERE p.active = 1",
                "UPDATE",
            ),
        ],
    )
    def test_requested_dialect_forms_are_classified_with_outer_where(
        self, engine, sql, expected_operation
    ):
        from mcp_win_stdio.db.server import _parse_modifying_statement

        parsed = _parse_modifying_statement(sql, engine)

        assert parsed is not None
        assert parsed["operation"] == expected_operation
        assert parsed["where"]
        assert parsed["_joined"] is True

    def test_postgres_multiple_update_sources_and_delete_using_sources_are_preserved(self):
        from mcp_win_stdio.db.server import _parse_modifying_statement

        update = _parse_modifying_statement(
            "UPDATE items AS i SET value = p.value FROM prices AS p, eligible AS e "
            "WHERE p.id = i.id AND e.id = i.id",
            "postgres",
        )
        delete = _parse_modifying_statement(
            "DELETE FROM items AS i USING stale AS s, archived AS a "
            "WHERE i.id = s.id AND a.id = i.id",
            "postgres",
        )

        assert update is not None and delete is not None
        assert update["_source_sql"] == "items AS i, prices AS p, eligible AS e"
        assert update["alias"] == "i"
        assert update["where"] == "p.id = i.id AND e.id = i.id"
        assert delete["_source_sql"] == "items AS i, stale AS s, archived AS a"
        assert delete["alias"] == "i"
        assert delete["where"] == "i.id = s.id AND a.id = i.id"

    def test_unsupported_mysql_multi_table_mutations_fail_closed(self):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        statements = [
            "UPDATE items AS i JOIN prices AS p ON i.id=p.id "
            "SET i.value=p.value, p.value=0 WHERE i.id=1",
            "DELETE i, p FROM items AS i JOIN prices AS p ON i.id=p.id WHERE i.id=1",
        ]
        for sql in statements:
            parsed = _parse_modifying_statement(sql, "mysql")
            assert parsed is not None
            assert parsed["operation"] == "UNVERIFIED_MUTATION"
            assert _check_write_policy(parsed, allow_unfiltered=True) is not None

    def test_joined_snapshot_without_primary_key_is_not_undoable(self):
        from mcp_win_stdio.db.server import _capture_before_image, _parse_modifying_statement

        parsed = _parse_modifying_statement(
            "UPDATE items AS i SET active = false FROM prices AS p WHERE i.id = p.item_id",
            "postgres",
        )
        assert parsed is not None
        mock_cur = MagicMock()
        mock_cur.fetchall.return_value = []

        result = _capture_before_image(mock_cur, parsed, "postgres")
        assert result is not None

        assert result["undo_supported"] is False
        assert "require a primary key" in result["capture_error"]
        executed = [call.args[0] for call in mock_cur.execute.call_args_list]
        assert "ROLLBACK TO SAVEPOINT mws_before_image" in executed
        assert not any(statement.startswith("SELECT DISTINCT") for statement in executed)

    def test_unparseable_mutation_fails_closed_even_with_safe_writes_disabled(self):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        with (
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch("mcp_win_stdio.core.config.is_safe_writes_enabled", return_value=False),
            patch.object(db_server, "_get_pg_client") as mock_get_pg_client,
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET WHERE id = 1",
                connection="test_pg",
                allow_unfiltered=True,
            )

        assert result["error"] is True
        assert "Mutation parsing is unsupported or ambiguous" in result["message"]
        mock_get_pg_client.assert_not_called()

    def test_sqlglot_error_family_fails_closed_without_reclassifying_read_only_sql(self):
        from mcp_win_stdio.db import server as db_server
        from sqlglot.errors import SqlglotError

        with patch.object(
            db_server.sqlglot, "parse_one", side_effect=SqlglotError("unsupported parser form")
        ):
            parsed_mutation = db_server._parse_modifying_statement(
                "UPDATE items SET value = 1", "postgres"
            )
            parsed_read = db_server._parse_modifying_statement("SELECT * FROM items", "postgres")
            parsed_read_cte = db_server._parse_modifying_statement(
                "WITH current_rows AS (SELECT * FROM items) SELECT * FROM current_rows",
                "postgres",
            )
            parsed_mutating_cte = db_server._parse_modifying_statement(
                "WITH removed AS (DELETE FROM items RETURNING id) SELECT id FROM removed",
                "postgres",
            )

        assert parsed_mutation is not None
        assert parsed_mutation["operation"] == "UNVERIFIED_MUTATION"
        assert parsed_mutation["parse_error"] == "unsupported parser form"
        assert parsed_read is None
        assert parsed_read_cte is None
        assert parsed_mutating_cte is not None
        assert parsed_mutating_cte["operation"] == "UNVERIFIED_CTE_MUTATION"

    def test_mysql_joined_update_requires_explicit_target_columns(self):
        from mcp_win_stdio.db.server import _check_write_policy, _parse_modifying_statement

        parsed = _parse_modifying_statement(
            "UPDATE items AS i JOIN prices AS p ON i.id = p.item_id SET price = p.price WHERE p.active = 1",
            "mysql",
        )

        assert parsed is not None
        assert parsed["operation"] == "UNVERIFIED_MUTATION"
        assert _check_write_policy(parsed, allow_unfiltered=True) is not None


# ==============================================================================
# Finding 2: Child-Process Stderr Pipe Draining & Redaction
# ==============================================================================


class TestChildStderrDraining:
    def test_mcp_process_drains_large_stderr_without_deadlock_and_redacts(self):
        from mcp_win_stdio.server.process_pool import MCPProcess

        # Child writes >128KB to stderr (exceeding typical 4KB-64KB OS pipe buffers),
        # includes a secret, and then serves JSON-RPC initialize + ping over stdio.
        child_script = (
            "import sys, json\n"
            "for i in range(1500):\n"
            "    sys.stderr.write(f'log line {i} ' + ('x' * 90) + '\\n')\n"
            "sys.stderr.write('secret leak password=supersecretvalue123\\n')\n"
            "sys.stderr.flush()\n"
            "while True:\n"
            "    line = sys.stdin.readline()\n"
            "    if not line:\n"
            "        break\n"
            "    req = json.loads(line)\n"
            "    mid = req.get('id')\n"
            "    if mid is not None:\n"
            "        res = {'protocolVersion': '2024-11-05'} if req.get('method') == 'initialize' else {'ok': True}\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n"
        )
        proc = MCPProcess("heavy_stderr_test", sys.executable, ["-u", "-c", child_script])
        try:
            proc.initialize()
            res = proc.send_request("ping", {}, timeout=10.0)
            assert res == {"ok": True}
            for _ in range(100):
                with proc._stderr_lock:
                    drained = "".join(proc._stderr_buffer)
                if "REDACTED" in drained:
                    break
                time.sleep(0.02)
            recent = proc.get_recent_stderr(500)
            assert "supersecretvalue123" not in recent
            assert "REDACTED" in recent
        finally:
            proc.kill_process_tree()

    def test_mcp_process_drain_continues_if_redaction_raises(self):
        from mcp_win_stdio.server.process_pool import MCPProcess

        child_script = (
            "import sys, json\n"
            "sys.stderr.write('line-before-error\\n')\n"
            "sys.stderr.write('line-after-error\\n')\n"
            "sys.stderr.flush()\n"
            "line = sys.stdin.readline()\n"
            "if line:\n"
            "    req = json.loads(line)\n"
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': req['id'], 'result': {'protocolVersion': '2024-11-05'}}) + '\\n')\n"
            "    sys.stdout.flush()\n"
        )
        call_count = 0

        def flaky_redact(val):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ValueError("simulated redaction failure")
            return val

        with patch("mcp_win_stdio.server.process_pool.redact_sensitive_data", side_effect=flaky_redact):
            proc = MCPProcess("flaky_redact_test", sys.executable, ["-u", "-c", child_script])
            try:
                proc.initialize()
                for _ in range(50):
                    with proc._stderr_lock:
                        drained = "".join(proc._stderr_buffer)
                    if "line-after-error" in drained:
                        break
                    time.sleep(0.02)
                recent = proc.get_recent_stderr(500)
                assert "[stderr redaction failed]" in recent
                assert "line-after-error" in recent
            finally:
                proc.kill_process_tree()

    def test_supervisor_drains_large_stderr_without_deadlock(self):
        from mcp_win_stdio.core.hub.models import ServerConfig, SupervisorConfig
        from mcp_win_stdio.core.hub.registry import HubRegistry
        from mcp_win_stdio.core.hub.supervisor import ProcessSupervisor

        child_script = (
            "import sys, json\n"
            "for i in range(1500):\n"
            "    sys.stderr.write(f'hub-log {i} ' + ('y' * 90) + '\\n')\n"
            "sys.stderr.write('token=hubsecret999\\n')\n"
            "sys.stderr.flush()\n"
            "while True:\n"
            "    line = sys.stdin.readline()\n"
            "    if not line:\n"
            "        break\n"
            "    req = json.loads(line)\n"
            "    mid = req.get('id')\n"
            "    if mid is not None:\n"
            "        method = req.get('method')\n"
            "        if method == 'initialize':\n"
            "            res = {'protocolVersion': '2024-11-05', 'capabilities': {}}\n"
            "        else:\n"
            "            res = {'pong': True}\n"
            "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
            "        sys.stdout.flush()\n"
        )
        registry = HubRegistry()
        registry.register_server(
            ServerConfig(
                name="hub_stderr_srv",
                command=sys.executable,
                args=["-u", "-c", child_script],
                supervisor=SupervisorConfig(startup_timeout_seconds=10.0, probe_timeout_seconds=5.0),
            )
        )
        sup = ProcessSupervisor(registry=registry, auto_start_monitor=False)
        try:
            snap = sup.start("hub_stderr_srv")
            assert snap.state.value == "healthy"
            inst = sup._instances["hub_stderr_srv"]
            recent = inst.get_recent_stderr(500)
            assert "hubsecret999" not in recent
            assert "REDACTED" in recent
        finally:
            sup.shutdown()


# ==============================================================================
# Finding 3: Failed Discovery Caching
# ==============================================================================


class TestCatalogDiscoveryCaching:
    def test_failed_probe_not_cached_and_recovers_automatically(self, tmp_path):
        from mcp_win_stdio.server import catalog

        cache_file = tmp_path / "server_cache.json"
        mock_proc = MagicMock()
        mock_proc.list_tools.side_effect = [
            RuntimeError("temporary spawn failure"),
            [{"name": "recovered_tool", "description": "Works now", "inputSchema": {"type": "object"}}],
        ]

        with (
            patch.object(catalog, "_IN_MEMORY_CACHE", {}),
            patch.object(catalog, "SERVER_CACHE_FILE", cache_file),
            patch.object(catalog, "_introspect_in_process", return_value=None),
            patch.object(catalog, "_introspect_from_schemas", return_value=None),
            patch.object(catalog.GLOBAL_POOL, "lease") as mock_lease,
        ):
            mock_lease.return_value.__enter__.return_value = mock_proc
            # 1. First probe fails -> returns [], does NOT write cache
            first = catalog.get_server_tools("transient_srv")
            assert first == []
            assert "transient-srv" not in catalog._IN_MEMORY_CACHE
            assert not cache_file.exists()

            # 2. Server recovers -> next normal read retries without force_refresh
            second = catalog.get_server_tools("transient_srv")
            assert len(second) == 1
            assert second[0]["name"] == "recovered_tool"
            assert "transient-srv" in catalog._IN_MEMORY_CACHE
            assert cache_file.exists()

    def test_failed_force_refresh_preserves_existing_cache(self, tmp_path):
        from mcp_win_stdio.server import catalog

        cache_file = tmp_path / "server_cache.json"
        existing = [{"name": "cached_tool", "description": "Previously known", "parameters": {}}]
        cache_file.write_text(json.dumps({"stable-srv": {"tools": existing, "updated_at": 100.0}}))

        mem_cache = {"stable-srv": {"tools": existing, "updated_at": 100.0}}

        with (
            patch.object(catalog, "_IN_MEMORY_CACHE", mem_cache),
            patch.object(catalog, "SERVER_CACHE_FILE", cache_file),
            patch.object(catalog, "_introspect_in_process", return_value=None),
            patch.object(catalog, "_introspect_from_schemas", return_value=None),
            patch.object(catalog.GLOBAL_POOL, "lease", side_effect=RuntimeError("offline")),
        ):
            # force_refresh=True fails -> returns [] to caller, preserves cache
            refreshed = catalog.get_server_tools("stable_srv", force_refresh=True)
            assert refreshed == []

            # Subsequent normal read still gets preserved cache
            normal = catalog.get_server_tools("stable_srv", force_refresh=False)
            assert len(normal) == 1
            assert normal[0]["name"] == "cached_tool"

    def test_legitimate_zero_tool_server_is_cached(self, tmp_path):
        from mcp_win_stdio.server import catalog

        cache_file = tmp_path / "server_cache.json"
        mock_proc = MagicMock()
        mock_proc.list_tools.return_value = []

        with (
            patch.object(catalog, "_IN_MEMORY_CACHE", {}),
            patch.object(catalog, "SERVER_CACHE_FILE", cache_file),
            patch.object(catalog, "_introspect_in_process", return_value=None),
            patch.object(catalog, "_introspect_from_schemas", return_value=None),
            patch.object(catalog.GLOBAL_POOL, "lease") as mock_lease,
        ):
            mock_lease.return_value.__enter__.return_value = mock_proc
            res = catalog.get_server_tools("resource_only_srv")
            assert res == []
            assert "resource-only-srv" in catalog._IN_MEMORY_CACHE
            assert cache_file.exists()


# ==============================================================================
# Finding 4: manage_context Session Isolation & Trusted Identity
# ==============================================================================


class TestSessionInfoIsolation:
    def _make_ctx(self, session_id: str):
        ctx = MagicMock()
        conn = MagicMock()
        conn.session_id = session_id
        sess = MagicMock()
        sess._connection = conn
        ctx.request_context.session = sess
        return ctx

    def test_session_info_and_list_sessions_are_caller_scoped(self):
        from mcp_win_stdio.core.context import GLOBAL_CONTEXT
        from mcp_win_stdio.server.server import manage_context

        GLOBAL_CONTEXT.clear()
        try:
            GLOBAL_CONTEXT.set("workspace", "/repo/alpha", session_id="alpha_sid")
            GLOBAL_CONTEXT.set("workspace", "/repo/beta", session_id="beta_sid")

            ctx_a = self._make_ctx("alpha_sid")
            for act in ("list_sessions", "session_info"):
                res = manage_context(action=act, value="beta_sid", ctx=ctx_a)
                assert res["status"] == "success"
                assert res["scope"] == "caller_only"
                assert len(res["sessions"]) == 1
                assert res["sessions"][0]["session_id"] == "alpha_sid"
                assert all(s["session_id"] != "beta_sid" for s in res["sessions"])
        finally:
            GLOBAL_CONTEXT.clear()

    def test_session_info_rejects_untrusted_spoofed_context(self):
        from mcp_win_stdio.server.server import manage_context

        class SpoofedCtx:
            session_id = "beta_sid"
            client_id = "beta_sid"

        with pytest.raises(RuntimeError, match="Unable to resolve trusted transport identity"):
            manage_context(action="session_info", ctx=SpoofedCtx())


# ==============================================================================
# Destructive-DDL Guardrails & Timeouts (db/server.py)
# ==============================================================================


class TestDestructiveDdlGuardrails:
    def test_destructive_ddl_blocked_by_default_and_string_literals_ignored(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_connections.json"

        blocked_cases = [
            ("ALTER TABLE props_management.prop_gatepass DROP COLUMN IF EXISTS receiver_phone_number;", "DROP_COLUMN"),
            ("DROP TABLE users;", "DROP_TABLE"),
            ("DROP SCHEMA staging CASCADE;", "DROP_SCHEMA"),
            ("DROP DATABASE old_db;", "DROP_DATABASE"),
            ("DO $$ BEGIN DROP TABLE users; END $$;", "DYNAMIC_OR_AMBIGUOUS_DDL"),
        ]

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client") as mock_pg,
        ):
            for sql, expected_kind in blocked_cases:
                res = db_server.execute_query(sql=sql, connection="test_pg")
                assert res.get("error") is True
                assert res.get("destructiveDdlKind") == expected_kind
                assert res.get("undoSupported") is False
                assert "undo_query" in res.get("message", "")
            mock_pg.assert_not_called()

        # String literal containing DROP TABLE should NOT trigger destructive DDL
        assert db_server._classify_destructive_ddl("INSERT INTO logs (msg) VALUES ('DROP TABLE users');") is None

    def test_dry_run_destructive_ddl_never_executes_against_target_db(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        pg_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mysql_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_connections.json"

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=pg_info),
            patch.object(db_server, "_get_pg_client") as mock_pg,
        ):
            res = db_server.execute_query(
                sql="ALTER TABLE t DROP COLUMN c;",
                dry_run=True,
                connection="test_pg",
            )
            assert res["dryRun"] is True
            assert res["executed"] is False
            assert res["status"] == "VALIDATED (NOT EXECUTED)"
            assert res["undoSupported"] is False
            assert res["destructiveOperations"][0]["kind"] == "DROP_COLUMN"
            mock_pg.assert_not_called()

        # Any MySQL DDL (even CREATE TABLE) must not execute on dry_run=True because MySQL DDL implicitly commits
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=mysql_info),
            patch.object(db_server, "_get_mysql_client") as mock_mysql,
        ):
            res = db_server.execute_query(
                sql="CREATE TABLE new_tbl (id INT);",
                dry_run=True,
                connection="test_mysql",
            )
            assert res["dryRun"] is True
            assert res["executed"] is False
            assert res["status"] == "VALIDATED (NOT EXECUTED)"
            mock_mysql.assert_not_called()

    def test_live_postgres_ddl_applies_timeouts_and_reports_undo_unsupported(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        mock_cur = MagicMock()
        mock_cur.rowcount = -1
        mock_cur.statusmessage = "ALTER TABLE"
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        pg_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_connections.json"

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=pg_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            res = db_server.execute_query(
                sql="ALTER TABLE prop_gatepass DROP COLUMN receiver_phone_number;",
                allow_destructive_ddl=True,
                lock_timeout_ms=2500,
                statement_timeout_ms=15000,
                connection="test_pg",
            )
            assert res["status"] == "ALTER TABLE"
            assert res["undoSupported"] is False
            assert "undo_query" in res["undoNotice"]
            assert res["lockTimeoutMs"] == 2500
            assert res["statementTimeoutMs"] == 15000
            executed_sqls = [c.args[0] for c in mock_cur.execute.call_args_list]
            assert "SET LOCAL lock_timeout = '2500ms';" in executed_sqls
            assert "SET LOCAL statement_timeout = '15000ms';" in executed_sqls

    def test_live_mysql_ddl_restores_lock_wait_timeout_without_max_execution_time(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        mock_cur = MagicMock()
        mock_cur.rowcount = 0
        mock_cur.fetchone.return_value = {"val": 31536000}
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

        mysql_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_connections.json"

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", audit_file),
            patch.object(db_server, "_get_connection", return_value=mysql_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
        ):
            res = db_server.execute_query(
                sql="DROP TABLE temp_items;",
                allow_destructive_ddl=True,
                lock_timeout_ms=4000,
                connection="test_mysql",
            )
            assert res["status"] == "SUCCESS"
            assert res["undoSupported"] is False
            assert res["lockTimeoutSeconds"] == 4
            assert "not supported for MySQL DDL" in res["lockTimeoutNote"]
            executed_sqls = [c.args[0] for c in mock_cur.execute.call_args_list]
            assert "SET SESSION lock_wait_timeout = 4;" in executed_sqls
            assert "SET SESSION lock_wait_timeout = 31536000;" in executed_sqls
            assert not any("max_execution_time" in s.lower() for s in executed_sqls)


# ==============================================================================
# Pre-Publish Audit Blockers (Tunnel Pipe Draining & publish_safe.py)
# ==============================================================================


class TestPrePublishBlockers:
    def test_tunnel_provider_drains_large_logs_after_discovery_without_blocking(self):
        import subprocess

        from mcp_win_stdio.core.tunnel import MwsTunnelManager

        # Fake provider writes URL, then floods both stdout and stderr (>128KB each)
        # while staying alive until terminated. Blocking pipe = child stalls and won't exit cleanly.
        provider_script = (
            "import sys, time\n"
            "sys.stdout.write('{\"lvl\":\"info\",\"url\":\"https://fake-tunnel-drain.ngrok.app\"}\\n')\n"
            "sys.stdout.flush()\n"
            "for i in range(1500):\n"
            "    sys.stdout.write(f'out {i} ' + ('a' * 90) + '\\n')\n"
            "    sys.stderr.write(f'err {i} ' + ('b' * 90) + '\\n')\n"
            "sys.stdout.write('password=tunnel_secret_xyz\\n')\n"
            "sys.stdout.flush()\n"
            "sys.stderr.flush()\n"
            "time.sleep(0.2)\n"
        )
        real_proc = subprocess.Popen(
            [sys.executable, "-u", "-c", provider_script],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            stdin=subprocess.DEVNULL,
        )
        mgr = MwsTunnelManager(port=8999, mode="read_only", auth_mode="bearer", token="tok", provider="ngrok")
        try:
            with (
                patch("mcp_win_stdio.core.tunnel.MwsTunnelManager.is_ngrok_installed", return_value=True),
                patch("mcp_win_stdio.core.tunnel.subprocess.Popen", return_value=real_proc),
            ):
                url = mgr.start_ngrok_tunnel(timeout=10.0)
                assert url == "https://fake-tunnel-drain.ngrok.app"
                # Wait for subprocess to finish writing all 270KB+ without blocking
                rc = real_proc.wait(timeout=10.0)
                assert rc == 0
                # Ring buffers stay bounded at maxlen=200
                assert len(mgr._proc_stdout_buffer) <= 200
                assert len(mgr._proc_stderr_buffer) <= 200
                logs = mgr._collect_provider_logs(real_proc)
                assert "tunnel_secret_xyz" not in logs
        finally:
            mgr.stop()

    def test_direct_mode_enables_dns_rebinding_protection(self):
        from mcp_win_stdio.core.tunnel import MwsTunnelManager

        captured = {}

        def fake_app(transport_security=None):
            captured["sec"] = transport_security
            app = MagicMock()
            return app

        mgr = MwsTunnelManager(
            port=8998,
            mode="read_only",
            auth_mode="bearer",
            token="tok",
            provider="direct",
            public_url="https://10.0.0.5:8998",
        )
        try:
            with (
                patch("mcp_win_stdio.core.tunnel.mcp.streamable_http_app", side_effect=fake_app),
                patch("mcp_win_stdio.core.tunnel.uvicorn.Server") as mock_srv_cls,
            ):
                mock_srv = MagicMock()
                mock_srv.started = True
                mock_srv_cls.return_value = mock_srv
                mgr.start_local_bridge()
                sec = captured["sec"]
                assert sec.enable_dns_rebinding_protection is True
                assert "10.0.0.5" in sec.allowed_hosts
                assert "127.0.0.1:*" in sec.allowed_hosts
        finally:
            mgr.stop()

    def test_publish_safe_exact_version_matching_and_dry_run_summary(self, tmp_path):
        import importlib.util

        spec = importlib.util.spec_from_file_location("publish_safe", Path("scripts/publish_safe.py"))
        assert spec and spec.loader
        pub = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pub)

        # Create real 0.5.5 artifacts alongside stale 0.5.50 and differently named subpackage artifacts
        (tmp_path / "mcp_win_stdio-0.5.5-py3-none-any.whl").write_bytes(b"w1")
        (tmp_path / "mcp_win_stdio-0.5.5.tar.gz").write_bytes(b"s1")
        (tmp_path / "mcp_win_stdio-0.5.50-py3-none-any.whl").write_bytes(b"stale")
        (tmp_path / "mcp_win_stdio-0.5.50.tar.gz").write_bytes(b"stale")
        (tmp_path / "mcp_win_stdio_db-0.5.5-py3-none-any.whl").write_bytes(b"w2")
        (tmp_path / "mcp_win_stdio_db-0.5.5.tar.gz").write_bytes(b"s2")

        with patch.object(pub, "DIST_DIR", tmp_path):
            root_files = pub.get_artifacts_for_package("mcp_win_stdio", "0.5.5")
            assert sorted(f.name for f in root_files) == [
                "mcp_win_stdio-0.5.5-py3-none-any.whl",
                "mcp_win_stdio-0.5.5.tar.gz",
            ]
            db_files = pub.get_artifacts_for_package("mcp_win_stdio_db", "0.5.5")
            assert sorted(f.name for f in db_files) == [
                "mcp_win_stdio_db-0.5.5-py3-none-any.whl",
                "mcp_win_stdio_db-0.5.5.tar.gz",
            ]

        # Test dry-run summary output
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with (
            patch.object(pub, "DIST_DIR", tmp_path),
            patch.object(pub, "check_is_published", return_value=False),
            patch.object(sys, "argv", ["publish_safe.py", "--dry-run", "--only", "mcp-win-stdio-db", "--version", "0.5.5"]),
            redirect_stdout(buf),
        ):
            pub.main()
        out = buf.getvalue()
        assert "No packages were uploaded to PyPI" in out
        assert "live on PyPI!" not in out

        # Verify --token CLI option is removed
        with patch.object(sys, "argv", ["publish_safe.py", "--token", "secret123"]):
            with pytest.raises(SystemExit):
                pub.main()


class TestArtifactLifecycleAndIsolation:
    def test_production_spill_and_reap_enforce_ttl_and_size_cap_even_without_new_writes(self, tmp_path, monkeypatch):
        import os
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts
        from mcp_win_stdio.server.process_pool import ProcessPool

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        monkeypatch.setattr(artifacts, "MAX_DIR_BYTES", 200)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        expired_file = art_dir / "art_20250101_deadbeef.json"
        expired_file.write_text('{"rows": ["expired"]}', encoding="utf-8")
        os.utime(expired_file, (now - 25 * 3600, now - 25 * 3600))

        older_overcap = art_dir / "art_20250102_11112222.json"
        older_overcap.write_text("{" + '"x":"' + ("a" * 160) + '"}', encoding="utf-8")
        os.utime(older_overcap, (now - 3600, now - 3600))

        newer_file = art_dir / "art_20250103_33334444.json"
        newer_file.write_text("{" + '"x":"' + ("b" * 100) + '"}', encoding="utf-8")
        os.utime(newer_file, (now - 60, now - 60))

        # Small non-spilling payload still invokes periodic pruning -> expired & over-cap oldest files removed
        spilled, payload = artifacts.maybe_spill_to_artifact({"ok": True}, threshold_bytes=4096)
        assert spilled is False
        assert payload == {"ok": True}
        assert not expired_file.exists()
        assert not older_overcap.exists()
        assert newer_file.exists()

        # Re-add an expired artifact and verify ProcessPool.reap_idle() also triggers pruning
        expired2 = art_dir / "art_20250104_cafebabe.json"
        expired2.write_text('{"rows": ["stale"]}', encoding="utf-8")
        os.utime(expired2, (now - 26 * 3600, now - 26 * 3600))

        pool = ProcessPool()
        pool.reap_idle()
        assert not expired2.exists()

    def test_active_read_refreshes_ttl_while_expired_artifact_is_pruned(self, tmp_path, monkeypatch):
        import os
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        _, active_file, _ = artifacts.write_artifact_atomically(
            {"rows": [{"id": 1}, {"id": 2}]},
            handle="art_20250105_aaaa1111",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        # 23 hours old: not yet expired; reading refreshes mtime
        os.utime(active_file, (now - 23 * 3600, now - 23 * 3600))

        _, stale_file, _ = artifacts.write_artifact_atomically(
            {"rows": [{"id": 99}]},
            handle="art_20250105_bbbb2222",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        os.utime(stale_file, (now - 25 * 3600, now - 25 * 3600))

        # Reading active artifact refreshes its mtime AND prunes already-expired stale artifact
        active_res = artifacts.read_artifact_payload(
            "art_20250105_aaaa1111",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        assert active_res["total_items"] == 2
        assert active_file.stat().st_mtime >= now - 5
        assert not stale_file.exists()

        # Attempting to read an expired handle prunes it and reports expired/not found
        expired_res = artifacts.read_artifact_payload(
            "art_20250105_bbbb2222",
            owner_principal_id="artifact-lifecycle-principal",
            owner_session_id="artifact-lifecycle-session",
            authenticated=True,
        )
        assert expired_res["isError"] is True
        assert "expired" in expired_res["error"].lower()

    def test_background_reaper_thread_lifecycle_and_periodic_reap(self, tmp_path, monkeypatch):
        import time as pytime

        import mcp_win_stdio.core.artifacts as artifacts
        from mcp_win_stdio.server.process_pool import ProcessPool

        art_dir = tmp_path / "artifacts"
        art_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(artifacts, "ARTIFACTS_DIR", art_dir)
        monkeypatch.setattr(artifacts, "PRUNE_INTERVAL_SECONDS", 0.0)
        artifacts._LAST_PRUNE_AT_BY_DIR.clear()

        now = pytime.time()
        expired_file = art_dir / "art_20250106_99998888.json"
        expired_file.write_text('{"rows": ["stale"]}', encoding="utf-8")
        import os
        os.utime(expired_file, (now - 25 * 3600, now - 25 * 3600))

        pool = ProcessPool()
        try:
            assert pool._reaper_thread is None
            pool.start_background_reaper(check_interval_seconds=0.1)
            assert pool._reaper_thread is not None
            assert pool._reaper_thread.is_alive()

            # Wait briefly for background loop iteration
            deadline = pytime.time() + 2.0
            while pytime.time() < deadline:
                if not expired_file.exists():
                    break
                pytime.sleep(0.05)

            assert not expired_file.exists(), "Background reaper failed to prune expired artifact"
        finally:
            pool.shutdown_all()
            assert pool._reaper_thread is None


# ==============================================================================
# Phase 2: Audit Durability & Failure-Injection Remediations
# ==============================================================================


class TestAuditDurabilityRemediations:
    def _mock_conn_and_cursor(self, engine: str, before_rows=None):
        mock_cur = MagicMock()
        mock_cur.rowcount = 1
        mock_cur.statusmessage = "UPDATE 1"
        if before_rows is not None:
            mock_cur.description = [("id", 23, None, None, None, None, None), ("name", 25, None, None, None, None, None)]
            mock_cur.fetchall.return_value = before_rows
        mock_conn = MagicMock()
        mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cur)
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        return mock_conn, mock_cur

    def test_before_image_serialization_failure_rolls_back_and_blocks_no_default_str(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("postgres")
        unserializable_before_image = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [{"id": 1, "bad": object()}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=unserializable_before_image),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET name = 'x' WHERE id = 1;",
                connection="test_pg",
            )

        assert result["error"] is True
        assert result["committed"] is False
        assert result["auditDurable"] is False
        assert result["auditComplete"] is False
        assert result["undoSupported"] is False
        assert "auditId" not in result
        mock_conn.rollback.assert_called()
        mock_conn.commit.assert_not_called()
        assert not (tmp_path / "db_audit.jsonl").exists()

    def test_audit_directory_creation_failure_rolls_back_mutation(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_conn, _ = self._mock_conn_and_cursor("postgres")
        before_image = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
            patch.object(db_server, "_prepare_audit_directory", side_effect=PermissionError("access denied")),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET name = 'new' WHERE id = 1;",
                connection="test_pg",
            )

        assert result["error"] is True
        assert result["committed"] is False
        assert result["auditDurable"] is False
        assert result["undoSupported"] is False
        assert "auditId" not in result
        assert "access denied" in result["message"]
        mock_conn.rollback.assert_called()
        mock_conn.commit.assert_not_called()

    @pytest.mark.parametrize("failure_mode", ["open", "write", "fsync"])
    def test_audit_file_open_write_flush_failure_rolls_back_mutation(self, tmp_path, failure_mode):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_conn, _ = self._mock_conn_and_cursor("postgres")
        before_image = {
            "operation": "DELETE",
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        audit_file = tmp_path / "db_audit.jsonl"

        fake_handle = MagicMock()
        fake_handle.__enter__ = MagicMock(return_value=fake_handle)
        fake_handle.__exit__ = MagicMock(return_value=False)
        fake_handle.fileno.return_value = 99
        if failure_mode == "write":
            fake_handle.write.side_effect = OSError("disk full")

        patches = [
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
            patch.object(db_server, "_prepare_audit_directory", return_value=audit_file),
        ]
        if failure_mode == "open":
            patches.append(patch("builtins.open", side_effect=OSError("cannot open audit file")))
        elif failure_mode == "write":
            patches.append(patch("builtins.open", return_value=fake_handle))
        elif failure_mode == "fsync":
            patches.append(patch("builtins.open", return_value=fake_handle))
            patches.append(patch.object(db_server.os, "fsync", side_effect=OSError("fsync failed")))

        with patches[0], patches[1], patches[2], patches[3], patches[4]:
            if len(patches) == 6:
                with patches[5]:
                    result = db_server.execute_query(
                        sql="DELETE FROM items WHERE id = 1;",
                        connection="test_pg",
                    )
            else:
                with patches[5], patches[6]:
                    result = db_server.execute_query(
                        sql="DELETE FROM items WHERE id = 1;",
                        connection="test_pg",
                    )

        assert result["error"] is True
        assert result["committed"] is False
        assert result["auditDurable"] is False
        assert result["undoSupported"] is False
        assert "auditId" not in result
        mock_conn.rollback.assert_called()
        mock_conn.commit.assert_not_called()

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_audit_failure_before_commit_rolls_back_pg_and_mysql(self, tmp_path, engine, client_factory):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor(engine)
        before_image = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
            patch.object(
                db_server,
                "_append_durable_audit_record",
                side_effect=db_server.AuditPersistenceError("disk offline", phase="pending"),
            ),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET name = 'new' WHERE id = 1;",
                connection="test_db",
            )

        assert result["error"] is True
        assert result["committed"] is False
        assert result["auditDurable"] is False
        assert result["undoSupported"] is False
        assert "auditId" not in result
        if engine == "postgres":
            mock_conn.rollback.assert_called()
            mock_conn.commit.assert_not_called()
        else:
            executed = [c.args[0] for c in mock_cur.execute.call_args_list]
            assert "ROLLBACK;" in executed
            assert "COMMIT;" not in executed

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_final_audit_status_failure_after_commit_is_not_reported_undoable(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor(engine)
        before_image = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        real_append = db_server._append_durable_audit_record
        call_count = 0

        def fail_on_committed_write(record):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                return real_append(record)
            raise db_server.AuditPersistenceError(
                "audit status write failed after commit",
                audit_id=record.get("audit_id"),
                phase="committed",
            )

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
            patch.object(db_server, "_append_durable_audit_record", side_effect=fail_on_committed_write),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET name = 'new' WHERE id = 1;",
                connection="test_db",
            )

        assert result["error"] is True
        assert result["isError"] is True
        assert result["committed"] is True
        assert result["auditDurable"] is True
        assert result["auditComplete"] is False
        assert result["auditPhase"] == "pending"
        assert result["undoSupported"] is False
        assert result["auditId"]
        assert "Reconcile" in result["message"]

        # Pending record is durable on disk, and undo_query refuses to undo it
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_res = db_server.undo_query(audit_id=result["auditId"], connection="test_db")

        assert undo_res["error"] is True
        assert undo_res["undoSupported"] is False
        assert "pending" in undo_res["message"]

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_batch_audit_failure_before_commit_rolls_back(self, tmp_path, engine, client_factory):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor(engine)
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
            patch.object(
                db_server,
                "_append_durable_audit_record",
                side_effect=db_server.AuditPersistenceError("batch audit failed", phase="pending"),
            ),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
                accept_no_undo=True,
            )

        assert result["error"] is True
        assert result["committed"] is False
        assert result["auditDurable"] is False
        assert "auditId" not in result
        if engine == "postgres":
            mock_conn.rollback.assert_called()
            mock_conn.commit.assert_not_called()
        else:
            executed = [c.args[0] for c in mock_cur.execute.call_args_list]
            assert "ROLLBACK;" in executed
            assert "COMMIT;" not in executed

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_batch_statement_failure_rolls_back_without_commit(self, tmp_path, engine, client_factory):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor(engine)

        def exec_side_effect(sql_stmt, *args):
            if "DELETE FROM items" in sql_stmt:
                raise RuntimeError("constraint violation")

        mock_cur.execute.side_effect = exec_side_effect
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET active = false WHERE id = 1; DELETE FROM items WHERE id = 2;",
                connection="test_db",
                accept_no_undo=True,
            )

        assert result["error"] is True
        assert result["batch_execution_failed"] is True
        assert "auditId" not in result
        if engine == "postgres":
            mock_conn.rollback.assert_called()
            mock_conn.commit.assert_not_called()
        else:
            executed = [c.args[0] for c in mock_cur.execute.call_args_list]
            assert "ROLLBACK;" in executed
            assert "COMMIT;" not in executed

    def test_accepted_no_undo_distinguished_and_blocked_in_undo_query(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        mock_conn, _ = self._mock_conn_and_cursor("postgres")
        no_undo_image = {
            "operation": "DATA_MODIFYING_CTE",
            "table": "items",
            "rows": [],
            "cascaded_children": {},
            "undo_supported": False,
            "capture_error": "CTE mutation",
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=no_undo_image),
        ):
            result = db_server.execute_query(
                sql="WITH x AS (DELETE FROM old_items RETURNING id) UPDATE items SET active = false WHERE id IN (SELECT id FROM x);",
                connection="test_pg",
                allow_unfiltered=True,
                accept_no_undo=True,
            )

        assert result["committed"] is True
        assert result["auditComplete"] is True
        assert result["auditDurable"] is True
        assert result["undoProtection"] == "accepted_no_undo"
        assert result["undoSupported"] is False

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_res = db_server.undo_query(audit_id=result["auditId"], connection="test_pg")

        assert undo_res["error"] is True
        assert undo_res["undoSupported"] is False
        assert "accepted no-undo" in undo_res["message"]

    def test_undo_query_folds_pending_and_failed_records_and_rejects_legacy(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_audit.jsonl"
        encoded_img = db_server._encode_before_image(
            {
                "operation": "DELETE",
                "table": "items",
                "rows": [{"id": 1, "name": "a"}],
                "cascaded_children": {},
                "undo_supported": True,
            }
        )
        lines = [
            json.dumps(
                {
                    "audit_id": "aud_legacy",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "dry_run": False,
                    "before_image": {
                        "operation": "DELETE",
                        "table": "items",
                        "rows": [{"id": 99, "name": "legacy"}],
                        "cascaded_children": {},
                    },
                }
            ),
            json.dumps(
                {
                    "audit_id": "aud_rolled_back",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "dry_run": False,
                    "audit_phase": "pending",
                    "mutation_outcome": "pending",
                    "undo_protection": "protected",
                    "before_image": encoded_img,
                }
            ),
            json.dumps(
                {
                    "audit_id": "aud_rolled_back",
                    "connection": "test_pg",
                    "status": "FAILED",
                    "dry_run": False,
                    "audit_phase": "failed",
                    "mutation_outcome": "rolled_back",
                    "undo_protection": "protected",
                }
            ),
        ]
        audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            failed_res = db_server.undo_query(audit_id="aud_rolled_back", connection="test_pg")
            legacy_res = db_server.undo_query(audit_id="aud_legacy", connection="test_pg")
            latest_res = db_server.undo_query(connection="test_pg")

        assert failed_res["error"] is True
        assert "failed" in failed_res["message"]
        assert legacy_res["error"] is True
        assert "predates lossless snapshot encoding" in legacy_res["message"]
        assert latest_res["error"] is True
        assert "No undoable mutation record" in latest_res["message"]

    def test_undo_query_folds_pending_and_committed_lines_for_successful_undo(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_pg", "engine": "postgres", "mode": "read_write", "env": "dev"}
        audit_file = tmp_path / "db_audit.jsonl"
        encoded_img = db_server._encode_before_image(
            {
                "operation": "DELETE",
                "table": "items",
                "rows": [{"id": 1, "name": "a"}],
                "cascaded_children": {},
                "undo_supported": True,
            }
        )
        lines = [
            json.dumps(
                {
                    "audit_id": "aud_ok",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "dry_run": False,
                    "audit_phase": "pending",
                    "mutation_outcome": "pending",
                    "undo_protection": "protected",
                    "before_image": encoded_img,
                }
            ),
            json.dumps(
                {
                    "audit_id": "aud_ok",
                    "connection": "test_pg",
                    "status": "SUCCESS",
                    "dry_run": False,
                    "audit_phase": "committed",
                    "mutation_outcome": "committed",
                    "undo_protection": "protected",
                }
            ),
        ]
        audit_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

        mock_conn, _ = self._mock_conn_and_cursor("postgres")
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_pg_client", return_value=mock_conn),
        ):
            res = db_server.undo_query(connection="test_pg")

        assert res["success"] is True
        assert res["auditId"] == "aud_ok"
        assert res["auditComplete"] is True
        assert res["auditDurable"] is True
        assert res["mainRowsRestored"] == 1

    @pytest.mark.parametrize(
        ("engine", "client_factory"),
        [("postgres", "_get_pg_client"), ("mysql", "_get_mysql_client")],
    )
    def test_commit_exception_marks_outcome_unknown_and_blocks_undo(
        self, tmp_path, engine, client_factory
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_db", "engine": engine, "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor(engine)
        if engine == "postgres":
            mock_conn.commit.side_effect = ConnectionError("connection lost during commit")
        else:
            def mysql_exec(stmt, *args):
                if stmt == "COMMIT;":
                    raise ConnectionError("connection lost during commit")
            mock_cur.execute.side_effect = mysql_exec

        before_image = {
            "operation": "UPDATE",
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, client_factory, return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
        ):
            result = db_server.execute_query(
                sql="UPDATE items SET name = 'new' WHERE id = 1;",
                connection="test_db",
            )

        assert result["error"] is True
        assert result["isError"] is True
        assert result["committed"] is None
        assert result["commitOutcomeUnknown"] is True
        assert result["auditPhase"] == "unknown"
        assert result["mutationOutcome"] == "commit_outcome_unknown"
        assert result["auditComplete"] is False
        assert result["auditDurable"] is True
        assert result["undoSupported"] is False
        assert result["auditId"]
        assert "unknown" in result["message"].lower()

        audit_lines = [
            json.loads(line)
            for line in (tmp_path / "db_audit.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert [line["audit_phase"] for line in audit_lines] == ["pending", "unknown"]
        assert audit_lines[1]["mutation_outcome"] == "commit_outcome_unknown"
        folded = db_server._fold_audit_records(audit_lines)
        assert len(folded) == 1
        assert folded[0]["audit_phase"] == "unknown"
        assert folded[0]["mutation_outcome"] == "commit_outcome_unknown"
        assert "before_image" in folded[0]

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_by_id = db_server.undo_query(audit_id=result["auditId"], connection="test_db")
            undo_latest = db_server.undo_query(connection="test_db")

        assert undo_by_id["error"] is True
        assert undo_by_id["undoSupported"] is False
        assert "unknown" in undo_by_id["message"]
        assert undo_latest["error"] is True

    def test_mysql_batch_ddl_followed_by_failing_statement_marks_partial_and_blocks_undo(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("mysql")

        def exec_side_effect(stmt, *args):
            if "UPDATE items" in stmt:
                raise RuntimeError("deadlock or constraint failure")

        mock_cur.execute.side_effect = exec_side_effect
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="CREATE TABLE temp_items (id INT); UPDATE items SET active = false WHERE id = 1;",
                connection="test_mysql",
                accept_no_undo=True,
                allow_destructive_ddl=True,
            )

        assert result["error"] is True
        assert result["batch_execution_failed"] is True
        assert result["partialCommitPossible"] is True
        assert result["committed"] is None
        assert result["undoSupported"] is False
        assert result["auditPhase"] == "partial"
        assert result["mutationOutcome"] == "partial_commit_possible"
        assert result["auditComplete"] is False
        assert result["auditDurable"] is True
        assert result["auditId"]
        assert "implicitly committed" in result["rollbackWarning"]

        audit_lines = [
            json.loads(line)
            for line in (tmp_path / "db_audit.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert [line["audit_phase"] for line in audit_lines] == ["pending", "partial"]
        assert audit_lines[1]["mutation_outcome"] == "partial_commit_possible"

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_res = db_server.undo_query(audit_id=result["auditId"], connection="test_mysql")

        assert undo_res["error"] is True
        assert undo_res["undoSupported"] is False
        assert "partial" in undo_res["message"]

    def test_mysql_batch_failure_after_implicit_commit_stmt_marks_partial(self, tmp_path):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("mysql")

        def exec_side_effect(stmt, *args):
            if "DELETE FROM items" in stmt:
                raise RuntimeError("delete failed after implicit commit")

        mock_cur.execute.side_effect = exec_side_effect
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql="LOCK TABLES items WRITE; DELETE FROM items WHERE id = 999;",
                connection="test_mysql",
                accept_no_undo=True,
            )

        assert result["error"] is True
        assert result["batch_execution_failed"] is True
        assert result["partialCommitPossible"] is True
        assert result["auditPhase"] == "partial"
        assert result["mutationOutcome"] == "partial_commit_possible"
        assert result["auditDurable"] is True

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_res = db_server.undo_query(audit_id=result["auditId"], connection="test_mysql")

        assert undo_res["error"] is True
        assert "partial" in undo_res["message"]

    @pytest.mark.parametrize(
        ("sql_stmt", "expected"),
        [
            ("CREATE USER 'alice'@'localhost' IDENTIFIED BY 'secret';", True),
            ("ALTER USER 'alice'@'localhost' IDENTIFIED BY 'new';", True),
            ("DROP USER 'alice'@'localhost';", True),
            ("RENAME USER 'alice'@'localhost' TO 'bob'@'localhost';", True),
            ("SET PASSWORD FOR 'alice'@'localhost' = 'newpass';", True),
            ("SET DEFAULT ROLE ALL TO 'alice'@'localhost';", True),
            ("CHECK TABLE items;", True),
            ("IMPORT TABLE FROM 'items.cfg';", True),
            ("INSTALL COMPONENT 'file://component_validate_password';", True),
            ("UNINSTALL COMPONENT 'file://component_validate_password';", True),
            ("XA START 'xid1';", True),
            ("START REPLICA;", True),
            ("STOP SLAVE;", True),
            ("CHANGE REPLICATION SOURCE TO SOURCE_HOST='db2';", True),
            ("PURGE BINARY LOGS BEFORE '2026-01-01 00:00:00';", True),
            ("/* comment */ SET PASSWORD = 'abc';", True),
            ("SELECT 1;", False),
            ("UPDATE items SET name = 'x' WHERE id = 1;", False),
            ("SET autocommit = 0;", False),
        ],
    )
    def test_mysql_implicit_commit_detection_categories(self, sql_stmt, expected):
        from mcp_win_stdio.db.server import _is_mysql_implicit_commit_statement

        assert _is_mysql_implicit_commit_statement(sql_stmt) is expected

    @pytest.mark.parametrize(
        "implicit_sql",
        [
            "CREATE USER 'alice'@'localhost' IDENTIFIED BY 'secret';",
            "ALTER USER 'alice'@'localhost' IDENTIFIED BY 'new';",
            "DROP USER 'alice'@'localhost';",
            "RENAME USER 'alice'@'localhost' TO 'bob'@'localhost';",
            "SET PASSWORD FOR 'alice'@'localhost' = 'newpass';",
            "CHECK TABLE items;",
        ],
    )
    def test_mysql_implicit_commit_single_statement_persists_pending_before_sql_execution(
        self, tmp_path, implicit_sql
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("mysql")
        events = []
        real_append = db_server._append_durable_audit_record

        def tracked_append(record):
            events.append(("audit", record.get("audit_phase")))
            return real_append(record)

        def tracked_execute(stmt, *args):
            if stmt == implicit_sql:
                events.append(("sql", stmt))

        mock_cur.execute.side_effect = tracked_execute
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
            patch.object(db_server, "_append_durable_audit_record", side_effect=tracked_append),
        ):
            result = db_server.execute_query(
                sql=implicit_sql,
                connection="test_mysql",
                allow_destructive_ddl=True,
            )

        assert result["status"] == "SUCCESS"
        assert result["auditComplete"] is True
        assert result["auditDurable"] is True
        assert events == [("audit", "pending"), ("sql", implicit_sql), ("audit", "committed")]
        assert "COMMIT;" not in [c.args[0] for c in mock_cur.execute.call_args_list]

    @pytest.mark.parametrize(
        "implicit_sql",
        [
            "CREATE USER 'alice'@'localhost' IDENTIFIED BY 'secret';",
            "ALTER USER 'alice'@'localhost' IDENTIFIED BY 'new';",
            "DROP USER 'alice'@'localhost';",
            "RENAME USER 'alice'@'localhost' TO 'bob'@'localhost';",
            "SET PASSWORD FOR 'alice'@'localhost' = 'newpass';",
            "CHECK TABLE items;",
        ],
    )
    def test_mysql_batch_implicit_commit_followed_by_failure_marks_partial_and_blocks_undo(
        self, tmp_path, implicit_sql
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("mysql")

        def exec_side_effect(stmt, *args):
            if "DELETE FROM items" in stmt:
                raise RuntimeError("later statement failed")

        mock_cur.execute.side_effect = exec_side_effect
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
        ):
            result = db_server.execute_query(
                sql=f"{implicit_sql} DELETE FROM items WHERE id = 999;",
                connection="test_mysql",
                accept_no_undo=True,
                allow_destructive_ddl=True,
            )

        assert result["error"] is True
        assert result["batch_execution_failed"] is True
        assert result["partialCommitPossible"] is True
        assert result["committed"] is None
        assert result["auditPhase"] == "partial"
        assert result["mutationOutcome"] == "partial_commit_possible"
        assert result["auditDurable"] is True

        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
        ):
            undo_res = db_server.undo_query(audit_id=result["auditId"], connection="test_mysql")

        assert undo_res["error"] is True
        assert undo_res["undoSupported"] is False
        assert "partial" in undo_res["message"]

    @pytest.mark.parametrize(
        ("sql_stmt", "operation"),
        [
            ("UPDATE items SET name = 'new' WHERE id = 1;", "UPDATE"),
            ("DELETE FROM items WHERE id = 1;", "DELETE"),
        ],
    )
    def test_mysql_transactional_update_delete_uses_pending_before_commit_flow(
        self, tmp_path, sql_stmt, operation
    ):
        from mcp_win_stdio.db import server as db_server

        conn_info = {"name": "test_mysql", "engine": "mysql", "mode": "read_write", "env": "dev"}
        mock_conn, mock_cur = self._mock_conn_and_cursor("mysql")
        events = []
        real_append = db_server._append_durable_audit_record
        before_image = {
            "operation": operation,
            "table": "items",
            "rows": [{"id": 1, "name": "old"}],
            "cascaded_children": {},
            "undo_supported": True,
        }

        def tracked_append(record):
            events.append(("audit", record.get("audit_phase")))
            return real_append(record)

        def tracked_execute(stmt, *args):
            if stmt == sql_stmt:
                events.append(("sql", stmt))
            elif stmt == "COMMIT;":
                events.append(("commit", stmt))

        mock_cur.execute.side_effect = tracked_execute
        with (
            patch.object(db_server, "DB_CONNECTIONS_FILE", tmp_path / "db_connections.json"),
            patch.object(db_server, "_get_connection", return_value=conn_info),
            patch.object(db_server, "_get_mysql_client", return_value=mock_conn),
            patch.object(db_server, "_capture_before_image", return_value=before_image),
            patch.object(db_server, "_append_durable_audit_record", side_effect=tracked_append),
        ):
            result = db_server.execute_query(sql=sql_stmt, connection="test_mysql")

        assert result["status"] == "SUCCESS"
        assert result["auditComplete"] is True
        assert result["undoSupported"] is True
        assert events == [
            ("sql", sql_stmt),
            ("audit", "pending"),
            ("commit", "COMMIT;"),
            ("audit", "committed"),
        ]



