"""
Dynamic Tool Catalog & In-Memory Search Engine for mws server.
Introspects tool schemas dynamically, caches them to server_cache.json, and provides relevance search.
"""

import importlib
import json
import re
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, NotRequired, Optional, TypedDict

from mcp_win_stdio.core.config import SERVER_CACHE_FILE, ensure_workspace_dirs

from .discovery import _denormalize_name, _normalize_name, discover_available_servers
from .process_pool import GLOBAL_POOL

# In-memory schema cache: {server_name: {"updated_at": float, "tools": [...]}}
_IN_MEMORY_CACHE: Dict[str, Dict[str, Any]] = {}
_DISK_CACHE_LOCK = threading.RLock()
_DISK_CACHE_SNAPSHOT: Optional[Dict[str, Any]] = None
_DISK_CACHE_SIGNATURE: Optional[tuple[Any, ...]] = None


class ToolSearchResult(TypedDict):
    """Tool match returned by `search_tools`."""

    score: NotRequired[int]
    server: str
    name: str
    tool: str
    signature: str
    description: str
    parameters: NotRequired[Dict[str, Any]]

COMMON_ALIASES: Dict[str, List[str]] = {
    # SQL & Database
    "sql": ["sql", "query", "sql_query", "statement"],
    "query": ["query", "sql", "sql_query", "search_term", "pattern"],
    "sqlquery": ["sql_query", "query", "sql"],
    "statement": ["sql", "query"],
    "table": ["tableName", "table_name", "table", "table1"],
    "tablename": ["tableName", "table_name", "table"],
    "targettable": ["tableName", "table_name", "table", "targetDatabase"],
    "schema": ["schema", "table_schema"],
    "schemaname": ["schema", "table_schema"],
    "database": ["database", "dbname", "db"],
    "dbname": ["database", "dbname", "db"],
    "db": ["database", "dbname", "db", "connection"],
    "conn": ["connection", "connection_name", "server"],
    "connection": ["connection", "connection_name", "server", "host"],
    "connectionname": ["connection_name", "connection"],
    "setactive": ["setActive", "set_active", "active"],
    "confirm": ["confirm", "confirmName", "confirm_name"],
    "confirmname": ["confirmName", "confirm_name", "confirm"],
    "auditid": ["audit_id", "auditId", "id"],
    "audit_id": ["audit_id", "auditId", "id"],
    "allowunfiltered": ["allow_unfiltered", "allowUnfiltered", "force"],
    "allow_unfiltered": ["allow_unfiltered", "allowUnfiltered", "force"],

    # Files & Paths
    "file": ["file_path", "filepath", "path", "remote_path", "local_path", "dumpFilePath"],
    "path": ["file_path", "filepath", "path", "project_path", "remote_path", "local_path", "directory_path"],
    "filepath": ["file_path", "path", "dumpFilePath"],
    "document": ["file_path", "path", "document_path"],
    "dumpfilepath": ["dumpFilePath", "dump_file_path", "file_path", "path"],
    "outputpath": ["outputPath", "output_path", "output_pdf_path", "path"],
    "dir": ["project_path", "directory_path", "directory", "cwd", "repo_path"],
    "directory": ["project_path", "directory_path", "project", "repo_path"],
    "folder": ["project_path", "directory_path", "directory"],
    "project": ["project_path", "project_name", "project"],
    "projectpath": ["project_path", "project"],
    "repo": ["repo_path", "repo_url", "repo"],
    "repopath": ["repo_path", "repo"],

    # Excel & Documents
    "sheet": ["sheet_name", "sheetname", "sheet"],
    "sheetname": ["sheet_name", "sheetname", "sheet"],
    "workbook": ["file_path", "path", "workbook"],
    "workbookpath": ["file_path", "path", "workbook"],
    "cell": ["start_cell", "range_address", "cells"],
    "range": ["range_address", "start_cell"],
    "rows": ["rows", "data", "updates"],
    "font": ["font_name", "font"],
    "fontsize": ["font_size_pt", "font_size"],

    # SSH & Shell
    "command": ["command", "cmd", "script", "script_content"],
    "cmd": ["command", "script_content", "script"],
    "script": ["script_content", "command", "script"],
    "scriptcontent": ["script_content", "script", "command"],
    "code": ["script_content", "command", "script", "content"],
    "interpreter": ["interpreter", "shell"],
    "shell": ["interpreter", "shell"],
    "host": ["host", "hostname", "server"],
    "hostname": ["hostname", "host"],
    "user": ["user", "username"],
    "username": ["username", "user"],
    "remotepath": ["remote_path", "path", "file_path"],
    "localpath": ["local_path", "path", "file_path"],
    "content": ["content", "script_content", "text", "data"],
    "text": ["content", "text", "search_text", "new_text", "script_content"],

    # Search & Text
    "searchterm": ["search_term", "query", "searchTerm", "search_text", "pattern", "filter"],
    "search": ["search_term", "query", "searchTerm", "search_text", "pattern", "filter"],
    "term": ["search_term", "searchTerm", "query", "search_text"],
    "find": ["search_text", "search_term", "pattern"],
    "target": ["target", "target_string", "search_text", "pattern", "old_text"],
    "targetstring": ["target", "target_string", "search_text", "pattern"],
    "replacement": ["replacement", "replace_text", "new_text", "content"],
    "overwrite": ["overwrite", "force"],
    "append": ["append"],
    "replace": ["replace_text", "replacement", "target"],
    "replacetext": ["replace_text", "replacement"],
    "pattern": ["filter", "search_term", "query"],

    # Git
    "branch": ["branch_name", "branch"],
    "branchname": ["branch_name", "branch"],
    "message": ["commit_message", "message", "msg"],
    "commitmessage": ["commit_message", "message"],
    "msg": ["commit_message", "message"],

    # General & Meta
    "url": ["db_url", "url", "connection_string", "target_url", "repo_url"],
    "name": ["name", "tool_name", "tool", "workflow_name", "tableName", "table_name"],
    "toolname": ["name", "tool_name", "tool"],
    "workflow": ["workflow_name", "name"],
    "workflowname": ["workflow_name", "name"],
}


