"""
Shared, platform-aware executable resolver for MCP child processes.

On Windows, ``subprocess.Popen([command, *args], shell=False)`` fails with
``[WinError 2]`` when ``command`` is an extensionless name backed by a
``.cmd``/``.bat`` wrapper (e.g. ``npx``, ``npm``, ``pnpm``, ``yarn``).

This module resolves commands cleanly against ``PATH`` and ``PATHEXT`` while:
- Never enabling ``shell=True`` or unsafe shell-string concatenation.
- Keeping native executable launches (``.exe``, ``.com``) untouched.
- Returning ``[resolved_path, *args]`` so ``subprocess.Popen`` preserves
  argument boundaries, MCP stdio pipes, ``CREATE_SUSPENDED``, and Windows
  Job Object containment.
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import Dict, List, Optional, Sequence

_WINDOWS_SCRIPT_EXTS = (".cmd", ".bat")
_DEFAULT_WINDOWS_PATHEXT = (".COM", ".EXE", ".BAT", ".CMD")


def _get_windows_pathext(env: Optional[Dict[str, str]] = None) -> List[str]:
    source = env if env is not None else os.environ
    raw = source.get("PATHEXT") or ";".join(_DEFAULT_WINDOWS_PATHEXT)
    exts: List[str] = []
    for item in raw.split(os.pathsep):
        ext = item.strip()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        exts.append(ext)
    return exts or list(_DEFAULT_WINDOWS_PATHEXT)


def resolve_executable(
    command: str,
    *,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
) -> Optional[str]:
    """Resolve ``command`` to a concrete executable or script wrapper path.

    Returns ``None`` if the executable cannot be found on the filesystem/``PATH``.
    On Windows, prefers ``PATHEXT`` matches (``.com``, ``.exe``, ``.bat``, ``.cmd``)
    when ``command`` has no extension, avoiding extensionless POSIX wrapper shims
    such as ``C:\\Program Files\\nodejs\\npx`` that fail under ``CreateProcessW``.
    """
    if not isinstance(command, str) or not command.strip():
        raise ValueError("MCP server command must be a non-empty string.")

    clean_cmd = command.strip()
    if sys.platform != "win32":
        search_path = (env if env is not None else os.environ).get("PATH")
        return shutil.which(clean_cmd, path=search_path)

    pathext = _get_windows_pathext(env)
    has_ext = bool(os.path.splitext(clean_cmd)[1])
    has_dir = bool(os.path.dirname(clean_cmd)) or (os.sep in clean_cmd) or (
        os.altsep is not None and os.altsep in clean_cmd
    )

    if has_dir:
        base_path = clean_cmd
        if not os.path.isabs(base_path) and cwd:
            base_path = os.path.join(cwd, base_path)
        if has_ext:
            return os.path.abspath(base_path) if os.path.isfile(base_path) else None
        # No extension: probe PATHEXT candidates first (e.g. .exe, .cmd, .bat)
        for ext in pathext:
            candidate = base_path + ext
            if os.path.isfile(candidate):
                return os.path.abspath(candidate)
        if os.path.isfile(base_path):
            return os.path.abspath(base_path)
        return None

    # Bare command name (e.g. "npx", "npm", "node", "uvx")
    search_path = (env if env is not None else os.environ).get("PATH")
    resolved = shutil.which(clean_cmd, path=search_path)
    if resolved:
        # If shutil.which somehow returned an extensionless shim on Windows,
        # prefer a sibling PATHEXT match (.exe/.cmd/.bat).
        if not os.path.splitext(resolved)[1]:
            for ext in pathext:
                candidate = resolved + ext
                if os.path.isfile(candidate):
                    return candidate
        return resolved

    # Fallback: explicit PATHEXT scan across search_path entries in case custom env
    # omitted or altered PATHEXT ordering.
    if search_path and not has_ext:
        for entry in search_path.split(os.pathsep):
            entry = entry.strip().strip('"')
            if not entry:
                continue
            for ext in pathext:
                candidate = os.path.join(entry, clean_cmd + ext)
                if os.path.isfile(candidate):
                    return candidate

    return None


def resolve_command(
    command: str,
    args: Sequence[str] = (),
    *,
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
    strict: bool = False,
) -> List[str]:
    """Return ``[resolved_executable, *args]`` suitable for ``subprocess.Popen(..., shell=False)``.

    When ``strict=False`` (default), returns ``[command, *args]`` if not found so
    caller error handling (and unit tests that mock ``subprocess.Popen``) continue
    to work seamlessly. When ``strict=True``, raises an actionable
    ``FileNotFoundError`` if the command cannot be resolved.
    """
    arg_list = [str(a) for a in args]
    if sys.platform != "win32":
        if strict and resolve_executable(command, env=env, cwd=cwd) is None:
            raise format_command_not_found_error(command)
        return [command, *arg_list]

    resolved = resolve_executable(command, env=env, cwd=cwd)
    if resolved is None:
        if strict:
            raise format_command_not_found_error(command)
        return [command, *arg_list]
    return [resolved, *arg_list]


def is_windows_script_wrapper(executable_path: str) -> bool:
    """Return True if ``executable_path`` is a Windows ``.cmd`` or ``.bat`` wrapper."""
    return os.path.splitext(executable_path)[1].lower() in _WINDOWS_SCRIPT_EXTS


def format_command_not_found_error(command: str, exc: Optional[BaseException] = None) -> FileNotFoundError:
    """Build a clear, actionable ``FileNotFoundError`` for missing MCP commands."""
    if sys.platform == "win32":
        msg = (
            f"Executable '{command}' could not be found on PATH "
            "(searched Windows extensions including .exe, .cmd, and .bat). "
            "Ensure the tool is installed and available on PATH, or specify the full path to the executable."
        )
    else:
        msg = (
            f"Executable '{command}' could not be found on PATH. "
            "Ensure the tool is installed and available on PATH, or specify the full path to the executable."
        )
    if exc is not None:
        msg = f"{msg} Original error: {exc}"
    return FileNotFoundError(msg)
