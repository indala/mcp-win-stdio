"""
Part-aware paragraph identity backed by ``w14:paraId``, with explicit separation
between **persistent anchors** and **temporary inspection selectors**.

Design guarantees:
- **Persistent identity** (``id_type="persistent"``, ``is_persistent=True``):
  Backed by Word's ``w14:paraId`` attribute. Remains valid across unrelated
  paragraph edits and structural insertions/deletions.
- **Temporary inspection selectors** (``id_type="temporary_selector"``,
  ``is_persistent=False``): When a document lacks ``w14:paraId``, inspection
  synthesizes a non-mutating selector (``SYN-<8-hex>``) derived from the
  current part key, paragraph ordinal, and text prefix. These selectors are
  NOT stable across text edits or structural changes — re-run
  ``inspect_document`` after modifying the document.
- **Part-aware identity & resolution**: covers body paragraphs, table cells
  (including nested tables), headers, and footers with explicit part keys
  (e.g., ``body``, ``table:1:r1:c2``, ``section:1:header``).
- **Duplicate detection**: if two paragraphs in the same document share the same
  ``w14:paraId``, inspection reports them in ``duplicate_ids`` and editing
  rejects ambiguous bare IDs with an actionable error listing part-qualified
  anchors instead of silently picking the first match.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from typing import Any, List, Optional, Set, Tuple

from docx.text.paragraph import Paragraph
from mcp_win_stdio.word.engine.ooxml import W14_PARA_ID
from typing_extensions import TypedDict


class ParagraphRecord(TypedDict):
    part: str
    paragraph_index: int
    paragraph_id: str
    raw_para_id: Optional[str]
    id_source: str
    id_type: str
    is_persistent: bool
    is_duplicate: bool
    paragraph: Paragraph


class ParagraphRecordsResult(TypedDict):
    records: List[ParagraphRecord]
    duplicate_ids: List[str]


def get_paragraph_id(paragraph: Paragraph) -> Optional[str]:
    """Return the raw ``w14:paraId`` attribute for a paragraph, or None."""
    val = paragraph._p.get(W14_PARA_ID)
    return val.upper() if val else None


def compute_temporary_selector(part_key: str, ordinal: int, text: str) -> str:
    """Compute a non-mutating **temporary** inspection selector (NOT persistent).

    Depends on part key, ordinal position, and text prefix, so it changes when
    text or document structure changes. Use only for addressing an unmodified
    document snapshot between ``inspect_document`` and an edit call.
    """
    digest = hashlib.sha1(f"{part_key}|{ordinal}|{text[:120]}".encode("utf-8")).hexdigest()[:8].upper()
    return f"SYN-{digest}"


# Backwards-compatible alias
compute_synthetic_id = compute_temporary_selector


def build_paragraph_records(doc: Any, *, include_tables: bool = True, include_hf: bool = True) -> ParagraphRecordsResult:
    """Collect part-aware identity records for body, tables (recursive), and headers/footers
    (including tables inside headers/footers when ``include_tables=True``).

    Does NOT mutate ``doc`` XML. Returns a dict with:
    - ``records``: list of dicts with ``part``, ``paragraph_index`` (1-based within part),
      ``paragraph_id``, ``raw_para_id``, ``id_source``, ``id_type`` (``"persistent"``,
      ``"ambiguous_temporary_selector"``, or ``"temporary_selector"``),
      ``is_persistent`` (bool), ``is_duplicate`` (bool), ``paragraph``
    - ``duplicate_ids``: sorted list of raw ``w14:paraId`` values appearing more than once
    """
    from mcp_win_stdio.word.engine.text_mapping import iter_all_tables_recursive

    raw_items: List[Tuple[str, int, Paragraph]] = []

    for idx, p in enumerate(doc.paragraphs, 1):
        raw_items.append(("body", idx, p))

    if include_tables:
        for t_idx, table in enumerate(iter_all_tables_recursive(doc), 1):
            seen_cells: Set[int] = set()
            for r_idx, row in enumerate(table.rows, 1):
                for c_idx, cell in enumerate(row.cells, 1):
                    cid = id(cell._tc)
                    if cid in seen_cells:
                        continue
                    seen_cells.add(cid)
                    part_key = f"table:{t_idx}:r{r_idx}:c{c_idx}"
                    for p_idx, p in enumerate(cell.paragraphs, 1):
                        raw_items.append((part_key, p_idx, p))

    if include_hf:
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
                hf_key = f"section:{s_idx}:{kind}"
                for p_idx, p in enumerate(hf.paragraphs, 1):
                    raw_items.append((hf_key, p_idx, p))
                if include_tables:
                    for t_idx, table in enumerate(iter_all_tables_recursive(hf), 1):
                        seen_cells = set()
                        for r_idx, row in enumerate(table.rows, 1):
                            for c_idx, cell in enumerate(row.cells, 1):
                                cid = id(cell._tc)
                                if cid in seen_cells:
                                    continue
                                seen_cells.add(cid)
                                part_key = f"{hf_key}:table:{t_idx}:r{r_idx}:c{c_idx}"
                                for p_idx, p in enumerate(cell.paragraphs, 1):
                                    raw_items.append((part_key, p_idx, p))

    raw_id_counts = Counter(
        pid for _, _, p in raw_items if (pid := get_paragraph_id(p)) is not None
    )
    duplicate_ids = sorted(pid for pid, count in raw_id_counts.items() if count > 1)
    dup_set = set(duplicate_ids)

    records: List[ParagraphRecord] = []
    for part_key, p_idx, p in raw_items:
        raw_pid = get_paragraph_id(p)
        if raw_pid:
            is_dup = raw_pid in dup_set
            if is_dup:
                # Ordinal-qualified duplicate selector is NOT persistent because
                # structural edits can shift its ordinal within the part.
                resolved_id = f"{part_key}:{p_idx}:{raw_pid}"
                id_source = "duplicate_w14:paraId"
                id_type = "ambiguous_temporary_selector"
                is_persistent = False
            else:
                resolved_id = raw_pid
                id_source = "w14:paraId"
                id_type = "persistent"
                is_persistent = True
        else:
            is_dup = False
            resolved_id = compute_temporary_selector(part_key, p_idx, p.text)
            id_source = "temporary_selector"
            id_type = "temporary_selector"
            is_persistent = False
        records.append(
            {
                "part": part_key,
                "paragraph_index": p_idx,
                "paragraph_id": resolved_id,
                "raw_para_id": raw_pid,
                "id_source": id_source,
                "id_type": id_type,
                "is_persistent": is_persistent,
                "is_duplicate": is_dup,
                "paragraph": p,
            }
        )

    return {
        "records": records,
        "duplicate_ids": duplicate_ids,
    }


def _generate_para_id(seed: str, used: Set[str]) -> str:
    """Generate a deterministic, collision-free 8-char uppercase hex ``w14:paraId``."""
    attempt = 0
    while True:
        digest = hashlib.sha1(f"{seed}:{attempt}".encode("utf-8")).hexdigest()[:8].upper()
        # Per Word OOXML spec (MS-DOCX), paraId must be > 0 and < 0x80000000
        int_val = int(digest, 16) & 0x7FFFFFFF
        if int_val == 0:
            int_val = 1
        candidate = f"{int_val:08X}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        attempt += 1


def ensure_paragraph_id(paragraph: Paragraph, used: Optional[Set[str]] = None, seed: str = "") -> str:
    """Return a paragraph's ``w14:paraId``, assigning a valid unique one if missing."""
    existing = get_paragraph_id(paragraph)
    if existing and (used is None or existing not in used):
        if used is not None:
            used.add(existing)
        return existing
    if used is None:
        used = set()
    new_id = _generate_para_id(seed or paragraph.text[:40], used)
    paragraph._p.set(W14_PARA_ID, new_id)
    return new_id


