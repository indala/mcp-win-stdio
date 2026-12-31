"""
Dynamic MCP Server Discovery for mws server.
Discovers available servers, plugins, and custom configurations without hardcoding.
"""

import ast
import importlib
import importlib.util
import pkgutil
import sys
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from mcp_win_stdio.core import config as core_config

from .config import (
    canonicalize_server_name,
    load_foreign_mcp_servers,
    validate_foreign_mcp_entry,
)

_DISCOVERY_LOCK = threading.RLock()
_BUILTIN_PLUGIN_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_BUILTIN_PLUGIN_FINGERPRINT: Optional[Tuple[Any, ...]] = None
_AVAILABLE_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_AVAILABLE_FINGERPRINT: Optional[Tuple[Any, ...]] = None


def _stat_signature(path: Path) -> Tuple[Any, ...]:
    """Return a cheap filesystem identity for cache invalidation."""
    try:
        stat = path.stat()
        return (str(path.resolve()), stat.st_mtime_ns, stat.st_size, stat.st_ino)
    except OSError:
        return (str(path), None, None, None)


def _discovery_fingerprint() -> Tuple[Any, ...]:
    """Track package roots, plugin files, and foreign config without rescanning package modules."""
    try:
        import mcp_win_stdio

        package_paths = tuple(str(Path(p).resolve()) for p in getattr(mcp_win_stdio, "__path__", ()))
    except Exception:
        package_paths = ()

    cwd = Path.cwd()
    repo_packages = cwd / "packages"
    package_roots = tuple(
        (_stat_signature(Path(p)), tuple(sorted(_stat_signature(child) for child in Path(p).iterdir() if child.is_dir())))
        for p in package_paths
        if Path(p).exists()
    )
    repo_signature = _stat_signature(repo_packages)
    plugin_dir_signature = _stat_signature(core_config.PLUGINS_DIR)
    try:
        plugin_files = tuple(
            sorted(_stat_signature(item) for item in core_config.PLUGINS_DIR.glob("*.py") if not item.name.startswith("__"))
        )
    except OSError:
        plugin_files = ()
    return (
        tuple(sys.path), package_paths, package_roots, str(cwd), repo_signature,
        plugin_dir_signature, plugin_files, _stat_signature(core_config.FOREIGN_MCP_FILE),
    )


def invalidate_discovery_cache() -> None:
    """Invalidate discovered server metadata after package/config/plugin changes."""
    global _BUILTIN_PLUGIN_CACHE, _BUILTIN_PLUGIN_FINGERPRINT, _AVAILABLE_CACHE, _AVAILABLE_FINGERPRINT
    with _DISCOVERY_LOCK:
        _BUILTIN_PLUGIN_CACHE = None
        _BUILTIN_PLUGIN_FINGERPRINT = None
        _AVAILABLE_CACHE = None
        _AVAILABLE_FINGERPRINT = None
        importlib.invalidate_caches()


def _normalize_name(name: str) -> str:
    """Normalize server module names (e.g. My_Server -> my-server)."""
    return canonicalize_server_name(name)


def _denormalize_name(name: str) -> str:
    """Denormalize server names to python identifiers (e.g. excel-db -> excel_db)."""
    return name.replace("-", "_")


