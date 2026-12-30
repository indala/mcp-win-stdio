"""
Phase 1 document editing and inspection operations.

All mutations operate over the shared OOXML preservation engine, support stable
``w14:paraId`` anchors (plus 1-based ``paragraph_index`` for compatibility), and
commit atomically through ``document_transaction``.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, NotRequired, Optional

from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.oxml import OxmlElement
from docx.shared import Pt
from docx.text.paragraph import Paragraph
from lxml import etree
from mcp_win_stdio.word.engine.anchors import (
    build_paragraph_records,
    ensure_all_paragraph_ids,
    ensure_paragraph_id,
    get_paragraph_id,
    resolve_paragraph,
    resolve_paragraph_record,
)
from mcp_win_stdio.word.engine.ooxml import (
    R_ID,
    W_ANCHOR,
    W_HYPERLINK,
    W_PPR,
    W_R,
    W_T,
    W_VAL,
    qn,
    set_bool_ppr_flag,
    set_xml_space_preserve,
)
from mcp_win_stdio.word.engine.text_mapping import (
    ParagraphStructureFlags,
    TextMatch,
    collect_text_segments,
    find_matches_in_paragraph,
    format_range_in_paragraph,
    iter_all_tables_recursive,
    paragraph_has_non_text_structures,
    replace_range_in_paragraph,
)
from mcp_win_stdio.word.engine.transaction import compute_file_hash, document_transaction
from typing_extensions import TypedDict


class TableSummary(TypedDict):
    table_index: int
    rows: int
    columns: int


class DocumentElementEntry(ParagraphStructureFlags):
    element_type: str
    part: str
    paragraph_index: int
    paragraph_id: str
    raw_para_id: Optional[str]
    id_source: str
    id_type: str
    is_persistent: bool
    is_duplicate: bool
    style: Optional[str]
    text_length: int
    text_preview: str
    segment_count: int


class TextMatchLocation(TextMatch):
    location: str
    paragraph_id: Optional[str]
    paragraph_index: NotRequired[int]


class HyperlinkEditResult(TypedDict):
    hyperlink_index: int
    old_text: str
    new_text: str
    old_url: Optional[str]
    new_url: Optional[str]

_ALIGN_MAP = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
    "distribute": WD_ALIGN_PARAGRAPH.DISTRIBUTE,
}

_LINE_RULE_MAP = {
    "single": WD_LINE_SPACING.SINGLE,
    "1.5": WD_LINE_SPACING.ONE_POINT_FIVE,
    "double": WD_LINE_SPACING.DOUBLE,
    "exact": WD_LINE_SPACING.EXACTLY,
    "atleast": WD_LINE_SPACING.AT_LEAST,
    "multiple": WD_LINE_SPACING.MULTIPLE,
}


def _get_or_create_ppr(p_elem: etree._Element) -> etree._Element:
    ppr = p_elem.find(W_PPR)
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        p_elem.insert(0, ppr)
    return ppr


def apply_paragraph_properties(doc: Any, paragraph: Paragraph, properties: Dict[str, Any]) -> List[str]:
    """Apply partial paragraph formatting updates.

    - Key omitted: preserve existing formatting.
    - Value ``None``: remove direct formatting so it inherits from the style.
    - Value ``False`` (booleans): explicitly disable the property.
    """
    changed: List[str] = []
    pf = paragraph.paragraph_format
    ppr = _get_or_create_ppr(paragraph._p)

    if "style" in properties:
        style_val = properties["style"]
        if style_val is None:
            ps = ppr.find(qn("w", "pStyle"))
            if ps is not None:
                ppr.remove(ps)
        else:
            paragraph.style = doc.styles[str(style_val)]
        changed.append("style")

    if "alignment" in properties:
        val = properties["alignment"]
        if val is None:
            jc = ppr.find(qn("w", "jc"))
            if jc is not None:
                ppr.remove(jc)
        else:
            key = str(val).strip().lower()
            if key not in _ALIGN_MAP:
                raise ValueError(f"Invalid alignment '{val}'. Allowed: {sorted(_ALIGN_MAP)}.")
            paragraph.alignment = _ALIGN_MAP[key]
        changed.append("alignment")

    if "line_spacing" in properties or "line_spacing_rule" in properties:
        ls = properties.get("line_spacing", ...)
        rule = properties.get("line_spacing_rule", ...)
        if ls is None and rule in (..., None):
            sp = ppr.find(qn("w", "spacing"))
            if sp is not None:
                for attr in (qn("w", "line"), qn("w", "lineRule")):
                    if attr in sp.attrib:
                        del sp.attrib[attr]
        else:
            if isinstance(ls, str) and ls.strip().lower() in ("single", "1.5", "double"):
                preset = ls.strip().lower()
                if preset == "single":
                    pf.line_spacing_rule = WD_LINE_SPACING.SINGLE
                elif preset == "1.5":
                    pf.line_spacing_rule = WD_LINE_SPACING.ONE_POINT_FIVE
                else:
                    pf.line_spacing_rule = WD_LINE_SPACING.DOUBLE
            elif ls is not ... and ls is not None:
                num = float(ls)
                if num <= 0:
                    raise ValueError("line_spacing must be > 0.")
                if rule not in (..., None):
                    rkey = str(rule).strip().lower()
                    if rkey not in _LINE_RULE_MAP:
                        raise ValueError(f"Invalid line_spacing_rule '{rule}'. Allowed: {sorted(_LINE_RULE_MAP)}.")
                    if rkey in ("exact", "atleast"):
                        pf.line_spacing_rule = _LINE_RULE_MAP[rkey]
                        pf.line_spacing = Pt(num)
                    else:
                        pf.line_spacing_rule = _LINE_RULE_MAP[rkey]
                        pf.line_spacing = num
                else:
                    pf.line_spacing = num
            elif rule not in (..., None):
                rkey = str(rule).strip().lower()
                if rkey not in _LINE_RULE_MAP:
                    raise ValueError(f"Invalid line_spacing_rule '{rule}'. Allowed: {sorted(_LINE_RULE_MAP)}.")
                pf.line_spacing_rule = _LINE_RULE_MAP[rkey]
        changed.append("line_spacing")

    if "space_before_pt" in properties:
        val = properties["space_before_pt"]
        if val is None:
            sp = ppr.find(qn("w", "spacing"))
            if sp is not None and qn("w", "before") in sp.attrib:
                del sp.attrib[qn("w", "before")]
        else:
            pf.space_before = Pt(float(val))
        changed.append("space_before_pt")

    if "space_after_pt" in properties:
        val = properties["space_after_pt"]
        if val is None:
            sp = ppr.find(qn("w", "spacing"))
            if sp is not None and qn("w", "after") in sp.attrib:
                del sp.attrib[qn("w", "after")]
        else:
            pf.space_after = Pt(float(val))
        changed.append("space_after_pt")

    indent_map = {
        "left_indent_pt": ("left_indent", "left"),
        "right_indent_pt": ("right_indent", "right"),
        "first_line_indent_pt": ("first_line_indent", "firstLine"),
    }
    for key, (pf_attr, xml_attr) in indent_map.items():
        if key in properties:
            val = properties[key]
            if val is None:
                ind = ppr.find(qn("w", "ind"))
                if ind is not None:
                    for a in (qn("w", xml_attr), qn("w", "hanging") if xml_attr == "firstLine" else None):
                        if a and a in ind.attrib:
                            del ind.attrib[a]
            else:
                setattr(pf, pf_attr, Pt(float(val)))
            changed.append(key)

    bool_map = {
        "keep_with_next": "keepNext",
        "keep_together": "keepLines",
        "page_break_before": "pageBreakBefore",
        "widow_control": "widowControl",
    }
    for key, xml_local in bool_map.items():
        if key in properties:
            val = properties[key]
            if val is not None and not isinstance(val, bool):
                raise ValueError(f"Property '{key}' must be a boolean or null.")
            set_bool_ppr_flag(ppr, xml_local, val)
            changed.append(key)

    if "outline_level" in properties:
        val = properties["outline_level"]
        tag = qn("w", "outlineLvl")
        existing = ppr.find(tag)
        if val is None:
            if existing is not None:
                ppr.remove(existing)
        else:
            lvl = int(val)
            if lvl < 0 or lvl > 9:
                raise ValueError("outline_level must be between 0 and 9.")
            if existing is None:
                existing = etree.SubElement(ppr, tag)
            existing.set(W_VAL, str(lvl))
        changed.append("outline_level")

    return changed


def inspect_document_op(
    file_path: str,
    loader: Callable[[str], Any],
    *,
    max_elements: int = 100,
    include_tables: bool = True,
    include_headers_footers: bool = False,
) -> Dict[str, Any]:
    """Return structured document elements with part-aware identity metadata and revision hash.

    Does NOT modify the source document.
    - Unique ``w14:paraId`` anchors report ``id_type="persistent"``, ``is_persistent=True``.
    - Duplicate ``w14:paraId`` values are reported in ``duplicate_ids``, preserve ``raw_para_id``,
      and use ordinal-qualified selectors marked ``id_type="ambiguous_temporary_selector"``,
      ``is_persistent=False`` (not stable across structural edits).
    - Paragraphs lacking ``w14:paraId`` receive non-mutating **temporary inspection selectors**
      (``SYN-<8-hex>``, ``id_type="temporary_selector"``, ``is_persistent=False``) which
      become invalid after content or structural edits.
    """
    abs_path = os.path.abspath(file_path.strip("\"'"))
    doc = loader(abs_path)
    rev_hash = compute_file_hash(abs_path)
    safe_max = min(max(1, max_elements), 500)

    identity = build_paragraph_records(
        doc,
        include_tables=include_tables,
        include_hf=include_headers_footers,
    )
    records = identity["records"]
    elements: List[DocumentElementEntry] = []
    for rec in records[:safe_max]:
        p = rec["paragraph"]
        full_text, segments = collect_text_segments(p._p)
        flags = paragraph_has_non_text_structures(p._p)
        elements.append(
            {
                "element_type": "paragraph",
                "part": rec["part"],
                "paragraph_index": rec["paragraph_index"],
                "paragraph_id": rec["paragraph_id"],
                "raw_para_id": rec["raw_para_id"],
                "id_source": rec["id_source"],
                "id_type": rec["id_type"],
                "is_persistent": rec["is_persistent"],
                "is_duplicate": rec["is_duplicate"],
                "style": p.style.name if p.style else "Normal",
                "text_length": len(full_text),
                "text_preview": full_text[:120] + ("..." if len(full_text) > 120 else ""),
                "segment_count": len(segments),
                **flags,
            }
        )

    tables_summary: List[TableSummary] = []
    if include_tables:
        for t_idx, table in enumerate(iter_all_tables_recursive(doc), 1):
            tables_summary.append(
                {
                    "table_index": t_idx,
                    "rows": len(table.rows),
                    "columns": len(table.columns),
                }
            )

    return {
        "file_path": abs_path,
        "revision_hash": rev_hash,
        "total_paragraphs": len(doc.paragraphs),
        "total_elements": len(records),
        "returned_paragraphs": len(elements),
        "has_more": len(records) > safe_max,
        "duplicate_ids": identity["duplicate_ids"],
        "elements": elements,
        "tables": tables_summary if include_tables else [],
    }


def find_text_op(
    file_path: str,
    loader: Callable[[str], Any],
    search_text: str,
    *,
    match_case: bool = False,
    max_matches: int = 50,
) -> Dict[str, Any]:
    """Search across run boundaries in body paragraphs, nested tables, headers, and footers."""
    abs_path = os.path.abspath(file_path.strip("\"'"))
    doc = loader(abs_path)
    safe_max = min(max(1, max_matches), 200)
    matches: List[TextMatchLocation] = []

    for idx, p in enumerate(doc.paragraphs, 1):
        for m in find_matches_in_paragraph(p, search_text, match_case=match_case):
            matches.append(
                {
                    "location": "body",
                    "paragraph_index": idx,
                    "paragraph_id": get_paragraph_id(p),
                    **m,
                }
            )
            if len(matches) >= safe_max:
                break
        if len(matches) >= safe_max:
            break

    if len(matches) < safe_max:
        for t_idx, table in enumerate(iter_all_tables_recursive(doc), 1):
            seen_cells = set()
            for r_idx, row in enumerate(table.rows, 1):
                for c_idx, cell in enumerate(row.cells, 1):
                    cid = id(cell._tc)
                    if cid in seen_cells:
                        continue
                    seen_cells.add(cid)
                    for p_idx, p in enumerate(cell.paragraphs, 1):
                        for m in find_matches_in_paragraph(p, search_text, match_case=match_case):
                            matches.append(
                                {
                                    "location": f"table:{t_idx}:r{r_idx}:c{c_idx}:p{p_idx}",
                                    "paragraph_id": get_paragraph_id(p),
                                    **m,
                                }
                            )
                            if len(matches) >= safe_max:
                                break
                        if len(matches) >= safe_max:
                            break
                    if len(matches) >= safe_max:
                        break
                if len(matches) >= safe_max:
                    break
            if len(matches) >= safe_max:
                break

    if len(matches) < safe_max:
        for s_idx, sec in enumerate(doc.sections, 1):
            for kind, hf in (
                ("header", sec.header),
                ("first_page_header", sec.first_page_header),
                ("even_page_header", getattr(sec, "even_page_header", None)),
                ("footer", sec.footer),
                ("first_page_footer", sec.first_page_footer),
                ("even_page_footer", getattr(sec, "even_page_footer", None)),
            ):
                if not hf:
                    continue
                for p_idx, p in enumerate(hf.paragraphs, 1):
                    for m in find_matches_in_paragraph(p, search_text, match_case=match_case):
                        matches.append(
                            {
                                "location": f"section:{s_idx}:{kind}:p{p_idx}",
                                "paragraph_id": get_paragraph_id(p),
                                **m,
                            }
                        )
                        if len(matches) >= safe_max:
                            break
                    if len(matches) >= safe_max:
                        break
                if len(matches) >= safe_max:
                    break
            if len(matches) >= safe_max:
                break

    return {
        "file_path": abs_path,
        "search_text": search_text,
        "total_matches": len(matches),
        "limit_reached": len(matches) >= safe_max,
        "matches": matches,
    }


def _insert_paragraph_relative(
    doc: Any,
    target_p: etree._Element,
    text: str,
    position: str,
    style: Optional[str] = None,
) -> Paragraph:
    new_p_elem = OxmlElement("w:p")
    if text:
        r_elem = OxmlElement("w:r")
        t_elem = OxmlElement("w:t")
        t_elem.text = text
        set_xml_space_preserve(t_elem)
        r_elem.append(t_elem)
        new_p_elem.append(r_elem)

    parent_obj = getattr(target_p, "_parent", None) or doc._body
    if isinstance(target_p, Paragraph):
        target_el = target_p._p
    else:
        target_el = target_p
    if position == "before":
        target_el.addprevious(new_p_elem)
    elif position == "after":
        target_el.addnext(new_p_elem)
    else:
        raise ValueError(f"Invalid position '{position}'. Allowed: 'before', 'after'.")

    new_para = Paragraph(new_p_elem, parent_obj)
    if style:
        new_para.style = doc.styles[style]
    return new_para


def _edit_hyperlink_in_paragraph(
    doc: Any,
    paragraph: Paragraph,
    *,
    hyperlink_index: int = 1,
    new_text: Optional[str] = None,
    new_url: Optional[str] = None,
) -> HyperlinkEditResult:
    hyperlinks = paragraph._p.findall(W_HYPERLINK)
    if not hyperlinks:
        raise ValueError("Target paragraph contains no hyperlinks.")
    if hyperlink_index < 1 or hyperlink_index > len(hyperlinks):
        raise ValueError(f"Invalid hyperlink_index {hyperlink_index}. Paragraph has {len(hyperlinks)} hyperlink(s).")

    hl = hyperlinks[hyperlink_index - 1]
    owner_part = getattr(paragraph, "part", None) or doc.part
    old_rid = hl.get(R_ID)
    old_url: Optional[str] = None
    if old_rid and old_rid in owner_part.rels:
        old_url = owner_part.rels[old_rid].target_ref
    old_text = "".join(t.text or "" for t in hl.findall(f".//{W_T}"))

    if new_text is not None:
        t_nodes = hl.findall(f".//{W_T}")
        if t_nodes:
            t_nodes[0].text = new_text
            set_xml_space_preserve(t_nodes[0])
            for extra in t_nodes[1:]:
                extra.text = ""
        else:
            r_elem = etree.SubElement(hl, W_R)
            t_elem = etree.SubElement(r_elem, W_T)
            t_elem.text = new_text
            set_xml_space_preserve(t_elem)

    if new_url is not None:
        # Update/create external hyperlink relationship on the owning part (body, header, or footer)
        new_rid = owner_part.relate_to(
            new_url,
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
            is_external=True,
        )
        hl.set(R_ID, new_rid)
        if W_ANCHOR in hl.attrib:
            del hl.attrib[W_ANCHOR]

    return {
        "hyperlink_index": hyperlink_index,
        "old_text": old_text,
        "new_text": new_text if new_text is not None else old_text,
        "old_url": old_url,
        "new_url": new_url if new_url is not None else old_url,
    }


def _execute_single_operation(doc: Any, op: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch a single validated batch edit operation against an open Document."""
    op_name = op.get("operation")
    part_arg = op.get("part")
    if op_name == "format_paragraph":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        props = op.get("properties")
        if not isinstance(props, dict) or not props:
            raise ValueError("format_paragraph requires a non-empty 'properties' object.")
        changed = apply_paragraph_properties(doc, p, props)
        return {
            "operation": op_name,
            "part": rec["part"],
            "paragraph_index": idx,
            "paragraph_id": get_paragraph_id(p),
            "changed_properties": changed,
        }

    if op_name == "format_text_range":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        props = op.get("properties")
        if not isinstance(props, dict) or not props:
            raise ValueError("format_text_range requires a non-empty 'properties' object.")
        res = format_range_in_paragraph(p, int(op["start"]), int(op["end"]), props)
        return {
            "operation": op_name,
            "part": rec["part"],
            "paragraph_index": idx,
            "paragraph_id": get_paragraph_id(p),
            **res,
        }

    if op_name == "replace_text_range":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        res = replace_range_in_paragraph(p, int(op["start"]), int(op["end"]), str(op.get("text", "")))
        return {
            "operation": op_name,
            "part": rec["part"],
            "paragraph_index": idx,
            "paragraph_id": get_paragraph_id(p),
            **res,
        }

    if op_name == "insert_paragraph_at":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        pos = str(op.get("position", "after")).strip().lower()
        new_p = _insert_paragraph_relative(doc, p, str(op.get("text", "")), pos, op.get("style"))
        if rec["part"] == "body":
            ids = ensure_all_paragraph_ids(doc)
            new_pid = get_paragraph_id(new_p)
            new_idx = ids.index(new_pid) + 1 if new_pid in ids else idx
        else:
            existing_ids = {
                r["raw_para_id"]
                for r in build_paragraph_records(doc, include_tables=True, include_hf=True)["records"]
                if r["raw_para_id"]
            }
            new_pid = ensure_paragraph_id(new_p, used=existing_ids, seed=f"{rec['part']}:{idx}:{op.get('text', '')[:40]}")
            new_idx = idx + (1 if pos == "after" else 0)
        return {
            "operation": op_name,
            "part": rec["part"],
            "position": pos,
            "paragraph_index": new_idx,
            "paragraph_id": new_pid,
        }

    if op_name == "delete_paragraph":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        pid = get_paragraph_id(p)
        preview = p.text[:80]
        parent = p._p.getparent()
        if parent is None:
            raise ValueError("Cannot delete paragraph without a parent container.")
        parent.remove(p._p)
        return {
            "operation": op_name,
            "part": rec["part"],
            "deleted_paragraph_index": idx,
            "deleted_paragraph_id": pid,
            "deleted_text_preview": preview,
        }

    if op_name == "move_paragraphs":
        target_rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("target_paragraph_id"),
            paragraph_index=op.get("target_paragraph_index"),
            part=op.get("target_part") or part_arg,
        )
        target_idx, target_p = target_rec["paragraph_index"], target_rec["paragraph"]
        pos = str(op.get("position", "after")).strip().lower()
        if pos not in ("before", "after"):
            raise ValueError("position must be 'before' or 'after'.")
        source_ids = op.get("source_paragraph_ids") or []
        source_indices = op.get("source_paragraph_indices") or []
        sources: List[Paragraph] = []
        for sid in source_ids:
            _, sp = resolve_paragraph(doc, paragraph_id=sid, part=part_arg)
            sources.append(sp)
        for sidx in source_indices:
            _, sp = resolve_paragraph(doc, paragraph_index=int(sidx), part=part_arg)
            sources.append(sp)
        if not sources:
            raise ValueError("move_paragraphs requires source_paragraph_ids or source_paragraph_indices.")
        if any(sp._p is target_p._p for sp in sources):
            raise ValueError("Cannot move a paragraph relative to itself.")

        moved_ids: List[Optional[str]] = []
        if pos == "before":
            for sp in sources:
                sp._p.getparent().remove(sp._p)
                target_p._p.addprevious(sp._p)
                moved_ids.append(get_paragraph_id(sp))
        else:
            anchor_el = target_p._p
            for sp in sources:
                sp._p.getparent().remove(sp._p)
                anchor_el.addnext(sp._p)
                anchor_el = sp._p
                moved_ids.append(get_paragraph_id(sp))
        return {
            "operation": op_name,
            "part": target_rec["part"],
            "position": pos,
            "target_paragraph_index": target_idx,
            "moved_paragraph_ids": moved_ids,
            "moved_count": len(moved_ids),
        }

    if op_name == "edit_hyperlink":
        rec = resolve_paragraph_record(
            doc,
            paragraph_id=op.get("paragraph_id"),
            paragraph_index=op.get("paragraph_index"),
            part=part_arg,
        )
        idx, p = rec["paragraph_index"], rec["paragraph"]
        res = _edit_hyperlink_in_paragraph(
            doc,
            p,
            hyperlink_index=int(op.get("hyperlink_index", 1)),
            new_text=op.get("new_text"),
            new_url=op.get("new_url"),
        )
        return {
            "operation": op_name,
            "part": rec["part"],
            "paragraph_index": idx,
            "paragraph_id": get_paragraph_id(p),
            **res,
        }

    raise ValueError(
        f"Unsupported operation '{op_name}'. Allowed: format_paragraph, format_text_range, "
        "replace_text_range, insert_paragraph_at, delete_paragraph, move_paragraphs, edit_hyperlink."
    )


