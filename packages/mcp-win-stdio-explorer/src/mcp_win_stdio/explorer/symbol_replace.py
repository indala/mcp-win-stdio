"""AST/structural symbol replacement orchestrator for Explorer's replace_symbol tool."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from mcp_win_stdio.explorer.parsers import (
    VALID_SYMBOL_TYPES,
    SymbolMatch,
    SymbolParserAdapter,
    get_adapters,
    get_parser_for_path,
)
from mcp_win_stdio.explorer.shared.atomic_write import atomic_write_text, check_write_mode
from mcp_win_stdio.explorer.shared.diff import make_unified_diff
from mcp_win_stdio.explorer.shared.file_discovery import discover_files, read_text_preserve_eol
from typing_extensions import TypedDict


class _FileSymbolPlan(TypedDict):
    path: Path
    adapter: SymbolParserAdapter
    matches: List[SymbolMatch]
    encoding: str
    line_ending: str
    new_content: str
    diff: str


def _apply_symbol_replacements(
    content: str,
    matches: List[SymbolMatch],
    adapter: SymbolParserAdapter,
    new_code: str,
    line_ending: str,
) -> Tuple[str, Optional[str]]:
    """Apply non-overlapping symbol span replacements in reverse offset order."""
    ordered = sorted(matches, key=lambda m: (m.start_offset, m.end_offset), reverse=True)
    # Reject overlapping spans (e.g. parent + nested symbol with same name).
    for idx in range(len(ordered) - 1):
        later = ordered[idx]
        earlier = ordered[idx + 1]
        if earlier.end_offset > later.start_offset:
            return "", (
                f"Overlapping symbol matches detected for '{earlier.name}' "
                f"(lines {earlier.start_line}-{earlier.end_line} and "
                f"{later.start_line}-{later.end_line}). Narrow with 'parent' or 'symbol_type'."
            )

    updated = content
    for match in ordered:
        formatted = adapter.format_replacement(new_code, match.indent, line_ending)
        updated = updated[: match.start_offset] + formatted + updated[match.end_offset :]

    return updated, None


def _match_to_dict(match: SymbolMatch) -> Dict[str, Any]:
    return {
        "name": match.name,
        "symbol_type": match.symbol_type,
        "parent": match.parent,
        "start_line": match.start_line,
        "end_line": match.end_line,
        "has_decorators": match.has_decorators,
        "language": match.language,
    }


def execute_replace_symbol(
    search_path: str,
    symbol_name: str,
    new_code: str,
    symbol_type: str = "any",
    parent: Optional[str] = None,
    file_patterns: Optional[List[str]] = None,
    exclude_patterns: Optional[List[str]] = None,
    include_decorators: bool = True,
    dry_run: bool = True,
    expected_count: Optional[int] = 1,
    max_files: int = 200,
) -> Dict[str, Any]:
    """Locate and safely replace a symbol declaration across a file or directory."""
    if not dry_run:
        mode_err = check_write_mode()
        if mode_err is not None:
            return mode_err

    if not symbol_name:
        return {"error": "'symbol_name' cannot be empty."}

    if symbol_type not in VALID_SYMBOL_TYPES:
        allowed = ", ".join(sorted(VALID_SYMBOL_TYPES))
        return {"error": f"Invalid symbol_type '{symbol_type}'. Allowed values: {allowed}."}

    if expected_count is not None and expected_count < 0:
        return {"error": "'expected_count' must be non-negative or None."}

    safe_max_files = max(1, max_files)

    from mcp_win_stdio.explorer.shared.path_guard import check_explorer_path

    guarded_path, path_err = check_explorer_path(search_path, label="search_path")
    if path_err or guarded_path is None:
        return path_err or {"error": "Invalid search_path."}

    supported_exts = sorted({ext for adapter in get_adapters() for ext in adapter.extensions})

    files, disc_err, limit_reached = discover_files(
        search_path=str(guarded_path),
        file_patterns=file_patterns,
        exclude_patterns=exclude_patterns,
        max_files=safe_max_files,
        respect_gitignore=True,
        extensions=supported_exts,
    )
    if disc_err:
        return {"error": disc_err}

    # Filter to files that have a registered parser adapter.
    supported_files: List[Tuple[Path, SymbolParserAdapter]] = []
    for fp in files:
        adapter = get_parser_for_path(fp)
        if adapter is not None:
            supported_files.append((fp, adapter))

    if not supported_files:
        return {
            "error": (
                "No supported source files found for symbol replacement "
                "(supported: Python .py/.pyw, TypeScript/JavaScript .ts/.tsx/.mts/.cts/.js/.jsx/.mjs/.cjs)."
            ),
            "search_path": str(Path(search_path).resolve()),
            "files_scanned": len(files),
            "limit_reached": limit_reached,
        }

    # Phase 1: Parse, locate matching symbols, build replacements, validate resulting syntax.
    plans: List[_FileSymbolPlan] = []
    parse_errors: List[Dict[str, str]] = []
    total_matches = 0

    for fp, adapter in supported_files:
        try:
            content, encoding, line_ending = read_text_preserve_eol(fp)
        except Exception as exc:
            parse_errors.append({"file_path": str(fp), "error": str(exc)})
            continue

        try:
            matches = adapter.find_symbols(
                source=content,
                file_path=fp,
                symbol_name=symbol_name,
                symbol_type=symbol_type,
                parent=parent,
                include_decorators=include_decorators,
            )
        except Exception as exc:
            parse_errors.append({"file_path": str(fp), "error": str(exc)})
            continue

        if not matches:
            continue

        new_content, overlap_err = _apply_symbol_replacements(
            content=content,
            matches=matches,
            adapter=adapter,
            new_code=new_code,
            line_ending=line_ending,
        )
        if overlap_err is not None:
            return {
                "error": overlap_err,
                "file_path": str(fp),
                "dry_run": dry_run,
                "matches": [_match_to_dict(m) for m in matches],
            }

        syntax_err = adapter.validate_syntax(new_content, fp)
        if syntax_err is not None:
            return {
                "error": f"Replacement rejected because resulting file has invalid syntax: {syntax_err}",
                "file_path": str(fp),
                "dry_run": dry_run,
                "matches": [_match_to_dict(m) for m in matches],
            }

        total_matches += len(matches)
        diff = make_unified_diff(content, new_content, fp)
        plans.append(
            {
                "path": fp,
                "adapter": adapter,
                "matches": matches,
                "encoding": encoding,
                "line_ending": line_ending,
                "new_content": new_content,
                "diff": diff,
            }
        )

    # Abort before any write if inspection was incomplete (read/parse errors or truncated
    # discovery when expected_count requires knowing the full total).
    if parse_errors or (expected_count is not None and limit_reached):
        if parse_errors and expected_count is not None and limit_reached:
            reason = (
                f"Incomplete scan: {len(parse_errors)} file(s) failed to read/parse and "
                f"file discovery stopped at max_files={safe_max_files}. "
                "Cannot establish total match count. No files were modified."
            )
        elif parse_errors:
            reason = (
                f"Incomplete scan: {len(parse_errors)} file(s) failed to read/parse. "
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
            "symbol_name": symbol_name,
            "symbol_type": symbol_type,
            "parent": parent,
            "expected_count": expected_count,
            "known_match_count": total_matches,
            "total_matches": total_matches,
            "files_scanned": len(supported_files),
            "files_inspected": len(supported_files) - len(parse_errors),
            "files_failed": parse_errors,
            "files_matched": len(plans),
            "files_modified": 0,
            "limit_reached": limit_reached,
            "files": [
                {
                    "file_path": str(plan["path"]),
                    "match_count": len(plan["matches"]),
                    "status": "aborted_incomplete_scan",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "matches": [_match_to_dict(m) for m in plan["matches"]],
                }
                for plan in plans
            ],
            "errors": parse_errors,
        }

    # Validate expected_count across all eligible files before modifying anything.
    if expected_count is not None and total_matches != expected_count:
        return {
            "error": (
                f"Expected {expected_count} matching symbol(s) for '{symbol_name}', "
                f"found {total_matches} across {len(plans)} file(s). No files were modified."
            ),
            "dry_run": dry_run,
            "symbol_name": symbol_name,
            "symbol_type": symbol_type,
            "parent": parent,
            "expected_count": expected_count,
            "actual_count": total_matches,
            "total_matches": total_matches,
            "files_scanned": len(supported_files),
            "files_matched": len(plans),
            "files_modified": 0,
            "files": [
                {
                    "file_path": str(plan["path"]),
                    "match_count": len(plan["matches"]),
                    "status": "aborted_count_mismatch",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "matches": [_match_to_dict(m) for m in plan["matches"]],
                }
                for plan in plans
            ],
            "errors": parse_errors,
        }

    # Phase 2: Preview or atomically write.
    results: List[Dict[str, Any]] = []
    files_modified = 0
    write_errors = list(parse_errors)

    for plan in plans:
        fp = plan["path"]
        match_dicts = [_match_to_dict(m) for m in plan["matches"]]
        if dry_run:
            results.append(
                {
                    "file_path": str(fp),
                    "match_count": len(plan["matches"]),
                    "status": "would_replace",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "matches": match_dicts,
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
                    "match_count": len(plan["matches"]),
                    "status": "replaced",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "matches": match_dicts,
                    "diff": plan["diff"],
                }
            )
        except Exception as exc:
            err_msg = str(exc)
            write_errors.append({"file_path": str(fp), "error": err_msg})
            results.append(
                {
                    "file_path": str(fp),
                    "match_count": len(plan["matches"]),
                    "status": "error",
                    "encoding": plan["encoding"],
                    "line_ending": plan["line_ending"],
                    "matches": match_dicts,
                    "error": err_msg,
                }
            )

    return {
        "success": len(write_errors) == 0,
        "dry_run": dry_run,
        "search_path": str(Path(search_path).resolve()),
        "symbol_name": symbol_name,
        "symbol_type": symbol_type,
        "parent": parent,
        "files_scanned": len(supported_files),
        "files_matched": len(plans),
        "files_modified": files_modified,
        "total_matches": total_matches,
        "files": results,
        "errors": write_errors,
    }
