"""Hub tool-catalog discovery cache recovery and refresh tests."""

import json
from unittest.mock import MagicMock, patch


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
