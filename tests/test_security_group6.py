"""Tests for MWS Group 6: Word auth gaps, DB schema_overview consolidation, and Word search wrapper."""

from __future__ import annotations

import asyncio
import inspect
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from docx import Document
from mcp_win_stdio.db import server as db_server
from mcp_win_stdio.excel import server as excel_server
from mcp_win_stdio.word import server as word_server

from mcp_win_stdio.core import permissions

# ==============================================================================
# 1. Word authorization gaps
# ==============================================================================


class TestWordUnauthenticatedRestrictions:
    @pytest.mark.parametrize("tool", ["find_text", "inspect_document"])
    def test_denied_under_auth_none_and_allowed_read_only_authenticated(self, tool: str) -> None:
        assert ("word", tool) in permissions.UNAUTHENTICATED_RESTRICTED_TOOLS
        assert ("word", tool) in permissions.SAFE_READ_TOOLS

        ok_anon, err_anon = permissions.check_tool_permission(
            "word", tool, mode="read_only", auth_mode="none", allow_sensitive_reads=False
        )
        assert ok_anon is False
        assert err_anon is not None

        ok_auth, err_auth = permissions.check_tool_permission(
            "word", tool, mode="read_only", auth_mode="bearer"
        )
        assert ok_auth is True, err_auth

        ok_opt_in, err_opt_in = permissions.check_tool_permission(
            "word", tool, mode="read_only", auth_mode="none", allow_sensitive_reads=True
        )
        assert ok_opt_in is True, err_opt_in


# ==============================================================================
# 2. DB schema_overview / compact_schema_overview consolidation
# ==============================================================================


class TestDBSchemaOverviewConsolidation:
    def test_defaults_and_deprecation_metadata(self) -> None:
        sig_canon = inspect.signature(db_server.schema_overview)
        assert sig_canon.parameters["detail"].default == "summary"
        assert sig_canon.parameters["max_tables"].default == 60

        sig_legacy = inspect.signature(db_server.compact_schema_overview)
        assert sig_legacy.parameters["max_tables"].default == 80
        doc = db_server.compact_schema_overview.__doc__ or ""
        assert "DEPRECATED" in doc and "schema_overview" in doc

    def test_invalid_detail_mode_returns_error_without_connecting(self) -> None:
        with patch.object(db_server, "_get_connection") as mock_conn:
            res = db_server.schema_overview(detail="bogus")  # type: ignore[arg-type]
        assert res["error"] is True
        mock_conn.assert_not_called()

    def test_postgres_summary_and_compact_via_canonical_and_wrapper(self) -> None:
        info = {"name": "pg", "engine": "postgres", "database": "app", "host": "h", "port": 5432, "url": "postgresql://h/app"}

        def _make_conn(summary_mode: bool) -> MagicMock:
            cur = MagicMock()
            if summary_mode:
                cur.fetchall.return_value = [
                    {"schema": "public", "table_name": "users", "estimated_rows": 10, "total_size": "8192 bytes"}
                ]
            else:
                cur.fetchall.side_effect = [
                    [{"schema": "public", "table_name": "users"}],
                    [
                        {"column_name": "id", "data_type": "uuid", "udt_name": "uuid", "constraint_type": "p", "fk_def": None},
                        {
                            "column_name": "org_id",
                            "data_type": "uuid",
                            "udt_name": "uuid",
                            "constraint_type": "f",
                            "fk_def": 'FOREIGN KEY (org_id) REFERENCES "orgs"(id)',
                        },
                    ],
                ]
            cur.__enter__ = lambda s: s
            cur.__exit__ = lambda s, *a: False
            conn = MagicMock()
            conn.cursor.return_value = cur
            return conn

        with (
            patch.object(db_server, "_get_connection", return_value=info),
            patch.object(db_server, "_get_pg_client", return_value=_make_conn(summary_mode=True)),
        ):
            summary = db_server.schema_overview(connection="pg")
        assert set(summary.keys()) == {"connection", "database", "totalTableCount", "returnedTableCount", "limitReached", "tables"}
        assert summary["totalTableCount"] == 1

        with (
            patch.object(db_server, "_get_connection", return_value=info),
            patch.object(db_server, "_get_pg_client", return_value=_make_conn(summary_mode=False)),
        ):
            compact = db_server.compact_schema_overview(connection="pg")
        assert set(compact.keys()) == {"connection", "database", "totalTables", "returnedTables", "truncated", "compactSummary"}
        assert compact["totalTables"] == 1
        assert "id: uuid PK" in compact["compactSummary"][0]
        assert "org_id: uuid FK->orgs" in compact["compactSummary"][0]

    def test_mysql_compact_wrapper_and_error_propagation(self) -> None:
        info = {"name": "my", "engine": "mysql", "database": "shop", "host": "h", "port": 3306, "url": "mysql://h/shop"}
        cur = MagicMock()
        cur.fetchall.side_effect = [
            [{"table_name": "orders"}],
            [{"Field": "id", "Type": "bigint", "Key": "PRI"}],
        ]
        cur.__enter__ = lambda s: s
        cur.__exit__ = lambda s, *a: False
        conn = MagicMock()
        conn.cursor.return_value = cur

        with (
            patch.object(db_server, "_get_connection", return_value=info),
            patch.object(db_server, "_get_mysql_client", return_value=conn),
        ):
            res = db_server.compact_schema_overview(connection="my")
        assert res["compactSummary"] == ["• orders (id: bigint PK)"]
        assert res["totalTables"] == 1

        with patch.object(db_server, "_get_connection", side_effect=ValueError("Unknown alias")):
            err = db_server.compact_schema_overview(connection="missing")
        assert err.get("error") is True


