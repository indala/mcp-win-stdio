"""Regression tests for discovery and catalog cache behavior."""

import json


def test_discovery_cache_tracks_plugin_and_foreign_config_changes(tmp_path, monkeypatch):
    from mcp_win_stdio.core import config as core_config
    from mcp_win_stdio.server import config as server_config
    from mcp_win_stdio.server import discovery

    plugin_dir = tmp_path / "plugins"
    plugin_dir.mkdir()
    foreign_file = tmp_path / "foreign_mcp.json"
    foreign_file.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")

    monkeypatch.setattr(core_config, "PLUGINS_DIR", plugin_dir)
    monkeypatch.setattr(core_config, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(server_config, "FOREIGN_MCP_FILE", foreign_file)
    monkeypatch.setattr(core_config, "ensure_workspace_dirs", lambda: None)
    monkeypatch.setattr(server_config, "ensure_workspace_dirs", lambda: None)
    discovery.invalidate_discovery_cache()

    plugin = plugin_dir / "sample_plugin.py"
    plugin.write_text('"""First plugin description."""\n', encoding="utf-8")
    first = discovery.discover_available_servers()
    assert first["sample-plugin"]["description"] == "First plugin description."
    first["sample-plugin"]["description"] = "mutated by caller"
    assert discovery.discover_available_servers()["sample-plugin"]["description"] == "First plugin description."

    plugin.write_text('"""Updated plugin description."""\n# changed\n', encoding="utf-8")
    foreign_file.write_text(
        json.dumps({"mcpServers": {"external_one": {"command": "python", "args": ["-V"]}}}),
        encoding="utf-8",
    )
    updated = discovery.discover_available_servers()
    assert updated["sample-plugin"]["description"] == "Updated plugin description."
    assert "external-one" in updated

    plugin.unlink()
    foreign_file.write_text(json.dumps({"mcpServers": {}}), encoding="utf-8")
    refreshed = discovery.discover_available_servers()
    assert "sample-plugin" not in refreshed
    assert "external-one" not in refreshed


def test_normal_catalog_listing_never_introspects_child_servers(monkeypatch):
    from mcp_win_stdio.server import catalog

    monkeypatch.setattr(catalog, "discover_available_servers", lambda refresh=False: {
        "sample": {"name": "sample", "description": "Sample server"}
    })
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})

    def unexpected_probe(*_args, **_kwargs):
        raise AssertionError("normal listing must not probe child servers")

    monkeypatch.setattr(catalog, "get_server_tools", unexpected_probe)
    result = catalog.get_server_catalog(include_tools=False)
    assert result["servers"]["sample"]["tool_count"] is None
    assert "tools" not in result["servers"]["sample"]


def test_refresh_discovery_is_separate_from_schema_refresh(monkeypatch):
    from mcp_win_stdio.server import catalog

    observed = []

    def fake_discovery(refresh=False):
        observed.append(refresh)
        return {"sample": {"name": "sample", "description": "Sample server"}}

    monkeypatch.setattr(catalog, "discover_available_servers", fake_discovery)
    monkeypatch.setattr(catalog, "_load_disk_cache", lambda: {})
    monkeypatch.setattr(
        catalog,
        "get_server_tools",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("schema probe was not requested")),
    )

    catalog.get_server_catalog(include_tools=False, refresh_discovery=True)
    assert observed == [True]
