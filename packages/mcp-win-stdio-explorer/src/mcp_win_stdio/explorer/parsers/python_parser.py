"""Python AST-based symbol parser adapter using the standard library ``ast`` module."""

from __future__ import annotations

import ast
import io
import tokenize
from pathlib import Path
from typing import FrozenSet, List, Optional, Set, Tuple

from mcp_win_stdio.explorer.parsers import SymbolMatch, normalize_line_endings


def _build_line_offsets(source: str) -> List[int]:
    """Return 0-based character offset where each 1-indexed line starts."""
    offsets = [0]
    for line in source.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets


def _utf8_col_to_char_offset(line_text: str, utf8_col: int) -> int:
    """Convert Python AST's UTF-8 byte column offset to a character index."""
    if utf8_col <= 0:
        return 0
    return len(line_text.encode("utf-8")[:utf8_col].decode("utf-8", errors="ignore"))


def _is_property_decorator(dec: ast.expr) -> bool:
    if isinstance(dec, ast.Name) and dec.id == "property":
        return True
    if isinstance(dec, ast.Attribute) and dec.attr in {"setter", "deleter", "getter"}:
        return True
    return False


def _parent_matches(parent_chain: List[str], requested_parent: Optional[str]) -> bool:
    if requested_parent is None:
        return True
    if not parent_chain:
        return False
    full_path = ".".join(parent_chain)
    return parent_chain[-1] == requested_parent or full_path == requested_parent


def _extract_node_span(
    source: str,
    lines: List[str],
    line_offsets: List[int],
    node: ast.stmt,
    include_decorators: bool,
) -> Tuple[int, int, int, int, str, bool]:
    """Return (start_offset, end_offset, start_line, end_line, indent, has_decorators)."""
    decorators = getattr(node, "decorator_list", None) or []
    has_decorators = bool(decorators)

    if include_decorators and has_decorators:
        start_line = int(decorators[0].lineno)
        start_col_bytes = int(decorators[0].col_offset)
        # Include the '@' character; in Python AST decorator col_offset points
        # at the expression after '@', so walk back to line start if whitespace only.
        line_start = line_offsets[start_line - 1]
        line_text = lines[start_line - 1]
        stripped_prefix = line_text.lstrip(" \t")
        if stripped_prefix.startswith("@"):
            indent = line_text[: len(line_text) - len(stripped_prefix)]
            start_offset = line_start + len(indent)
        else:
            char_col = _utf8_col_to_char_offset(line_text, start_col_bytes)
            start_offset = line_start + char_col
            indent = line_text[: len(line_text) - len(line_text.lstrip(" \t"))]
    else:
        start_line = node.lineno
        start_col_bytes = node.col_offset
        line_start = line_offsets[start_line - 1]
        line_text = lines[start_line - 1]
        char_col = _utf8_col_to_char_offset(line_text, start_col_bytes)
        indent = line_text[:char_col] if line_text[:char_col].strip() == "" else line_text[: len(line_text) - len(line_text.lstrip(" \t"))]
        start_offset = line_start + char_col

    end_line = node.end_lineno or start_line
    end_col_bytes = node.end_col_offset or 0
    end_line_start = line_offsets[end_line - 1]
    end_line_text = lines[end_line - 1]
    end_char_col = _utf8_col_to_char_offset(end_line_text, end_col_bytes)
    end_offset = end_line_start + end_char_col

    return start_offset, end_offset, start_line, end_line, indent, has_decorators


def _string_interior_lines(source: str) -> Set[int]:
    """Return 1-indexed line numbers that are continuation lines inside multiline string literals."""
    interior: Set[int] = set()
    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type == tokenize.STRING:
                s_line = tok.start[0]
                e_line = tok.end[0]
                if e_line > s_line:
                    for ln in range(s_line + 1, e_line + 1):
                        interior.add(ln)
    except tokenize.TokenError:
        pass
    return interior


class PythonSymbolAdapter:
    """Symbol parser adapter for Python files using stdlib ``ast``."""

    language: str = "python"
    extensions: FrozenSet[str] = frozenset({".py", ".pyw"})

    def find_symbols(
        self,
        source: str,
        file_path: Path,
        symbol_name: str,
        symbol_type: str = "any",
        parent: Optional[str] = None,
        include_decorators: bool = True,
    ) -> List[SymbolMatch]:
        tree = ast.parse(source, filename=str(file_path))
        lines = source.splitlines(keepends=True)
        if not lines:
            return []
        line_offsets = _build_line_offsets(source)
        matches: List[SymbolMatch] = []

        def _visit_body(body: List[ast.stmt], parent_chain: List[str], in_class: bool) -> None:
            parent_str = ".".join(parent_chain) if parent_chain else None
            for node in body:
                if isinstance(node, ast.ClassDef):
                    if (
                        node.name == symbol_name
                        and symbol_type in ("any", "class")
                        and _parent_matches(parent_chain, parent)
                    ):
                        s_off, e_off, s_ln, e_ln, indent, has_dec = _extract_node_span(
                            source, lines, line_offsets, node, include_decorators
                        )
                        matches.append(
                            SymbolMatch(
                                name=node.name,
                                symbol_type="class",
                                parent=parent_str,
                                start_offset=s_off,
                                end_offset=e_off,
                                start_line=s_ln,
                                end_line=e_ln,
                                indent=indent,
                                has_decorators=has_dec,
                                language=self.language,
                            )
                        )
                    _visit_body(node.body, [*parent_chain, node.name], in_class=True)

                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    is_prop = in_class and any(_is_property_decorator(d) for d in node.decorator_list)
                    actual_type = "property" if is_prop else ("method" if in_class else "function")
                    type_ok = (
                        symbol_type == "any"
                        or symbol_type == actual_type
                        or (is_prop and symbol_type == "method")
                    )
                    if node.name == symbol_name and type_ok and _parent_matches(parent_chain, parent):
                        s_off, e_off, s_ln, e_ln, indent, has_dec = _extract_node_span(
                            source, lines, line_offsets, node, include_decorators
                        )
                        matches.append(
                            SymbolMatch(
                                name=node.name,
                                symbol_type=actual_type,
                                parent=parent_str,
                                start_offset=s_off,
                                end_offset=e_off,
                                start_line=s_ln,
                                end_line=e_ln,
                                indent=indent,
                                has_decorators=has_dec,
                                language=self.language,
                            )
                        )
                    _visit_body(node.body, [*parent_chain, node.name], in_class=False)

                elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                    actual_type = "property" if in_class and symbol_type == "property" else "variable"
                    if (
                        node.target.id == symbol_name
                        and symbol_type in ("any", actual_type)
                        and _parent_matches(parent_chain, parent)
                    ):
                        s_off, e_off, s_ln, e_ln, indent, has_dec = _extract_node_span(
                            source, lines, line_offsets, node, include_decorators
                        )
                        matches.append(
                            SymbolMatch(
                                name=node.target.id,
                                symbol_type="variable",
                                parent=parent_str,
                                start_offset=s_off,
                                end_offset=e_off,
                                start_line=s_ln,
                                end_line=e_ln,
                                indent=indent,
                                has_decorators=has_dec,
                                language=self.language,
                            )
                        )

                elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    if (
                        node.targets[0].id == symbol_name
                        and symbol_type in ("any", "variable")
                        and _parent_matches(parent_chain, parent)
                    ):
                        s_off, e_off, s_ln, e_ln, indent, has_dec = _extract_node_span(
                            source, lines, line_offsets, node, include_decorators
                        )
                        matches.append(
                            SymbolMatch(
                                name=node.targets[0].id,
                                symbol_type="variable",
                                parent=parent_str,
                                start_offset=s_off,
                                end_offset=e_off,
                                start_line=s_ln,
                                end_line=e_ln,
                                indent=indent,
                                has_decorators=has_dec,
                                language=self.language,
                            )
                        )

        _visit_body(tree.body, [], in_class=False)
        return matches

    def validate_syntax(self, source: str, file_path: Path) -> Optional[str]:
        try:
            ast.parse(source, filename=str(file_path))
            return None
        except SyntaxError as exc:
            return f"Python SyntaxError at line {exc.lineno}, col {exc.offset}: {exc.msg}"

    def format_replacement(
        self,
        new_code: str,
        target_indent: str,
        line_ending: str,
    ) -> str:
        """Conservatively align indentation of ``new_code`` without corrupting multiline strings."""
        code = normalize_line_endings(new_code, line_ending)
        if not code.strip():
            return code

        # Split using normalized line endings so continuation checks stay exact.
        lines = code.splitlines(keepends=True)
        # Find first non-empty line's indentation.
        first_idx = 0
        for idx, line in enumerate(lines):
            if line.strip():
                first_idx = idx
                break
        first_line = lines[first_idx]
        first_indent = first_line[: len(first_line) - len(first_line.lstrip(" \t"))]

        # If caller already matched target_indent (or target is top-level col 0),
        # keep code verbatim. Note: first line's indent is NOT inserted twice
        # because start_offset is at the start of the declaration (after indent).
        interior_lines = _string_interior_lines(code)
        out_lines: List[str] = []

        for idx, line in enumerate(lines):
            line_no = idx + 1
            if not line.strip():
                # Preserve blank lines without adding trailing whitespace.
                out_lines.append(line)
                continue

            if line_no in interior_lines:
                # Never alter continuation lines inside triple-quoted strings.
                out_lines.append(line)
                continue

            if first_indent and line.startswith(first_indent):
                stripped_line = line[len(first_indent) :]
            else:
                stripped_line = line

            if idx == first_idx:
                # start_offset already sits after target_indent on the declaration line.
                out_lines.append(stripped_line)
            else:
                out_lines.append(target_indent + stripped_line)

        return "".join(out_lines)