# ==============================================================================
# 3. Word search_word_document -> find_text consolidation
# ==============================================================================


class TestWordSearchConsolidation:
    def test_wrapper_signature_and_deprecation_metadata(self) -> None:
        sig = inspect.signature(word_server.search_word_document)
        assert "search_term" in sig.parameters
        assert sig.parameters["match_case"].default is False
        assert sig.parameters["max_matches"].default == 50
        doc = word_server.search_word_document.__doc__ or ""
        assert "DEPRECATED" in doc and "find_text" in doc

    def test_split_runs_nested_table_literal_search_and_anchors(self, tmp_path: Path) -> None:
        docx_path = tmp_path / "sample.docx"
        doc = Document()

        # Split-run match with regex metacharacters and a long non-default-style body paragraph
        prefix = "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda "
        suffix = " mu nu xi omicron pi rho sigma tau upsilon phi chi psi omega."
        p = doc.add_paragraph(style="Heading 2")
        p.add_run(prefix + "Total price (")
        p.add_run("$10.00")
        p.add_run(") [USD]" + suffix)
        expected_full_para = (prefix + "Total price ($10.00) [USD]" + suffix).strip()

        # Header and footer matches
        doc.sections[0].header.paragraphs[0].text = "Doc header price ($10.00) [USD]"
        doc.sections[0].footer.paragraphs[0].text = "Doc footer price ($10.00) [USD]"

        # Top-level table cell + nested table match
        outer = doc.add_table(rows=1, cols=2)
        outer.cell(0, 1).text = "Top table price ($10.00) [USD]"
        nested = outer.cell(0, 0).add_table(rows=1, cols=1)
        nested.cell(0, 0).text = "Nested price ($10.00) [USD] item"
        doc.save(str(docx_path))

        canon = word_server.find_text(str(docx_path), search_text="price ($10.00) [USD]")
        assert canon["total_matches"] == 5
        assert all("paragraph_id" in m and "start" in m and "end" in m for m in canon["matches"])
        assert any(m["location"].startswith("table:") for m in canon["matches"])

        legacy = word_server.search_word_document(str(docx_path), search_term="price ($10.00) [USD]")
        assert legacy["search_term"] == "price ($10.00) [USD]"
        assert legacy["total_matches"] == 5
        assert legacy["limit_reached"] is False
        assert all("location" in m and "text" in m and "paragraph_id" in m for m in legacy["matches"])

        body_match = legacy["matches"][0]
        assert body_match["location"] == "Paragraph #1"
        assert body_match["style"] == "Heading 2"
        assert body_match["text"] == expected_full_para
        assert body_match["matched_text"] == "price ($10.00) [USD]"

        locations = {m["location"]: m["text"] for m in legacy["matches"]}
        assert locations["Table 1, Row 1, Col 2"] == "Top table price ($10.00) [USD]"
        assert locations["Section 1 Header"] == "Doc header price ($10.00) [USD]"
        assert locations["Section 1 Footer"] == "Doc footer price ($10.00) [USD]"
        nested_matches = [m for m in legacy["matches"] if m["location"].startswith("table:")]
        assert len(nested_matches) == 1
        assert nested_matches[0]["text"] == "Nested price ($10.00) [USD] item"

        # Regex metacharacters must be treated literally (not matching arbitrary text)
        no_hit = word_server.search_word_document(str(docx_path), search_term="price.*USD")
        assert no_hit["total_matches"] == 0

    def test_error_propagation_on_missing_file(self, tmp_path: Path) -> None:
        missing = str(tmp_path / "does_not_exist.docx")
        canon_err = word_server.find_text(missing, search_text="abc")
        legacy_err = word_server.search_word_document(missing, search_term="abc")
        assert "error" in canon_err
        assert "error" in legacy_err

        # Second load_document() failure between canonical search and metadata lookup returns error dict
        fake_canon = {
            "file_path": missing,
            "search_text": "abc",
            "total_matches": 1,
            "limit_reached": False,
            "matches": [{"location": "body", "paragraph_index": 1, "paragraph_id": "p1", "context": "abc"}],
        }
        with (
            patch.object(word_server, "find_text", return_value=fake_canon),
            patch.object(word_server, "load_document", side_effect=OSError("file disappeared")),
        ):
            reload_err = word_server.search_word_document(missing, search_term="abc")
        assert reload_err == {"error": "file disappeared"}


# ==============================================================================
# 4. Separate tools remain registered
# ==============================================================================


class TestSeparateToolsPreserved:
    def test_all_expected_tools_remain_registered(self) -> None:
        db_names = {t.name for t in asyncio.run(db_server.mcp.list_tools())}
        assert {"schema_overview", "compact_schema_overview"}.issubset(db_names)

        excel_names = {t.name for t in asyncio.run(excel_server.mcp.list_tools())}
        assert {
            "preview_sheet",
            "read_range",
            "query_rows",
            "update_cells",
            "write_range",
            "batch_update_sheets",
        }.issubset(excel_names)

        word_names = {t.name for t in asyncio.run(word_server.mcp.list_tools())}
        assert {
            "read_word_document",
            "inspect_document",
            "find_text",
            "search_word_document",
        }.issubset(word_names)
