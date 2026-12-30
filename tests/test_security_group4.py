"""Comprehensive tests for MWS Group 4: SEC-09 permissions reconciliation and PERF-01..PERF-05."""

from __future__ import annotations

import ast
import inspect
import socket
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
from mcp_win_stdio.db import server as db_server
from mcp_win_stdio.excel import server as excel_server
from mcp_win_stdio.rag import crawler as rag_crawler
from mcp_win_stdio.rag import server as rag_server

from mcp_win_stdio.core import permissions
from mcp_win_stdio.server.concurrency import DEFAULT_CONCURRENCY_POLICIES


def _discover_actual_tools() -> set[tuple[str, str]]:
    repo_root = Path(__file__).resolve().parent.parent
    tools: set[tuple[str, str]] = set()
    for path in sorted((repo_root / "packages").glob("mcp-win-stdio-*/src/mcp_win_stdio/*/server.py")):
        srv = path.parent.name
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if (
                        (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "tool")
                        or (isinstance(dec, ast.Attribute) and dec.attr == "tool")
                    ):
                        tools.add((srv, node.name))

    gw_path = repo_root / "src/mcp_win_stdio/server/server.py"
    gw_tree = ast.parse(gw_path.read_text(encoding="utf-8"), filename=str(gw_path))
    for node in gw_tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if (
                    (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "tool")
                    or (isinstance(dec, ast.Attribute) and dec.attr == "tool")
                ):
                    tools.add(("gateway", node.name))
    return tools


# ==============================================================================
# SEC-09 — Permission manifest reconciliation
# ==============================================================================


class TestSEC09PermissionsReconciliation:
    def test_every_builtin_and_gateway_tool_is_classified_once(self) -> None:
        actual = _discover_actual_tools()
        known = permissions.SAFE_READ_TOOLS | permissions.MUTATING_TOOLS
        assert actual - known == set(), f"Unclassified tools: {sorted(actual - known)}"
        assert known - actual == set(), f"Stale entries in permissions.py: {sorted(known - actual)}"
        assert permissions.SAFE_READ_TOOLS & permissions.MUTATING_TOOLS == set()

    @pytest.mark.parametrize(
        ("server", "tool"),
        [
            ("db", "backup_capabilities"),
            ("explorer", "get_imports"),
            ("explorer", "get_dependents"),
            ("explorer", "find_references"),
            ("terminal", "terminal_read"),
            ("terminal", "terminal_status"),
            ("gateway", "plan_engineering_task"),
        ],
    )
    def test_new_read_only_tools_allowed_in_read_only_mode(self, server: str, tool: str) -> None:
        ok, err = permissions.check_tool_permission(server, tool, mode="read_only", auth_mode="bearer")
        assert ok is True, err

    @pytest.mark.parametrize(
        ("server", "tool"),
        [
            ("explorer", "replace_text"),
            ("explorer", "replace_symbol"),
            ("explorer", "edit_files"),
            ("explorer", "move_path"),
            ("explorer", "delete_path"),
            ("explorer", "rename_symbol"),
            ("terminal", "terminal_start"),
            ("terminal", "terminal_write"),
            ("terminal", "terminal_stop"),
            ("gateway", "create_engineering_report"),
        ],
    )
    def test_new_mutating_tools_blocked_in_read_only_mode(self, server: str, tool: str) -> None:
        ok, err = permissions.check_tool_permission(server, tool, mode="read_only", auth_mode="bearer")
        assert ok is False
        assert err is not None

    @pytest.mark.parametrize(
        ("server", "tool"),
        [
            ("terminal", "terminal_start"),
            ("terminal", "terminal_read"),
            ("terminal", "terminal_write"),
            ("terminal", "terminal_status"),
            ("terminal", "terminal_stop"),
            ("explorer", "get_imports"),
            ("explorer", "get_dependents"),
            ("explorer", "find_references"),
            ("db", "list_active_queries"),
            ("db", "list_slow_queries"),
            ("db", "get_audit_log"),
        ],
    )
    def test_sensitive_tools_blocked_under_auth_none(self, server: str, tool: str) -> None:
        ok, err = permissions.check_tool_permission(
            server, tool, mode="read_only", auth_mode="none", allow_sensitive_reads=False
        )
        assert ok is False
        assert err is not None

    def test_any_terminal_tool_blocked_under_auth_none_even_with_sensitive_reads(self) -> None:
        ok, _ = permissions.check_tool_permission(
            "terminal", "terminal_start", mode="read_write", auth_mode="none", allow_sensitive_reads=True
        )
        assert ok is False


# ==============================================================================
# PERF-01 — Bounded DB connection pooling
# ==============================================================================


class _FakePGConn:
    def __init__(
        self,
        *,
        fail_discard: bool = False,
        fail_reset_role: bool = False,
        default_role: str = "login_user",
    ) -> None:
        self.closed = 0
        self.autocommit = False
        self.readonly = False
        self.rollbacks = 0
        self.physical_closes = 0
        self.fail_discard = fail_discard
        self.fail_reset_role = fail_reset_role
        self.login_role = "login_user"
        self.default_role = default_role
        self.current_role = default_role
        self.reset_commands: list[str] = []
        self.temp_tables: set[str] = set()
        self.session_vars: dict[str, str] = {}
        self.discard_in_autocommit: list[bool] = []
        self.set_session_calls: list[tuple[bool, bool]] = []

    def rollback(self) -> None:
        self.rollbacks += 1

    def commit(self) -> None:
        pass

    def set_session(self, readonly: bool = False, autocommit: bool = False) -> None:
        self.readonly = readonly
        self.autocommit = autocommit
        self.set_session_calls.append((readonly, autocommit))

    def cursor(self) -> Any:
        conn = self

        class _Cur:
            def execute(self, sql: str, params: object = None) -> None:
                raw_sql = sql.strip()
                norm = raw_sql.upper()
                if norm.startswith("DISCARD ALL"):
                    conn.discard_in_autocommit.append(conn.autocommit)
                    conn.reset_commands.append("DISCARD ALL")
                    if conn.fail_discard:
                        raise RuntimeError("DISCARD ALL denied")
                    conn.temp_tables.clear()
                    conn.session_vars.clear()
                    # Mirrors PostgreSQL: DISCARD ALL runs SET SESSION AUTHORIZATION DEFAULT
                    # (reverting to login_role) rather than restoring default_role.
                    conn.current_role = conn.login_role
                elif norm.startswith("RESET ROLE"):
                    conn.reset_commands.append("RESET ROLE")
                    if conn.fail_reset_role:
                        raise RuntimeError("RESET ROLE failed")
                    conn.current_role = conn.default_role
                elif norm.startswith("SET ROLE "):
                    conn.current_role = raw_sql[9:].strip().rstrip(";")
                elif norm.startswith("CREATE TEMP TABLE "):
                    conn.temp_tables.add(raw_sql.split()[3])
                elif norm.startswith("SET "):
                    k, v = raw_sql[4:].split("=", 1)
                    conn.session_vars[k.strip()] = v.strip()

            def fetchone(self) -> tuple[int]:
                return (1,)

            def close(self) -> None:
                pass

            def __enter__(self) -> "_Cur":
                return self

            def __exit__(self, *args: object) -> bool:
                return False

        return _Cur()

    def close(self) -> None:
        self.physical_closes += 1
        self.closed = 1


class _FakeMySQLConn:
    def __init__(self, *, with_reset: bool = False, fail_reset: bool = False) -> None:
        self.open = True
        self.rollbacks = 0
        self.physical_closes = 0
        self.autocommit_calls: list[bool] = []
        self.reset_calls = 0
        self.temp_tables: set[str] = set()
        self.session_vars: dict[str, object] = {"lock_wait_timeout": 31536000}
        self._fail_reset = fail_reset
        if with_reset:
            self.reset_connection = self._do_reset  # type: ignore[attr-defined]

    def _do_reset(self) -> None:
        self.reset_calls += 1
        if self._fail_reset:
            raise RuntimeError("COM_RESET_CONNECTION failed")
        self.temp_tables.clear()
        self.session_vars = {"lock_wait_timeout": 31536000}

    def rollback(self) -> None:
        self.rollbacks += 1

    def commit(self) -> None:
        pass

    def autocommit(self, val: bool) -> None:
        self.autocommit_calls.append(val)

    def ping(self, reconnect: bool = False) -> None:
        if not self.open:
            raise RuntimeError("connection closed")

    def close(self) -> None:
        self.physical_closes += 1
        self.open = False


class TestPERF01DBConnectionPool:
    def test_reuse_rollback_discard_all_and_idempotent_close(self) -> None:
        pool = db_server._DBConnectionPool(max_idle_per_key=2, max_keys=4, idle_ttl_seconds=60.0)
        created: list[_FakePGConn] = []

        def factory() -> _FakePGConn:
            c = _FakePGConn()
            created.append(c)
            return c

        key = db_server._pool_key_pg("postgresql://u:p1@localhost:5432/app")
        c1 = pool.acquire(key, "postgres", factory)
        c1.set_session(readonly=True, autocommit=False)
        with c1.cursor() as cur:
            cur.execute("CREATE TEMP TABLE leak_tmp (id int)")
            cur.execute("SET app.tenant = 'secret_a'")
        c1.close()
        c1.close()  # double-close must be idempotent

        assert len(created) == 1
        assert created[0].rollbacks == 1
        # DISCARD ALL must run with autocommit=True (outside a transaction block)
        assert created[0].discard_in_autocommit == [True]
        assert created[0].temp_tables == set()
        assert created[0].session_vars == {}
        assert created[0].readonly is False
        assert created[0].autocommit is False
        assert pool.stats() == {"keys": 1, "idle_connections": 1}

        c2 = pool.acquire(key, "postgres", factory)
        assert c2._raw is created[0]
        assert c2.temp_tables == set()
        assert c2.session_vars == {}
        assert len(created) == 1
        c2.close()
        pool.close_all()
        assert created[0].physical_closes == 1

    def test_pg_discard_all_failure_closes_physically_instead_of_pooling(self) -> None:
        pool = db_server._DBConnectionPool()
        key = db_server._pool_key_pg("postgresql://u:p@localhost:5432/app")
        bad = _FakePGConn(fail_discard=True)
        good = _FakePGConn()
        seq = iter([bad, good])

        c1 = pool.acquire(key, "postgres", lambda: next(seq))
        with c1.cursor() as cur:
            cur.execute("CREATE TEMP TABLE t_leak (id int)")
        c1.close()
        assert bad.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

        c2 = pool.acquire(key, "postgres", lambda: next(seq))
        assert c2._raw is good
        assert c2.temp_tables == set()
        c2.close()
        pool.close_all()

    def test_pg_reset_role_restores_configured_default_role_and_fails_closed(self) -> None:
        pool = db_server._DBConnectionPool()
        key = db_server._pool_key_pg("postgresql://login_user:p@localhost:5432/app")
        fresh_role = _FakePGConn(default_role="app_default_role").current_role
        conn_ok = _FakePGConn(default_role="app_default_role")

        c1 = pool.acquire(key, "postgres", lambda: conn_ok)
        assert c1.current_role == fresh_role == "app_default_role"
        with c1.cursor() as cur:
            cur.execute("SET ROLE elevated_admin;")
        assert c1.current_role == "elevated_admin"
        c1.close()

        assert conn_ok.reset_commands == ["DISCARD ALL", "RESET ROLE"]
        assert conn_ok.current_role == fresh_role == "app_default_role"
        assert conn_ok.physical_closes == 0

        c2 = pool.acquire(key, "postgres", _FakePGConn)
        assert c2._raw is conn_ok
        assert c2.current_role == fresh_role
        c2.mark_non_reusable()
        c2.close()

        # RESET ROLE failure must physically close the connection instead of pooling it.
        conn_bad = _FakePGConn(default_role="app_default_role", fail_reset_role=True)
        conn_fresh = _FakePGConn(default_role="app_default_role")
        seq = iter([conn_bad, conn_fresh])
        c3 = pool.acquire(key, "postgres", lambda: next(seq))
        with c3.cursor() as cur:
            cur.execute("SET ROLE elevated_admin;")
        c3.close()
        assert conn_bad.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

        c4 = pool.acquire(key, "postgres", lambda: next(seq))
        assert c4._raw is conn_fresh
        assert c4.current_role == fresh_role
        c4.close()
        pool.close_all()

    def test_mysql_without_reset_connection_is_not_pooled(self) -> None:
        """PyMySQL 2.2.8 lacks reset_connection(); connections must be physically closed."""
        pool = db_server._DBConnectionPool()
        key = db_server._pool_key_mysql({"host": "h", "port": 3306, "user": "u", "password": "p"}, "app")
        m1 = _FakeMySQLConn(with_reset=False)
        m2 = _FakeMySQLConn(with_reset=False)
        seq = iter([m1, m2])

        c1 = pool.acquire(key, "mysql", lambda: next(seq))
        c1.temp_tables.add("tmp_secret")
        c1.session_vars["@user_var"] = "tenant_a"
        c1.session_vars["lock_wait_timeout"] = 5
        c1.close()

        assert m1.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

        c2 = pool.acquire(key, "mysql", lambda: next(seq))
        assert c2._raw is m2
        assert c2.temp_tables == set()
        assert "@user_var" not in c2.session_vars
        assert c2.session_vars["lock_wait_timeout"] == 31536000
        c2.close()

    def test_mysql_with_reset_connection_resets_or_closes_on_failure(self) -> None:
        pool = db_server._DBConnectionPool()
        key = db_server._pool_key_mysql({"host": "h", "port": 3306, "user": "u", "password": "p"}, "app")
        good = _FakeMySQLConn(with_reset=True)
        c1 = pool.acquire(key, "mysql", lambda: good)
        c1.temp_tables.add("tmp_a")
        c1.session_vars["@x"] = "1"
        c1.close()
        assert good.reset_calls == 1
        assert good.temp_tables == set()
        assert "@x" not in good.session_vars
        assert pool.stats() == {"keys": 1, "idle_connections": 1}

        c2 = pool.acquire(key, "mysql", _FakeMySQLConn)
        assert c2._raw is good
        c2.mark_non_reusable()
        c2.close()
        assert good.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

        broken = _FakeMySQLConn(with_reset=True, fail_reset=True)
        c3 = pool.acquire(key, "mysql", lambda: broken)
        c3.close()
        assert broken.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

    @pytest.mark.parametrize("failure_mode", ["read_prev_fails", "restore_fails"])
    def test_mysql_failed_lock_wait_timeout_restore_marks_non_reusable(self, failure_mode: str) -> None:
        pool = db_server._DBConnectionPool()
        key = db_server._pool_key_mysql({"host": "h", "port": 3306, "user": "u", "password": "p"}, "app")
        raw1 = _FakeMySQLConn(with_reset=True)
        raw2 = _FakeMySQLConn(with_reset=True)
        seq = iter([raw1, raw2])

        def make_conn(_info: dict[str, object], dbname: str | None = None) -> db_server._PooledDBConnection:
            return pool.acquire(key, "mysql", lambda: next(seq))

        class _TimeoutCursor:
            def __init__(self, target_raw: _FakeMySQLConn) -> None:
                self._raw = target_raw
                self._last: dict[str, object] | None = None

            def execute(self, sql: str, params: object = None) -> None:
                if "SELECT @@SESSION.lock_wait_timeout" in sql:
                    if failure_mode == "read_prev_fails":
                        raise RuntimeError("cannot read lock_wait_timeout")
                    self._last = {"val": self._raw.session_vars["lock_wait_timeout"]}
                elif sql.startswith("SET SESSION lock_wait_timeout ="):
                    new_val = int(sql.split("=")[1].strip().rstrip(";"))
                    if failure_mode == "restore_fails" and self._raw.session_vars["lock_wait_timeout"] != 31536000:
                        raise RuntimeError("cannot restore lock_wait_timeout")
                    self._raw.session_vars["lock_wait_timeout"] = new_val

            def fetchone(self) -> dict[str, object] | None:
                return self._last

            def fetchall(self) -> list[dict[str, object]]:
                return []

            @property
            def rowcount(self) -> int:
                return 0

            def __enter__(self) -> "_TimeoutCursor":
                return self

            def __exit__(self, *args: object) -> bool:
                return False

        raw1.cursor = lambda: _TimeoutCursor(raw1)  # type: ignore[attr-defined]
        raw2.cursor = lambda: _TimeoutCursor(raw2)  # type: ignore[attr-defined]

        info = {"name": "my", "engine": "mysql", "database": "app", "host": "h", "port": 3306, "user": "u", "password": "p"}
        with (
            patch.object(db_server, "_get_connection", return_value=info),
            patch.object(db_server, "_get_mysql_client", side_effect=make_conn),
        ):
            db_server.execute_query(
                sql="CREATE TABLE test_t (id INT);",
                connection="my",
                lock_timeout_ms=2000,
                accept_no_undo=True,
                confirm=True,
            )

        assert raw1.physical_closes == 1
        assert pool.stats() == {"keys": 0, "idle_connections": 0}

        next_conn = pool.acquire(key, "mysql", lambda: next(seq))
        assert next_conn._raw is raw2
        assert next_conn.session_vars["lock_wait_timeout"] == 31536000
        next_conn.close()
        pool.close_all()

    def test_credential_rotation_isolates_pool_keys(self) -> None:
        pool = db_server._DBConnectionPool()
        k1 = db_server._pool_key_pg("postgresql://u:old_pass@localhost:5432/app")
        k2 = db_server._pool_key_pg("postgresql://u:new_pass@localhost:5432/app")
        assert k1 != k2
        c1 = pool.acquire(k1, "postgres", _FakePGConn)
        c1.close()
        c2 = pool.acquire(k2, "postgres", _FakePGConn)
        assert c2._raw is not c1._raw
        c2.close()
        pool.close_all()

    def test_bounds_eviction_and_disable_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pool = db_server._DBConnectionPool(max_idle_per_key=1, max_keys=2, idle_ttl_seconds=0.0)
        conns = [pool.acquire(("postgres", f"h/{i}", "c"), "postgres", _FakePGConn) for i in range(3)]
        for c in conns:
            c.close()
        assert pool.stats()["keys"] == 2
        assert conns[0]._raw.physical_closes == 1

        # TTL expired -> discarded and recreated
        fresh = pool.acquire(("postgres", "h/2", "c"), "postgres", _FakePGConn)
        assert fresh._raw is not conns[2]._raw
        assert conns[2]._raw.physical_closes == 1
        fresh.close()

        monkeypatch.setenv("MWS_DB_POOL_DISABLE", "1")
        raw_direct = pool.acquire(("postgres", "h/direct", "c"), "postgres", _FakePGConn)
        assert isinstance(raw_direct, _FakePGConn)
        pool.close_all()


# ==============================================================================
# PERF-02 — Excel SQLite VIEW aliases
# ==============================================================================


class TestPERF02ExcelSQLiteViews:
    @pytest.mark.parametrize("alias", ["source", "sheet", "df", "data"])
    def test_sql_aliases_work_with_views(self, tmp_path: Path, alias: str) -> None:
        src = tmp_path / "in.csv"
        dst = tmp_path / f"out_{alias}.csv"
        src.write_text("item,qty\napple,2\npear,5\n", encoding="utf-8")

        res = excel_server.export_transformed_workbook(
            source_path=str(src),
            destination_path=str(dst),
            sql_query=f"SELECT item, qty FROM {alias} WHERE qty >= 2",
        )
        assert res["exported_rows"] == 2
        out_df = pd.read_csv(dst)
        assert out_df["item"].tolist() == ["apple", "pear"]

    def test_aliases_created_as_views_not_duplicate_tables(self, tmp_path: Path) -> None:
        src = tmp_path / "in.csv"
        dst = tmp_path / "out.csv"
        src.write_text("x\n1\n", encoding="utf-8")
        observed: dict[str, str] = {}
        real_connect = sqlite3.connect

        def spy_connect(*args: object, **kwargs: object) -> sqlite3.Connection:
            conn = real_connect(*args, **kwargs)

            class _SpyConn:
                def __getattr__(self, name: str) -> object:
                    return getattr(conn, name)

                def close(self) -> None:
                    for name, typ in conn.execute("SELECT name, type FROM sqlite_master WHERE name IN ('source','sheet','df','data')"):
                        observed[name] = typ
                    conn.close()

            return _SpyConn()  # type: ignore[return-value]

        with patch.object(excel_server.sqlite3, "connect", side_effect=spy_connect):
            excel_server.export_transformed_workbook(
                source_path=str(src),
                destination_path=str(dst),
                sql_query="SELECT x FROM sheet",
            )
        assert observed == {"source": "table", "sheet": "view", "df": "view", "data": "view"}


