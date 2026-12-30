"""Comprehensive tests for MWS Group 5: strict schema validation, cache safety, pagination, typed schemas, and error envelopes."""

from __future__ import annotations

import ast
import asyncio
import logging
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from mcp_win_stdio.explorer import server as explorer_server

from mcp_win_stdio.core.discovery import BUILTIN_SERVERS
from mcp_win_stdio.core.errors import make_error_envelope
from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER, ToolScopeFilter
from mcp_win_stdio.server import catalog
from mcp_win_stdio.server import server as gateway_server

# ==============================================================================
# Strict JSON Schema argument validation
# ==============================================================================


class TestStrictArgumentValidation:
    _SAMPLE_META = {
        "name": "read_query",
        "server": "db",
        "description": "Execute read-only SQL",
        "parameters": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 1000},
                "format": {"type": "string", "enum": ["json", "table"]},
            },
            "required": ["sql"],
        },
    }

    def test_valid_alias_normalization_and_canonical_dispatch(self) -> None:
        norm, err = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"statement": "SELECT 1", "limit": 10, "format": "json"}, tool_meta=self._SAMPLE_META
        )
        assert err is None
        assert norm == {"sql": "SELECT 1", "limit": 10, "format": "json"}

    def test_rejects_alias_collisions(self) -> None:
        _, err = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"sql": "SELECT 1", "statement": "SELECT 2"}, tool_meta=self._SAMPLE_META
        )
        assert err is not None
        assert "conflicting argument aliases" in err.lower()

        tbl_meta = {
            "name": "describe_table",
            "parameters": {
                "type": "object",
                "properties": {"tableName": {"type": "string"}},
                "required": ["tableName"],
            },
        }
        _, err2 = catalog.normalize_and_validate_arguments(
            "db", "describe_table", {"tableName": "users", "table_name": "orders"}, tool_meta=tbl_meta
        )
        assert err2 is not None
        assert "conflicting" in err2.lower()

    def test_rejects_unknown_arguments_unless_additional_properties_true(self) -> None:
        _, err = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"sql": "SELECT 1", "unexpected": True}, tool_meta=self._SAMPLE_META
        )
        assert err is not None
        assert "Unknown argument(s)" in err
        assert "unexpected" in err

        open_meta = {
            "name": "open_tool",
            "parameters": {
                "type": "object",
                "properties": {"sql": {"type": "string"}},
                "additionalProperties": True,
            },
        }
        norm, err_open = catalog.normalize_and_validate_arguments(
            "db", "open_tool", {"sql": "SELECT 1", "extra": 123}, tool_meta=open_meta
        )
        assert err_open is None
        assert norm == {"sql": "SELECT 1", "extra": 123}

    def test_additional_properties_schema_object_and_explicit_false(self) -> None:
        typed_extra_meta = {
            "name": "typed_extra_tool",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
                "additionalProperties": {"type": "string", "minLength": 1},
            },
        }
        norm_ok, err_ok = catalog.normalize_and_validate_arguments(
            "db", "typed_extra_tool", {"name": "svc", "env_a": "prod", "env_b": "us-east"}, tool_meta=typed_extra_meta
        )
        assert err_ok is None
        assert norm_ok == {"name": "svc", "env_a": "prod", "env_b": "us-east"}

        _, err_bad_type = catalog.normalize_and_validate_arguments(
            "db", "typed_extra_tool", {"name": "svc", "env_a": 123}, tool_meta=typed_extra_meta
        )
        assert err_bad_type is not None
        assert "env_a" in err_bad_type

        _, err_bad_len = catalog.normalize_and_validate_arguments(
            "db", "typed_extra_tool", {"name": "svc", "env_a": ""}, tool_meta=typed_extra_meta
        )
        assert err_bad_len is not None
        assert "env_a" in err_bad_len

        closed_meta = {
            "name": "closed_tool",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
                "additionalProperties": False,
            },
        }
        _, err_closed = catalog.normalize_and_validate_arguments(
            "db", "closed_tool", {"name": "svc", "extra": "nope"}, tool_meta=closed_meta
        )
        assert err_closed is not None
        assert "Unknown argument(s)" in err_closed

    def test_rejects_missing_required_type_enum_and_range_violations(self) -> None:
        _, err_req = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"limit": 5}, tool_meta=self._SAMPLE_META
        )
        assert err_req is not None and "required" in err_req.lower()

        _, err_type = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"sql": "SELECT 1", "limit": "ten"}, tool_meta=self._SAMPLE_META
        )
        assert err_type is not None

        _, err_enum = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"sql": "SELECT 1", "format": "xml"}, tool_meta=self._SAMPLE_META
        )
        assert err_enum is not None

        _, err_min = catalog.normalize_and_validate_arguments(
            "db", "read_query", {"sql": "SELECT 1", "limit": 0}, tool_meta=self._SAMPLE_META
        )
        assert err_min is not None

    def test_call_tool_returns_invalid_arguments_envelope_without_starting_child(self) -> None:
        with (
            patch.object(gateway_server, "authorize_child_tool", return_value=(True, None)),
            patch.object(gateway_server, "catalog_describe_tool", return_value=self._SAMPLE_META),
            patch.object(gateway_server.GLOBAL_POOL, "lease") as mock_lease,
        ):
            res = gateway_server.call_tool(
                name="read_query",
                server="db",
                arguments={"sql": "SELECT 1", "bogus_param": 42},
            )
        assert res["isError"] is True
        assert res["error_code"] == "invalid_arguments"
        assert "bogus_param" in res["error"]
        mock_lease.assert_not_called()


