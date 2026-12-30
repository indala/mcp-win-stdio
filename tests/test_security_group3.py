"""Comprehensive adversarial and regression tests for MWS Group 3 security hardening (SEC-05..SEC-08, SEC-10..SEC-13)."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shlex
import socket
import subprocess
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pandas as pd
import pytest
from mcp_win_stdio.db import server as db_server
from mcp_win_stdio.excel import server as excel_server
from mcp_win_stdio.explorer import server as explorer_server
from mcp_win_stdio.explorer.shared import project_graph
from mcp_win_stdio.explorer.shared.path_guard import get_configured_allowed_roots, validate_explorer_path
from mcp_win_stdio.rag import crawler as rag_crawler
from mcp_win_stdio.ssh import server as ssh_server
from starlette.requests import Request
from starlette.responses import Response

from mcp_win_stdio.core.hub.security import WindowsSecurityError, verify_security_descriptor
from mcp_win_stdio.core.tunnel import (
    MwsTunnelManager,
    TunnelAuthMiddleware,
    _validate_cert_host_or_san,
    generate_direct_self_signed_cert,
    get_stored_direct_certs,
    import_direct_certs,
)
from mcp_win_stdio.core.tunnel_auth import BearerAuthProvider
from mcp_win_stdio.server.config import validate_foreign_mcp_entry
from mcp_win_stdio.server.process_pool import _build_child_env

# ==============================================================================
# SEC-05 — SSH command construction
# ==============================================================================


class TestSEC05SSHCommandConstruction:
    @pytest.mark.parametrize(
        "bad_key",
        [
            "",
            "1BAD",
            "FOO;id",
            "FOO$(whoami)",
            "FOO`id`",
            "FOO=BAR",
            "FOO BAR",
            "FOO-BAR",
            "FOO\nBAR",
            "FOO\x00BAR",
        ],
    )
    def test_rejects_malicious_env_keys(self, bad_key: str) -> None:
        client = MagicMock()
        with pytest.raises(ValueError, match="Invalid environment variable name"):
            ssh_server._run_exec_channel(client, "echo hi", env={bad_key: "val"})
        client.exec_command.assert_not_called()

    def test_quotes_env_values_with_spaces_and_metacharacters(self) -> None:
        client = MagicMock()
        stdout = MagicMock()
        stdout.read.return_value = b"ok"
        stdout.channel.recv_exit_status.return_value = 0
        stderr = MagicMock()
        stderr.read.return_value = b""
        client.exec_command.return_value = (MagicMock(), stdout, stderr)

        val = "hello world; $(id) 'quoted' `uname` $HOME"
        ssh_server._run_exec_channel(client, "env", env={"APP_MSG": val, "_PRIVATE_2": "a|b&c"})
        sent_cmd = client.exec_command.call_args.args[0]
        assert f"APP_MSG={shlex.quote(val)}" in sent_cmd
        assert f"_PRIVATE_2={shlex.quote('a|b&c')}" in sent_cmd

    @pytest.mark.parametrize(
        "flt",
        [
            "python'$(id)'",
            "nginx; reboot",
            "a|b(c)",
            "foo`whoami`bar",
            "-e evil --exec=id",
            "proc 'with' \"quotes\" & $VAR",
        ],
    )
    def test_list_processes_filter_safe_literal_quoting(self, flt: str) -> None:
        client = MagicMock()
        stdout = MagicMock()
        stdout.read.return_value = b"PID USER %CPU %MEM STAT TIME COMMAND\n1 root 0.0 0.0 Ss 0:00 init"
        client.exec_command.return_value = (MagicMock(), stdout, MagicMock())

        with (
            patch.object(ssh_server, "resolve_host_info", return_value={"name": "h1"}),
            patch.object(ssh_server, "get_cached_or_connect", return_value=client),
        ):
            res = ssh_server.ssh_list_processes(filter=flt, host="h1")

        assert not res.get("error")
        sent_cmd = client.exec_command.call_args.args[0]
        assert f"| grep -F -e PID -e {shlex.quote(flt)}" in sent_cmd
        assert "grep -E 'PID|" not in sent_cmd

    def test_exec_script_rejects_malicious_interpreter(self) -> None:
        res = ssh_server.ssh_exec_script(script="echo hi", interpreter="bash;id")
        assert res["error"] is True

    def test_kill_job_rejects_unknown_signal_and_bad_pid(self) -> None:
        client = MagicMock()
        with (
            patch.object(ssh_server, "resolve_host_info", return_value={"name": "h1"}),
            patch.object(ssh_server, "get_cached_or_connect", return_value=client),
        ):
            res_sig = ssh_server.ssh_kill_job(pid=123, signal="BADSIG", host="h1")
            res_pid = ssh_server.ssh_kill_job(pid=-5, signal="SIGTERM", host="h1")
        assert res_sig["error"] is True
        assert res_pid["error"] is True

    def test_tail_logs_rejects_option_injection_for_journal(self) -> None:
        client = MagicMock()
        with (
            patch.object(ssh_server, "resolve_host_info", return_value={"name": "h1"}),
            patch.object(ssh_server, "get_cached_or_connect", return_value=client),
        ):
            res = ssh_server.ssh_tail_logs(target="--root=/etc", is_journal=True, host="h1")
        assert res["error"] is True


# ==============================================================================
# SEC-06 — MySQL/MariaDB identifier quoting
# ==============================================================================


class TestSEC06MySQLIdentifierQuoting:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("users", "`users`"),
            ("order items", "`order items`"),
            ("select", "`select`"),
            ("café_données_日本語", "`café_données_日本語`"),
            ("a`b", "`a``b`"),
            ("t`; DROP TABLE users; --", "`t``; DROP TABLE users; --`"),
            ("```", "````````"),
        ],
    )
    def test_quote_mysql_ident(self, raw: str, expected: str) -> None:
        assert db_server._quote_mysql_ident(raw) == expected

    @pytest.mark.parametrize("bad", ["", "a\x00b", None, 123])
    def test_quote_mysql_ident_rejects_invalid(self, bad: object) -> None:
        with pytest.raises(ValueError):
            db_server._quote_mysql_ident(bad)  # type: ignore[arg-type]

    def test_quote_mysql_table_schema_qualified_and_injection(self) -> None:
        assert db_server._quote_mysql_table("mydb.orders") == "`mydb`.`orders`"
        assert db_server._quote_mysql_table("evil`; DROP TABLE x; --") == "`evil``; DROP TABLE x; --`"
        assert db_server._quote_mysql_table("a.b.c") == "`a.b.c`"

    def test_describe_and_create_database_quote_mysql_identifiers(self) -> None:
        executed: list[str] = []
        cursor = MagicMock()
        cursor.execute.side_effect = lambda sql, params=None: executed.append(sql)
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = {}
        cursor.__enter__ = lambda s: s
        cursor.__exit__ = lambda s, *a: False

        conn = MagicMock()
        conn.cursor.return_value = cursor
        info = {"name": "my", "engine": "mysql", "database": "testdb", "host": "h", "port": 3306, "url": "mysql://h/testdb"}

        with (
            patch.object(db_server, "_get_connection", return_value=info),
            patch.object(db_server, "_get_mysql_client", return_value=conn),
        ):
            payload = "t`; DROP TABLE secret; --"
            db_server.describe_table(tableName=payload, connection="my")
            assert any(f"SHOW FULL COLUMNS FROM `{payload.replace('`', '``')}`;" == q for q in executed)
            assert any(f"SHOW INDEX FROM `{payload.replace('`', '``')}`;" == q for q in executed)

            res = db_server.create_database(database="good_db", encoding="utf8mb4; DROP TABLE x", connection="my")
            assert res["error"] is True


# ==============================================================================
# SEC-07 — RAG crawler SSRF
# ==============================================================================


class TestSEC07RAGCrawlerSSRF:
    @pytest.mark.parametrize(
        "url",
        [
            "file:///etc/passwd",
            "javascript:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "ftp://example.com/file",
            "http://user:pass@example.com/",
            "http://localhost/admin",
            "https://sub.localhost/docs",
            "http://127.0.0.1/secret",
            "http://127.1/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://0177.0.0.1/",
            "http://169.254.169.254/latest/meta-data/",
            "http://10.0.0.1/",
            "http://172.16.5.4/",
            "http://192.168.1.1/",
            "http://0.0.0.0/",
            "http://[::1]/",
            "http://[::ffff:127.0.0.1]/",
            "http://[fc00::1]/",
            "http://[fe80::1]/",
            "https://example.com\\@127.0.0.1/",
        ],
    )
    def test_validate_crawl_url_blocks_ssrf_and_bad_urls(self, url: str) -> None:
        with pytest.raises(rag_crawler.CrawlerSSRFError):
            rag_crawler.validate_crawl_url(url)

    def test_dns_resolution_blocks_mixed_and_private_records(self) -> None:
        # Public + loopback in same DNS answer -> must reject (fail closed)
        fake_infos = [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443)),
        ]
        with patch.object(rag_crawler.socket, "getaddrinfo", return_value=fake_infos):
            with pytest.raises(rag_crawler.CrawlerSSRFError):
                rag_crawler.resolve_and_validate_destination("https://example.com/docs")

    def test_dns_rebinding_detected_across_requests(self) -> None:
        pinned: dict[tuple[str, int], set[str]] = {}
        first = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        second = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("151.101.1.69", 443))]
        with patch.object(rag_crawler.socket, "getaddrinfo", side_effect=[first, second]):
            assert rag_crawler.resolve_and_validate_destination("https://example.com/", pinned_ips=pinned) == ["93.184.216.34"]
            with pytest.raises(rag_crawler.CrawlerSSRFError, match="rebinding"):
                rag_crawler.resolve_and_validate_destination("https://example.com/next", pinned_ips=pinned)

    @pytest.mark.anyio
    async def test_handle_route_gates_invalid_and_continues_valid_through_proxy(self) -> None:
        public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with patch.object(rag_crawler.socket, "getaddrinfo", return_value=public_dns):
            crawler = rag_crawler.AsyncPlaywrightCrawler("https://docs.example.com/")

            # 1. Valid same-origin navigation continues (actual egress is pinned by DNSPinnedEgressProxy)
            ok_route = MagicMock()
            ok_route.request.url = "https://docs.example.com/guide"
            ok_route.request.is_navigation_request.return_value = True
            ok_route.abort = AsyncMock()
            ok_route.continue_ = AsyncMock()

            await crawler._handle_route(ok_route)
            ok_route.continue_.assert_awaited_once()
            ok_route.abort.assert_not_awaited()

            # 2. Subresource targeting internal IP must abort
            sub_route = MagicMock()
            sub_route.request.url = "http://127.0.0.1:8080/internal.js"
            sub_route.request.is_navigation_request.return_value = False
            sub_route.abort = AsyncMock()
            sub_route.continue_ = AsyncMock()

            await crawler._handle_route(sub_route)
            sub_route.abort.assert_awaited_once_with("blockedbyclient")
            sub_route.continue_.assert_not_awaited()

            # 3. Cross-origin navigation must abort
            x_route = MagicMock()
            x_route.request.url = "https://other.example.org/page"
            x_route.request.is_navigation_request.return_value = True
            x_route.abort = AsyncMock()
            x_route.continue_ = AsyncMock()

            await crawler._handle_route(x_route)
            x_route.abort.assert_awaited_once_with("blockedbyclient")
            x_route.continue_.assert_not_awaited()

    @pytest.mark.anyio
    async def test_dns_pinned_proxy_prevents_rebinding_between_validation_and_connect(self) -> None:
        """Demonstrate DNS change between validation and connect never reaches an unapproved IP."""
        approved_ip = "93.184.216.34"
        rebound_ip = "151.101.1.69"
        dialed: list[tuple[str, int]] = []
        dns_answers = [
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (approved_ip, 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (rebound_ip, 443))],
            [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 443))],
        ]
        dns_idx = {"i": 0}

        def fake_dns(host: str, port: int, **kwargs: object) -> list[tuple]:
            ans = dns_answers[min(dns_idx["i"], len(dns_answers) - 1)]
            dns_idx["i"] += 1
            return ans

        async def fake_connector(ip: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            dialed.append((ip, port))
            reader = asyncio.StreamReader()
            reader.feed_data(b"TLS_SERVER_OK")
            reader.feed_eof()
            writer = MagicMock(spec=asyncio.StreamWriter)
            writer.write = MagicMock()
            writer.drain = AsyncMock()
            writer.close = MagicMock()
            writer.wait_closed = AsyncMock()
            writer.can_write_eof = MagicMock(return_value=False)
            return reader, writer

        proxy = rag_crawler.DNSPinnedEgressProxy(
            allowed_origin=("docs.example.com", 443),
            require_auth=True,
            connector=fake_connector,
            dns_resolver=fake_dns,
        )
        await proxy.start()
        try:
            auth_b64 = base64.b64encode(f"{proxy.username}:{proxy.password}".encode("ascii")).decode("ascii")
            assert proxy.port is not None

            # 1. Missing auth -> 407, zero outbound dials
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(b"CONNECT docs.example.com:443 HTTP/1.1\r\nHost: docs.example.com:443\r\n\r\n")
            await w.drain()
            resp = await r.read()
            w.close()
            await w.wait_closed()
            assert b"407 Proxy Authentication Required" in resp
            assert dialed == []

            # 2. First authorized CONNECT pins approved_ip and dials that exact IP literal (never hostname)
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(
                (
                    "CONNECT docs.example.com:443 HTTP/1.1\r\n"
                    "Host: docs.example.com:443\r\n"
                    f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n"
                ).encode("ascii")
            )
            await w.drain()
            head = await r.readuntil(b"\r\n\r\n")
            body = await r.read()
            w.close()
            await w.wait_closed()
            assert b"200 Connection Established" in head
            assert body == b"TLS_SERVER_OK"
            assert dialed == [(approved_ip, 443)]

            # 3. Second CONNECT sees rebound public IP -> blocked with 403, NOT dialed
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(
                (
                    "CONNECT docs.example.com:443 HTTP/1.1\r\n"
                    "Host: docs.example.com:443\r\n"
                    f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n"
                ).encode("ascii")
            )
            await w.drain()
            resp2 = await r.read()
            w.close()
            await w.wait_closed()
            assert b"403 Forbidden" in resp2
            assert dialed == [(approved_ip, 443)]

            # 4. Third CONNECT sees loopback 127.0.0.1 -> blocked with 403, NOT dialed
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(
                (
                    "CONNECT docs.example.com:443 HTTP/1.1\r\n"
                    "Host: docs.example.com:443\r\n"
                    f"Proxy-Authorization: Basic {auth_b64}\r\n\r\n"
                ).encode("ascii")
            )
            await w.drain()
            resp3 = await r.read()
            w.close()
            await w.wait_closed()
            assert b"403 Forbidden" in resp3
            assert dialed == [(approved_ip, 443)]
        finally:
            await proxy.stop()

    @pytest.mark.anyio
    async def test_dns_pinned_proxy_preserves_host_and_blocks_ssrf_http_redirect(self) -> None:
        """HTTP forwarding preserves original Host and rejects redirects to internal/metadata IPs."""
        approved_ip = "93.184.216.34"
        sent_requests: list[bytes] = []
        dialed: list[tuple[str, int]] = []

        # Local echo server simulating the approved upstream returning a 302 to AWS metadata IP
        async def fake_connector(ip: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
            dialed.append((ip, port))
            reader = asyncio.StreamReader()
            reader.feed_data(
                b"HTTP/1.1 302 Found\r\n"
                b"Location: http://169.254.169.254/latest/meta-data/\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
            reader.feed_eof()
            writer = MagicMock(spec=asyncio.StreamWriter)
            writer.write = lambda data: sent_requests.append(bytes(data))
            writer.drain = AsyncMock()
            writer.close = MagicMock()
            writer.wait_closed = AsyncMock()
            writer.can_write_eof = MagicMock(return_value=False)
            return reader, writer

        def fake_dns(host: str, port: int, **kwargs: object) -> list[tuple]:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (approved_ip, port))]

        proxy = rag_crawler.DNSPinnedEgressProxy(
            allowed_origin=("docs.example.com", 80),
            require_auth=False,
            connector=fake_connector,
            dns_resolver=fake_dns,
        )
        await proxy.start()
        try:
            assert proxy.port is not None
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(
                b"GET http://docs.example.com/start HTTP/1.1\r\n"
                b"Host: docs.example.com\r\n"
                b"Sec-Fetch-Mode: navigate\r\n\r\n"
            )
            await w.drain()
            resp = await r.read()
            w.close()
            await w.wait_closed()
            assert b"403 Forbidden" in resp
            assert dialed == [(approved_ip, 80)]
            assert sent_requests and b"Host: docs.example.com\r\n" in sent_requests[0]
        finally:
            await proxy.stop()

    @pytest.mark.anyio
    async def test_dns_pinned_proxy_blocks_plain_http_cross_origin_redirect_with_upgrade_insecure_requests(self) -> None:
        """Plain HTTP navigations omit Sec-Fetch-* in Chromium; Upgrade-Insecure-Requests: 1 enforces origin."""
        approved_ip = "93.184.216.34"
        dialed: list[tuple[str, int]] = []

        async def fake_connector(ip: str, port: int):
            dialed.append((ip, port))
            reader = asyncio.StreamReader()
            reader.feed_data(
                b"HTTP/1.1 302 Found\r\n"
                b"Location: http://other.example.com/elsewhere\r\n"
                b"Content-Length: 0\r\n\r\n"
            )
            reader.feed_eof()
            writer = MagicMock()
            writer.write = MagicMock()
            writer.drain = AsyncMock()
            writer.close = MagicMock()
            writer.wait_closed = AsyncMock()
            writer.can_write_eof = MagicMock(return_value=False)
            return reader, writer

        def fake_dns(host: str, port: int, **kwargs: object) -> list[tuple]:
            ip = approved_ip if host == "docs.example.com" else "93.184.216.35"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

        proxy = rag_crawler.DNSPinnedEgressProxy(
            allowed_origin=("docs.example.com", 80),
            require_auth=False,
            connector=fake_connector,
            dns_resolver=fake_dns,
        )
        await proxy.start()
        try:
            assert proxy.port is not None
            r, w = await asyncio.open_connection("127.0.0.1", proxy.port)
            w.write(
                b"GET http://docs.example.com/redir-cross HTTP/1.1\r\n"
                b"Host: docs.example.com\r\n"
                b"Upgrade-Insecure-Requests: 1\r\n\r\n"
            )
            await w.drain()
            resp = await r.read()
            w.close()
            await w.wait_closed()
            assert b"403 Forbidden" in resp
            assert dialed == [(approved_ip, 80)]
        finally:
            await proxy.stop()

    @pytest.mark.anyio
    async def test_crawl_fails_closed_if_proxy_cannot_start_and_passes_hardened_launch_args(self) -> None:
        public_dns = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        with (
            patch.object(rag_crawler.socket, "getaddrinfo", return_value=public_dns),
            patch.object(rag_crawler.DNSPinnedEgressProxy, "start", AsyncMock(side_effect=rag_crawler.CrawlerSSRFError("bind failed"))),
            patch.object(rag_crawler, "async_playwright") as mock_pw,
        ):
            crawler = rag_crawler.AsyncPlaywrightCrawler("https://docs.example.com/")
            with pytest.raises(rag_crawler.CrawlerSSRFError, match="bind failed"):
                await crawler.crawl()
            mock_pw.assert_not_called()

        captured_launch: dict[str, object] = {}
        captured_context: dict[str, object] = {}
        fake_page = MagicMock()
        fake_page.url = "https://docs.example.com/"
        fake_page.goto = AsyncMock()
        fake_page.title = AsyncMock(return_value="Docs")
        fake_page.evaluate = AsyncMock(return_value=[])
        fake_page.eval_on_selector_all = AsyncMock(return_value=[])
        fake_context = MagicMock()
        fake_context.route = AsyncMock()
        fake_context.new_page = AsyncMock(return_value=fake_page)

        async def fake_new_context(**kwargs: object) -> MagicMock:
            captured_context.update(kwargs)
            return fake_context

        fake_browser = MagicMock()
        fake_browser.new_context = fake_new_context
        fake_browser.close = AsyncMock()

        async def fake_launch(**kwargs: object) -> MagicMock:
            captured_launch.update(kwargs)
            return fake_browser

        fake_p = MagicMock()
        fake_p.chromium.launch = fake_launch
        fake_pw_cm = MagicMock()
        fake_pw_cm.__aenter__ = AsyncMock(return_value=fake_p)
        fake_pw_cm.__aexit__ = AsyncMock(return_value=False)

        with (
            patch.object(rag_crawler.socket, "getaddrinfo", return_value=public_dns),
            patch.object(rag_crawler, "async_playwright", return_value=fake_pw_cm),
        ):
            crawler = rag_crawler.AsyncPlaywrightCrawler("https://docs.example.com/", max_depth=0, max_pages=1)
            await crawler.crawl()

        proxy_cfg = captured_launch.get("proxy")
        args = captured_launch.get("args")
        assert isinstance(proxy_cfg, dict) and str(proxy_cfg["server"]).startswith("http://127.0.0.1:")
        assert proxy_cfg["bypass"] == ""
        assert proxy_cfg["username"] and proxy_cfg["password"]
        assert isinstance(args, list)
        assert "--proxy-bypass-list=<-loopback>" in args
        assert "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1" in args
        assert captured_context.get("service_workers") == "block"


# ==============================================================================
# SEC-08 — Excel safe expression execution
# ==============================================================================


class TestSEC08ExcelSafeExpressions:
    def test_legitimate_arithmetic_and_comparisons(self) -> None:
        df = pd.DataFrame(
            {
                "price": [10.0, 20.0, 5.0],
                "qty": [2, 3, 4],
                "Unit Cost": [4.0, 10.0, 1.0],
                "status": ["active", "closed", "active"],
            }
        )
        total = excel_server._safe_eval_dataframe_expr(df, "price * qty")
        assert total.tolist() == [20.0, 60.0, 20.0]

        margin = excel_server._safe_eval_dataframe_expr(df, "(price - `Unit Cost`) / price")
        assert margin.round(2).tolist() == [0.6, 0.5, 0.8]

        filtered = excel_server._safe_filter_dataframe(df, "status in ['active'] and price >= 10")
        assert len(filtered) == 1
        assert filtered.iloc[0]["price"] == 10.0

    @pytest.mark.parametrize(
        "payload",
        [
            "__import__('os').system('echo pwned')",
            "@__import__('os').system('id')",
            "price.__class__.__bases__[0].__subclasses__()",
            "eval('1+1')",
            "price.sum()",
            "price[0]",
            "open('/etc/passwd')",
            "[x for x in price]",
            "price ** 10000",
            "nonexistent_col + 1",
            "f'{price}'",
        ],
    )
    def test_adversarial_expressions_raise_value_error(self, payload: str) -> None:
        df = pd.DataFrame({"price": [10.0, 20.0], "qty": [1, 2]})
        with pytest.raises(ValueError):
            excel_server._safe_eval_dataframe_expr(df, payload)

    def test_computed_columns_does_not_silently_fallback_to_literal(self, tmp_path: Path) -> None:
        src = tmp_path / "in.csv"
        dst = tmp_path / "out.csv"
        src.write_text("price,qty\n10,2\n", encoding="utf-8")
        with pytest.raises(ValueError, match="Invalid computed column expression"):
            excel_server.export_transformed_workbook(
                source_path=str(src),
                destination_path=str(dst),
                computed_columns={"evil": "__import__('os').system('id')"},
            )


# ==============================================================================
# SEC-10 & SEC-11 — Tunnel security
# ==============================================================================


class TestSEC10SEC11TunnelSecurity:
    @pytest.mark.parametrize(
        "bad_host",
        [
            "example.com/O=Evil",
            "example.com,DNS:attacker.com",
            "-subj",
            "example.com\nCN=evil",
            "bad host",
            "example.com;id",
            "",
            "http://example.com",
        ],
    )
    def test_rejects_invalid_tls_host_or_san(self, bad_host: str, tmp_path: Path) -> None:
        with pytest.raises(ValueError):
            _validate_cert_host_or_san(bad_host)
        if bad_host:
            with pytest.raises(ValueError):
                generate_direct_self_signed_cert(bad_host, certs_dir=tmp_path)
        else:
            with pytest.raises(ValueError):
                generate_direct_self_signed_cert("127.0.0.1", certs_dir=tmp_path, extra_sans=[""])

    def test_rejects_invalid_cert_validity_days(self, tmp_path: Path) -> None:
        for bad_days in (0, -1, 900, True):
            with pytest.raises(ValueError):
                generate_direct_self_signed_cert("127.0.0.1", certs_dir=tmp_path, days=bad_days)  # type: ignore[arg-type]

    def test_generated_and_imported_keys_have_hardened_permissions(self, tmp_path: Path) -> None:
        gen_dir = tmp_path / "gen"
        cert_p, key_p = generate_direct_self_signed_cert("127.0.0.1", certs_dir=gen_dir, days=30)
        assert cert_p.is_file() and key_p.is_file()
        assert verify_security_descriptor(key_p, is_directory=False) is True
        assert get_stored_direct_certs(gen_dir) == (cert_p, key_p)

        imp_dir = tmp_path / "imp"
        _, imp_key = import_direct_certs(cert_p, key_p, certs_dir=imp_dir)
        assert verify_security_descriptor(imp_key, is_directory=False) is True

    @pytest.mark.anyio
    async def test_health_status_minimal_and_cors_explicit_only(self) -> None:
        provider = BearerAuthProvider(token="secret-tok")

        async def ok_next(request: Request) -> Response:
            return Response("ok", media_type="text/plain")

        mw = TunnelAuthMiddleware(
            app=MagicMock(),
            auth_provider=provider,
            permission_mode="read_write",
            allowed_origins=["https://app.example.com"],
        )

        # /health without Origin -> no auth_mode, no permission_mode, no ACAO
        req = Request({"type": "http", "method": "GET", "path": "/health", "headers": []})
        resp = await mw.dispatch(req, ok_next)
        data = json.loads(resp.body.decode("utf-8"))
        assert data["status"] == "ok"
        assert "auth_mode" not in data
        assert "permission_mode" not in data
        assert "access-control-allow-origin" not in resp.headers

        # /status disallowed Origin -> no ACAO
        req_bad = Request(
            {"type": "http", "method": "GET", "path": "/status", "headers": [(b"origin", b"https://evil.example")]}
        )
        resp_bad = await mw.dispatch(req_bad, ok_next)
        assert "access-control-allow-origin" not in resp_bad.headers

        # OPTIONS preflight from disallowed Origin -> 403
        preflight_bad = Request(
            {"type": "http", "method": "OPTIONS", "path": "/mcp", "headers": [(b"origin", b"https://evil.example")]}
        )
        resp_pre_bad = await mw.dispatch(preflight_bad, ok_next)
        assert resp_pre_bad.status_code == 403

        # OPTIONS preflight from allowed Origin -> 204 echoing exact Origin
        preflight_ok = Request(
            {"type": "http", "method": "OPTIONS", "path": "/mcp", "headers": [(b"origin", b"https://app.example.com")]}
        )
        resp_pre_ok = await mw.dispatch(preflight_ok, ok_next)
        assert resp_pre_ok.status_code == 204
        assert resp_pre_ok.headers["access-control-allow-origin"] == "https://app.example.com"
        assert "Origin" in resp_pre_ok.headers["vary"]

        # Authenticated request from allowed Origin -> echoes exact Origin, not '*'
        auth_req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/mcp",
                "headers": [
                    (b"origin", b"https://app.example.com"),
                    (b"authorization", b"Bearer secret-tok"),
                ],
            }
        )
        auth_resp = await mw.dispatch(auth_req, ok_next)
        assert auth_resp.status_code == 200
        assert auth_resp.headers["access-control-allow-origin"] == "https://app.example.com"


# ==============================================================================
# SEC-12 — Explorer filesystem containment
# ==============================================================================


class TestSEC12ExplorerContainment:
    def test_traversal_outside_root_and_nonexistent_parent_blocked(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        root = tmp_path / "ws"
        outside = tmp_path / "outside"
        root.mkdir()
        outside.mkdir()
        secret = outside / "secret.txt"
        secret.write_text("top-secret", encoding="utf-8")

        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(root))

        # Traversal read
        res_read = explorer_server.read_file(str(root / ".." / "outside" / "secret.txt"))
        assert res_read.get("error") is True

        # Absolute outside write
        res_write = explorer_server.write_file(str(outside / "pwn.txt"), "x", overwrite=True)
        assert res_write.get("error") is True

        # Nonexistent nested parent outside root
        with pytest.raises(PermissionError):
            validate_explorer_path(outside / "new" / "nested" / "file.txt", allow_nonexistent=True)

        # Inside nonexistent nested parent is allowed
        ok_path = validate_explorer_path(root / "new" / "nested" / "file.txt", allow_nonexistent=True)
        assert ok_path.is_relative_to(root.resolve())

    def test_move_and_delete_enforced_against_project_root(self, tmp_path: Path) -> None:
        proj = tmp_path / "proj"
        other = tmp_path / "other"
        proj.mkdir()
        other.mkdir()
        inside_file = proj / "a.ts"
        inside_file.write_text("export const a = 1;\n", encoding="utf-8")
        outside_file = other / "b.ts"
        outside_file.write_text("export const b = 2;\n", encoding="utf-8")

        # Move destination escaping project_root
        mv_out = project_graph.execute_move_path(
            str(inside_file), str(other / "escaped.ts"), project_root=str(proj), dry_run=False
        )
        assert mv_out.get("error") is True
        assert inside_file.exists()

        # Delete outside project_root
        del_out = project_graph.execute_delete_path(str(outside_file), project_root=str(proj), dry_run=False)
        assert del_out.get("error") is True
        assert outside_file.exists()

        # Refuse deleting project_root itself
        del_root = project_graph.execute_delete_path(str(proj), project_root=str(proj), dry_run=False)
        assert del_root.get("error") is True
        assert proj.exists()

    def test_symlink_or_junction_escape_blocked(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        root = tmp_path / "ws"
        outside = tmp_path / "outside"
        root.mkdir()
        outside.mkdir()
        (outside / "secret.txt").write_text("secret", encoding="utf-8")
        link_path = root / "escape_link"

        created_kind = None
        if sys.platform == "win32":
            # Prefer NTFS junction on Windows (works without admin/Developer Mode)
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(outside)],
                capture_output=True,
                text=True,
            )
            if proc.returncode == 0:
                created_kind = "junction"
        if created_kind is None:
            try:
                os.symlink(outside, link_path, target_is_directory=True)
                created_kind = "symlink"
            except OSError:
                pytest.skip("Platform/privileges do not permit creating symlinks or junctions.")

        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(root))
        try:
            with pytest.raises(PermissionError):
                validate_explorer_path(link_path / "secret.txt")
            del_res = project_graph.execute_delete_path(str(link_path), project_root=str(root), dry_run=False)
            assert del_res.get("error") is True
        finally:
            if link_path.exists() or link_path.is_symlink():
                if created_kind == "junction":
                    subprocess.run(["cmd", "/c", "rmdir", str(link_path)], capture_output=True)
                else:
                    link_path.unlink()

    def test_missing_optional_root_config_preserves_unrestricted_mode(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_win_stdio.core import config as core_config

        monkeypatch.delenv("MWS_EXPLORER_ALLOWED_ROOTS", raising=False)
        monkeypatch.delenv("MWS_TERMINAL_ALLOWED_ROOTS", raising=False)
        missing_cfg = tmp_path / "missing_config.json"
        monkeypatch.setattr(core_config, "CONFIG_FILE", missing_cfg)
        monkeypatch.setattr(core_config, "get_workspace_config_path", lambda: (tmp_path / "ws.json", False))
        monkeypatch.setattr(core_config, "load_hierarchical_config", lambda: {"mode": "read_write"})
        assert get_configured_allowed_roots() == []

    def test_valid_configured_roots_from_config_and_env_precedence(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_win_stdio.core import config as core_config

        cfg_root = tmp_path / "cfg_root"
        term_root = tmp_path / "term_root"
        exp_root = tmp_path / "exp_root"
        for d in (cfg_root, term_root, exp_root):
            d.mkdir()

        cfg_file = tmp_path / "config.json"
        cfg_file.write_text(json.dumps({"explorer_allowed_roots": [str(cfg_root)]}), encoding="utf-8")
        monkeypatch.setattr(core_config, "CONFIG_FILE", cfg_file)
        monkeypatch.setattr(core_config, "get_workspace_config_path", lambda: (tmp_path / "ws.json", False))
        monkeypatch.setattr(
            core_config, "load_hierarchical_config", lambda: {"explorer_allowed_roots": [str(cfg_root)]}
        )

        # 3. Config fallback
        monkeypatch.delenv("MWS_EXPLORER_ALLOWED_ROOTS", raising=False)
        monkeypatch.delenv("MWS_TERMINAL_ALLOWED_ROOTS", raising=False)
        assert get_configured_allowed_roots() == [cfg_root.resolve()]

        # 2. MWS_TERMINAL_ALLOWED_ROOTS overrides config
        monkeypatch.setenv("MWS_TERMINAL_ALLOWED_ROOTS", str(term_root))
        assert get_configured_allowed_roots() == [term_root.resolve()]

        # 1. MWS_EXPLORER_ALLOWED_ROOTS overrides both
        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(exp_root))
        assert get_configured_allowed_roots() == [exp_root.resolve()]

    @pytest.mark.parametrize(
        "bad_value",
        [
            "not-a-list",
            [],
            [""],
            [123],
            None,
            ["a\x00b"],
            [r"\\.\pipe\x"],
        ],
    )
    def test_malformed_explorer_allowed_roots_fails_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_value: object
    ) -> None:
        from mcp_win_stdio.core import config as core_config

        monkeypatch.delenv("MWS_EXPLORER_ALLOWED_ROOTS", raising=False)
        monkeypatch.delenv("MWS_TERMINAL_ALLOWED_ROOTS", raising=False)
        monkeypatch.setattr(core_config, "CONFIG_FILE", tmp_path / "missing.json")
        monkeypatch.setattr(core_config, "get_workspace_config_path", lambda: (tmp_path / "ws.json", False))
        monkeypatch.setattr(core_config, "load_hierarchical_config", lambda: {"explorer_allowed_roots": bad_value})

        target = tmp_path / "file.txt"
        target.write_text("hi", encoding="utf-8")
        with pytest.raises((ValueError, PermissionError)):
            get_configured_allowed_roots()
        res = explorer_server.read_file(str(target))
        assert res.get("error") is True

    def test_config_loading_failure_and_corrupt_json_fail_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from mcp_win_stdio.core import config as core_config

        monkeypatch.delenv("MWS_EXPLORER_ALLOWED_ROOTS", raising=False)
        monkeypatch.delenv("MWS_TERMINAL_ALLOWED_ROOTS", raising=False)
        target = tmp_path / "file.txt"
        target.write_text("secret", encoding="utf-8")

        # Corrupt JSON on disk must NOT be silently swallowed
        corrupt = tmp_path / "config.json"
        corrupt.write_text("{not valid json", encoding="utf-8")
        monkeypatch.setattr(core_config, "CONFIG_FILE", corrupt)
        monkeypatch.setattr(core_config, "get_workspace_config_path", lambda: (tmp_path / "ws.json", False))
        with pytest.raises(PermissionError, match="fail-closed"):
            get_configured_allowed_roots()
        assert explorer_server.read_file(str(target)).get("error") is True

        # load_hierarchical_config exception must fail closed
        monkeypatch.setattr(core_config, "CONFIG_FILE", tmp_path / "missing.json")

        def _boom() -> dict[str, object]:
            raise RuntimeError("config disk I/O error")

        monkeypatch.setattr(core_config, "load_hierarchical_config", _boom)
        with pytest.raises(PermissionError, match="fail-closed"):
            get_configured_allowed_roots()
        assert explorer_server.read_file(str(target)).get("error") is True

    def test_invalid_empty_and_inaccessible_roots_fail_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Empty env var refuses unrestricted access
        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", "   ;  ")
        with pytest.raises(PermissionError):
            get_configured_allowed_roots()

        # Nonexistent root fails closed
        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(tmp_path / "does_not_exist"))
        with pytest.raises(ValueError, match="does not exist"):
            get_configured_allowed_roots()

        # File path instead of directory fails closed
        f = tmp_path / "not_a_dir.txt"
        f.write_text("x", encoding="utf-8")
        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(f))
        with pytest.raises(ValueError, match="not a directory"):
            get_configured_allowed_roots()

        # Inaccessible directory (os.scandir raises PermissionError) fails closed
        locked = tmp_path / "locked"
        locked.mkdir()
        monkeypatch.setenv("MWS_EXPLORER_ALLOWED_ROOTS", str(locked))
        with patch("mcp_win_stdio.explorer.shared.path_guard.os.scandir", side_effect=PermissionError("denied")):
            with pytest.raises(PermissionError, match="inaccessible"):
                get_configured_allowed_roots()
            res = explorer_server.read_file(str(f))
            assert res.get("error") is True


# ==============================================================================
# SEC-13 — Child process env filtering and foreign MCP config trust
# ==============================================================================


class TestSEC13EnvAndConfigTrust:
    def test_foreign_child_env_uses_strict_allowlist(self) -> None:
        base = {
            "PATH": "C:\\Windows\\System32",
            "SYSTEMROOT": "C:\\Windows",
            "AWS_SECRET_ACCESS_KEY": "super-secret",
            "OPENAI_API_KEY": "sk-secret",
            "MWS_TUNNEL_TOKEN": "tok-secret",
            "RANDOM_USER_SECRET": "hidden",
        }
        env = _build_child_env(server_type="foreign", env_overrides={"EXPLICIT_KEY": "allowed"}, base_env=base)
        assert env["PATH"] == "C:\\Windows\\System32"
        assert env["SYSTEMROOT"] == "C:\\Windows"
        assert env["EXPLICIT_KEY"] == "allowed"
        for secret_k in ("AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "MWS_TUNNEL_TOKEN", "RANDOM_USER_SECRET"):
            assert secret_k not in env

    def test_builtin_child_env_strips_gateway_and_cloud_secrets(self) -> None:
        base = {
            "PATH": "/usr/bin",
            "MWS_TUNNEL_TOKEN": "tok",
            "MWS_OAUTH_SECRET": "oauth-sec",
            "AWS_SECRET_ACCESS_KEY": "aws-sec",
            "OPENAI_API_KEY": "sk-sec",
            "MWS_EXPLORER_ALLOWED_ROOTS": "/work",
        }
        env = _build_child_env(server_type="builtin", base_env=base)
        assert env["PATH"] == "/usr/bin"
        assert env["MWS_EXPLORER_ALLOWED_ROOTS"] == "/work"
        for secret_k in ("MWS_TUNNEL_TOKEN", "MWS_OAUTH_SECRET", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY"):
            assert secret_k not in env

    @pytest.mark.parametrize(
        ("name", "spec"),
        [
            ("bad name", {"command": "node"}),
            ("good", {"command": ""}),
            ("good", {"command": "node\n--eval=1"}),
            ("good", {"command": r"\\.\pipe\evil"}),
            ("good", {"command": "node", "args": "not-a-list"}),
            ("good", {"command": "node", "args": ["ok\x00bad"]}),
            ("good", {"command": "node", "env": {"BAD=KEY": "1"}}),
            ("good", {"command": "node", "cwd": r"\\?\C:\Windows"}),
        ],
    )
    def test_validate_foreign_mcp_entry_rejects_malicious_configs(self, name: str, spec: dict) -> None:
        with pytest.raises(ValueError):
            validate_foreign_mcp_entry(name, spec)

    def test_validate_foreign_mcp_entry_accepts_valid_config(self) -> None:
        res = validate_foreign_mcp_entry(
            "my_tool",
            {"command": "npx", "args": ["-y", "some-mcp"], "env": {"API_MODE": "read"}, "cwd": "."},
        )
        assert res["canonical_name"] == "my-tool"
        assert res["command"] == "npx"
        assert res["args"] == ["-y", "some-mcp"]
        assert res["env"] == {"API_MODE": "read"}