def apply_document_edits_op(
    file_path: str,
    loader: Callable[[str], Any],
    operations: List[Dict[str, Any]],
    *,
    output_path: Optional[str] = None,
    overwrite: bool = False,
    expected_hash: Optional[str] = None,
    expected_destination_hash: Optional[str] = None,
    dry_run: bool = False,
    backup: bool = False,
) -> Dict[str, Any]:
    """Execute one or more edits in a single atomic, validated transaction.

    If ANY operation raises an error, zero changes are committed to disk.
    """
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations must be a non-empty list of edit operation objects.")

    allowed_ops = {
        "format_paragraph",
        "format_text_range",
        "replace_text_range",
        "insert_paragraph_at",
        "delete_paragraph",
        "move_paragraphs",
        "edit_hyperlink",
    }
    for i, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("operation") not in allowed_ops:
            raise ValueError(
                f"Operation #{i + 1} has invalid type '{op.get('operation') if isinstance(op, dict) else op}'. "
                f"Allowed: {sorted(allowed_ops)}."
            )

    with document_transaction(
        file_path,
        loader=loader,
        output_path=output_path,
        overwrite=overwrite,
        expected_hash=expected_hash,
        expected_destination_hash=expected_destination_hash,
        dry_run=dry_run,
        backup=backup,
    ) as tx:
        doc = tx["doc"]
        reports = [_execute_single_operation(doc, op) for op in operations]

    commit = tx["commit_result"] or {}
    return {
        "status": "dry_run" if dry_run else "success",
        "file_path": tx["destination_path"],
        "initial_hash": tx["initial_hash"],
        "revision_hash": commit.get("revision_hash", tx["initial_hash"]),
        "backup_path": commit.get("backup_path"),
        "operations_applied": len(reports),
        "results": reports,
    }
