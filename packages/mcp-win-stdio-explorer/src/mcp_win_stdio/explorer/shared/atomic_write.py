"""Atomic file writing and fail-closed write-mode guard helpers for Explorer tools."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, Optional


def check_write_mode() -> Optional[Dict[str, Any]]:
    """Verify workspace/system mode permits edits using fail-closed semantics.

    - ``read_write`` → returns ``None`` (permit writing).
    - ``read_only`` → returns error payload (reject writing).
    - Any load failure or unknown mode → returns error payload (reject writing).
    """
    try:
        from mcp_win_stdio.core.config import get_effective_mode

        mode = get_effective_mode()
    except Exception as exc:
        return {
            "error": True,
            "message": (
                "File editing denied: unable to verify system/workspace write mode "
                f"(fail-closed policy): {exc}"
            ),
        }

    if mode == "read_write":
        return None
    if mode == "read_only":
        return {
            "error": True,
            "message": (
                "File editing is disabled because system/workspace configuration "
                "is set to read-only (mode='read_only'). Run "
                "'mws config set mode read_write' to permit edits."
            ),
        }
    return {
        "error": True,
        "message": (
            f"File editing denied: unrecognized write mode {mode!r} "
            "(expected 'read_write' or 'read_only'; fail-closed policy)."
        ),
    }


def atomic_write_text(
    path: Path,
    content: str,
    encoding: str = "utf-8",
) -> None:
    """Write text atomically to path using a same-directory temp file and os.replace.

    Preserves exact line endings in ``content`` (uses ``newline=""``) and cleans up
    the temporary file on failure.
    """
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=str(parent),
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            shutil.copymode(path, tmp_path)
        except OSError:
            pass
        # Re-verify path containment right before replacing (mitigates replacement races)
        from .path_guard import validate_explorer_path

        validate_explorer_path(path, allow_nonexistent=True, reject_reparse_target=True, label="write target")
        os.replace(tmp_path, path)
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise
