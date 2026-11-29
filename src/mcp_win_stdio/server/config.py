"""
Configuration constants and defaults for mws server.
"""

import json
import os
import re
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, Optional, Set

from mcp_win_stdio.core.config import (
    FOREIGN_MCP_FILE,
    PLUGINS_DIR,
    SERVER_CACHE_FILE,
    SERVER_CUSTOM_FILE,
    USER_DIR,
    ensure_workspace_dirs,
)

DEFAULT_IDLE_TIMEOUT_SECONDS = 600  # 10 minutes idle before auto-reap
MAX_RESPONSE_CHARS = 120_000        # Safeguard agent context window


def _read_custom_file() -> Dict[str, Any]:
    ensure_workspace_dirs()
    if not SERVER_CUSTOM_FILE.exists():
        return {}
    try:
        with open(SERVER_CUSTOM_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_custom_file(data: Dict[str, Any]) -> None:
    ensure_workspace_dirs()
    try:
        with open(SERVER_CUSTOM_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


_FOREIGN_MCP_THREAD_LOCK = threading.RLock()
_FOREIGN_MCP_TX_LOCAL = threading.local()
_FOREIGN_SERVER_NAME_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z")


def validate_foreign_server_name(name: str) -> str:
    """
    Validate a foreign MCP server name against ^[A-Za-z0-9_-]+$ before normalization.
    Returns the canonicalized name, or raises ValueError if invalid.
    """
    if not isinstance(name, str) or not _FOREIGN_SERVER_NAME_RE.match(name):
        raise ValueError(
            f"Invalid foreign MCP server name {name!r}: must match ^[A-Za-z0-9_-]+$ "
            "(no empty names, whitespace, dots, path separators, or special characters)."
        )
    return canonicalize_server_name(name)


@contextmanager
def foreign_mcp_transaction() -> Iterator[None]:
    """
    Serialize read-modify-write transactions on FOREIGN_MCP_FILE across threads and processes.
    Uses an in-process RLock + per-thread depth tracking so nested transactions on the same
    thread reuse the outer OS advisory lock without deadlocking on Windows msvcrt.locking.
    """
    ensure_workspace_dirs()
    lock_path = FOREIGN_MCP_FILE.with_suffix(".lock")
    with _FOREIGN_MCP_THREAD_LOCK:
        depth = getattr(_FOREIGN_MCP_TX_LOCAL, "depth", 0)
        if depth > 0:
            _FOREIGN_MCP_TX_LOCAL.depth = depth + 1
            try:
                yield
            finally:
                _FOREIGN_MCP_TX_LOCAL.depth = depth
            return

        lock_file = open(lock_path, "a+b")
        locked = False
        try:
            lock_file.seek(0, os.SEEK_END)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()

            if sys.platform == "win32":
                import msvcrt

                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                locked = True
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                locked = True

            _FOREIGN_MCP_TX_LOCAL.depth = 1
            try:
                yield
            finally:
                _FOREIGN_MCP_TX_LOCAL.depth = 0
        finally:
            if locked:
                try:
                    if sys.platform == "win32":
                        import msvcrt

                        lock_file.seek(0)
                        msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                lock_file.close()
            except OSError:
                pass


def read_foreign_mcp_config() -> Dict[str, Any]:
    """Read ~/.mcp-win-stdio/foreign_mcp.json (standard mcpServers schema)."""
    ensure_workspace_dirs()
    if not FOREIGN_MCP_FILE.exists():
        return {"mcpServers": {}}
    try:
        raw_text = FOREIGN_MCP_FILE.read_text(encoding="utf-8")
    except OSError as e:
        raise ValueError(f"Failed to read foreign MCP config {FOREIGN_MCP_FILE}: {e}") from e

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as e:
        raise ValueError(
            f"Malformed JSON in foreign MCP config {FOREIGN_MCP_FILE} (line {e.lineno}, col {e.colno}): {e.msg}"
        ) from e

    if not isinstance(data, dict):
        raise ValueError(
            f"Invalid configuration in {FOREIGN_MCP_FILE}: top-level JSON value must be an object."
        )
    if "mcpServers" not in data or not isinstance(data["mcpServers"], dict):
        raise ValueError(
            f"Invalid configuration in {FOREIGN_MCP_FILE}: 'mcpServers' must be a JSON object."
        )
    return data


def write_foreign_mcp_config(data: Dict[str, Any]) -> None:
    """Atomically write ~/.mcp-win-stdio/foreign_mcp.json via temp file + os.replace()."""
    ensure_workspace_dirs()
    if not isinstance(data, dict) or not isinstance(data.get("mcpServers"), dict):
        raise ValueError("Invalid foreign MCP configuration: expected a dict with a 'mcpServers' dict.")

    tmp_path: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(FOREIGN_MCP_FILE.parent),
            prefix=".foreign_mcp_",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_path = tf.name
            json.dump(data, tf, indent=2)
            tf.write("\n")
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_path, FOREIGN_MCP_FILE)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def canonicalize_server_name(name: str) -> str:
    """Canonicalize a server name: strip whitespace, lowercase, and convert underscores to hyphens."""
    return (name or "").strip().lower().replace("_", "-")


def load_foreign_mcp_servers() -> Dict[str, Any]:
    """Load foreign MCP server definitions from ~/.mcp-win-stdio/foreign_mcp.json."""
    data = read_foreign_mcp_config()
    return data.get("mcpServers", {})


def load_custom_servers_config() -> Dict[str, Any]:
    """Alias for load_foreign_mcp_servers()."""
    return load_foreign_mcp_servers()


def load_disabled_servers() -> Set[str]:
    """Load set of canonicalized disabled server names from server_custom.json and foreign_mcp.json."""
    data = _read_custom_file()
    disabled = data.get("disabled_servers", [])
    result: Set[str] = set()
    if isinstance(disabled, list):
        result.update(canonicalize_server_name(str(s)) for s in disabled if s)
    for name, spec in load_foreign_mcp_servers().items():
        if isinstance(spec, dict) and spec.get("disabled") is True:
            result.add(canonicalize_server_name(str(name)))
    return result


def save_disabled_servers(disabled: Set[str]) -> None:
    """Save disabled server names to ~/.mcp-win-stdio/server_custom.json."""
    data = _read_custom_file()
    data["disabled_servers"] = sorted(list(disabled))
    _write_custom_file(data)


def is_server_enabled(name: str) -> bool:
    """Check if a server is currently enabled."""
    disabled = load_disabled_servers()
    return canonicalize_server_name(name) not in disabled


def set_server_enabled(name: str, enabled: bool) -> bool:
    """Enable or disable a server. Returns True if changed."""
    clean_name = canonicalize_server_name(name)
    disabled = load_disabled_servers()
    if enabled:
        if clean_name in disabled:
            disabled.remove(clean_name)
            save_disabled_servers(disabled)
            return True
        return False
    else:
        if clean_name not in disabled:
            disabled.add(clean_name)
            save_disabled_servers(disabled)
            return True
        return False