def _to_snake_case(name: str) -> str:
    """Convert camelCase or PascalCase identifier to snake_case."""
    s = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s).lower()


def generate_compact_signature(tool_name: str, parameters: Dict[str, Any]) -> str:
    """Generate a compact, readable TypeScript/Python style parameter signature."""
    if not isinstance(parameters, dict):
        return f"{tool_name}()"
    props = parameters.get("properties", {})
    required = set(parameters.get("required", []))
    parts = []
    for prop_name, prop_meta in props.items():
        is_req = prop_name in required
        type_str = prop_meta.get("type", "any") if isinstance(prop_meta, dict) else "any"
        if isinstance(prop_meta, dict) and "anyOf" in prop_meta:
            types = [t.get("type", "any") for t in prop_meta["anyOf"] if isinstance(t, dict)]
            type_str = "/".join(types) if types else "any"

        default_val = prop_meta.get("default") if isinstance(prop_meta, dict) else None
        if is_req:
            parts.append(f"{prop_name}: {type_str}")
        else:
            default_repr = f" = {repr(default_val)}" if isinstance(prop_meta, dict) and "default" in prop_meta else ""
            parts.append(f"{prop_name}?: {type_str}{default_repr}")
    return f"{tool_name}({', '.join(parts)})"


def normalize_arguments(server: str, tool_name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Intelligently maps parameter aliases, camelCase -> snake_case, and shorthand names
    against the target tool's declared schema properties.
    """
    if not arguments or not isinstance(arguments, dict):
        return arguments or {}

    tool_meta = describe_tool(server, tool_name)
    if not tool_meta:
        return arguments

    params = tool_meta.get("parameters", {})
    props = params.get("properties", {}) if isinstance(params, dict) else {}
    if not props:
        return arguments

    normalized: Dict[str, Any] = {}
    valid_props_lower = {k.lower(): k for k in props.keys()}
    valid_props_clean = {k.lower().replace("_", ""): k for k in props.keys()}

    for k, v in arguments.items():
        # 1. Exact match
        if k in props:
            normalized[k] = v
            continue

        # 2. Convert camelCase to snake_case
        snake_k = _to_snake_case(k)
        if snake_k in props:
            normalized[snake_k] = v
            continue

        # 2b. Convert snake_case to camelCase (e.g. table_name -> tableName, search_term -> searchTerm)
        camel_k = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), k)
        if camel_k in props:
            normalized[camel_k] = v
            continue

        # 3. Lowercase match
        if k.lower() in valid_props_lower:
            normalized[valid_props_lower[k.lower()]] = v
            continue

        # 4. Clean match (ignoring underscores)
        clean_k = k.lower().replace("_", "")
        if clean_k in valid_props_clean:
            normalized[valid_props_clean[clean_k]] = v
            continue

        # 5. Semantic alias match
        mapped = False
        if clean_k in COMMON_ALIASES:
            for candidate in COMMON_ALIASES[clean_k]:
                if candidate in props:
                    normalized[candidate] = v
                    mapped = True
                    break
        if mapped:
            continue

        # Fallback: keep original argument
        normalized[k] = v

    return normalized


def _load_disk_cache() -> Dict[str, Any]:
    """Load the persistent schema cache, re-reading only when its file identity changes."""
    global _DISK_CACHE_SNAPSHOT, _DISK_CACHE_SIGNATURE
    from mcp_win_stdio.core.json_store import read_json

    ensure_workspace_dirs()
    try:
        stat = SERVER_CACHE_FILE.stat()
        signature = (str(SERVER_CACHE_FILE.resolve()), stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = (str(SERVER_CACHE_FILE), None, None)

    with _DISK_CACHE_LOCK:
        if _DISK_CACHE_SNAPSHOT is not None and signature == _DISK_CACHE_SIGNATURE:
            return deepcopy(_DISK_CACHE_SNAPSHOT)
        loaded = read_json(SERVER_CACHE_FILE, default={}, expect_dict=True, strict=False)
        _DISK_CACHE_SNAPSHOT = deepcopy(loaded)
        _DISK_CACHE_SIGNATURE = signature
        return loaded


def _save_disk_cache(cache_data: Dict[str, Any]) -> None:
    """Save tool schemas cache to disk and refresh the in-process snapshot."""
    global _DISK_CACHE_SNAPSHOT, _DISK_CACHE_SIGNATURE
    from mcp_win_stdio.core.json_store import write_json_atomic

    ensure_workspace_dirs()
    try:
        write_json_atomic(SERVER_CACHE_FILE, cache_data)
        try:
            stat = SERVER_CACHE_FILE.stat()
            signature = (str(SERVER_CACHE_FILE.resolve()), stat.st_mtime_ns, stat.st_size)
        except OSError:
            signature = (str(SERVER_CACHE_FILE), None, None)
        with _DISK_CACHE_LOCK:
            _DISK_CACHE_SNAPSHOT = deepcopy(cache_data)
            _DISK_CACHE_SIGNATURE = signature
    except Exception:
        pass


def _introspect_in_process(server_name: str) -> Optional[List[Dict[str, Any]]]:
    """Attempt 0ms in-process introspection if server module is importable."""
    norm = _denormalize_name(server_name)
    mod_name = f"mcp_win_stdio.{norm}.server"
    try:
        mod = importlib.import_module(mod_name)
        mcp_obj = getattr(mod, "mcp", None)
        if mcp_obj and hasattr(mcp_obj, "_tool_manager"):
            raw_tools = mcp_obj._tool_manager.list_tools()
            tools_list = []
            for t in raw_tools:
                params = {}
                if hasattr(t, "parameters"):
                    params = t.parameters if isinstance(t.parameters, dict) else getattr(t.parameters, "model_dump", lambda: {})()
                tools_list.append({
                    "name": getattr(t, "name", str(t)),
                    "description": getattr(t, "description", "") or "",
                    "parameters": params,
                })
            return tools_list
    except Exception:
        return None
    return None


def _introspect_from_schemas(server_name: str) -> Optional[List[Dict[str, Any]]]:
    """Scan schema JSON files if available on disk in Antigravity MCP directory."""
    schema_dir = Path.home() / ".gemini" / "antigravity" / "mcp" / server_name.lower()
    if not schema_dir.exists():
        schema_dir = Path.home() / ".gemini" / "antigravity" / "mcp" / _denormalize_name(server_name.lower())
    if schema_dir.exists() and schema_dir.is_dir():
        tools = []
        for f in sorted(schema_dir.glob("*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                tools.append({
                    "name": data.get("name", f.stem),
                    "description": data.get("description", ""),
                    "parameters": data.get("parameters", {}),
                })
            except Exception:
                continue
        if tools:
            return tools
    return None


def get_server_tools(server_name: str, force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Get all tools and full schemas for a specific server dynamically.
    Checks:
      1. In-memory cache
      2. Disk cache (~/.mcp-win-stdio/server_cache.json)
      3. In-process FastMCP introspection
      4. Dynamic MCP stdio probe via process pool
      5. Schema directory fallback

    Discovery failures are never written to memory or disk caches. On a failed
    ``force_refresh=True``, this returns ``[]`` to the current caller while
    preserving any previously cached catalog for subsequent normal reads.
    """
    canonical = _normalize_name(server_name.lower())

    if not force_refresh:
        # Check in-memory
        if canonical in _IN_MEMORY_CACHE:
            return _IN_MEMORY_CACHE[canonical].get("tools", [])

        # Check disk cache
        disk_cache = _load_disk_cache()
        if canonical in disk_cache and isinstance(disk_cache[canonical], dict):
            cached_tools = disk_cache[canonical].get("tools", [])
            _IN_MEMORY_CACHE[canonical] = {"tools": cached_tools, "updated_at": disk_cache[canonical].get("updated_at", 0)}
            return cached_tools

    # 1. Try fast in-process introspection
    tools = _introspect_in_process(canonical)

    # 2. If not importable, probe live server via MCP JSON-RPC
    if tools is None:
        try:
            with GLOBAL_POOL.lease(canonical) as proc:
                raw_tools = proc.list_tools()
            tools = []
            for t in raw_tools:
                params = t.get("inputSchema") or t.get("parameters") or {}
                tools.append({
                    "name": t.get("name", ""),
                    "description": t.get("description", ""),
                    "parameters": params,
                })
        except Exception:
            tools = None

    # 3. Fallback: schema files directory (only when both in-process and live probe failed)
    if tools is None:
        tools = _introspect_from_schemas(canonical)

    if tools is None:
        # Discovery failed across all backends; do not cache an empty list
        # so subsequent calls can retry once the server recovers.
        return []

    # Cache only successful discovery results (including legitimate 0-tool servers)
    now = time.time()
    _IN_MEMORY_CACHE[canonical] = {"tools": tools, "updated_at": now}
    disk_cache = _load_disk_cache()
    disk_cache[canonical] = {"tools": tools, "updated_at": now}
    _save_disk_cache(disk_cache)

    return tools


def get_server_catalog(
    server: Optional[str] = None,
    include_tools: bool = False,
    include_signatures: bool = False,
    refresh: bool = False,
    refresh_discovery: bool = False,
) -> Dict[str, Any]:
    """
    Dynamically build catalog of all available MCP servers without hardcoded lists.
    Shows tool counts and capability descriptions without package-installation details.
    Normal listings use cached schemas only; refresh_discovery reloads metadata, while refresh
    explicitly re-probes tool schemas and may start child processes.
    Optionally filters to a specific server.
    """
    available = discover_available_servers(refresh=refresh_discovery)
    if server:
        clean_target = _normalize_name(server)
        available = {k: v for k, v in available.items() if k == clean_target}

    catalog: Dict[str, Any] = {}

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()

    # A normal inventory reads only already-cached schemas. It must never probe/start
    # child processes merely to display server metadata.
    cached_schemas = {} if (include_tools or refresh) else _load_disk_cache()

    for name, srv_meta in sorted(available.items()):
        if scope_filter and not scope_filter.is_server_allowed(name):
            continue

        if include_tools or refresh:
            tools = get_server_tools(name, force_refresh=refresh)
        else:
            cached_entry = _IN_MEMORY_CACHE.get(name) or cached_schemas.get(name)
            tools = cached_entry.get("tools", []) if isinstance(cached_entry, dict) else []

        # Filter tools if specific tool scope is active
        if scope_filter:
            tools = [t for t in tools if scope_filter.is_tool_allowed(name, t.get("name", ""))]

        known_count = len(tools) if (include_tools or refresh or name in _IN_MEMORY_CACHE or name in cached_schemas) else srv_meta.get("tools_count")
        entry = {
            "tool_count": known_count,
            "description": srv_meta.get("description", f"MCP server: {name}"),
        }

        if include_tools:
            if include_signatures:
                entry["tools"] = [
                    {"name": t["name"], "signature": generate_compact_signature(t["name"], t.get("parameters", {}))}
                    for t in tools
                ]
            else:
                entry["tools"] = [t["name"] for t in tools]

        catalog[name] = entry

    return {
        "total_servers": len(catalog),
        "servers": catalog,
    }


def search_tools(
    query: str = "",
    server: Optional[str] = None,
    limit: int = 25,
    detail: bool = False,
) -> List[Dict[str, Any]]:
    """
    Dynamically search all tools across all servers or within a specific server.
    Matches tool names, descriptions, and parameter properties.
    Returns compact signatures by default (saving context tokens), or full schemas when detail=True.
    When query is empty or '*', returns tools for target server(s) with clean 1-line signatures.
    """
    available = discover_available_servers()
    if server:
        norm_srv = _normalize_name(server)
        targets = [norm_srv] if norm_srv in available else []
    else:
        targets = list(available.keys())

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter:
        targets = [srv for srv in targets if scope_filter.is_server_allowed(srv)]

    is_wildcard = not query or not query.strip() or query.strip() == "*"
    query_tokens = [] if is_wildcard else [tok.lower() for tok in re.findall(r"\w+", query) if len(tok) > 1]
    results: List[ToolSearchResult] = []

    for srv in targets:
        tools = get_server_tools(srv)
        for t in tools:
            name = t.get("name", "")
            if scope_filter and not scope_filter.is_tool_allowed(srv, name):
                continue
            desc = t.get("description", "")
            params = t.get("parameters", {})
            param_names = list(params.get("properties", {}).keys()) if isinstance(params, dict) else []

            if is_wildcard:
                score = 1
            else:
                # Scoring algorithm
                haystack = f"{name} {desc} {' '.join(param_names)} {srv}".lower()
                score = 0

                # Exact match boost
                if query.lower() in name.lower():
                    score += 100
                if query.lower() in haystack:
                    score += 50

                # Token overlap score
                for tok in query_tokens:
                    if tok in name.lower():
                        score += 25
                    elif tok in param_names:
                        score += 15
                    elif tok in desc.lower():
                        score += 10

            if score > 0:
                clean_desc = desc.splitlines()[0].strip() if desc else ""
                item: ToolSearchResult = {
                    "score": score,
                    "server": srv,
                    "name": name,
                    "tool": name,
                    "signature": generate_compact_signature(name, params),
                    "description": clean_desc if not detail else desc,
                }
                if detail:
                    item["parameters"] = params
                results.append(item)

    if not is_wildcard:
        # Sort by relevance score descending
        results.sort(key=lambda x: x["score"], reverse=True)
    top_results = results[:limit]

    # Clean score from final output for cleaner token usage
    for r in top_results:
        r.pop("score", None)

    return [dict(r) for r in top_results]


def find_servers_for_tool(tool_name: str) -> List[str]:
    """Find all servers that implement a given tool name."""
    clean_name = tool_name.lower().strip()
    available = discover_available_servers()
    matches: List[str] = []
    for srv in available.keys():
        for t in get_server_tools(srv):
            if t.get("name", "").lower() == clean_name:
                matches.append(srv)
                break
    return matches


def describe_tool(server: str, tool_name: str) -> Optional[Dict[str, Any]]:
    """Get full schema and parameter definitions for a specific tool."""
    canonical = _normalize_name(server)
    tools = get_server_tools(canonical)
    for t in tools:
        if t.get("name", "").lower() == tool_name.lower():
            return {
                "name": t.get("name"),
                "tool": t.get("name"),
                "server": canonical,
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {}),
            }
    return None
