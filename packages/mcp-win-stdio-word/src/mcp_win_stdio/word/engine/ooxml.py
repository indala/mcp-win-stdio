"""
OOXML namespaces, element helpers, and property preservation utilities.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Optional

from docx.oxml import OxmlElement
from lxml import etree

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
XML_NS = "http://www.w3.org/XML/1998/namespace"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
V_NS = "urn:schemas-microsoft-com:vml"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"

NSMAP = {
    "w": W_NS,
    "w14": W14_NS,
    "r": R_NS,
    "wp": WP_NS,
    "a": A_NS,
    "pic": PIC_NS,
    "v": V_NS,
    "m": M_NS,
}


def qn(prefix: str, local_name: str) -> str:
    """Return a Clark-notation qualified name for a known OOXML prefix."""
    return f"{{{NSMAP[prefix]}}}{local_name}"


W_P = qn("w", "p")
W_PPR = qn("w", "pPr")
W_R = qn("w", "r")
W_RPR = qn("w", "rPr")
W_T = qn("w", "t")
W_TAB = qn("w", "tab")
W_BR = qn("w", "br")
W_HYPERLINK = qn("w", "hyperlink")
W_FLDCHAR = qn("w", "fldChar")
W_INSTRTEXT = qn("w", "instrText")
W_DRAWING = qn("w", "drawing")
W_PICT = qn("w", "pict")
W_BOOKMARK_START = qn("w", "bookmarkStart")
W_BOOKMARK_END = qn("w", "bookmarkEnd")
W_COMMENT_RANGE_START = qn("w", "commentRangeStart")
W_COMMENT_RANGE_END = qn("w", "commentRangeEnd")
W_COMMENT_REF = qn("w", "commentReference")
W_SDT = qn("w", "sdt")
W_CUSTOM_XML = qn("w", "customXml")
W_INS = qn("w", "ins")
W_DEL = qn("w", "del")
W_MOVE_FROM = qn("w", "moveFrom")
W_MOVE_TO = qn("w", "moveTo")
M_OMATH = qn("m", "oMath")
M_OMATH_PARA = qn("m", "oMathPara")
W_VAL = qn("w", "val")

# Explicit OOXML container classification for safe editing guarantees.
SUPPORTED_EDIT_CONTAINERS = frozenset({W_R, W_HYPERLINK})
PROTECTED_INLINE_STRUCTURES = frozenset(
    {
        W_DRAWING,
        W_PICT,
        W_FLDCHAR,
        W_INSTRTEXT,
        W_BOOKMARK_START,
        W_BOOKMARK_END,
        W_COMMENT_RANGE_START,
        W_COMMENT_RANGE_END,
        W_COMMENT_REF,
    }
)
UNSUPPORTED_CONTAINERS = frozenset(
    {
        W_SDT,
        W_CUSTOM_XML,
        W_INS,
        W_DEL,
        W_MOVE_FROM,
        W_MOVE_TO,
        M_OMATH,
        M_OMATH_PARA,
    }
)
W_ID = qn("w", "id")
W_ANCHOR = qn("w", "anchor")
R_ID = qn("r", "id")
W14_PARA_ID = qn("w14", "paraId")
XML_SPACE = f"{{{XML_NS}}}space"


def set_xml_space_preserve(t_elem: etree._Element) -> None:
    """Ensure ``xml:space="preserve"`` is set whenever text has edge/double spaces."""
    text = t_elem.text or ""
    if text != text.strip() or "  " in text or "\t" in text or "\n" in text:
        t_elem.set(XML_SPACE, "preserve")
    elif XML_SPACE in t_elem.attrib:
        del t_elem.attrib[XML_SPACE]


def get_or_create_rpr(r_elem: etree._Element) -> etree._Element:
    """Return the ``w:rPr`` child of a ``w:r``, inserting it at index 0 if absent."""
    rpr = r_elem.find(W_RPR)
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        r_elem.insert(0, rpr)
    return rpr


def clone_run_with_text(source_r: etree._Element, text: str) -> etree._Element:
    """Clone a ``w:r`` preserving its ``w:rPr`` and replacing content with one ``w:t``."""
    new_r = OxmlElement("w:r")
    src_rpr = source_r.find(W_RPR)
    if src_rpr is not None:
        new_r.append(deepcopy(src_rpr))
    t_elem = OxmlElement("w:t")
    t_elem.text = text
    set_xml_space_preserve(t_elem)
    new_r.append(t_elem)
    return new_r


def find_direct_child(parent: etree._Element, tag: str) -> Optional[etree._Element]:
    return parent.find(tag)


def set_bool_rpr_flag(rpr: etree._Element, tag_local: str, value: Optional[bool]) -> None:
    """Set/clear a Word boolean run property (e.g., ``b``, ``i``, ``strike``, ``caps``).

    - ``value is None``: remove direct element so it inherits from style.
    - ``value is True``: add empty element (enabled).
    - ``value is False``: add element with ``w:val="0"`` (explicitly disabled).
    """
    tag = qn("w", tag_local)
    existing = rpr.find(tag)
    if value is None:
        if existing is not None:
            rpr.remove(existing)
        return
    if existing is None:
        existing = etree.SubElement(rpr, tag)
    if value:
        if W_VAL in existing.attrib:
            del existing.attrib[W_VAL]
    else:
        existing.set(W_VAL, "0")


def set_bool_ppr_flag(ppr: etree._Element, tag_local: str, value: Optional[bool]) -> None:
    """Set/clear a Word boolean paragraph property (e.g., ``keepNext``, ``widowControl``)."""
    tag = qn("w", tag_local)
    existing = ppr.find(tag)
    if value is None:
        if existing is not None:
            ppr.remove(existing)
        return
    if existing is None:
        existing = etree.SubElement(ppr, tag)
    if value:
        if W_VAL in existing.attrib:
            del existing.attrib[W_VAL]
    else:
        existing.set(W_VAL, "0")


def element_has_tag(elem: etree._Element, tag: str) -> bool:
    """Return True if ``elem`` contains any descendant with the given Clark tag."""
    return elem.find(f".//{tag}") is not None
