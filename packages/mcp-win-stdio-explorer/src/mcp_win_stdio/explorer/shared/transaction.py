"""Multi-file transactional write and rollback service for Explorer tools."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .atomic_write import atomic_write_text


def apply_file_writes_transactionally(
    writes: Dict[Path, Tuple[str, str]],
) -> Optional[str]:
    """Write multiple files atomically with best-effort rollback on any failure.

    Args:
        writes: Mapping of target Path -> (new_content, encoding).

    Returns:
        None on success, or an error message string after rolling back written files.
    """
    backups: List[Tuple[Path, Optional[bytes]]] = []
    try:
        for target in writes:
            raw = target.read_bytes() if target.exists() and target.is_file() else None
            backups.append((target, raw))
        for target, (new_content, enc) in writes.items():
            atomic_write_text(target, new_content, encoding=enc)
        return None
    except Exception as exc:
        # Roll back every file that was backed up.
        for target, raw in reversed(backups):
            try:
                if raw is None:
                    if target.exists():
                        target.unlink()
                else:
                    target.write_bytes(raw)
            except OSError:
                pass
        return f"Transaction failed and rolled back: {exc}"


def rollback_moves(moved_pairs: List[Tuple[Path, Path]]) -> None:
    """Undo completed filesystem moves in reverse order."""
    for src, dst in reversed(moved_pairs):
        try:
            if dst.exists() and not src.exists():
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
        except OSError:
            pass
