"""
Configuration constants and defaults for mws server.
"""

import re
from contextlib import contextmanager
from typing import Any, Dict, Generator, Set

from mcp_win_stdio.core.config import (
    FOREIGN_MCP_FILE,
    SERVER_CUSTOM_FILE,
    ensure_workspace_dirs,
)
from mcp_win_stdio.core.json_store import (
    JsonStoreError,
    file_lock,
    read_json,
    write_json_atomic,
)

DEFAULT_IDLE_TIMEOUT_SECONDS = 600  # 10 minutes idle before auto-reap
MAX_RESPONSE_CHARS = 120_000        # Safeguard agent context window


def _read_custom_file() -> Dict[str, Any]:
    ensure_workspace_dirs()
    return read_json(SERVER_CUSTOM_FILE, default={}, expect_dict=True, strict=False)


def _write_custom_file(data: Dict[str, Any]) -> None:
    ensure_workspace_dirs()
    write_json_atomic(SERVER_CUSTOM_FILE, data)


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
def foreign_mcp_transaction() -> Generator[None, None, None]:
    """
    Serialize read-modify-write transactions on FOREIGN_MCP_FILE across threads and processes.
    """
    ensure_workspace_dirs()
    with file_lock(FOREIGN_MCP_FILE):
        yield


def read_foreign_mcp_config() -> Dict[str, Any]:
    """Read ~/.mcp-win-stdio/foreign_mcp.json (standard mcpServers schema)."""
    ensure_workspace_dirs()
    if not FOREIGN_MCP_FILE.exists():
        return {"mcpServers": {}}
    try:
        data = read_json(FOREIGN_MCP_FILE, default={"mcpServers": {}}, expect_dict=True, strict=True)
    except JsonStoreError as e:
        raise ValueError(str(e)) from e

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

    try:
        write_json_atomic(FOREIGN_MCP_FILE, data, indent=2, ensure_ascii=True, trailing_newline=True)
    except JsonStoreError as e:
        raise ValueError(str(e)) from e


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
            result.add(canonicalize_server_name(name))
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
