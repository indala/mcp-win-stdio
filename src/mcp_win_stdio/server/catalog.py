"""
Dynamic Tool Catalog & In-Memory Search Engine for mws server.
Introspects tool schemas dynamically, caches them to server_cache.json, and provides relevance search.
"""

import hashlib
import importlib
import json
import logging
import re
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, NotRequired, Optional, Tuple

from jsonschema import Draft202012Validator
from typing_extensions import TypedDict

from mcp_win_stdio.core.config import SERVER_CACHE_FILE, ensure_workspace_dirs

from .discovery import _denormalize_name, _normalize_name, discover_available_servers
from .process_pool import GLOBAL_POOL

logger = logging.getLogger("mcp_win_stdio.catalog")

# In-memory schema cache: {server_name: {"updated_at": float, "tools": [...]}}
_IN_MEMORY_CACHE_LOCK = threading.RLock()
_IN_MEMORY_CACHE: Dict[str, Dict[str, Any]] = {}
_DISK_CACHE_LOCK = threading.RLock()
_DISK_CACHE_SNAPSHOT: Optional[Dict[str, Any]] = None
_DISK_CACHE_SIGNATURE: Optional[tuple[Any, ...]] = None
_SCHEMA_VALIDATOR_LOCK = threading.Lock()
_SCHEMA_VALIDATOR_CACHE: Dict[str, Draft202012Validator] = {}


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


def _resolve_argument_key(key: str, props: Dict[str, Any], valid_props_lower: Dict[str, str], valid_props_clean: Dict[str, str]) -> str:
    """Resolve an input argument key to its canonical schema property name if matched."""
    if key in props:
        return key
    snake_k = _to_snake_case(key)
    if snake_k in props:
        return snake_k
    camel_k = re.sub(r"_([a-z])", lambda m: m.group(1).upper(), key)
    if camel_k in props:
        return camel_k
    low = key.lower()
    if low in valid_props_lower:
        return valid_props_lower[low]
    clean_k = low.replace("_", "")
    if clean_k in valid_props_clean:
        return valid_props_clean[clean_k]
    if clean_k in COMMON_ALIASES:
        for candidate in COMMON_ALIASES[clean_k]:
            if candidate in props:
                return candidate
    return key


