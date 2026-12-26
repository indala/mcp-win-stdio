"""Unified diff helpers for Explorer editing tools."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Union


def make_unified_diff(
    old_text: str,
    new_text: str,
    file_path: Union[str, Path],
    context_lines: int = 3,
) -> str:
    """Build a unified diff string comparing old_text and new_text."""
    path_str = str(file_path)
    diff_lines = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=path_str,
        tofile=path_str,
        n=context_lines,
    )
    return "".join(diff_lines)