# ==============================================================================
# PERF-03 — Parallel read-only concurrency policies
# ==============================================================================


class TestPERF03ConcurrencyPolicies:
    @pytest.mark.parametrize(
        ("server", "tool"),
        [
            ("explorer", "get_imports"),
            ("explorer", "get_dependents"),
            ("explorer", "find_references"),
            ("excel", "list_tables"),
            ("excel", "audit_formulas"),
            ("excel", "get_cell_formatting"),
            ("excel", "analyze_reconciliation_keys"),
        ],
    )
    def test_audited_read_only_tools_are_parallel(self, server: str, tool: str) -> None:
        assert DEFAULT_CONCURRENCY_POLICIES.resolve(server, tool).policy.mode == "parallel"

    @pytest.mark.parametrize(
        ("server", "tool"),
        [
            ("excel", "get_active_excel_window"),
            ("excel", "diff_workbooks"),
            ("db", "read_query"),
        ],
    )
    def test_com_file_output_and_stateful_tools_stay_serialized(self, server: str, tool: str) -> None:
        assert DEFAULT_CONCURRENCY_POLICIES.resolve(server, tool).policy.mode == "serialized"


# ==============================================================================
# PERF-04 & PERF-05 — RAG async crawl & no implicit browser download
# ==============================================================================


