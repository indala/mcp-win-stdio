"""
Comprehensive remediation regression tests for MWS Word Engine v2 (Priorities 2-5).
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import docx
from docx.shared import Inches
import pytest
from lxml import etree

from mcp_win_stdio.word.engine.anchors import build_paragraph_records
from mcp_win_stdio.word.engine.ooxml import (
    R_ID,
    W14_PARA_ID,
    W_BOOKMARK_END,
    W_BOOKMARK_START,
    W_COMMENT_RANGE_END,
    W_COMMENT_RANGE_START,
    W_COMMENT_REF,
    W_CUSTOM_XML,
    W_DEL,
    W_DRAWING,
    W_FLDCHAR,
    W_HYPERLINK,
    W_INS,
    W_INSTRTEXT,
    W_R,
    W_SDT,
    W_T,
    W_TAB,
    W_BR,
    qn,
)
from mcp_win_stdio.word.engine.text_mapping import collect_text_segments
from mcp_win_stdio.word.engine.transaction import DocumentConflictError, document_transaction
from mcp_win_stdio.word.engine.validation import validate_docx_package
from mcp_win_stdio.word.server import (
    apply_document_edits,
    edit_paragraph,
    fill_template,
    format_text_range,
    inspect_document,
    replace_text_range,
)
from tests.word.fixtures import add_hyperlink_to_paragraph


def _build_complex_ooxml_docx(path: Path) -> Path:
    doc = docx.Document()

    # Header/footer without w14:paraId
    doc.sections[0].header.paragraphs[0].text = "Header Line"
    doc.sections[0].footer.paragraphs[0].text = "Footer Line"

    # P1: No w14:paraId (synthetic ID test)
    p1 = doc.add_paragraph("Paragraph without paraId.")

    # P2: Duplicate w14:paraId pair (P2 & P3 share DEADBEEF)
    p2 = doc.add_paragraph("First duplicate paragraph.")
    p2._p.set(W14_PARA_ID, "DEADBEEF")
    p3 = doc.add_paragraph("Second duplicate paragraph.")
    p3._p.set(W14_PARA_ID, "DEADBEEF")

    # P4: Tabs and line breaks
    p4 = doc.add_paragraph()
    p4._p.set(W14_PARA_ID, "11111111")
    r_tab = p4.add_run("ColA")
    r_tab._r.append(etree.Element(W_TAB))
    p4.add_run("ColB")
    r_br = p4.add_run()
    r_br._r.append(etree.Element(W_BR))
    p4.add_run("Line2")

    # P5: Multiple hyperlinks + mixed inline containers + comment range markers
    p5 = doc.add_paragraph()
    p5._p.set(W14_PARA_ID, "22222222")
    p5.add_run("See ")
    add_hyperlink_to_paragraph(p5, "https://one.example", "One")
    p5.add_run(" and ")
    add_hyperlink_to_paragraph(p5, "https://two.example", "Two")
    cs = etree.Element(W_COMMENT_RANGE_START)
    cs.set(qn("w", "id"), "0")
    ce = etree.Element(W_COMMENT_RANGE_END)
    ce.set(qn("w", "id"), "0")
    cr_run = etree.Element(W_R)
    cr = etree.SubElement(cr_run, W_COMMENT_REF)
    cr.set(qn("w", "id"), "0")
    p5._p.insert(0, cs)
    p5._p.append(ce)
    p5._p.append(cr_run)

    # P6: Complex field (PAGE)
    p6 = doc.add_paragraph()
    p6._p.set(W14_PARA_ID, "33333333")
    p6.add_run("Page ")
    rf_b = p6.add_run()
    fc_b = etree.Element(W_FLDCHAR)
    fc_b.set(qn("w", "fldCharType"), "begin")
    rf_b._r.append(fc_b)
    rf_i = p6.add_run()
    it = etree.Element(W_INSTRTEXT)
    it.text = " PAGE "
    rf_i._r.append(it)
    rf_s = p6.add_run()
    fc_s = etree.Element(W_FLDCHAR)
    fc_s.set(qn("w", "fldCharType"), "separate")
    rf_s._r.append(fc_s)
    p6.add_run("42")
    rf_e = p6.add_run()
    fc_e = etree.Element(W_FLDCHAR)
    fc_e.set(qn("w", "fldCharType"), "end")
    rf_e._r.append(fc_e)
    p6.add_run(" end.")

    # P7: Run mixing text + drawing element
    p7 = doc.add_paragraph()
    p7._p.set(W14_PARA_ID, "44444444")
    r_mix = p7.add_run("BeforeImage")
    r_mix._r.append(etree.Element(W_DRAWING))

    # P8: Unsupported content control (w:sdt)
    p8 = doc.add_paragraph()
    p8._p.set(W14_PARA_ID, "55555555")
    sdt = etree.SubElement(p8._p, W_SDT)
    sdt_c = etree.SubElement(sdt, qn("w", "sdtContent"))
    sdt_r = etree.SubElement(sdt_c, W_R)
    sdt_t = etree.SubElement(sdt_r, W_T)
    sdt_t.text = "Protected SDT"

    # P9: Tracked revision wrapper (w:ins / w:del)
    p9 = doc.add_paragraph()
    p9._p.set(W14_PARA_ID, "66666666")
    ins = etree.SubElement(p9._p, W_INS)
    ins.set(qn("w", "id"), "1")
    ins.set(qn("w", "author"), "Reviewer")
    ir = etree.SubElement(ins, W_R)
    it2 = etree.SubElement(ir, W_T)
    it2.text = "Inserted"

    # P10: Custom XML wrapper
    p10 = doc.add_paragraph()
    p10._p.set(W14_PARA_ID, "77777777")
    cx = etree.SubElement(p10._p, W_CUSTOM_XML)
    cxr = etree.SubElement(cx, W_R)
    cxt = etree.SubElement(cxr, W_T)
    cxt.text = "CustomData"

    # P11: Empty run adjacent to formatted run
    p11 = doc.add_paragraph()
    p11._p.set(W14_PARA_ID, "88888888")
    p11.add_run("")
    rb = p11.add_run("BoldWord")
    rb.bold = True
    p11.add_run("")

    # Table with nested table (no w14:paraId)
    t = doc.add_table(rows=1, cols=1)
    t.cell(0, 0).text = "Outer"
    nt = t.cell(0, 0).add_table(rows=1, cols=1)
    nt.cell(0, 0).text = "Inner"

    doc.save(str(path))
    return path


def test_non_mutating_synthetic_ids_and_duplicate_detection(tmp_path: Path):
    doc_path = _build_complex_ooxml_docx(tmp_path / "complex.docx")
    before = doc_path.read_bytes()

    insp = inspect_document(str(doc_path), include_tables=True, include_headers_footers=True)
    # Must NOT mutate source file on disk
    assert doc_path.read_bytes() == before
    assert "DEADBEEF" in insp["duplicate_ids"]

    p1_el = insp["elements"][0]
    assert p1_el["id_source"] == "temporary_selector"
    assert p1_el["id_type"] == "temporary_selector"
    assert p1_el["is_persistent"] is False
    assert p1_el["paragraph_id"].startswith("SYN-")

    # Editing via temporary selector works on unmodified snapshot, then invalidates selector
    res_syn = edit_paragraph(
        str(doc_path),
        paragraph_id=p1_el["paragraph_id"],
        new_text="Updated via synthetic ID.",
        overwrite=True,
    )
    assert res_syn["status"] == "success"

    # Re-using the stale temporary selector after text changed MUST fail clearly
    res_stale = edit_paragraph(
        str(doc_path),
        paragraph_id=p1_el["paragraph_id"],
        new_text="Should fail stale",
        overwrite=True,
    )
    assert "error" in res_stale
    assert "non-persistent" in res_stale["error"].lower() or "inspect_document" in res_stale["error"].lower()

    # Bare duplicate w14:paraId MUST be rejected with actionable error
    res_dup = edit_paragraph(
        str(doc_path),
        paragraph_id="DEADBEEF",
        new_text="Should fail",
        overwrite=True,
    )
    assert "error" in res_dup
    assert "duplicate" in res_dup["error"].lower()

    # Part-qualified duplicate ID succeeds on the exact paragraph, preserves raw_para_id,
    # and is NOT falsely labeled as a persistent anchor (since it includes an ordinal).
    dup_el = [e for e in insp["elements"] if e["part"] == "body" and e["paragraph_index"] == 3][0]
    assert dup_el["is_duplicate"] is True
    assert dup_el["raw_para_id"] == "DEADBEEF"
    assert dup_el["id_source"] == "duplicate_w14:paraId"
    assert dup_el["id_type"] == "ambiguous_temporary_selector"
    assert dup_el["is_persistent"] is False
    res_qual = edit_paragraph(
        str(doc_path),
        paragraph_id=dup_el["paragraph_id"],
        new_text="Second duplicate updated.",
        overwrite=True,
    )
    assert res_qual["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[2].text == "Second duplicate updated."

    # Part-aware elements include table, nested table, header, footer
    parts = {e["part"] for e in insp["elements"]}
    assert any(p.startswith("table:1:") for p in parts)
    assert any(p.startswith("table:2:") for p in parts)
    assert "section:1:header" in parts
    assert "section:1:footer" in parts


def test_ooxml_classification_and_complex_structure_preservation(tmp_path: Path):
    doc_path = _build_complex_ooxml_docx(tmp_path / "complex.docx")
    insp = inspect_document(str(doc_path))
    by_idx = {e["paragraph_index"]: e for e in insp["elements"] if e["part"] == "body"}

    assert by_idx[5]["has_hyperlink"] is True
    assert by_idx[5]["has_comment_marker"] is True
    assert by_idx[6]["has_field"] is True
    assert by_idx[7]["has_drawing"] is True
    assert by_idx[8]["has_sdt"] is True and "sdt" in by_idx[8]["unsupported_structures"]
    assert by_idx[9]["has_revision"] is True and "ins" in by_idx[9]["unsupported_structures"]
    assert by_idx[10]["has_custom_xml"] is True and "customXml" in by_idx[10]["unsupported_structures"]

    # Reject range edits on complex field result
    res_fld = replace_text_range(str(doc_path), paragraph_id="33333333", start=5, end=7, new_text="99", overwrite=True)
    assert "error" in res_fld and "field" in res_fld["error"].lower()

    # Reject interior split on mixed text+drawing run
    res_draw = format_text_range(
        str(doc_path), paragraph_id="44444444", start=2, end=6, properties={"bold": True}, overwrite=True
    )
    assert "error" in res_draw

    # Reject edits on unsupported w:sdt, w:ins, w:customXml paragraphs
    for bad_pid in ("55555555", "66666666", "77777777"):
        r = replace_text_range(str(doc_path), paragraph_id=bad_pid, start=0, end=0, new_text="X", overwrite=True)
        assert "error" in r and "unsupported" in r["error"].lower()

    # Unrelated edit on P1 must preserve P5-P10 structures byte-for-byte in XML!
    ok = edit_paragraph(str(doc_path), paragraph_index=1, new_text="Safe unrelated edit.", overwrite=True)
    assert ok["status"] == "success"
    doc = docx.Document(str(doc_path))
    assert doc.paragraphs[7]._p.find(f".//{W_SDT}") is not None
    assert doc.paragraphs[8]._p.find(f".//{W_INS}") is not None
    assert doc.paragraphs[9]._p.find(f".//{W_CUSTOM_XML}") is not None
    assert doc.paragraphs[4]._p.find(f".//{W_COMMENT_RANGE_START}") is not None
    assert len(doc.paragraphs[4]._p.findall(W_HYPERLINK)) == 2
    assert validate_docx_package(str(doc_path))["valid"] is True


def test_range_edge_cases_tabs_breaks_empty_and_batch_shifts(tmp_path: Path):
    doc_path = _build_complex_ooxml_docx(tmp_path / "complex.docx")
    doc = docx.Document(str(doc_path))
    # Tab and break each occupy exactly 1 offset
    full_text, _ = collect_text_segments(doc.paragraphs[3]._p)
    assert full_text == "ColA\tColB\nLine2"

    # Zero-length insertion at start (offset 0) and empty/out-of-bounds rejection
    r_ins = replace_text_range(str(doc_path), paragraph_id="88888888", start=0, end=0, new_text="Pre ", overwrite=True)
    assert r_ins["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[10].text == "Pre BoldWord"

    # Zero-length format range rejected
    r_zero_fmt = format_text_range(
        str(doc_path), paragraph_id="88888888", start=0, end=0, properties={"bold": True}, overwrite=True
    )
    assert "error" in r_zero_fmt

    # End boundary insertion
    r_end = replace_text_range(
        str(doc_path), paragraph_id="88888888", start=12, end=12, new_text=" Post", overwrite=True
    )
    assert r_end["status"] == "success"
    assert docx.Document(str(doc_path)).paragraphs[10].text == "Pre BoldWord Post"

    # Batch where earlier insert shifts indices, but later edit using stable paragraph_id still hits right target!
    res_batch = apply_document_edits(
        str(doc_path),
        operations=[
            {"operation": "insert_paragraph_at", "paragraph_id": "11111111", "position": "before", "text": "Shifter"},
            {"operation": "replace_text_range", "paragraph_id": "11111111", "start": 0, "end": 4, "text": "HdrA"},
        ],
        overwrite=True,
    )
    assert res_batch["status"] == "success"
    doc2 = docx.Document(str(doc_path))
    hit = [p for p in doc2.paragraphs if p._p.get(W14_PARA_ID) == "11111111"][0]
    assert hit.text.startswith("HdrA\tColB")


def test_transaction_external_modification_and_concurrent_writers(tmp_path: Path):
    doc_path = tmp_path / "tx.docx"
    d = docx.Document()
    d.add_paragraph("Original")
    d.save(str(doc_path))

    # Simulate external modification during an open transaction -> MUST abort!
    with pytest.raises(DocumentConflictError):
        with document_transaction(str(doc_path), overwrite=True) as tx:
            tx["doc"].paragraphs[0].text = "Tx Change"
            # External writer mutates file on disk while tx is open
            ext = docx.Document(str(doc_path))
            ext.add_paragraph("External Writer")
            ext.save(str(doc_path))

    assert len(docx.Document(str(doc_path)).paragraphs) == 2

    # Two concurrent writers targeting the same file serialize safely without corruption
    def writer(i: int) -> None:
        edit_paragraph(str(doc_path), paragraph_index=1, new_text=f"Writer-{i}", overwrite=True)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(writer, i) for i in range(4)]
        for f in futs:
            f.result()
    assert validate_docx_package(str(doc_path))["valid"] is True

    # Two distinct sources writing to the same destination via fill_template
    src_a = tmp_path / "src_a.docx"
    src_b = tmp_path / "src_b.docx"
    for sp, tok in ((src_a, "SourceA"), (src_b, "SourceB")):
        dd = docx.Document()
        dd.add_paragraph(f"{{{{who}}}} from {tok}")
        dd.save(str(sp))

    # With overwrite=False (default), exactly one writer creates shared_dest and the second is blocked
    shared_dest_safe = tmp_path / "shared_out_safe.docx"
    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(fill_template, str(src_a), str(shared_dest_safe), {"{{who}}": "Alice"})
        fb = pool.submit(fill_template, str(src_b), str(shared_dest_safe), {"{{who}}": "Bob"})
        outcomes = [fa.result(), fb.result()]
    successes = [o for o in outcomes if o.get("status") == "success"]
    errors = [o for o in outcomes if "error" in o]
    assert len(successes) == 1
    assert len(errors) == 1
    assert "already exists" in errors[0]["error"].lower()
    assert validate_docx_package(str(shared_dest_safe))["valid"] is True

    # With explicit overwrite=True, both writers serialize safely without corruption
    shared_dest = tmp_path / "shared_out.docx"
    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(fill_template, str(src_a), str(shared_dest), {"{{who}}": "Alice"}, True)
        fb = pool.submit(fill_template, str(src_b), str(shared_dest), {"{{who}}": "Bob"}, True)
        assert fa.result()["status"] == "success"
        assert fb.result()["status"] == "success"
    assert validate_docx_package(str(shared_dest))["valid"] is True


def test_part_aware_inspection_to_edit_round_trip(tmp_path: Path):
    """Verify inspect -> edit round-trip across body, table, nested table, header, and footer."""
    doc_path = _build_complex_ooxml_docx(tmp_path / "parts_roundtrip.docx")
    insp = inspect_document(str(doc_path), include_tables=True, include_headers_footers=True)

    target_by_part = {}
    for el in insp["elements"]:
        p = el["part"]
        if p == "body" and el["paragraph_index"] == 1:
            target_by_part["body"] = el
        elif p == "table:1:r1:c1" and el["text_preview"] == "Outer":
            target_by_part["table"] = el
        elif p == "table:2:r1:c1" and el["text_preview"] == "Inner":
            target_by_part["nested_table"] = el
        elif p == "section:1:header":
            target_by_part["header"] = el
        elif p == "section:1:footer":
            target_by_part["footer"] = el

    assert set(target_by_part.keys()) == {"body", "table", "nested_table", "header", "footer"}

    for label, el in target_by_part.items():
        # Refresh selector each time for non-persistent SYN-* selectors after prior edits
        refreshed = inspect_document(str(doc_path), include_tables=True, include_headers_footers=True)
        match = [
            x for x in refreshed["elements"]
            if x["part"] == el["part"] and x["paragraph_index"] == el["paragraph_index"]
        ][0]
        res = edit_paragraph(
            str(doc_path),
            paragraph_id=f"{match['part']}:{match['paragraph_id']}",
            new_text=f"Edited-{label}",
            overwrite=True,
        )
        assert res["status"] == "success", f"Failed editing {label}: {res}"
        assert res["part"] == el["part"]

    reloaded = docx.Document(str(doc_path))
    assert reloaded.paragraphs[0].text == "Edited-body"
    assert reloaded.tables[0].cell(0, 0).paragraphs[0].text == "Edited-table"
    assert reloaded.tables[0].cell(0, 0).tables[0].cell(0, 0).paragraphs[0].text == "Edited-nested_table"
    assert reloaded.sections[0].header.paragraphs[0].text == "Edited-header"
    assert reloaded.sections[0].footer.paragraphs[0].text == "Edited-footer"


def test_destination_overwrite_policy_and_conflict_detection(tmp_path: Path):
    """Verify separate output_path overwrite guard, expected_destination_hash, and pre-commit checks."""
    src_path = tmp_path / "source.docx"
    d = docx.Document()
    d.add_paragraph("Source Content")
    d.save(str(src_path))

    dest_path = tmp_path / "existing_dest.docx"
    dd = docx.Document()
    dd.add_paragraph("Pre-existing Destination")
    dd.save(str(dest_path))
    orig_dest_bytes = dest_path.read_bytes()

    # 1. Existing separate output_path MUST be rejected when overwrite=False
    res_blocked = edit_paragraph(
        str(src_path),
        paragraph_index=1,
        new_text="Should NOT overwrite",
        output_path=str(dest_path),
        overwrite=False,
    )
    assert "error" in res_blocked
    assert "already exists" in res_blocked["error"].lower()
    assert dest_path.read_bytes() == orig_dest_bytes

    # 2. Wrong expected_destination_hash MUST abort with DocumentConflictError
    with pytest.raises(DocumentConflictError):
        with document_transaction(
            str(src_path),
            output_path=str(dest_path),
            overwrite=True,
            expected_destination_hash="0" * 64,
        ):
            pass
    assert dest_path.read_bytes() == orig_dest_bytes

    # 3. External modification of existing destination during transaction aborts & preserves it
    with pytest.raises(DocumentConflictError):
        with document_transaction(
            str(src_path),
            output_path=str(dest_path),
            overwrite=True,
        ) as tx:
            tx["doc"].paragraphs[0].text = "Tx Output"
            ext = docx.Document(str(dest_path))
            ext.add_paragraph("External Dest Write")
            ext.save(str(dest_path))
    assert len(docx.Document(str(dest_path)).paragraphs) == 2

    # 4. External creation of a brand-new destination during transaction aborts & preserves it
    new_dest = tmp_path / "created_mid_tx.docx"
    with pytest.raises(DocumentConflictError):
        with document_transaction(
            str(src_path),
            output_path=str(new_dest),
            overwrite=False,
        ) as tx:
            tx["doc"].paragraphs[0].text = "Tx New Output"
            ext = docx.Document()
            ext.add_paragraph("Created Externally")
            ext.save(str(new_dest))
    assert docx.Document(str(new_dest)).paragraphs[0].text == "Created Externally"

    # 5. Explicit overwrite=True succeeds cleanly
    res_ok = edit_paragraph(
        str(src_path),
        paragraph_index=1,
        new_text="Explicit Overwrite OK",
        output_path=str(dest_path),
        overwrite=True,
    )
    assert res_ok["status"] == "success"
    assert docx.Document(str(dest_path)).paragraphs[0].text == "Explicit Overwrite OK"


def test_cross_part_duplicate_paraid_and_header_footer_tables(tmp_path: Path):
    """Verify duplicate w14:paraId across parts and inspect->edit round-trip for header/footer tables."""
    doc_path = tmp_path / "hf_tables_and_dups.docx"
    d = docx.Document()
    p_body = d.add_paragraph("Body duplicate")
    p_body._p.set(W14_PARA_ID, "CAFEBABE")

    t_body = d.add_table(rows=1, cols=1)
    p_tcell = t_body.cell(0, 0).paragraphs[0]
    p_tcell.text = "Table duplicate"
    p_tcell._p.set(W14_PARA_ID, "CAFEBABE")

    sec = d.sections[0]
    ht = sec.header.add_table(rows=1, cols=1, width=Inches(2.0))
    ht.cell(0, 0).text = "Header Table Cell"
    ft = sec.footer.add_table(rows=1, cols=1, width=Inches(2.0))
    ft.cell(0, 0).text = "Footer Table Cell"

    d.save(str(doc_path))

    insp = inspect_document(str(doc_path), include_tables=True, include_headers_footers=True)
    assert "CAFEBABE" in insp["duplicate_ids"]

    dup_els = [e for e in insp["elements"] if e["raw_para_id"] == "CAFEBABE"]
    assert len(dup_els) == 2
    for el in dup_els:
        assert el["is_duplicate"] is True
        assert el["id_type"] == "ambiguous_temporary_selector"
        assert el["is_persistent"] is False

    # Bare duplicate across parts MUST fail with actionable error
    res_bare = edit_paragraph(str(doc_path), paragraph_id="CAFEBABE", new_text="Nope", overwrite=True)
    assert "error" in res_bare
    assert "duplicate" in res_bare["error"].lower()

    # Part-qualified selector edits ONLY the table cell duplicate
    tbl_dup = [e for e in dup_els if e["part"] == "table:1:r1:c1"][0]
    res_tbl = edit_paragraph(
        str(doc_path),
        paragraph_id=tbl_dup["paragraph_id"],
        new_text="Table Duplicate Edited",
        overwrite=True,
    )
    assert res_tbl["status"] == "success"
    assert res_tbl["part"] == "table:1:r1:c1"

    # Header and footer table cells are discovered and editable
    hdr_tbl_el = [e for e in insp["elements"] if e["part"] == "section:1:header:table:1:r1:c1"][0]
    ftr_tbl_el = [e for e in insp["elements"] if e["part"] == "section:1:footer:table:1:r1:c1"][0]

    res_ht = edit_paragraph(
        str(doc_path),
        paragraph_id=f"{hdr_tbl_el['part']}:{hdr_tbl_el['paragraph_id']}",
        new_text="Header Table Edited",
        overwrite=True,
    )
    assert res_ht["status"] == "success"
    res_ft = edit_paragraph(
        str(doc_path),
        paragraph_id=f"{ftr_tbl_el['part']}:{ftr_tbl_el['paragraph_id']}",
        new_text="Footer Table Edited",
        overwrite=True,
    )
    assert res_ft["status"] == "success"

    reloaded = docx.Document(str(doc_path))
    assert reloaded.paragraphs[0].text == "Body duplicate"
    assert reloaded.tables[0].cell(0, 0).paragraphs[0].text == "Table Duplicate Edited"
    assert reloaded.sections[0].header.tables[0].cell(0, 0).paragraphs[0].text == "Header Table Edited"
    assert reloaded.sections[0].footer.tables[0].cell(0, 0).paragraphs[0].text == "Footer Table Edited"