def discover_builtin_and_plugin_servers(refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """
    Discover built-in mcp_win_stdio subpackages and user plugins in ~/.mcp-win-stdio/plugins/*.py.
    Independent of foreign_mcp.json validity so collision checks can always inspect built-ins/plugins.
    """
    global _BUILTIN_PLUGIN_CACHE, _BUILTIN_PLUGIN_FINGERPRINT
    core_config.ensure_workspace_dirs()
    with _DISCOVERY_LOCK:
        if refresh:
            invalidate_discovery_cache()
        fingerprint = _discovery_fingerprint()
        if _BUILTIN_PLUGIN_CACHE is not None and fingerprint == _BUILTIN_PLUGIN_FINGERPRINT:
            return deepcopy(_BUILTIN_PLUGIN_CACHE)

    discovered: Dict[str, Dict[str, Any]] = {}

    # 1. Discover subpackages of mcp_win_stdio
    search_paths = []
    try:
        import mcp_win_stdio

        if hasattr(mcp_win_stdio, "__path__"):
            search_paths.extend(list(mcp_win_stdio.__path__))
    except Exception:
        pass

    # Include development workspace packages if running from source
    cwd = Path.cwd()
    repo_packages = cwd / "packages"
    if repo_packages.exists() and repo_packages.is_dir():
        for p in repo_packages.glob("*/src/mcp_win_stdio"):
            if p.is_dir():
                search_paths.append(str(p.resolve()))

    # Deduplicate paths
    unique_paths = []
    for sp in search_paths:
        if sp not in unique_paths and Path(sp).exists():
            unique_paths.append(sp)

    for finder, name, ispkg in pkgutil.iter_modules(unique_paths):
        # Exclude pip-temporary/uninstalled trash dirs, internal packages, and the gateway server itself
        if (
            name.startswith("~")
            or name.startswith("_")
            or not name.isidentifier()
            or name in ("core", "cli", "server", "hub", "__main__", "__pycache__")
        ):
            continue

        canonical_name = _normalize_name(name)
        cmd = [sys.executable, "-m", "mcp_win_stdio", "run", canonical_name]

        # Extract docstring dynamically if available
        description = f"Built-in {canonical_name} MCP server"
        try:
            server_file: Optional[Path] = None
            finder_path = getattr(finder, "path", None)
            if finder_path:
                candidate_file = Path(finder_path) / name / "server.py"
                if candidate_file.is_file():
                    server_file = candidate_file
            if server_file is None:
                mod_name = f"mcp_win_stdio.{_denormalize_name(name)}.server"
                spec = importlib.util.find_spec(mod_name)
                if spec and spec.origin:
                    server_file = Path(spec.origin)
            if server_file is not None and server_file.is_file():
                source = server_file.read_text(encoding="utf-8", errors="replace")
                parsed_doc = ast.get_docstring(ast.parse(source))
                if parsed_doc:
                    first_line = parsed_doc.strip().splitlines()[0].strip()
                    if first_line:
                        description = first_line
        except Exception:
            pass

        discovered[canonical_name] = {
            "name": canonical_name,
            "type": "builtin",
            "module": f"mcp_win_stdio.{_denormalize_name(name)}",
            "command": cmd[0],
            "args": cmd[1:],
            "description": description,
        }

    # 2. Discover user plugins in ~/.mcp-win-stdio/plugins
    if core_config.PLUGINS_DIR.exists():
        for item in core_config.PLUGINS_DIR.glob("*.py"):
            if item.name.startswith("__"):
                continue
            doc = f"User plugin script: {item.name}"
            try:
                content = item.read_text(encoding="utf-8")
                if content.strip().startswith('"""') or content.strip().startswith("'''"):
                    first_line = content.strip()[3:].splitlines()[0].strip().strip('"\'')
                    if first_line:
                        doc = first_line
            except Exception:
                pass

            plugin_key = _normalize_name(item.stem)
            if plugin_key in discovered:
                raise ValueError(
                    f"Plugin '{item.stem}' collides with existing server '{plugin_key}' after normalization."
                )
            discovered[plugin_key] = {
                "name": plugin_key,
                "display_name": item.stem,
                "type": "plugin",
                "path": str(item),
                "command": sys.executable,
                "args": [str(item)],
                "description": doc,
            }

    with _DISCOVERY_LOCK:
        _BUILTIN_PLUGIN_CACHE = deepcopy(discovered)
        _BUILTIN_PLUGIN_FINGERPRINT = _discovery_fingerprint()
    return discovered


def discover_available_servers(refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    """
    Dynamically discover all available MCP servers without any hardcoded lists.
    Discovers:
      1. All installed subpackages under mcp_win_stdio (except server, core, cli).
      2. User plugin scripts in ~/.mcp-win-stdio/plugins/*.py.
      3. Foreign MCP servers defined in ~/.mcp-win-stdio/foreign_mcp.json (mcpServers).
    """
    global _AVAILABLE_CACHE, _AVAILABLE_FINGERPRINT
    core_config.ensure_workspace_dirs()
    with _DISCOVERY_LOCK:
        if refresh:
            invalidate_discovery_cache()
        fingerprint = _discovery_fingerprint()
        if _AVAILABLE_CACHE is not None and fingerprint == _AVAILABLE_FINGERPRINT:
            return deepcopy(_AVAILABLE_CACHE)

    discovered = discover_builtin_and_plugin_servers()

    # 3. Discover foreign MCP servers from ~/.mcp-win-stdio/foreign_mcp.json (mcpServers)
    foreign_servers = load_foreign_mcp_servers()
    seen_foreign_canonical: Dict[str, str] = {}
    for name, srv_def in foreign_servers.items():
        validated = validate_foreign_mcp_entry(name, srv_def)
        canonical_name = validated["canonical_name"]
        if canonical_name in seen_foreign_canonical:
            raise ValueError(
                f"Duplicate foreign MCP '{name}' collides with '{seen_foreign_canonical[canonical_name]}' "
                f"(both normalize to '{canonical_name}')."
            )
        seen_foreign_canonical[canonical_name] = name
        if canonical_name in discovered:
            existing = discovered[canonical_name]
            existing_label = existing.get("display_name") or existing.get("name") or canonical_name
            raise ValueError(
                f"Foreign MCP '{name}' collides with {existing['type']} server '{existing_label}' "
                f"(both normalize to '{canonical_name}')."
            )
        if validated["disabled"]:
            continue
        discovered[canonical_name] = {
            "name": canonical_name,
            "display_name": name,
            "configured_name": name,
            "type": "foreign",
            "command": validated["command"],
            "args": validated["args"],
            "env": validated["env"],
            "cwd": validated["cwd"],
            "description": validated["description"],
        }

    with _DISCOVERY_LOCK:
        _AVAILABLE_CACHE = deepcopy(discovered)
        _AVAILABLE_FINGERPRINT = _discovery_fingerprint()
    return discovered