class TestPERF04PERF05RAGAsyncAndInstall:
    @pytest.mark.anyio
    async def test_crawl_and_index_url_is_async_and_awaits_directly(self, tmp_path: Path) -> None:
        assert inspect.iscoroutinefunction(rag_server.crawl_and_index_url)
        fake_result = {
            "target_url": "https://docs.example.com",
            "total_pages_crawled": 1,
            "total_sections_extracted": 1,
            "is_single_page_doc": False,
            "pages": [{"url": "https://docs.example.com/", "title": "Docs", "sections": [{"anchor_id": "", "section_title": "Intro", "text": "Hello"}]}],
            "site_graph": {},
        }
        fake_crawler = MagicMock()
        fake_crawler.crawl = AsyncMock(return_value=fake_result)
        fake_store = MagicMock()
        fake_store.get_metadata.return_value = {"total_sections": 1, "total_chunks": 1, "size_mb": 0.01}

        with (
            patch.object(rag_server, "AsyncPlaywrightCrawler", return_value=fake_crawler),
            patch.object(rag_server, "_get_collection_dir", return_value=tmp_path),
            patch.object(rag_server, "RAGVectorStore", return_value=fake_store),
        ):
            raw = await rag_server.crawl_and_index_url("https://docs.example.com")
        assert '"status": "success"' in raw
        fake_crawler.crawl.assert_awaited_once()

    @pytest.mark.anyio
    async def test_missing_chromium_fails_fast_without_subprocess_install(self) -> None:
        public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        fake_p = MagicMock()
        fake_p.chromium.launch = AsyncMock(
            side_effect=RuntimeError("BrowserType.launch: Executable doesn't exist; run playwright install")
        )
        fake_pw_cm = MagicMock()
        fake_pw_cm.__aenter__ = AsyncMock(return_value=fake_p)
        fake_pw_cm.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.object(rag_crawler.socket, "getaddrinfo", return_value=public_dns),
            patch.object(rag_crawler, "async_playwright", return_value=fake_pw_cm),
            patch("subprocess.run") as mock_run,
        ):
            crawler = rag_crawler.AsyncPlaywrightCrawler("https://docs.example.com/")
            with pytest.raises(RuntimeError, match="python -m playwright install chromium"):
                await crawler.crawl()
        mock_run.assert_not_called()
