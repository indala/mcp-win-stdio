"""
Regression test suite for MWS Word Engine v2 (Phase 0 + Phase 1).
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from mcp_win_stdio.word.engine.ooxml import R_ID, W_BOOKMARK_START, W_HYPERLINK, W_T
from mcp_win_stdio.word.engine.validation import validate_docx_package
from mcp_win_stdio.word.server import (
    apply_document_edits,
    delete_paragraph,
    edit_hyperlink,
    edit_paragraph,
    fill_template,
    find_text,
    format_paragraph,
    format_text_range,
    insert_paragraph_at,
    inspect_document,
    move_paragraphs,
    replace_text,
    replace_text_range,
)

from tests.word.fixtures import create_rich_docx


def test_edit_paragraph_preserves_mixed_formatting_and_bookmark(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")
    res = edit_paragraph(
        str(doc_path),
        paragraph_id=pid,
        new_text="This is important information for Globex.",
        overwrite=True,
    )
    assert res["status"] == "success"
    assert res["paragraph_id"] == pid

    doc = docx.Document(str(doc_path))
    p = doc.paragraphs[1]
    assert p.text == "This is important information for Globex."
    # Bold run 'important' must still be bold and red!
    bold_runs = [r for r in p.runs if r.text == "important"]
    assert len(bold_runs) == 1
    assert bold_runs[0].bold is True
    assert str(bold_runs[0].font.color.rgb) == "C00000"
    # Bookmark must survive!
    assert p._p.find(f".//{W_BOOKMARK_START}") is not None
    assert validate_docx_package(str(doc_path))["valid"] is True


def test_replace_text_preserves_runs_hyperlinks_nested_tables_and_headers(tmp_path: Path):
    doc_path, _ = create_rich_docx(tmp_path / "rich.docx")
    res = replace_text(str(doc_path), "ACME", "Contoso")
    assert res["status"] == "success"
    assert res["occurrences_replaced"] == 4  # body, outer table, nested split table, footer

    doc = docx.Document(str(doc_path))
    p_mixed = doc.paragraphs[1]
    assert "Contoso" in p_mixed.text
    bold_runs = [r for r in p_mixed.runs if r.text == "important"]
    assert len(bold_runs) == 1 and bold_runs[0].bold is True
    # Italic styling preserved on replaced run
    italic_runs = [r for r in p_mixed.runs if "Contoso" in r.text]
    assert len(italic_runs) == 1 and italic_runs[0].italic is True
    # Footer updated
    assert "Contoso" in doc.sections[0].footer.paragraphs[0].text
    # Nested table split match replaced
    nested_tbl = doc.tables[0].cell(0, 1).tables[0]
    assert "Contoso" in nested_tbl.cell(0, 0).text
    # Hyperlink untouched
    p_hl = doc.paragraphs[2]
    assert p_hl._p.find(f".//{W_HYPERLINK}") is not None
    assert validate_docx_package(str(doc_path))["valid"] is True


def test_fill_template_handles_split_placeholder_without_flattening(tmp_path: Path):
    src_path, _ = create_rich_docx(tmp_path / "tpl.docx")
    out_path = tmp_path / "filled.docx"
    res = fill_template(str(src_path), str(out_path), {"{{client}}": "Northwind"})
    assert res["status"] == "success"
    assert res["total_replacements_applied"] == 2  # header + split body paragraph

    doc = docx.Document(str(out_path))
    p_split = doc.paragraphs[3]
    assert p_split.text == "Prepared for Northwind today."
    nw_runs = [r for r in p_split.runs if "Northwind" in r.text]
    assert len(nw_runs) == 1 and nw_runs[0].bold is True
    assert doc.sections[0].header.paragraphs[0].text == "Header Token: Northwind"
    assert validate_docx_package(str(out_path))["valid"] is True


def test_inspect_document_and_find_text_across_runs(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")
    insp = inspect_document(str(doc_path))
    assert "revision_hash" in insp
    assert insp["elements"][1]["paragraph_id"] == pid
    assert insp["elements"][1]["has_bookmark"] is True
    assert insp["elements"][2]["has_hyperlink"] is True
    assert len(insp["tables"]) == 2  # outer + nested

    found = find_text(str(doc_path), "{{client}}")
    assert found["total_matches"] == 2
    body_hit = [m for m in found["matches"] if m["location"] == "body"][0]
    assert body_hit["paragraph_id"] == "3C4D5E6F"
    assert body_hit["matched_text"] == "{{client}}"


def test_format_paragraph_partial_and_inherit_and_false(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")
    # Set multiple properties
    r1 = format_paragraph(
        str(doc_path),
        paragraph_id=pid,
        properties={
            "alignment": "justify",
            "line_spacing": 1.5,
            "space_after_pt": 12,
            "keep_with_next": True,
        },
        overwrite=True,
    )
    assert r1["status"] == "success"

    # Partial update: clear space_after_pt (inherit) and disable keep_with_next (False)
    r2 = format_paragraph(
        str(doc_path),
        paragraph_id=pid,
        properties={"space_after_pt": None, "keep_with_next": False},
        overwrite=True,
    )
    assert r2["status"] == "success"

    doc = docx.Document(str(doc_path))
    p = doc.paragraphs[1]
    assert p.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY
    assert p.paragraph_format.space_after is None
    assert p.paragraph_format.keep_with_next is False
    assert p.paragraph_format.line_spacing == 1.5


def test_format_text_range_and_replace_text_range(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")
    # Format "is important" across run boundary: "This is important..."
    r_fmt = format_text_range(
        str(doc_path),
        paragraph_id=pid,
        start=5,
        end=17,
        properties={"italic": True, "font_size_pt": 14, "color_hex": "002060"},
        overwrite=True,
    )
    assert r_fmt["status"] == "success"

    doc = docx.Document(str(doc_path))
    p = doc.paragraphs[1]
    assert p.text == "This is important information for ACME."
    # First run "This " must remain un-italicized
    assert p.runs[0].text == "This "
    assert not p.runs[0].italic
    # Formatted slice runs must be italic and 14pt
    hit = [r for r in p.runs if r.text.strip() == "is"][0]
    assert hit.italic is True
    assert hit.font.size is not None
    assert hit.font.size.pt == 14.0

    # Range replacement
    r_rep = replace_text_range(
        str(doc_path),
        paragraph_id=pid,
        start=0,
        end=4,
        new_text="That",
        overwrite=True,
    )
    assert r_rep["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[1].text == "That is important information for ACME."


def test_insert_move_delete_paragraph_and_edit_hyperlink(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")

    ins = insert_paragraph_at(str(doc_path), text="Inserted before.", position="before", paragraph_id=pid, overwrite=True)
    assert ins["status"] == "success"
    new_pid = ins["results"][0]["paragraph_id"]

    # Move inserted paragraph after the last paragraph
    mv = move_paragraphs(
        str(doc_path),
        source_paragraph_ids=[new_pid],
        target_paragraph_id="4D5E6F70",
        position="after",
        overwrite=True,
    )
    assert mv["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[-1].text == "Inserted before."

    # Delete it back
    dl = delete_paragraph(str(doc_path), paragraph_id=new_pid, overwrite=True)
    assert dl["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[-1].text == "Final summary paragraph."

    # Edit hyperlink text + URL
    hl = edit_hyperlink(
        str(doc_path),
        paragraph_id="2B3C4D5E",
        hyperlink_index=1,
        new_text="New Portal",
        new_url="https://example.org/new",
        overwrite=True,
    )
    assert hl["status"] == "success"
    doc = docx.Document(str(doc_path))
    p_hl = doc.paragraphs[2]
    hl_el = p_hl._p.find(W_HYPERLINK)
    assert hl_el is not None
    assert "".join(t.text or "" for t in hl_el.findall(f".//{W_T}")) == "New Portal"
    assert doc.part.rels[hl_el.get(R_ID)].target_ref == "https://example.org/new"
    assert validate_docx_package(str(doc_path))["valid"] is True


def test_apply_document_edits_atomic_rollback_and_hash_conflict(tmp_path: Path):
    doc_path, pid = create_rich_docx(tmp_path / "rich.docx")
    before_bytes = doc_path.read_bytes()

    # Batch where op 1 succeeds and op 2 fails -> ZERO disk changes!
    res_fail = apply_document_edits(
        str(doc_path),
        operations=[
            {"operation": "format_paragraph", "paragraph_id": pid, "properties": {"alignment": "center"}},
            {"operation": "delete_paragraph", "paragraph_id": "DEADBEEF"},
        ],
        overwrite=True,
    )
    assert "error" in res_fail
    assert doc_path.read_bytes() == before_bytes

    # Optimistic concurrency mismatch rejected
    res_conflict = apply_document_edits(
        str(doc_path),
        operations=[{"operation": "format_paragraph", "paragraph_id": pid, "properties": {"alignment": "right"}}],
        expected_hash="0" * 64,
        overwrite=True,
    )
    assert "error" in res_conflict
    assert "hash mismatch" in res_conflict["error"].lower()

    # dry_run returns status=dry_run without mutating file
    insp = inspect_document(str(doc_path))
    res_dry = apply_document_edits(
        str(doc_path),
        operations=[{"operation": "format_paragraph", "paragraph_id": pid, "properties": {"alignment": "center"}}],
        expected_hash=insp["revision_hash"],
        dry_run=True,
        overwrite=True,
    )
    assert res_dry["status"] == "dry_run"
    assert doc_path.read_bytes() == before_bytes


def test_validate_docx_package_catches_broken_relationship(tmp_path: Path):
    doc_path, _ = create_rich_docx(tmp_path / "broken.docx")
    bad_path = tmp_path / "broken_copy.docx"
    with zipfile.ZipFile(doc_path, "r") as zin, zipfile.ZipFile(bad_path, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/_rels/document.xml.rels":
                data = data.replace(
                    b"</Relationships>",
                    b'<Relationship Id="rId999" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/missing.png"/></Relationships>',
                )
            zout.writestr(item, data)
    report = validate_docx_package(str(bad_path))
    assert report["valid"] is False
    assert any("missing.png" in err for err in report["errors"])


def test_word_com_lifecycle_pairs_coinitialize_and_cleanup():
    from mcp_win_stdio.word.rendering import word_com

    fake_pythoncom = MagicMock()
    fake_win32 = MagicMock()
    fake_app = MagicMock()
    fake_doc = MagicMock()
    fake_app.Documents.Open.return_value = fake_doc
    fake_win32.client.DispatchEx.return_value = fake_app

    with patch.dict("sys.modules", {"pythoncom": fake_pythoncom, "win32com": fake_win32, "win32com.client": fake_win32.client}):
        word_com.export_docx_to_pdf_com("in.docx", "out.pdf")

    fake_pythoncom.CoInitialize.assert_called_once()
    fake_win32.client.DispatchEx.assert_called_once_with("Word.Application")
    fake_doc.SaveAs2.assert_called_once_with("out.pdf", FileFormat=17)
    fake_doc.Close.assert_called_once_with(False)
    fake_app.Quit.assert_called_once()
    fake_pythoncom.CoUninitialize.assert_called_once()
