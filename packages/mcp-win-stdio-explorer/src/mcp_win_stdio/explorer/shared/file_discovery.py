"""File discovery and EOL/encoding-preserving reading for Explorer tools."""

from __future__ import annotations

import fnmatch
import os
import stat
from pathlib import Path
from typing import List, Optional, Sequence, Tuple, Union

import pathspec

DEFAULT_EXCLUDE_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".next",
        ".nuxt",
        "dist",
        "build",
        "out",
        ".output",
        "target",
        "bin",
        "obj",
        "__pycache__",
        ".venv",
        "venv",
        "env",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".cache",
        "coverage",
        ".turbo",
        ".parcel-cache",
    }
)

_BINARY_EXTENSIONS = frozenset(
    {
        ".exe", ".dll", ".so", ".dylib", ".bin", ".iso", ".img",
        ".zip", ".tar", ".gz", ".7z", ".rar", ".bz2", ".xz",
        ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tiff",
        ".mp3", ".wav", ".flac", ".ogg", ".aac",
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm",
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
        ".pyc", ".pyo", ".pyd", ".class", ".jar", ".war",
        ".ttf", ".otf", ".woff", ".woff2", ".eot",
    }
)


def is_hidden(path: Path) -> bool:
    """Return True if path is a dotfile or marked hidden on Windows."""
    try:
        if path.name.startswith("."):
            return True
        if os.name == "nt":
            attrs = path.stat().st_file_attributes
            return bool(attrs & stat.FILE_ATTRIBUTE_HIDDEN)
    except OSError:
        pass
    return False


def is_binary_file(path: Path) -> bool:
    """Return True if path looks like a binary file."""
    if path.suffix.lower() in _BINARY_EXTENSIONS:
        return True
    try:
        with open(path, "rb") as fh:
            return b"\x00" in fh.read(1024)
    except OSError:
        return False


def load_gitignore_spec(root: Path) -> Optional[pathspec.PathSpec]:
    """Load .gitignore / .mcpignore rules from root directory if present."""
    patterns: List[str] = []
    for name in (".gitignore", ".mcpignore"):
        ignore_file = root / name
        if ignore_file.is_file():
            try:
                patterns.extend(
                    ignore_file.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                )
            except OSError:
                pass
    if not patterns:
        return None
    try:
        return pathspec.PathSpec.from_lines("gitignore", patterns)
    except Exception:
        try:
            return pathspec.PathSpec.from_lines("gitwildmatch", patterns)
        except Exception:
            return None


def _matches_gitignore(gi_spec: Optional[pathspec.PathSpec], rel_posix: str, is_dir: bool = False) -> bool:
    if not gi_spec:
        return False
    try:
        if gi_spec.match_file(rel_posix):
            return True
        if is_dir and gi_spec.match_file(rel_posix.rstrip("/") + "/"):
            return True
    except Exception:
        pass
    return False


def _matches_any_pattern(name: str, rel_posix: str, patterns: Sequence[str]) -> bool:
    for raw_pat in patterns:
        pat = raw_pat.strip().replace("\\", "/")
        if not pat:
            continue
        pat_clean = pat.rstrip("/")
        if fnmatch.fnmatch(name, pat_clean) or fnmatch.fnmatch(rel_posix, pat_clean):
            return True
        # Match directory prefix patterns like "dist/**" or "src/generated"
        if rel_posix.startswith(pat_clean + "/"):
            return True
    return False


def detect_line_ending(text: str) -> str:
    """Detect dominant line ending in text ('\\r\\n', '\\n', or '\\r')."""
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    if crlf >= lf and crlf >= cr and crlf > 0:
        return "\r\n"
    if cr > lf and cr > 0:
        return "\r"
    return "\n"


def read_text_preserve_eol(path: Path) -> Tuple[str, str, str]:
    """Read a text file preserving exact line endings and detecting encoding.

    Returns:
        (content, encoding, dominant_line_ending)
    """
    raw = path.read_bytes()

    if raw.startswith(b"\xef\xbb\xbf"):
        text = raw.decode("utf-8-sig")
        return text, "utf-8-sig", detect_line_ending(text)
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = raw.decode("utf-16")
        return text, "utf-16", detect_line_ending(text)

    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            return text, enc, detect_line_ending(text)
        except (UnicodeDecodeError, UnicodeError):
            continue

    text = raw.decode("utf-8", errors="replace")
    return text, "utf-8", detect_line_ending(text)


def discover_files(
    search_path: Union[str, Path],
    file_patterns: Optional[Sequence[str]] = None,
    exclude_patterns: Optional[Sequence[str]] = None,
    max_files: Optional[int] = None,
    respect_gitignore: bool = True,
    max_file_size_bytes: int = 5 * 1024 * 1024,
    extensions: Optional[Sequence[str]] = None,
) -> Tuple[List[Path], Optional[str], bool]:
    """Discover eligible text files under a file or directory path.

    Returns:
        (sorted_file_paths, error_message, limit_reached)
    """
    target = Path(search_path).resolve()
    if not target.exists():
        return [], f"Path not found: {target}", False

    excludes = list(exclude_patterns) if exclude_patterns else []
    includes = list(file_patterns) if file_patterns else []
    ext_set = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in extensions} if extensions else None

    if target.is_file():
        if is_binary_file(target):
            return [], f"File appears to be binary: {target}", False
        if excludes and _matches_any_pattern(target.name, target.name, excludes):
            return [], None, False
        if includes and not _matches_any_pattern(target.name, target.name, includes):
            return [], None, False
        if ext_set is not None and target.suffix.lower() not in ext_set:
            return [], None, False
        return [target], None, False

    if not target.is_dir():
        return [], f"Path is neither a file nor a directory: {target}", False

    gi_spec = load_gitignore_spec(target) if respect_gitignore else None

    files: List[Path] = []
    limit_reached = False

    for dirpath, dirnames, filenames in os.walk(target):
        current = Path(dirpath)
        kept_dirs: List[str] = []
        for d in sorted(dirnames):
            if d in DEFAULT_EXCLUDE_DIRS:
                continue
            d_path = current / d
            if is_hidden(d_path):
                continue
            rel_posix = str(d_path.relative_to(target)).replace("\\", "/")
            if excludes and _matches_any_pattern(d, rel_posix, excludes):
                continue
            if _matches_gitignore(gi_spec, rel_posix, is_dir=True):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for f in sorted(filenames):
            fp = current / f
            if is_hidden(fp):
                continue
            rel_posix = str(fp.relative_to(target)).replace("\\", "/")
            if excludes and _matches_any_pattern(f, rel_posix, excludes):
                continue
            if _matches_gitignore(gi_spec, rel_posix, is_dir=False):
                continue
            if includes and not _matches_any_pattern(f, rel_posix, includes):
                continue
            if ext_set is not None and fp.suffix.lower() not in ext_set:
                continue
            if is_binary_file(fp):
                continue
            try:
                if fp.stat().st_size > max_file_size_bytes:
                    continue
            except OSError:
                continue

            if max_files is not None and len(files) >= max_files:
                # Only mark truncated when an additional eligible file actually exists.
                limit_reached = True
                return files, None, limit_reached

            files.append(fp)

    return files, None, limit_reached
