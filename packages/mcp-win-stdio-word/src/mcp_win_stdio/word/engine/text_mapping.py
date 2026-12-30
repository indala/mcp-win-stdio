"""
Run-aware text mapping, replacement, and range formatting over OOXML.

Character-offset model:
- Offsets are 0-based Python Unicode codepoint indices over the visible text
  concatenated from *supported* direct runs (``w:r``) and hyperlink runs
  (``w:hyperlink/w:r``) in document order.
- Each character in a ``w:t`` node counts as 1 offset.
- ``w:tab`` counts as 1 offset (``"\\t"``); ``w:br`` counts as 1 offset (``"\\n"``).
- Non-text inline structures (``w:drawing``, ``w:pict``, ``w:bookmarkStart``,
  ``w:bookmarkEnd``, ``w:commentRangeStart``, ``w:commentRangeEnd``,
  ``w:commentReference``, ``w:fldChar``, ``w:instrText``) occupy 0 offsets and
  are preserved untouched.
- Complex field values between ``fldChar begin`` and ``fldChar end`` are marked
  protected and cannot be replaced or split.
- Unsupported inline containers (``w:sdt``, ``w:customXml``, ``w:ins``,
  ``w:del``, ``w:moveFrom``, ``w:moveTo``, ``m:oMath``, ``m:oMathPara``) are
  classified explicitly, excluded from flattening, and preserved untouched.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from docx.text.paragraph import Paragraph
from lxml import etree
from mcp_win_stdio.word.engine.ooxml import (
    M_OMATH,
    M_OMATH_PARA,
    UNSUPPORTED_CONTAINERS,
    W_BOOKMARK_END,
    W_BOOKMARK_START,
    W_BR,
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
    W_MOVE_FROM,
    W_MOVE_TO,
    W_PICT,
    W_R,
    W_RPR,
    W_SDT,
    W_T,
    W_TAB,
    W_VAL,
    clone_run_with_text,
    get_or_create_rpr,
    qn,
    set_bool_rpr_flag,
    set_xml_space_preserve,
)
from typing_extensions import TypedDict


class ParagraphStructureFlags(TypedDict):
    has_hyperlink: bool
    has_drawing: bool
    has_bookmark: bool
    has_field: bool
    has_comment_marker: bool
    has_sdt: bool
    has_custom_xml: bool
    has_revision: bool
    has_equation: bool
    unsupported_structures: List[str]


class RangeReplacementResult(TypedDict):
    old_text: str
    new_text: str
    start: int
    end: int
    affected_segments: int


class TextMatch(TypedDict):
    start: int
    end: int
    matched_text: str
    context: str


class FormatRangeResult(TypedDict):
    formatted_text: str
    start: int
    end: int
    runs_formatted: int


@dataclass
class TextSegment:
    """One contiguous ``w:t`` text node with its visible offset range."""

    r_elem: etree._Element
    t_elem: etree._Element
    start: int
    end: int
    in_hyperlink: bool = False
    is_protected: bool = False

    @property
    def text(self) -> str:
        return self.t_elem.text or ""


def collect_text_segments(p_elem: etree._Element) -> Tuple[str, List[TextSegment]]:
    """Build the ordered list of ``w:t`` segments across direct runs and hyperlinks."""
    segments: List[TextSegment] = []
    parts: List[str] = []
    cursor = 0
    field_depth = 0

    def _visit_run(r_elem: etree._Element, in_hyperlink: bool) -> None:
        nonlocal cursor, field_depth
        for child in r_elem:
            tag = child.tag
            if tag == W_FLDCHAR:
                ftype = child.get(qn("w", "fldCharType"))
                if ftype == "begin":
                    field_depth += 1
                elif ftype == "end" and field_depth > 0:
                    field_depth -= 1
            elif tag == W_T:
                txt = child.text or ""
                if txt:
                    start = cursor
                    cursor += len(txt)
                    segments.append(
                        TextSegment(
                            r_elem=r_elem,
                            t_elem=child,
                            start=start,
                            end=cursor,
                            in_hyperlink=in_hyperlink,
                            is_protected=(field_depth > 0),
                        )
                    )
                    parts.append(txt)
            elif tag == W_TAB:
                cursor += 1
                parts.append("\t")
            elif tag == W_BR:
                cursor += 1
                parts.append("\n")

    for child in p_elem:
        if child.tag == W_R:
            _visit_run(child, in_hyperlink=False)
        elif child.tag == W_HYPERLINK:
            for h_child in child:
                if h_child.tag == W_R:
                    _visit_run(h_child, in_hyperlink=True)

    return "".join(parts), segments


def paragraph_has_non_text_structures(p_elem: etree._Element) -> ParagraphStructureFlags:
    """Classify supported, protected, and unsupported OOXML structures in a paragraph."""
    unsupported_found: List[str] = []
    for child in p_elem.iter():
        if child.tag in UNSUPPORTED_CONTAINERS:
            local = etree.QName(child).localname
            if local not in unsupported_found:
                unsupported_found.append(local)

    return {
        "has_hyperlink": p_elem.find(f".//{W_HYPERLINK}") is not None,
        "has_drawing": p_elem.find(f".//{W_DRAWING}") is not None or p_elem.find(f".//{W_PICT}") is not None,
        "has_bookmark": p_elem.find(f".//{W_BOOKMARK_START}") is not None
        or p_elem.find(f".//{W_BOOKMARK_END}") is not None,
        "has_field": p_elem.find(f".//{W_FLDCHAR}") is not None
        or p_elem.find(f".//{W_INSTRTEXT}") is not None,
        "has_comment_marker": p_elem.find(f".//{W_COMMENT_RANGE_START}") is not None
        or p_elem.find(f".//{W_COMMENT_RANGE_END}") is not None
        or p_elem.find(f".//{W_COMMENT_REF}") is not None,
        "has_sdt": p_elem.find(f".//{W_SDT}") is not None,
        "has_custom_xml": p_elem.find(f".//{W_CUSTOM_XML}") is not None,
        "has_revision": any(p_elem.find(f".//{t}") is not None for t in (W_INS, W_DEL, W_MOVE_FROM, W_MOVE_TO)),
        "has_equation": p_elem.find(f".//{M_OMATH}") is not None or p_elem.find(f".//{M_OMATH_PARA}") is not None,
        "unsupported_structures": unsupported_found,
    }


def _check_unsupported_direct_children(p_elem: etree._Element, operation: str) -> None:
    """Reject mutations that could misalign offsets or relocate unsupported containers."""
    present = []
    for child in p_elem:
        if child.tag in UNSUPPORTED_CONTAINERS:
            local = etree.QName(child).localname
            if local not in present:
                present.append(local)
    if present:
        raise ValueError(
            f"Cannot safely perform '{operation}' on paragraph containing unsupported OOXML container(s): "
            f"{', '.join(present)}. Unrelated paragraphs can still be edited safely."
        )


def replace_range_in_paragraph(
    paragraph: Paragraph,
    start: int,
    end: int,
    new_text: str,
) -> RangeReplacementResult:
    """Replace character range ``[start, end)`` while preserving surrounding runs.

    Non-overlapping runs, hyperlinks, inline drawings, and bookmarks remain untouched.
    When a replacement spans multiple runs, the first touched run retains its
    ``w:rPr`` formatting and receives ``new_text``; subsequent fully-covered text
    nodes are emptied/removed without destroying sibling inline drawings or bookmarks.
    """
    p_elem = paragraph._p
    _check_unsupported_direct_children(p_elem, "replace_text_range")
    full_text, segments = collect_text_segments(p_elem)
    total_len = len(full_text)

    if start < 0 or end < start or end > total_len:
        raise ValueError(f"Invalid range [{start}, {end}) for paragraph of length {total_len}.")

    if not segments:
        # Empty paragraph: create a new run with new_text
        if new_text:
            r_elem = etree.SubElement(p_elem, W_R)
            t_elem = etree.SubElement(r_elem, W_T)
            t_elem.text = new_text
            set_xml_space_preserve(t_elem)
        return {
            "old_text": "",
            "new_text": new_text,
            "start": start,
            "end": end,
            "affected_segments": 0,
        }

    # Insertion point (start == end)
    if start == end:
        for seg in segments:
            if seg.start <= start <= seg.end:
                local_pos = start - seg.start
                txt = seg.text
                seg.t_elem.text = txt[:local_pos] + new_text + txt[local_pos:]
                set_xml_space_preserve(seg.t_elem)
                return {
                    "old_text": "",
                    "new_text": new_text,
                    "start": start,
                    "end": end,
                    "affected_segments": 1,
                }
        # Fallback: append to last segment
        last_seg = segments[-1]
        last_seg.t_elem.text = last_seg.text + new_text
        set_xml_space_preserve(last_seg.t_elem)
        return {
            "old_text": "",
            "new_text": new_text,
            "start": start,
            "end": end,
            "affected_segments": 1,
        }

    touched = [seg for seg in segments if seg.end > start and seg.start < end]
    if not touched:
        raise ValueError(
            f"Range [{start}, {end}) does not intersect any editable text run "
            "(it may fall entirely on a tab or break element)."
        )

    for seg in touched:
        if seg.is_protected:
            raise ValueError(
                f"Range [{start}, {end}) overlaps a complex Word field; "
                "refusing to flatten or corrupt field instructions."
            )

    old_slice = full_text[start:end]

    if len(touched) == 1:
        seg = touched[0]
        local_start = start - seg.start
        local_end = end - seg.start
        txt = seg.text
        seg.t_elem.text = txt[:local_start] + new_text + txt[local_end:]
        set_xml_space_preserve(seg.t_elem)
    else:
        first = touched[0]
        last = touched[-1]
        first_prefix = first.text[: max(0, start - first.start)]
        last_suffix = last.text[max(0, end - last.start) :]

        first.t_elem.text = first_prefix + new_text
        set_xml_space_preserve(first.t_elem)

        for mid in touched[1:-1]:
            mid.t_elem.text = ""
            set_xml_space_preserve(mid.t_elem)
            # Clean up empty w:r only if it contains no drawings/fields/tabs/breaks
            _prune_empty_run_if_safe(mid.r_elem)

        last.t_elem.text = last_suffix
        set_xml_space_preserve(last.t_elem)
        if not last_suffix:
            _prune_empty_run_if_safe(last.r_elem)

    return {
        "old_text": old_slice,
        "new_text": new_text,
        "start": start,
        "end": end,
        "affected_segments": len(touched),
    }


def _prune_empty_run_if_safe(r_elem: etree._Element) -> None:
    """Remove a ``w:r`` element only if all its content children are empty ``w:t`` nodes."""
    parent = r_elem.getparent()
    if parent is None:
        return
    for child in r_elem:
        if child.tag == W_RPR:
            continue
        if child.tag == W_T and not (child.text or ""):
            continue
        # Contains drawing, tab, br, field, or non-empty text — keep the run!
        return
    parent.remove(r_elem)


def find_matches_in_paragraph(
    paragraph: Paragraph,
    search_text: str,
    *,
    match_case: bool = False,
) -> List[TextMatch]:
    """Find all occurrences of ``search_text`` across run boundaries in a paragraph."""
    if not search_text:
        return []
    full_text, _ = collect_text_segments(paragraph._p)
    flags = 0 if match_case else re.IGNORECASE
    pattern = re.compile(re.escape(search_text), flags)
    results: List[TextMatch] = []
    for m in pattern.finditer(full_text):
        s, e = m.start(), m.end()
        ctx_start = max(0, s - 25)
        ctx_end = min(len(full_text), e + 25)
        results.append(
            {
                "start": s,
                "end": e,
                "matched_text": m.group(0),
                "context": full_text[ctx_start:ctx_end],
            }
        )
    return results


def replace_text_in_paragraph_preserving_runs(
    paragraph: Paragraph,
    search_text: str,
    replace_text: str,
    *,
    match_case: bool = False,
) -> int:
    """Replace all occurrences of ``search_text`` across runs without flattening formatting.

    Processes matches in reverse offset order so earlier character indices remain valid.
    Returns the number of occurrences replaced.
    """
    matches = find_matches_in_paragraph(paragraph, search_text, match_case=match_case)
    if not matches:
        return 0
    for m in reversed(matches):
        replace_range_in_paragraph(paragraph, m["start"], m["end"], replace_text)
    return len(matches)


def replace_paragraph_text_preserving_style(paragraph: Paragraph, new_text: str) -> Dict[str, Any]:
    """Replace a paragraph's full text while preserving paragraph properties and
    avoiding unnecessary loss of formatting when only a substring changed.

    Uses minimal common prefix/suffix diffing so mixed formatting outside the
    changed span survives intact!
    """
    full_text, _ = collect_text_segments(paragraph._p)
    if full_text == new_text:
        return {"old_text": full_text, "new_text": new_text, "changed": False}

    # Compute common prefix and suffix
    prefix_len = 0
    max_prefix = min(len(full_text), len(new_text))
    while prefix_len < max_prefix and full_text[prefix_len] == new_text[prefix_len]:
        prefix_len += 1

    suffix_len = 0
    max_suffix = min(len(full_text) - prefix_len, len(new_text) - prefix_len)
    while (
        suffix_len < max_suffix
        and full_text[len(full_text) - 1 - suffix_len] == new_text[len(new_text) - 1 - suffix_len]
    ):
        suffix_len += 1

    replace_start = prefix_len
    replace_end = len(full_text) - suffix_len
    replacement_mid = new_text[prefix_len : len(new_text) - suffix_len if suffix_len else len(new_text)]

    res: Dict[str, Any] = dict(replace_range_in_paragraph(paragraph, replace_start, replace_end, replacement_mid))
    res["old_text"] = full_text
    res["new_text"] = new_text
    res["changed"] = True
    return res


def _split_text_segment(seg: TextSegment, split_at: int) -> Tuple[Optional[etree._Element], etree._Element, Optional[etree._Element]]:
    """Split a segment's ``w:r`` so ``seg.text`` is isolated strictly to ``[start, end)``.

    Wait: this helper splits at a single local offset ``split_at`` inside ``seg.text``.
    Returns ``(before_r, after_r)`` where either may be None if ``split_at`` is at an edge.
    """
    raise NotImplementedError


def _isolate_segment_slice(
    seg: TextSegment,
    global_start: int,
    global_end: int,
) -> etree._Element:
    """Split ``seg.r_elem`` at ``global_start`` / ``global_end`` boundaries and return
    the isolated middle ``w:r`` element strictly covering the overlap.
    """
    txt = seg.text
    local_s = max(0, global_start - seg.start)
    local_e = min(len(txt), global_end - seg.start)

    if local_s == 0 and local_e == len(txt):
        return seg.r_elem

    r_elem = seg.r_elem
    parent = r_elem.getparent()
    if parent is None:
        return r_elem

    before_txt = txt[:local_s]
    mid_txt = txt[local_s:local_e]
    after_txt = txt[local_e:]

    # Only safe to clone-split a simple run containing a single w:t
    non_rpr_children = [c for c in r_elem if c.tag != W_RPR]
    if len(non_rpr_children) != 1 or non_rpr_children[0] is not seg.t_elem:
        raise ValueError(
            "Cannot split a run that mixes text with non-text elements (e.g., drawing/tab/field) "
            "at an interior character offset."
        )

    idx = list(parent).index(r_elem)
    mid_r = clone_run_with_text(r_elem, mid_txt)

    if before_txt and after_txt:
        seg.t_elem.text = before_txt
        set_xml_space_preserve(seg.t_elem)
        after_r = clone_run_with_text(r_elem, after_txt)
        parent.insert(idx + 1, mid_r)
        parent.insert(idx + 2, after_r)
    elif before_txt:
        seg.t_elem.text = before_txt
        set_xml_space_preserve(seg.t_elem)
        parent.insert(idx + 1, mid_r)
    else:
        # Only after_txt
        seg.t_elem.text = after_txt
        set_xml_space_preserve(seg.t_elem)
        parent.insert(idx, mid_r)

    return mid_r


_UNDERLINE_VALID = {
    "single",
    "double",
    "thick",
    "dotted",
    "dash",
    "wave",
    "none",
}

_HIGHLIGHT_VALID = {
    "yellow",
    "green",
    "cyan",
    "magenta",
    "blue",
    "red",
    "darkBlue",
    "darkCyan",
    "darkGreen",
    "darkMagenta",
    "darkRed",
    "darkYellow",
    "darkGray",
    "lightGray",
    "black",
    "white",
    "none",
}


def apply_rpr_properties(r_elem: etree._Element, properties: Dict[str, Any]) -> None:
    """Apply partial run formatting updates to a ``w:r`` element's ``w:rPr``.

    Semantics for every key:
    - key omitted: leave untouched (preserve existing formatting).
    - value is ``None``: remove direct formatting element (inherit from style).
    - value is ``False`` (for booleans): explicitly write ``w:val="0"``.
    """
    rpr = get_or_create_rpr(r_elem)

    bool_map = {
        "bold": "b",
        "italic": "i",
        "strikethrough": "strike",
        "all_caps": "caps",
        "small_caps": "smallCaps",
    }
    for prop_key, xml_local in bool_map.items():
        if prop_key in properties:
            val = properties[prop_key]
            if val is not None and not isinstance(val, bool):
                raise ValueError(f"Property '{prop_key}' must be a boolean or null.")
            set_bool_rpr_flag(rpr, xml_local, val)

    if "underline" in properties:
        val = properties["underline"]
        u_tag = qn("w", "u")
        existing = rpr.find(u_tag)
        if val is None:
            if existing is not None:
                rpr.remove(existing)
        elif isinstance(val, bool):
            if existing is None:
                existing = etree.SubElement(rpr, u_tag)
            existing.set(W_VAL, "single" if val else "none")
        elif isinstance(val, str):
            u_val = val.strip().lower()
            if u_val not in _UNDERLINE_VALID:
                raise ValueError(f"Invalid underline style '{val}'. Allowed: {sorted(_UNDERLINE_VALID)}.")
            if existing is None:
                existing = etree.SubElement(rpr, u_tag)
            existing.set(W_VAL, u_val)
        else:
            raise ValueError("Property 'underline' must be a boolean, underline style name, or null.")

    if "font_name" in properties:
        val = properties["font_name"]
        rf_tag = qn("w", "rFonts")
        existing = rpr.find(rf_tag)
        if val is None:
            if existing is not None:
                rpr.remove(existing)
        else:
            font_str = str(val).strip()
            if not font_str:
                raise ValueError("Property 'font_name' cannot be empty string; use null to inherit.")
            if existing is None:
                existing = etree.SubElement(rpr, rf_tag)
            existing.set(qn("w", "ascii"), font_str)
            existing.set(qn("w", "hAnsi"), font_str)
            existing.set(qn("w", "cs"), font_str)

    if "font_size_pt" in properties:
        val = properties["font_size_pt"]
        for xml_local in ("sz", "szCs"):
            tag = qn("w", xml_local)
            existing = rpr.find(tag)
            if val is None:
                if existing is not None:
                    rpr.remove(existing)
            else:
                pt = float(val)
                if pt <= 0:
                    raise ValueError("Property 'font_size_pt' must be > 0.")
                if existing is None:
                    existing = etree.SubElement(rpr, tag)
                existing.set(W_VAL, str(round(pt * 2)))

    if "color_hex" in properties:
        val = properties["color_hex"]
        tag = qn("w", "color")
        existing = rpr.find(tag)
        if val is None:
            if existing is not None:
                rpr.remove(existing)
        else:
            clean_hex = str(val).strip().lstrip("#").upper()
            if not re.fullmatch(r"[0-9A-F]{6}", clean_hex):
                raise ValueError(f"Invalid color_hex '{val}'. Expected 6-digit hex (e.g. '002060' or '#C00000').")
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, clean_hex)
            for attr in (qn("w", "themeColor"), qn("w", "themeTint"), qn("w", "themeShade")):
                if attr in existing.attrib:
                    del existing.attrib[attr]

    if "highlight" in properties:
        val = properties["highlight"]
        tag = qn("w", "highlight")
        existing = rpr.find(tag)
        if val is None:
            if existing is not None:
                rpr.remove(existing)
        else:
            h_val = str(val).strip()
            if h_val not in _HIGHLIGHT_VALID:
                raise ValueError(f"Invalid highlight '{val}'. Allowed: {sorted(_HIGHLIGHT_VALID)}.")
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, h_val)

    if "superscript" in properties or "subscript" in properties:
        tag = qn("w", "vertAlign")
        existing = rpr.find(tag)
        sup = properties.get("superscript")
        sub = properties.get("subscript")
        if sup and sub:
            raise ValueError("Cannot set both 'superscript' and 'subscript' to true.")
        if sup is True:
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, "superscript")
        elif sub is True:
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, "subscript")
        elif (sup is None and "superscript" in properties) or (sub is None and "subscript" in properties):
            if existing is not None:
                rpr.remove(existing)
        else:
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, "baseline")

    if "character_spacing_pt" in properties:
        val = properties["character_spacing_pt"]
        tag = qn("w", "spacing")
        existing = rpr.find(tag)
        if val is None:
            if existing is not None:
                rpr.remove(existing)
        else:
            twips = round(float(val) * 20.0)
            if existing is None:
                existing = etree.SubElement(rpr, tag)
            existing.set(W_VAL, str(twips))


def format_range_in_paragraph(
    paragraph: Paragraph,
    start: int,
    end: int,
    properties: Dict[str, Any],
) -> FormatRangeResult:
    """Apply run-level formatting strictly to character range ``[start, end)``."""
    _check_unsupported_direct_children(paragraph._p, "format_text_range")
    full_text, segments = collect_text_segments(paragraph._p)
    total_len = len(full_text)
    if start < 0 or end <= start or end > total_len:
        raise ValueError(f"Invalid format range [{start}, {end}) for paragraph of length {total_len}.")

    touched = [seg for seg in segments if seg.end > start and seg.start < end]
    if not touched:
        raise ValueError(f"Range [{start}, {end}) does not intersect any editable text run.")

    for seg in touched:
        if seg.is_protected:
            raise ValueError(
                f"Range [{start}, {end}) overlaps a complex Word field; "
                "refusing to split or modify field instructions."
            )

    # Split from right to left so DOM positions of earlier segments stay unchanged
    isolated_runs: List[etree._Element] = []
    for seg in reversed(touched):
        iso_r = _isolate_segment_slice(seg, start, end)
        isolated_runs.append(iso_r)

    for iso_r in isolated_runs:
        apply_rpr_properties(iso_r, properties)

    return {
        "formatted_text": full_text[start:end],
        "start": start,
        "end": end,
        "runs_formatted": len(isolated_runs),
    }


def iter_all_tables_recursive(container: Any) -> List[Any]:
    """Return all tables inside a document/cell/header/footer, including nested tables."""
    found: List[Any] = []
    for table in getattr(container, "tables", []):
        found.append(table)
        seen_cells = set()
        for row in table.rows:
            for cell in row.cells:
                cid = id(cell._tc)
                if cid in seen_cells:
                    continue
                seen_cells.add(cid)
                found.extend(iter_all_tables_recursive(cell))
    return found
