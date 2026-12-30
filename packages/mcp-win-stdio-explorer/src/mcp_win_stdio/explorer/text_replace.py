"""Offset-preserving text replacement engine for Explorer's replace_text tool."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from mcp_win_stdio.explorer.shared.atomic_write import atomic_write_text, check_write_mode
from mcp_win_stdio.explorer.shared.diff import make_unified_diff
from mcp_win_stdio.explorer.shared.file_discovery import discover_files, read_text_preserve_eol
from typing_extensions import TypedDict


class _FileReplacePlan(TypedDict):
    path: Path
    content: str
    new_content: str
    encoding: str
    line_ending: str
    match_count: int
    diff: str


def _is_word_char(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def build_text_pattern(
    find: str,
    case_sensitive: bool = True,
    whole_word: bool = False,
    flexible_whitespace: bool = True,
) -> re.Pattern[str]:
    """Compile a regex that matches ``find`` while preserving original offsets.

    - When ``flexible_whitespace=True``, runs of whitespace in ``find`` match
      any run of whitespace (including newlines and indentation) across lines.
    - When ``whole_word=True``, word boundaries are added only at edges that are
      word characters, so sentence matching ending in punctuation still works.
    """
    if flexible_whitespace:
        parts = re.split(r"(\s+)", find)
        pattern_parts: List[str] = []
        for part in parts:
            if not part:
                continue
            if part.isspace():
                pattern_parts.append(r"\s+")
            else:
                pattern_parts.append(re.escape(part))
        body = "".join(pattern_parts)
    else:
        body = re.escape(find)

    if whole_word and find:
        if _is_word_char(find[0]):
            body = r"(?<!\w)" + body
        if _is_word_char(find[-1]):
            body = body + r"(?!\w)"

    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(body, flags)


def _apply_spans_literal(
    content: str,
    spans: Sequence[Tuple[int, int]],
    replacement: str,
) -> str:
    """Replace exact character spans with a literal replacement string.

    Avoids ``re.sub`` backslash interpretation and preserves every character
    outside matched spans verbatim.
    """
    if not spans:
        return content
    chunks: List[str] = []
    cursor = 0
    for start, end in spans:
        chunks.append(content[cursor:start])
        chunks.append(replacement)
        cursor = end
    chunks.append(content[cursor:])
    return "".join(chunks)


def execute_replace_text(
    search_path: str,
    find: str,
    replace: str,
    file_patterns: Optional[List[str]] = None,
    exclude_patterns: Optional[List[str]] = None,
    case_sensitive: bool = True,
    whole_word: bool = False,
    flexible_whitespace: bool = True,
    dry_run: bool = True,
    expected_count: Optional[int] = None,
    max_files: int = 50,
) -> Dict[str, Any]:
    """Search and replace text across a file or directory using exact offset mapping."""
    if not dry_run:
        mode_err = check_write_mode()
        if mode_err is not None:
            return mode_err

    if not find:
        return {"error": "'find' string cannot be empty."}

    if expected_count is not None and expected_count < 0:
        return {"error": "'expected_count' must be non-negative or None."}

    safe_max_files = max(1, max_files)

    from mcp_win_stdio.explorer.shared.path_guard import check_explorer_path

    guarded_path, path_err = check_explorer_path(search_path, label="search_path")
    if path_err or guarded_path is None:
        return path_err or {"error": "Invalid search_path."}

    files, disc_err, limit_reached = discover_files(
        search_path=str(guarded_path),
        file_patterns=file_patterns,
        exclude_patterns=exclude_patterns,
        max_files=safe_max_files,
        respect_gitignore=True,
    )
    if disc_err:
        return {"error": disc_err}

    pattern = build_text_pattern(
        find=find,
        case_sensitive=case_sensitive,
        whole_word=whole_word,
        flexible_whitespace=flexible_whitespace,
    )

    # Phase 1: Scan and compute plans without writing anything.
    plans: List[_FileReplacePlan] = []
    total_matches = 0
    scan_errors: List[Dict[str, str]] = []

    for fp in files:
        try:
            content, encoding, line_ending = read_text_preserve_eol(fp)
        except Exception as exc:
            scan_errors.append({"file_path": str(fp), "error": str(exc)})
            continue

        spans = [(m.start(), m.end()) for m in pattern.finditer(content)]
        if not spans:
            continue

        match_count = len(spans)
        total_matches += match_count
        new_content = _apply_spans_literal(content, spans, replace)
        diff = make_unified_diff(content, new_content, fp)
        plans.append(
            {
                "path": fp,
                "content": content,
                "new_content": new_content,
                "encoding": encoding,
                "line_ending": line_ending,
                "match_count": match_count,
                "diff": diff,
            }
        )

    # Abort before any write if scan was incomplete (unreadable files or truncated
    # discovery when expected_count requires knowing the full workspace total).
    if scan_errors or (expected_count is not None and limit_reached):
        if scan_errors and expected_count is not None and limit_reached:
            reason = (
                f"Incomplete scan: {len(scan_errors)} file(s) failed to read and "
                f"file discovery stopped at max_files={safe_max_files}. "
                "Cannot establish total match count. No files were modified."
            )
        elif scan_errors:
            reason = (
                f"Incomplete scan: {len(scan_errors)} file(s) failed to read. "
                "Cannot establish total match count. No files were modified."
            )
        else:
            reason = (
                f"Incomplete scan: file discovery reached max_files={safe_max_files} "
                "with more eligible files remaining. Cannot validate expected_count "
                "across the entire search path. No files were modified."
            )
        return {
            "error": reason,
            "reason": reason,
            "dry_run": dry_run,
            "expected_count": expected_count,
            "known_match_count": total_matches,
            "total_matches": total_matches,
            "files_scanned": len(files),
            "files_inspected": len(files) - len(scan_errors),
            "files_failed": scan_errors,
            "files_matched": len(plans),
            "files_modified": 0,
            "limit_reached": limit_reached,
            "files": [
                {
                    "file_path": str(plan["path"]),
                    "match_count": plan["match_count"],
                    "status": "aborted_incomplete_scan",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                }
                for plan in plans
            ],
            "errors": scan_errors,
        }

    # Validate total expected_count across all eligible files before any write.
    if expected_count is not None and total_matches != expected_count:
        return {
            "error": (
                f"Expected {expected_count} total match(es), found {total_matches} "
                f"across {len(plans)} file(s). No files were modified."
            ),
            "dry_run": dry_run,
            "expected_count": expected_count,
            "actual_count": total_matches,
            "total_matches": total_matches,
            "files_scanned": len(files),
            "files_matched": len(plans),
            "files_modified": 0,
            "limit_reached": limit_reached,
            "files": [
                {
                    "file_path": str(plan["path"]),
                    "match_count": plan["match_count"],
                    "status": "aborted_count_mismatch",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                }
                for plan in plans
            ],
            "errors": scan_errors,
        }

    # Phase 2: Preview or atomically apply writes.
    results: List[Dict[str, Any]] = []
    files_modified = 0
    write_errors = list(scan_errors)

    for plan in plans:
        fp = plan["path"]
        if dry_run:
            results.append(
                {
                    "file_path": str(fp),
                    "match_count": plan["match_count"],
                    "status": "would_replace",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "diff": plan["diff"],
                }
            )
            continue

        try:
            atomic_write_text(fp, plan["new_content"], encoding=plan["encoding"])
            files_modified += 1
            results.append(
                {
                    "file_path": str(fp),
                    "match_count": plan["match_count"],
                    "status": "replaced",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "diff": plan["diff"],
                }
            )
        except Exception as exc:
            err_msg = str(exc)
            write_errors.append({"file_path": str(fp), "error": err_msg})
            results.append(
                {
                    "file_path": str(fp),
                    "match_count": plan["match_count"],
                    "status": "error",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "error": err_msg,
                }
            )

    return {
        "success": len(write_errors) == 0,
        "dry_run": dry_run,
        "search_path": str(Path(search_path).resolve()),
        "files_scanned": len(files),
        "files_matched": len(plans),
        "files_modified": files_modified,
        "total_matches": total_matches,
        "limit_reached": limit_reached,
        "files": results,
        "errors": write_errors,
    }
