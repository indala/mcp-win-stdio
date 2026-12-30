"""
OOXML package integrity validator.

Verifies that a ``.docx`` / ``.docm`` / ``.dotx`` archive is a valid ZIP,
all XML/RELS parts are well-formed, ``[Content_Types].xml`` exists, and
internal relationship targets resolve to existing archive entries.
"""

from __future__ import annotations

import posixpath
import zipfile
from typing import List

from lxml import etree
from mcp_win_stdio.word.engine.ooxml import REL_NS
from typing_extensions import TypedDict


class DocxValidationResult(TypedDict):
    valid: bool
    errors: List[str]
    warnings: List[str]
    parts_checked: int


def _resolve_rel_target(rels_path: str, target: str) -> str:
    """Resolve a relative OOXML relationship target to a normalized ZIP path."""
    if target.startswith("/"):
        return target.lstrip("/")
    # e.g., rels_path = "word/_rels/document.xml.rels" -> base = "word"
    rels_dir = posixpath.dirname(rels_path)
    if rels_dir.endswith("/_rels"):
        base_dir = rels_dir[: -len("/_rels")]
    elif rels_dir == "_rels":
        base_dir = ""
    else:
        base_dir = rels_dir
    return posixpath.normpath(posixpath.join(base_dir, target))


def validate_docx_package(file_path: str) -> DocxValidationResult:
    """Validate structural and relationship integrity of an OOXML Word package.

    Returns a dict with ``valid`` (bool), ``errors`` (list[str]), ``warnings``
    (list[str]), and ``parts_checked`` (int).
    """
    errors: List[str] = []
    warnings: List[str] = []
    parts_checked = 0

    if not zipfile.is_zipfile(file_path):
        return {
            "valid": False,
            "errors": [f"File is not a valid ZIP/OOXML package: {file_path}"],
            "warnings": [],
            "parts_checked": 0,
        }

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names:
                errors.append("Missing required [Content_Types].xml part.")
            if "word/document.xml" not in names:
                errors.append("Missing required word/document.xml part.")

            for name in sorted(names):
                if name.endswith(".xml") or name.endswith(".rels"):
                    parts_checked += 1
                    try:
                        data = zf.read(name)
                        root = etree.fromstring(data)
                    except etree.XMLSyntaxError as exc:
                        errors.append(f"Malformed XML in '{name}': {exc}")
                        continue

                    if name.endswith(".rels"):
                        for rel in root.findall(f"{{{REL_NS}}}Relationship"):
                            target_mode = (rel.get("TargetMode") or "").strip().lower()
                            target = rel.get("Target") or ""
                            if target_mode == "external" or not target:
                                continue
                            # Strip any fragment identifier
                            clean_target = target.split("#", 1)[0]
                            if not clean_target:
                                continue
                            resolved = _resolve_rel_target(name, clean_target)
                            if resolved not in names:
                                errors.append(
                                    f"Broken relationship in '{name}' (Id={rel.get('Id', '')}): "
                                    f"target '{target}' resolved to missing part '{resolved}'."
                                )
    except zipfile.BadZipFile as exc:
        errors.append(f"Corrupt ZIP archive: {exc}")
    except Exception as exc:
        errors.append(f"Unexpected validation error: {exc}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "parts_checked": parts_checked,
    }
