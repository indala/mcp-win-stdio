"""
100% Dynamic MCP Server Discovery for mws server.
Discovers available servers, plugins, and custom configurations without hardcoding.
"""

import importlib
import os
import pkgutil
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from mcp_win_stdio.core.config import PLUGINS_DIR, ensure_workspace_dirs

from .config import canonicalize_server_name, load_foreign_mcp_servers, validate_foreign_server_name


def _normalize_name(name: str) -> str:
    """Normalize server module names (e.g. My_Server -> my-server)."""
    return canonicalize_server_name(name)


def _denormalize_name(name: str) -> str:
    """Denormalize server names to python identifiers (e.g. excel-db -> excel_db)."""
    return name.replace("-", "_")


def discover_builtin_and_plugin_servers() -> Dict[str, Dict[str, Any]]:
    """
    Discover built-in mcp_win_stdio subpackages and user plugins in ~/.mcp-win-stdio/plugins/*.py.
    Independent of foreign_mcp.json validity so collision checks can always inspect built-ins/plugins.
    """
    ensure_workspace_dirs()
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
            mod_name = f"mcp_win_stdio.{_denormalize_name(name)}.server"
            spec = importlib.util.find_spec(mod_name)
            if spec and spec.origin:
                with open(spec.origin, "r", encoding="utf-8") as f:
                    first_lines = [f.readline() for _ in range(15)]
                    raw_header = "".join(first_lines).strip()
                    if raw_header.startswith('"""') or raw_header.startswith("'''"):
                        clean_doc = raw_header.strip('"\' \n').splitlines()[0]
                        if clean_doc:
                            description = clean_doc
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
    if PLUGINS_DIR.exists():
        for item in PLUGINS_DIR.glob("*.py"):
            if item.name.startswith("__"):
                continue
            plugin_name = item.stem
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

    return discovered


def discover_available_servers() -> Dict[str, Dict[str, Any]]:
    """
    Dynamically discover all available MCP servers without any hardcoded lists.
    Discovers:
      1. All installed subpackages under mcp_win_stdio (except server, core, cli).
      2. User plugin scripts in ~/.mcp-win-stdio/plugins/*.py.
      3. Foreign MCP servers defined in ~/.mcp-win-stdio/foreign_mcp.json (mcpServers).
    """
    discovered = discover_builtin_and_plugin_servers()

    # 3. Discover foreign MCP servers from ~/.mcp-win-stdio/foreign_mcp.json (mcpServers)
    foreign_servers = load_foreign_mcp_servers()
    seen_foreign_canonical: Dict[str, str] = {}
    for name, srv_def in foreign_servers.items():
        canonical_name = validate_foreign_server_name(name)
        if not isinstance(srv_def, dict) or "command" not in srv_def:
            raise ValueError(
                f"Invalid foreign MCP entry '{name}': must be a JSON object with a 'command' field."
            )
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
        if srv_def.get("disabled") is True:
            continue
        discovered[canonical_name] = {
            "name": canonical_name,
            "display_name": name,
            "configured_name": name,
            "type": "foreign",
            "command": srv_def["command"],
            "args": list(srv_def.get("args") or []),
            "env": {str(k): str(v) for k, v in (srv_def.get("env") or {}).items()}
            if isinstance(srv_def.get("env"), dict)
            else {},
            "cwd": srv_def.get("cwd"),
            "description": srv_def.get("description", f"Foreign MCP server: {name}"),
        }

    return discovered
