"""Release and pre-publish security blocker regression tests."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest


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