def normalize_arguments(server: str, tool_name: str, arguments: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Intelligently maps parameter aliases, camelCase -> snake_case, and shorthand names
    against the target tool's declared schema properties.
    """
    if not arguments or not isinstance(arguments, dict):
        return arguments or {}

    tool_meta = describe_tool(server, tool_name)
    if not tool_meta:
        return dict(arguments)

    params = tool_meta.get("parameters", {})
    props = params.get("properties", {}) if isinstance(params, dict) else {}
    if not props:
        return dict(arguments)

    normalized: Dict[str, Any] = {}
    valid_props_lower = {k.lower(): k for k in props.keys()}
    valid_props_clean = {k.lower().replace("_", ""): k for k in props.keys()}

    for k, v in arguments.items():
        target_k = _resolve_argument_key(k, props, valid_props_lower, valid_props_clean)
        normalized[target_k] = v

    return normalized


def _get_schema_validator(schema: Dict[str, Any]) -> Draft202012Validator:
    digest = hashlib.sha256(json.dumps(schema, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    with _SCHEMA_VALIDATOR_LOCK:
        validator = _SCHEMA_VALIDATOR_CACHE.get(digest)
        if validator is None:
            if len(_SCHEMA_VALIDATOR_CACHE) >= 512:
                _SCHEMA_VALIDATOR_CACHE.clear()
            validator = Draft202012Validator(schema)
            _SCHEMA_VALIDATOR_CACHE[digest] = validator
        return validator


def normalize_and_validate_arguments(
    server: str,
    tool_name: str,
    arguments: Optional[Dict[str, Any]],
    *,
    tool_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """Normalize aliases, detect collisions, reject unknown params, and validate JSON Schema.

    Returns ``(validated_args, None)`` on success or ``({}, error_message)`` on failure.
    When ``tool_meta`` is unavailable (e.g., mocked/unlisted tool), returns a shallow copy
    unchanged so callers fall back gracefully without silently mutating input dicts.
    """
    if arguments is None:
        raw_args: Dict[str, Any] = {}
    elif not isinstance(arguments, dict):
        return {}, f"Invalid arguments for '{server}.{tool_name}': expected an object/dict."
    else:
        raw_args = arguments

    meta = tool_meta if tool_meta is not None else describe_tool(server, tool_name)
    if not meta:
        return dict(raw_args), None

    schema = meta.get("parameters")
    if not isinstance(schema, dict):
        return dict(raw_args), None

    props = schema.get("properties")
    if not isinstance(props, dict) or not props:
        # Open schema with no declared properties: still validate top-level constraints if any
        if schema:
            validator = _get_schema_validator(schema)
            err = next(validator.iter_errors(raw_args), None)
            if err is not None:
                field_path = ".".join(str(p) for p in err.path) if err.path else "arguments"
                return {}, f"Invalid parameter '{field_path}' for '{server}.{tool_name}': {err.message}"
        return dict(raw_args), None

    valid_props_lower = {k.lower(): k for k in props.keys()}
    valid_props_clean = {k.lower().replace("_", ""): k for k in props.keys()}
    normalized: Dict[str, Any] = {}
    mapped_sources: Dict[str, List[str]] = {}
    unknown_keys: List[str] = []

    for k, v in raw_args.items():
        target_k = _resolve_argument_key(k, props, valid_props_lower, valid_props_clean)
        if target_k not in props:
            unknown_keys.append(k)
            normalized[k] = v
            continue
        mapped_sources.setdefault(target_k, []).append(k)
        normalized[target_k] = v

    collisions = {target: srcs for target, srcs in mapped_sources.items() if len(srcs) > 1}
    if collisions:
        details = "; ".join(f"{target} <- {srcs}" for target, srcs in sorted(collisions.items()))
        return {}, f"Duplicate/conflicting argument aliases for '{server}.{tool_name}': {details}."

    additional_props = schema.get("additionalProperties")
    allows_additional = additional_props is True or isinstance(additional_props, dict)
    if unknown_keys and not allows_additional:
        allowed_list = ", ".join(sorted(props.keys()))
        bad_list = ", ".join(sorted(unknown_keys))
        return (
            {},
            f"Unknown argument(s) for '{server}.{tool_name}': {bad_list}. Allowed parameters: {allowed_list}.",
        )

    # Validate required fields, types, enums, and constraints with JSON Schema Draft 2020-12
    try:
        validator = _get_schema_validator(schema)
        first_err = next(validator.iter_errors(normalized), None)
    except Exception as exc:
        logger.debug("JSON Schema validator error for %s.%s: %s", server, tool_name, type(exc).__name__)
        return {}, f"Schema validation failed for '{server}.{tool_name}': {exc}"

    if first_err is not None:
        field_path = ".".join(str(p) for p in first_err.path) if first_err.path else "arguments"
        return {}, f"Invalid parameter '{field_path}' for '{server}.{tool_name}': {first_err.message}"

    return normalized, None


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
    except Exception as exc:
        logger.debug(
            "Failed to persist tool schema cache to '%s' (%s): %s",
            SERVER_CACHE_FILE,
            type(exc).__name__,
            str(exc),
        )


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


def _server_may_have_allowed_tools(scope_filter: Any, server_name: str) -> bool:
    """Return False when a scope filter definitely permits zero tools on server_name."""
    if scope_filter is None:
        return True
    if not scope_filter.is_server_allowed(server_name):
        return False
    allow_tools = scope_filter.allow_tools
    if allow_tools is None:
        return True
    norm_srv = _normalize_name(server_name).replace("-", "_")
    for entry in allow_tools:
        if "." not in entry:
            return True
        entry_srv = entry.split(".", 1)[0].strip().lower().replace("-", "_")
        if entry_srv == norm_srv:
            return True
    return False


def _filter_tools_for_scope(tools: List[Dict[str, Any]], canonical: str, scope_filter: Any) -> List[Dict[str, Any]]:
    """Apply tool-level scope filtering and return defensive copies so callers cannot mutate cache."""
    if scope_filter is None:
        return deepcopy(tools)
    return [deepcopy(t) for t in tools if scope_filter.is_tool_allowed(canonical, t.get("name", ""))]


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

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter is not None and not _server_may_have_allowed_tools(scope_filter, canonical):
        return []

    if not force_refresh:
        # Check in-memory cache under lock and return defensive copies
        with _IN_MEMORY_CACHE_LOCK:
            mem_entry = _IN_MEMORY_CACHE.get(canonical)
            if mem_entry is not None:
                return _filter_tools_for_scope(mem_entry.get("tools", []), canonical, scope_filter)

        # Check disk cache
        disk_cache = _load_disk_cache()
        if canonical in disk_cache and isinstance(disk_cache[canonical], dict):
            cached_tools = deepcopy(disk_cache[canonical].get("tools", []))
            with _IN_MEMORY_CACHE_LOCK:
                _IN_MEMORY_CACHE[canonical] = {
                    "tools": cached_tools,
                    "updated_at": disk_cache[canonical].get("updated_at", 0),
                }
            return _filter_tools_for_scope(cached_tools, canonical, scope_filter)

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
    cached_copy = deepcopy(tools)
    with _IN_MEMORY_CACHE_LOCK:
        _IN_MEMORY_CACHE[canonical] = {"tools": cached_copy, "updated_at": now}
    disk_cache = _load_disk_cache()
    disk_cache[canonical] = {"tools": deepcopy(cached_copy), "updated_at": now}
    _save_disk_cache(disk_cache)

    return _filter_tools_for_scope(cached_copy, canonical, scope_filter)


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
        if scope_filter and not _server_may_have_allowed_tools(scope_filter, name):
            continue

        if include_tools or refresh:
            tools = get_server_tools(name, force_refresh=refresh)
            has_cached_entry = True
        else:
            with _IN_MEMORY_CACHE_LOCK:
                mem_entry = _IN_MEMORY_CACHE.get(name)
                has_mem_entry = isinstance(mem_entry, dict)
                cached_entry = deepcopy(mem_entry) if has_mem_entry else None
            if cached_entry is None:
                disk_entry = cached_schemas.get(name)
                has_cached_entry = isinstance(disk_entry, dict)
                cached_entry = disk_entry if has_cached_entry else None
            else:
                has_cached_entry = True
            tools = cached_entry.get("tools", []) if isinstance(cached_entry, dict) else []

        # Filter tools if specific tool scope is active
        if scope_filter:
            tools = [t for t in tools if scope_filter.is_tool_allowed(name, t.get("name", ""))]

        has_tool_scope = bool(
            scope_filter is not None
            and (scope_filter.allow_tools is not None or scope_filter.disallow_tools)
        )
        if include_tools or refresh or has_cached_entry:
            known_count = len(tools)
        elif has_tool_scope:
            known_count = None
        else:
            known_count = srv_meta.get("tools_count")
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


def search_tools_paginated(
    query: str = "",
    server: Optional[str] = None,
    limit: int = 25,
    offset: int = 0,
    detail: bool = False,
) -> Dict[str, Any]:
    """Search tools and return a paginated envelope with total/offset/limit/has_more/next_offset."""
    available = discover_available_servers()
    if server:
        norm_srv = _normalize_name(server)
        targets = [norm_srv] if norm_srv in available else []
    else:
        targets = list(available.keys())

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter:
        targets = [srv for srv in targets if _server_may_have_allowed_tools(scope_filter, srv)]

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
                haystack = f"{name} {desc} {' '.join(param_names)} {srv}".lower()
                score = 0
                if query.lower() in name.lower():
                    score += 100
                if query.lower() in haystack:
                    score += 50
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
                    item["parameters"] = deepcopy(params)
                results.append(item)

    if not is_wildcard:
        results.sort(key=lambda x: x["score"], reverse=True)

    safe_limit = max(1, int(limit))
    safe_offset = max(0, int(offset))
    total = len(results)
    page = results[safe_offset : safe_offset + safe_limit]
    has_more = (safe_offset + len(page)) < total
    next_offset = (safe_offset + len(page)) if has_more else None

    for r in page:
        r.pop("score", None)

    return {
        "results": [dict(r) for r in page],
        "total": total,
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": has_more,
        "next_offset": next_offset,
    }


def search_tools(
    query: str = "",
    server: Optional[str] = None,
    limit: int = 25,
    offset: int = 0,
    detail: bool = False,
) -> List[Dict[str, Any]]:
    """
    Dynamically search all tools across all servers or within a specific server.
    Matches tool names, descriptions, and parameter properties.
    Returns compact signatures by default (saving context tokens), or full schemas when detail=True.
    When query is empty or '*', returns tools for target server(s) with clean 1-line signatures.
    """
    page = search_tools_paginated(query=query, server=server, limit=limit, offset=offset, detail=detail)
    return page["results"]


def find_servers_for_tool(tool_name: str) -> List[str]:
    """Find all servers that implement a given tool name within the active scope."""
    clean_name = tool_name.lower().strip()
    available = discover_available_servers()

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()
    matches: List[str] = []
    for srv in available.keys():
        if scope_filter is not None and not scope_filter.is_tool_allowed(srv, clean_name):
            continue
        for t in get_server_tools(srv):
            t_name = t.get("name", "")
            if t_name.lower() == clean_name:
                if scope_filter is not None and not scope_filter.is_tool_allowed(srv, t_name):
                    continue
                matches.append(srv)
                break
    return matches


def describe_tool(server: str, tool_name: str) -> Optional[Dict[str, Any]]:
    """Get full schema and parameter definitions for a specific tool within the active scope."""
    canonical = _normalize_name(server)

    from mcp_win_stdio.core.permissions import CURRENT_SCOPE_FILTER

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter is not None:
        if not scope_filter.is_server_allowed(canonical):
            return None
        if not scope_filter.is_tool_allowed(canonical, tool_name):
            return None

    tools = get_server_tools(canonical)
    for t in tools:
        t_name = t.get("name", "")
        if t_name.lower() == tool_name.lower():
            if scope_filter is not None and not scope_filter.is_tool_allowed(canonical, t_name):
                return None
            return {
                "name": t_name,
                "tool": t_name,
                "server": canonical,
                "description": t.get("description", ""),
                "parameters": deepcopy(t.get("parameters", {})),
            }
    return None