# ==============================================================================
# Catalog cache isolation, synchronization, and diagnostics
# ==============================================================================


class TestCatalogCacheSafety:
    def test_public_catalog_boundaries_return_defensive_copies(self) -> None:
        srv = "test-cache-iso"
        original_tools = [
            {
                "name": "alpha",
                "description": "alpha tool",
                "parameters": {"type": "object", "properties": {"x": {"type": "string"}}},
            }
        ]
        with catalog._IN_MEMORY_CACHE_LOCK:
            catalog._IN_MEMORY_CACHE[srv] = {"tools": original_tools, "updated_at": 1.0}
        try:
            with patch.object(catalog, "discover_available_servers", return_value={srv: {"name": srv}}):
                t_list = catalog.get_server_tools(srv)
                t_list[0]["description"] = "MUTATED"
                t_list[0]["parameters"]["properties"]["x"]["type"] = "integer"
                t_list.append({"name": "injected"})

                desc = catalog.describe_tool(srv, "alpha")
                assert desc is not None
                desc["parameters"]["properties"]["y"] = {"type": "boolean"}

                hits = catalog.search_tools(query="alpha", server=srv, detail=True)
                hits[0]["parameters"]["properties"]["z"] = {"type": "number"}

                fresh = catalog.get_server_tools(srv)
                assert len(fresh) == 1
                assert fresh[0]["description"] == "alpha tool"
                assert fresh[0]["parameters"]["properties"] == {"x": {"type": "string"}}
        finally:
            with catalog._IN_MEMORY_CACHE_LOCK:
                catalog._IN_MEMORY_CACHE.pop(srv, None)

    def test_concurrent_in_memory_cache_reads_and_refreshes_are_safe(self) -> None:
        srv = "test-cache-conc"
        errors: list[Exception] = []
        stop = threading.Event()

        def reader() -> None:
            while not stop.is_set():
                try:
                    tools = catalog.get_server_tools(srv)
                    assert isinstance(tools, list)
                except Exception as exc:
                    errors.append(exc)

        def writer() -> None:
            for i in range(40):
                try:
                    with catalog._IN_MEMORY_CACHE_LOCK:
                        catalog._IN_MEMORY_CACHE[srv] = {
                            "tools": [{"name": f"t_{i}", "description": "d", "parameters": {}}],
                            "updated_at": float(i),
                        }
                except Exception as exc:
                    errors.append(exc)
            stop.set()

        try:
            threads = [threading.Thread(target=reader) for _ in range(4)] + [threading.Thread(target=writer)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            assert not errors
        finally:
            with catalog._IN_MEMORY_CACHE_LOCK:
                catalog._IN_MEMORY_CACHE.pop(srv, None)

    def test_save_disk_cache_logs_debug_on_failure(self, caplog: pytest.LogCaptureFixture) -> None:
        with (
            patch("mcp_win_stdio.core.json_store.write_json_atomic", side_effect=OSError("disk full")),
            caplog.at_level(logging.DEBUG, logger="mcp_win_stdio.catalog"),
        ):
            catalog._save_disk_cache({"x": {"tools": [], "updated_at": 1.0}})
        assert any("Failed to persist tool schema cache" in rec.message and "OSError" in rec.message for rec in caplog.records)


# ==============================================================================
# Search pagination
# ==============================================================================


class TestSearchPagination:
    def test_search_tools_pagination_and_scope(self) -> None:
        srv = "test-page-srv"
        tools = [
            {"name": f"tool_{i:02d}", "description": f"desc {i}", "parameters": {}}
            for i in range(10)
        ]
        with catalog._IN_MEMORY_CACHE_LOCK:
            catalog._IN_MEMORY_CACHE[srv] = {"tools": tools, "updated_at": 1.0}
        try:
            with patch.object(catalog, "discover_available_servers", return_value={srv: {"name": srv}}):
                p1 = gateway_server.search_tools(query="*", server=srv, limit=4, offset=0, include_pagination=True)
                assert isinstance(p1, dict)
                assert p1["total"] == 10
                assert p1["has_more"] is True
                assert p1["next_offset"] == 4
                assert [r["name"] for r in p1["results"]] == [f"tool_{i:02d}" for i in range(4)]

                p2 = gateway_server.search_tools(query="*", server=srv, limit=4, offset=8, include_pagination=True)
                assert isinstance(p2, dict)
                assert p2["has_more"] is False
                assert p2["next_offset"] is None
                assert [r["name"] for r in p2["results"]] == ["tool_08", "tool_09"]

                # Default list return remains backward-compatible with offset support
                plain = gateway_server.search_tools(query="*", server=srv, limit=3, offset=2)
                assert isinstance(plain, list)
                assert [r["name"] for r in plain] == ["tool_02", "tool_03", "tool_04"]

                # Respects tool allowlist in pagination total (including hyphenated server names)
                tok = CURRENT_SCOPE_FILTER.set(ToolScopeFilter(allow_tools=[f"{srv}.tool_01", f"{srv}.tool_05"]))
                try:
                    scoped = catalog.search_tools_paginated(query="*", server=srv, limit=5, offset=0)
                    assert scoped["total"] == 2
                    assert [r["name"] for r in scoped["results"]] == ["tool_01", "tool_05"]
                finally:
                    CURRENT_SCOPE_FILTER.reset(tok)

                # Hyphenated server prefix in disallow_tools must block normalized server names (e.g. excel-db)
                deny_filter = ToolScopeFilter(disallow_tools=["excel-db.py_template_pipeline"])
                assert deny_filter.is_tool_allowed("excel_db", "py_template_pipeline") is False
                assert deny_filter.is_tool_allowed("excel-db", "py_template_pipeline") is False
        finally:
            with catalog._IN_MEMORY_CACHE_LOCK:
                catalog._IN_MEMORY_CACHE.pop(srv, None)


# ==============================================================================
# Discovery tool counts, typed schemas, and error envelope
# ==============================================================================


class TestInventoryTypedSchemasAndErrors:
    def test_builtin_server_tool_counts_match_source(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        for p in sorted((repo_root / "packages").glob("mcp-win-stdio-*/src/mcp_win_stdio/*/server.py")):
            srv = p.parent.name
            key = "excel-db" if srv == "excel_db" else srv
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            count = 0
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for dec in node.decorator_list:
                        if (
                            (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute) and dec.func.attr == "tool")
                            or (isinstance(dec, ast.Attribute) and dec.attr == "tool")
                        ):
                            count += 1
            assert BUILTIN_SERVERS[key]["tools_count"] == count, f"Stale count for {key}"

    def test_high_impact_tools_expose_typed_object_schemas(self) -> None:
        gw_tools = {t.name: t.model_dump(by_alias=True, exclude_none=True) for t in asyncio.run(gateway_server.mcp.list_tools())}
        pe_schema = gw_tools["parallel_execute"]["inputSchema"]
        assert "calls" in pe_schema["properties"]
        assert "$defs" in pe_schema and "ParallelCallSpec" in pe_schema["$defs"]
        assert {"id", "server", "tool"}.issubset(pe_schema["$defs"]["ParallelCallSpec"]["properties"])

        sw_schema = gw_tools["save_workflow"]["inputSchema"]
        assert "$defs" in sw_schema and "WorkflowDefinition" in sw_schema["$defs"]
        assert "steps" in sw_schema["$defs"]["WorkflowDefinition"]["properties"]

        er_schema = gw_tools["create_engineering_report"]["inputSchema"]
        assert "$defs" in er_schema
        assert {"EvidenceItem", "FindingItem", "TestResultItem", "SourceRefItem"}.issubset(er_schema["$defs"])

        exp_tools = {t.name: t.model_dump(by_alias=True, exclude_none=True) for t in asyncio.run(explorer_server.mcp.list_tools())}
        ef_schema = exp_tools["edit_files"]["inputSchema"]
        assert "$defs" in ef_schema and "FileEditSpec" in ef_schema["$defs"]
        assert {"file_path", "target", "replacement"}.issubset(ef_schema["$defs"]["FileEditSpec"]["properties"])

    def test_error_envelope_contract(self) -> None:
        err = make_error_envelope(
            "invalid_arguments",
            "Bad input",
            server="db",
            tool="read_query",
            details={"field": "limit"},
        )
        assert err == {
            "isError": True,
            "error_code": "invalid_arguments",
            "error": "Bad input",
            "server": "db",
            "tool": "read_query",
            "details": {"field": "limit"},
        }
        with pytest.raises(ValueError):
            make_error_envelope("unknown_code", "nope")  # type: ignore[arg-type]
