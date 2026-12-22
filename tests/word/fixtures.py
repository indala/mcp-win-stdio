"""
Reusable DOCX fixture builders for Word Engine v2 regression tests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Tuple

import docx
from docx.shared import Pt, RGBColor
from lxml import etree

from mcp_win_stdio.word.engine.ooxml import (
    R_ID,
    W14_PARA_ID,
    W_BOOKMARK_END,
    W_BOOKMARK_START,
    W_HYPERLINK,
    W_ID,
    W_R,
    W_T,
    qn,
)


def add_hyperlink_to_paragraph(paragraph, url: str, text: str) -> str:
    """Append a real OOXML hyperlink to a python-docx paragraph and return its rId."""
    part = paragraph.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hyperlink = etree.SubElement(paragraph._p, W_HYPERLINK)
    hyperlink.set(R_ID, r_id)
    new_run = etree.SubElement(hyperlink, W_R)
    r_pr = etree.SubElement(new_run, qn("w", "rPr"))
    color = etree.SubElement(r_pr, qn("w", "color"))
    color.set(qn("w", "val"), "0563C1")
    u = etree.SubElement(r_pr, qn("w", "u"))
    u.set(qn("w", "val"), "single")
    t_elem = etree.SubElement(new_run, W_T)
    t_elem.text = text
    return r_id


def add_bookmark_to_paragraph(paragraph, bookmark_id: str, name: str) -> None:
    """Wrap the paragraph's start with a valid OOXML bookmarkStart/bookmarkEnd pair."""
    bm_start = etree.Element(W_BOOKMARK_START)
    bm_start.set(W_ID, bookmark_id)
    bm_start.set(qn("w", "name"), name)
    bm_end = etree.Element(W_BOOKMARK_END)
    bm_end.set(W_ID, bookmark_id)
    paragraph._p.insert(0, bm_start)
    paragraph._p.append(bm_end)


def create_rich_docx(path: Path) -> Tuple[Path, str]:
    """Create a realistic DOCX with mixed formatting, split placeholders, hyperlinks,
    bookmarks, headers/footers, and nested tables.

    Returns ``(file_path, fixed_para_id_of_mixed_para)``.
    """
    doc = docx.Document()

    # Header & Footer
    doc.sections[0].header.paragraphs[0].text = "Header Token: {{client}}"
    doc.sections[0].footer.paragraphs[0].text = "Footer confidential for ACME"

    # P1: Title
    doc.add_heading("Project Proposal", level=0)

    # P2: Mixed formatting paragraph with known w14:paraId and bookmark
    p_mixed = doc.add_paragraph()
    fixed_pid = "1A2B3C4D"
    p_mixed._p.set(W14_PARA_ID, fixed_pid)
    r1 = p_mixed.add_run("This is ")
    r2 = p_mixed.add_run("important")
    r2.bold = True
    r2.font.color.rgb = RGBColor(0xC0, 0x00, 0x00)
    r3 = p_mixed.add_run(" information for ")
    r4 = p_mixed.add_run("ACME")
    r4.italic = True
    r5 = p_mixed.add_run(".")
    r5.font.size = Pt(12)
    add_bookmark_to_paragraph(p_mixed, "1", "key_clause")

    # P3: Hyperlink paragraph
    p_hl = doc.add_paragraph()
    p_hl._p.set(W14_PARA_ID, "2B3C4D5E")
    p_hl.add_run("Visit ")
    add_hyperlink_to_paragraph(p_hl, "https://example.com/old", "Example Portal")
    p_hl.add_run(" for details.")

    # P4: Split placeholder across 3 runs: "{{" + "client" + "}}"
    p_split = doc.add_paragraph()
    p_split._p.set(W14_PARA_ID, "3C4D5E6F")
    p_split.add_run("Prepared for ")
    rs1 = p_split.add_run("{{")
    rs1.bold = True
    rs2 = p_split.add_run("cli")
    rs2.bold = True
    rs3 = p_split.add_run("ent}}")
    rs3.bold = True
    p_split.add_run(" today.")

    # P5: Plain paragraph for structural insert/delete/move tests
    p_plain = doc.add_paragraph("Final summary paragraph.")
    p_plain._p.set(W14_PARA_ID, "4D5E6F70")

    # Outer table with a nested inner table containing split text
    outer = doc.add_table(rows=1, cols=2)
    outer.cell(0, 0).text = "Outer Cell ACME"
    inner = outer.cell(0, 1).add_table(rows=1, cols=1)
    ip = inner.cell(0, 0).paragraphs[0]
    ip.add_run("Nested ")
    ir = ip.add_run("AC")
    ir.bold = True
    ip.add_run("ME")

    doc.save(str(path))
    return path, fixed_pid