def ensure_all_paragraph_ids(doc: Any) -> List[str]:
    """Ensure every top-level body paragraph has a unique ``w14:paraId``."""
    used: Set[str] = set()
    assigned: List[str] = []
    for idx, p in enumerate(doc.paragraphs, 1):
        existing = get_paragraph_id(p)
        if existing and existing not in used:
            used.add(existing)
            assigned.append(existing)
        else:
            new_id = _generate_para_id(f"body:{idx}:{p.text[:40]}", used)
            p._p.set(W14_PARA_ID, new_id)
            assigned.append(new_id)
    return assigned


def resolve_paragraph_record(
    doc: Any,
    *,
    paragraph_id: Optional[str] = None,
    paragraph_index: Optional[int] = None,
    part: Optional[str] = None,
) -> ParagraphRecord:
    """Resolve a target paragraph record across ALL supported document parts:
    body, tables (including nested tables), headers, and footers.

    Supports:
    - Exact part-qualified duplicate IDs (e.g. ``body:1:ABCD1234``, ``table:1:r1:c2:1:ABCD1234``)
    - Part-qualified IDs or selectors (e.g. ``table:1:r1:c2:ABCD1234``, ``section:1:header:SYN-12345678``)
    - Bare persistent ``w14:paraId`` (rejects ambiguous duplicates with actionable suggestions)
    - Bare temporary ``SYN-<8-hex>`` inspection selectors
    - 1-based ``paragraph_index`` within ``part`` (defaults to ``"body"`` when ``part`` is omitted)
    """
    identity = build_paragraph_records(doc, include_tables=True, include_hf=True)
    all_records: List[ParagraphRecord] = identity["records"]
    part_filter = part.strip().lower() if part else None

    if part_filter:
        scoped_records = [r for r in all_records if r["part"].lower() == part_filter]
        if not scoped_records:
            available_parts = sorted({r["part"] for r in all_records})
            raise ValueError(
                f"Document part '{part}' not found. Available parts include: {available_parts[:15]}"
            )
    else:
        scoped_records = all_records

    if paragraph_id is not None:
        raw_target = paragraph_id.strip()
        target_upper = raw_target.upper()

        # 1. Exact match against computed record paragraph_id (covers disambiguated duplicates and bare SYN-*)
        exact_matches = [
            r for r in scoped_records if r["paragraph_id"].upper() == target_upper
        ]
        if len(exact_matches) == 1:
            return exact_matches[0]
        if len(exact_matches) > 1:
            candidates = [f"{r['part']}:{r['paragraph_index']}:{r['paragraph_id']}" for r in exact_matches]
            raise ValueError(
                f"Ambiguous paragraph_id '{paragraph_id}' matched multiple paragraphs: {candidates}. "
                "Specify 'part' or use a part-qualified anchor."
            )

        # 2. Part-qualified forms: "<part>:<idx>:<id>" or "<part>:<id>"
        if ":" in raw_target:
            target_lower = raw_target.lower()
            # 2a. "<part>:<idx>:<id>"
            for r in scoped_records:
                r_part = r["part"].lower()
                if r["raw_para_id"]:
                    qualified_idx = f"{r_part}:{r['paragraph_index']}:{r['raw_para_id'].lower()}"
                    if target_lower == qualified_idx:
                        return r
                qualified_idx_syn = f"{r_part}:{r['paragraph_index']}:{r['paragraph_id'].lower()}"
                if target_lower == qualified_idx_syn:
                    return r

            # 2b. "<part>:<id>" (without ordinal)
            pq_matches: List[ParagraphRecord] = []
            for r in scoped_records:
                r_part = r["part"].lower()
                if target_lower.startswith(r_part + ":"):
                    suffix = target_lower[len(r_part) + 1 :]
                    if r["raw_para_id"] and suffix == r["raw_para_id"].lower():
                        pq_matches.append(r)
                    elif suffix == r["paragraph_id"].lower():
                        pq_matches.append(r)
            if len(pq_matches) == 1:
                return pq_matches[0]
            if len(pq_matches) > 1:
                candidates = [
                    f"{r['part']}:{r['paragraph_index']}:{r['raw_para_id'] or r['paragraph_id']}"
                    for r in pq_matches
                ]
                raise ValueError(
                    f"Ambiguous part-qualified paragraph_id '{paragraph_id}' matched multiple paragraphs: "
                    f"{candidates}. Include the 1-based paragraph ordinal (<part>:<idx>:<id>)."
                )

        # 3. Bare raw w14:paraId match (detecting duplicates across all scoped parts!)
        raw_matches = [
            r for r in scoped_records if r["raw_para_id"] and r["raw_para_id"].upper() == target_upper
        ]
        if len(raw_matches) > 1:
            candidates = [f"{r['part']}:{r['paragraph_index']}:{r['raw_para_id']}" for r in raw_matches]
            raise ValueError(
                f"Ambiguous duplicate paragraph_id '{paragraph_id}' found at {candidates}. "
                "Use a part-qualified anchor (e.g., 'body:<idx>:<id>' or 'table:1:r1:c1:<idx>:<id>')."
            )
        if len(raw_matches) == 1:
            return raw_matches[0]

        # 4. Actionable error depending on whether caller used a temporary selector or persistent ID
        if target_upper.startswith("SYN-") or ":SYN-" in target_upper:
            raise ValueError(
                f"Temporary selector '{paragraph_id}' did not match any paragraph. "
                "SYN-* selectors are non-persistent and become invalid after edits or insertions/deletions. "
                "Re-run inspect_document to retrieve fresh selectors or use persistent w14:paraId anchors."
            )

        scope_hint = f"part '{part}'" if part_filter else "any supported document part"
        raise ValueError(
            f"Paragraph with paragraph_id '{paragraph_id}' not found in {scope_hint}. "
            "Call inspect_document to retrieve current paragraph IDs."
        )

    if paragraph_index is not None:
        target_part = part_filter or "body"
        part_records = [r for r in all_records if r["part"].lower() == target_part]
        if not part_records:
            raise ValueError(f"Document part '{target_part}' not found or contains no paragraphs.")
        if paragraph_index < 1 or paragraph_index > len(part_records):
            raise ValueError(
                f"Invalid paragraph_index {paragraph_index} for part '{target_part}'. "
                f"Part has {len(part_records)} paragraphs (1-indexed)."
            )
        return part_records[paragraph_index - 1]

    raise ValueError("Provide either 'paragraph_id' (preferred) or 1-based 'paragraph_index'.")


def resolve_paragraph(
    doc: Any,
    *,
    paragraph_id: Optional[str] = None,
    paragraph_index: Optional[int] = None,
    part: Optional[str] = None,
) -> Tuple[int, Paragraph]:
    """Resolve a target paragraph across all supported parts and return ``(index, Paragraph)``."""
    rec = resolve_paragraph_record(
        doc,
        paragraph_id=paragraph_id,
        paragraph_index=paragraph_index,
        part=part,
    )
    return rec["paragraph_index"], rec["paragraph"]
