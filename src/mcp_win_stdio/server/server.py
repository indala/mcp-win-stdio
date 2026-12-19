"""
FastMCP Server definition for mws.
Universal Dynamic On-Demand MCP Gateway & Tool Router.
"""

import json
import re
import threading
import time
import uuid
import weakref
from typing import Any, Dict, List, Optional, Union

try:
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP
except (ImportError, ModuleNotFoundError):
    try:
        from mcp.server.fastmcp import (
            Context,  # type: ignore[import-not-found]
            FastMCP,  # type: ignore[import-not-found]
        )
    except (ImportError, ModuleNotFoundError):
        Context = Any  # type: ignore[assignment]
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

from mcp.types import CallToolResult, TextContent

from mcp_win_stdio.core.context import GLOBAL_CONTEXT
from mcp_win_stdio.core.gateway_authorization import (
    GATEWAY_TOOL_POLICIES,
    authorize_child_tool,
    authorize_gateway_tool,
    authorize_workflow_scope,
    get_visible_workflow_scopes,
)
from mcp_win_stdio.core.permissions import (
    CURRENT_AUTH_MODE,
    CURRENT_AUTHENTICATED,
    CURRENT_PRINCIPAL_ID,
    CURRENT_SESSION_ID,
)
from mcp_win_stdio.core.workflows import (
    delete_workflow as core_delete_workflow,
)
from mcp_win_stdio.core.workflows import (
    list_workflows as core_list_workflows,
)
from mcp_win_stdio.core.workflows import (
    run_workflow as core_run_workflow,
)
from mcp_win_stdio.core.workflows import (
    save_workflow as core_save_workflow,
)
from mcp_win_stdio.core.workflows import (
    validate_workflow_preflight,
)

from .catalog import (
    describe_tool as catalog_describe_tool,
)
from .catalog import (
    discover_available_servers,
    find_servers_for_tool,
    generate_compact_signature,
    get_server_catalog,
    normalize_arguments,
)
from .catalog import (
    search_tools as catalog_search_tools,
)
from .concurrency import DEFAULT_CONCURRENCY_POLICIES, GLOBAL_CONCURRENCY_LOCKS
from .config import canonicalize_server_name
from .engineering import plan_engineering_task as build_engineering_plan
from .engineering_report import create_engineering_report as build_engineering_report
from .process_pool import GLOBAL_POOL

_MAX_DESC_CHARS = 160
_MAX_TOTAL_SUMMARY_CHARS = 2500
_MAX_INSTRUCTIONS_SUMMARY_CHARS = 4500
_CONTEXT_SESSION_CLEANUP_LOCK = threading.Lock()
_CONTEXT_SESSION_CLEANUP_STATE_KEY = "_mws_context_cleanup_session_id"
_MODERN_STREAM_SESSIONS_LOCK = threading.Lock()
_MODERN_STREAM_SESSIONS: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()

try:
    from mcp.server.connection import NotifyOnlyOutbound as _MCPNotifyOnlyOutbound
except Exception:
    _MCPNotifyOnlyOutbound = None  # type: ignore[assignment]


def _sanitize_summary_text(text: str, max_len: int = _MAX_DESC_CHARS) -> str:
    """Normalize whitespace, strip control characters, and cap length for untrusted metadata."""
    cleaned = "".join(ch if ch >= " " or ch in "\t\n\r" else " " for ch in str(text))
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > max_len:
        return collapsed[: max_len - 3].rstrip() + "..."
    return collapsed


def _get_installed_server_summaries(
    max_total_chars: int = _MAX_TOTAL_SUMMARY_CHARS,
) -> tuple[List[tuple[str, str]], int]:
    """
    Return (summaries, omitted_count) for currently installed servers at startup,
    respecting a total character budget so many plugins cannot bloat context.
    """
    try:
        discovered = discover_available_servers()
    except Exception:
        return [], 0

    try:
        from mcp_win_stdio.core.discovery import BUILTIN_SERVERS
    except Exception:
        BUILTIN_SERVERS = {}

    summaries: List[tuple[str, str]] = []
    total_chars = 0
    all_names = sorted(discovered.keys())
    for idx, srv_name in enumerate(all_names):
        meta = discovered[srv_name]
        builtin_meta = BUILTIN_SERVERS.get(srv_name, {})
        raw_desc = (
            builtin_meta.get("description")
            or meta.get("description")
            or f"{srv_name} MCP server"
        )
        desc = _sanitize_summary_text(raw_desc)
        line_len = len(srv_name) + len(desc) + 5  # "- <name>: <desc>\n"
        if summaries and total_chars + line_len > max_total_chars:
            return summaries, len(all_names) - idx
        summaries.append((srv_name, desc))
        total_chars += line_len
    return summaries, 0


def build_gateway_instructions() -> str:
    """Build detailed agent guidance and the available server inventory."""
    lines = [
        "mws is the Unified On-Demand MCP Gateway. Servers and their tools are managed automatically on demand.",
        "",
        "## Available Servers & Capabilities",
    ]

    summaries, omitted = _get_installed_server_summaries(max_total_chars=_MAX_INSTRUCTIONS_SUMMARY_CHARS)
    if summaries:
        for name, desc in summaries:
            lines.append(f"- `{name}`: {desc}")
    else:
        lines.append("- No servers discovered at startup. Call `list_servers()` to inspect.")
    if omitted > 0:
        lines.append(f"- ... (+{omitted} more servers omitted; call `list_servers()` for the full list)")

    lines.extend(
        [
            "",
            "## Agent Guidance",
            "1. **Discover & Inspect Tools**:",
            "   - Use `list_servers(server=..., include_tools=True, include_signatures=True)` to inspect available servers and their tools.",
            "   - Use `search_tools(query=..., server=..., limit=25, detail=False)` to find tools by keyword, and `describe_tool(server=..., tool=...)` for the exact JSON schema before calling unfamiliar tools.",
            "2. **Execute Tools & Workflows**:",
            "   - Single call: `call_tool(server=..., tool=..., arguments={...})`.",
            "   - Batch / DAG execution: `parallel_execute(calls=[...])` (up to 32 calls, optional `depends_on`). Cross-server calls may overlap; same-server calls overlap only for audited parallel-safe tools.",
            "   - Reusable chains: `save_workflow`, `run_workflow`, `list_workflows`, `delete_workflow`.",
            "3. **Session Context Injection (`manage_context`)**:",
            "   - Set defaults once with `manage_context(action='set'|'push'|'pop'|'get'|'clear'|'session_info', type=..., value=...)` so child calls omit repeated parameters.",
            "   - Supported types: `'db_connection'` (`db`, `excel-db`), `'ssh_host'` (`ssh`), `'workspace'` (tools with workspace/directory params & terminal fallback), `'workbook'` (`excel`, `excel-db`), `'terminal'` (`terminal`).",
            "   - Prefer `push`/`pop` when temporarily switching context so the previous scope is preserved.",
            "4. **Large Outputs, Resources, Prompts & Sessions**:",
            "   - Oversized tool responses automatically spill to durable artifacts; page through them with `read_artifact(artifact_id=..., offset=..., limit=...)`.",
            "   - Proxy server resources and prompts via `list_server_resources`, `list_server_resource_templates`, `read_server_resource`, `list_server_prompts`, and `get_server_prompt`.",
            "5. **Structured Engineering Audits & Reports (Optional)**:",
            "   - For multi-server audits or investigations, `plan_engineering_task(task=..., project_path=...)` generates a read-only investigation plan and `create_engineering_report(...)` writes a durable JSON + Markdown report under `<project_path>/.mws/reports/engineering/`.",
        ]
    )
    return "\n".join(lines)


def _normalize_internal_content_blocks(payload: Dict[str, Any]) -> bool:
    """Convert non-standard {'type': 'json', 'data': ...} content blocks to MCP text blocks.

    Mutates a parsed response dict in place and returns True if any block was converted.
    Leaves standard MCP blocks (text, image, audio, resource, resource_link) and all
    metadata fields (isError, result_status, server, tool, _artifact, etc.) intact.
    """
    changed = False
    content = payload.get("content")
    if isinstance(content, list):
        normalized_content: List[Any] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "json" and "data" in item:
                normalized_content.append(
                    {
                        "type": "text",
                        "text": json.dumps(item["data"], ensure_ascii=False, default=str),
                    }
                )
                changed = True
            else:
                normalized_content.append(item)
        if changed:
            payload["content"] = normalized_content

    results = payload.get("results")
    if isinstance(results, list):
        for entry in results:
            if isinstance(entry, dict) and isinstance(entry.get("result"), dict):
                if _normalize_internal_content_blocks(entry["result"]):
                    changed = True

    return changed


def _normalize_gateway_tool_result(tool_name: str, result: Any) -> Any:
    """Ensure external MCP clients never receive non-standard {'type': 'json'} blocks."""
    if tool_name not in ("call_tool", "parallel_execute", "run_workflow"):
        return result
    content = getattr(result, "content", None)
    if not isinstance(content, list) or not content:
        return result

    updated_content: List[Any] = []
    changed = False
    for item in content:
        if getattr(item, "type", None) == "text" and isinstance(getattr(item, "text", None), str):
            try:
                parsed = json.loads(item.text)
            except (TypeError, ValueError):
                updated_content.append(item)
                continue
            if isinstance(parsed, dict) and _normalize_internal_content_blocks(parsed):
                updated_text = json.dumps(parsed, ensure_ascii=False)
                if hasattr(item, "model_copy"):
                    updated_content.append(item.model_copy(update={"text": updated_text}))
                else:
                    updated_content.append(TextContent(type="text", text=updated_text))
                changed = True
            else:
                updated_content.append(item)
        else:
            updated_content.append(item)

    if not changed:
        return result
    if hasattr(result, "model_copy"):
        return result.model_copy(update={"content": updated_content})
    return result


class GatewayMCPServer(FastMCP):  # type: ignore[reportGeneralTypeIssues]
    """Apply one invocation-time policy check before any registered tool handler runs."""

    async def call_tool(
        self,
        name: str,
        arguments: Dict[str, Any],
        context: Optional[Any] = None,
    ) -> Any:
        if name not in GATEWAY_TOOL_POLICIES:
            return CallToolResult(
                is_error=True,
                content=[TextContent(type="text", text=f"Authorization Denied: No policy is registered for '{name}'.")],
            )

        principal_id = CURRENT_PRINCIPAL_ID.get()
        authenticated = CURRENT_AUTHENTICATED.get()
        if context is None:
            session_id = "local:stdio"
            principal_id = principal_id or "local:process"
            authenticated = True
        else:
            try:
                session_id = _resolve_session_id(context)
            except RuntimeError as exc:
                return CallToolResult(
                    is_error=True,
                    content=[TextContent(type="text", text=f"Authorization Denied: {exc}")],
                )

            request_context = getattr(context, "request_context", None)
            request = getattr(request_context, "request", None)
            if request is None and not principal_id:
                principal_id = f"local:{session_id}"
                authenticated = True
            elif CURRENT_AUTH_MODE.get() != "none" and not principal_id:
                return CallToolResult(
                    is_error=True,
                    content=[
                        TextContent(
                            type="text",
                            text="Authorization Denied: Authenticated principal identity is missing.",
                        )
                    ],
                )

        session_token = CURRENT_SESSION_ID.set(session_id)
        principal_token = CURRENT_PRINCIPAL_ID.set(principal_id)
        authenticated_token = CURRENT_AUTHENTICATED.set(authenticated)
        try:
            permitted, error = authorize_gateway_tool(name, arguments)
            if not permitted:
                return CallToolResult(
                    is_error=True,
                    content=[
                        TextContent(
                            type="text",
                            text=error or f"Authorization Denied: Gateway operation '{name}' is not permitted.",
                        )
                    ],
                )
            raw_result = await super().call_tool(name, arguments, context)
            return _normalize_gateway_tool_result(name, raw_result)
        finally:
            CURRENT_AUTHENTICATED.reset(authenticated_token)
            CURRENT_PRINCIPAL_ID.reset(principal_token)
            CURRENT_SESSION_ID.reset(session_token)


# The MCP server name is "mws"
mcp = GatewayMCPServer("mws", instructions=build_gateway_instructions())


def _resolve_session_id(ctx: Any = None) -> str:
    """
    Resolves session ID strictly from trusted transport identity:
    1. Active transport-level session or connection:
       - Checks connection.session_id (if available on the transport).
       - Checks connection.state dict for persistent per-connection identifier.
       - Checks ctx.session attributes (session_id, id).
    2. Fallback to 'default' session ONLY when ctx is None (standard single-client stdio mode).
    3. If ctx is provided but has no transport identity, raises RuntimeError to prevent
       cross-client pollution or session spoofing.
    Caller-supplied session IDs and unvalidated request headers are never accepted.
    """
    if ctx is not None:
        conn = None
        session_id = None
        is_modern_stream = False
        try:
            # 1. Inspect request_context and underlying connection
            req_ctx = getattr(ctx, "request_context", None) or getattr(ctx, "_request_context", None)
            sess = getattr(req_ctx, "session", None) if req_ctx is not None else getattr(ctx, "session", None)
            if sess is not None:
                conn = getattr(sess, "_connection", None)
                if conn is not None:
                    transport_session_id = getattr(conn, "session_id", None)
                    if transport_session_id:
                        session_id = str(transport_session_id)
                    else:
                        outbound = getattr(conn, "outbound", None)
                        if _MCPNotifyOnlyOutbound is not None and isinstance(outbound, _MCPNotifyOnlyOutbound):
                            # Modern (2026-07-28) duplex streams create a fresh Connection per request
                            # and tear down conn.exit_stack at the end of every request, while sharing
                            # one connection-scoped NotifyOnlyOutbound instance for the stream's lifetime.
                            is_modern_stream = True
                            with _MODERN_STREAM_SESSIONS_LOCK:
                                existing = _MODERN_STREAM_SESSIONS.get(outbound)
                                if existing:
                                    session_id = existing
                                else:
                                    session_id = f"mcp_conn_{uuid.uuid4().hex[:12]}"
                                    _MODERN_STREAM_SESSIONS[outbound] = session_id
                                    weakref.finalize(outbound, GLOBAL_CONTEXT.release_session, session_id)
                        else:
                            state = getattr(conn, "state", None)
                            if isinstance(state, dict):
                                if "_mws_session_id" not in state:
                                    state["_mws_session_id"] = f"mcp_conn_{uuid.uuid4().hex[:12]}"
                                session_id = str(state["_mws_session_id"])
        except Exception:
            pass

        if conn is not None and session_id:
            if not is_modern_stream:
                _register_context_session_cleanup(conn, session_id)
            return session_id

        raise RuntimeError(
            "Unable to resolve trusted transport identity from request context. "
            "Multi-client requests must have a valid transport session or connection."
        )

    # Only when ctx is None (stdio CLI or single-agent local mode) do we use "default"
    return "default"


def _register_context_session_cleanup(conn: Any, session_id: str) -> None:
    """Release transport-scoped context when the MCP connection's exit stack closes."""
    exit_stack = getattr(conn, "exit_stack", None)
    register_callback = getattr(exit_stack, "callback", None)
    if not callable(register_callback):
        return

    state = getattr(conn, "state", None)
    if not isinstance(state, dict):
        register_callback(GLOBAL_CONTEXT.release_session, session_id)
        return

    with _CONTEXT_SESSION_CLEANUP_LOCK:
        if state.get(_CONTEXT_SESSION_CLEANUP_STATE_KEY) == session_id:
            return
        register_callback(GLOBAL_CONTEXT.release_session, session_id)
        state[_CONTEXT_SESSION_CLEANUP_STATE_KEY] = session_id



def _proxy_server_capability(server: str, method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    clean_server = canonicalize_server_name(server)
    available = discover_available_servers()
    if clean_server not in available:
        return {
            "isError": True,
            "error": f"Unknown server '{server}'. Use list_servers to see available servers.",
        }

    try:
        with GLOBAL_POOL.lease(clean_server) as proc:
            result = proc.request_capability(method, params)
        GLOBAL_POOL.circuit_breaker.record_success(clean_server)
    except (TimeoutError, ConnectionError, RuntimeError, BrokenPipeError) as exc:
        error = str(exc)
        if isinstance(exc, RuntimeError) and error.startswith(f"MCP Error from '{clean_server}'"):
            GLOBAL_POOL.circuit_breaker.record_success(clean_server)
        else:
            GLOBAL_POOL.circuit_breaker.record_infrastructure_failure(clean_server, error)
        return {
            "isError": True,
            "server": clean_server,
            "capability": method,
            "error": error,
        }

    payload = {**result, "server": clean_server} if isinstance(result, dict) else {
        "server": clean_server, "result": result,
    }
    from mcp_win_stdio.core.artifacts import maybe_spill_to_artifact

    _, payload = maybe_spill_to_artifact(payload)
    return payload


@mcp.tool()
def list_server_resources(server: str, cursor: Optional[str] = None) -> Dict[str, Any]:
    """
    List resources exposed by a child MCP server.
    Returns the server's page and any nextCursor value for follow-up requests.

    Args:
        server: Target server name (e.g. 'rag', 'db').
        cursor: Optional pagination cursor returned by a previous request.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "resources/list", params)


@mcp.tool()
def list_server_resource_templates(server: str, cursor: Optional[str] = None) -> Dict[str, Any]:
    """
    List resource templates exposed by a child MCP server.

    Args:
        server: Target server name.
        cursor: Optional pagination cursor returned by a previous request.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "resources/templates/list", params)


@mcp.tool()
def read_server_resource(server: str, uri: str) -> Dict[str, Any]:
    """
    Read a resource URI from a child MCP server.

    Args:
        server: Target server name.
        uri: Resource URI returned by list_server_resources.
    """
    return _proxy_server_capability(server, "resources/read", {"uri": uri})


@mcp.tool()
def list_server_prompts(server: str, cursor: Optional[str] = None) -> Dict[str, Any]:
    """
    List prompt templates exposed by a child MCP server.

    Args:
        server: Target server name.
        cursor: Optional pagination cursor returned by a previous request.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "prompts/list", params)


@mcp.tool()
def get_server_prompt(
    server: str,
    name: str,
    arguments: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """
    Get a rendered prompt from a child MCP server.

    Args:
        server: Target server name.
        name: Prompt name returned by list_server_prompts.
        arguments: Optional prompt arguments as string key/value pairs.
    """
    return _proxy_server_capability(
        server,
        "prompts/get",
        {"name": name, "arguments": arguments or {}},
    )


def _redact_context_value(ctype: Optional[str], val: Any) -> Any:
    """Redact sensitive environment values from terminal context before returning to callers."""
    if (ctype or "").lower().strip() == "terminal" and isinstance(val, dict):
        redacted = dict(val)
        if isinstance(redacted.get("env"), dict):
            redacted["env"] = {k: "******" for k in redacted["env"]}
        return redacted
    return val


@mcp.tool()
def manage_context(
    action: str = "get",
    type: Optional[str] = None,
    value: Optional[Union[str, Dict[str, Any]]] = None,
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Manage scoped session context stacks for this MWS gateway session.
    Context values are automatically injected into eligible target servers when parameters are omitted,
    eliminating argument repetition. Independent stacks ensure changing one context never alters another.
    Session identity is securely derived from the transport connection to prevent cross-agent interference.

    Actions:
      - 'get':           Get active context value for a type, or snapshot of all if type is omitted.
      - 'set':           Set or replace active value for a context type.
      - 'push':          Push a new temporary value onto stack (preserves previous value for later pop).
      - 'pop':           Pop active value from stack, restoring previous context.
      - 'clear':         Clear a specific context stack or all stacks.
      - 'session_info':  Inspect the calling client's own active session and idle duration.
      - 'list_sessions': Alias for 'session_info' (intentionally scoped to the caller's session to prevent cross-client session enumeration).

    Supported Types & Injection Scope:
      - 'db_connection': Active database connection alias (injected into 'db' and 'excel-db').
      - 'ssh_host':      Active remote SSH host alias (injected into 'ssh').
      - 'workspace':     Active project/workspace directory (injected only into tools with workspace/directory params, and as terminal fallback).
      - 'workbook':      Active Excel workbook file (injected into 'excel' and 'excel-db').
      - 'terminal':      Active terminal execution configuration (shell type, workspace, optional env overrides; injected into 'terminal').
    """
    act = action.lower().strip()
    scoped_session_id = CURRENT_SESSION_ID.get()
    context_session_id = _resolve_session_id(ctx) if ctx is not None else None
    if scoped_session_id and context_session_id and scoped_session_id != context_session_id:
        return {
            "isError": True,
            "error": "Authorization Denied: Request context does not match the active transport session.",
        }
    sid = context_session_id or scoped_session_id or _resolve_session_id()
    session = GLOBAL_CONTEXT.get_session(sid)

    if type and act != "clear":
        norm_type = type.lower().strip()
        if norm_type == "server":
            return {
                "status": "error",
                "error": "Server activation context is not supported. Pass the server directly to call_tool.",
            }
        if norm_type == "tool":
            return {
                "status": "error",
                "error": "Tool activation context is not supported. Pass 'name' directly to call_tool.",
            }

    if act in ("list_sessions", "session_info"):
        now = time.time()
        idle = max(0.0, now - session.last_accessed_at)
        created_ago = max(0.0, now - session.created_at)
        return {
            "status": "success",
            "scope": "caller_only",
            "sessions": [
                {
                    "session_id": session.session_id,
                    "is_active": idle <= GLOBAL_CONTEXT.active_lease_seconds,
                    "idle_seconds": round(idle, 1),
                    "created_seconds_ago": round(created_ago, 1),
                }
            ],
        }

    if act == "get":
        if not type:
            return {"status": "success", "session_id": session.session_id, "contexts": session.snapshot()}
        return {
            "status": "success",
            "session_id": session.session_id,
            "type": type,
            "active": _redact_context_value(type, session.get(type)),
        }
    elif act == "set":
        if not type or value is None:
            return {"status": "error", "error": "Both 'type' and 'value' are required for 'set'."}
        stored_val: Any = value
        if type.lower().strip() == "terminal" and isinstance(value, str):
            try:
                parsed = json.loads(value)
                if not isinstance(parsed, dict):
                    return {"status": "error", "error": "Terminal context value must be a JSON object/dictionary."}
                stored_val = parsed
            except Exception as exc:
                return {"status": "error", "error": f"Invalid JSON for terminal context: {exc}"}
        session.set(type, stored_val)
        safe_val = _redact_context_value(type, stored_val)
        return {
            "status": "success",
            "session_id": session.session_id,
            "message": f"Context '{type}' set.",
            "active": safe_val,
        }
    elif act == "push":
        if not type or value is None:
            return {"status": "error", "error": "Both 'type' and 'value' are required for 'push'."}
        stored_val = value
        if type.lower().strip() == "terminal" and isinstance(value, str):
            try:
                parsed = json.loads(value)
                if not isinstance(parsed, dict):
                    return {"status": "error", "error": "Terminal context value must be a JSON object/dictionary."}
                stored_val = parsed
            except Exception as exc:
                return {"status": "error", "error": f"Invalid JSON for terminal context: {exc}"}
        session.push(type, stored_val)
        safe_val = _redact_context_value(type, stored_val)
        return {
            "status": "success",
            "session_id": session.session_id,
            "message": f"Context '{type}' pushed onto stack.",
            "active": safe_val,
            "depth": len(session._stacks.get(type.lower().strip(), [])),
        }
    elif act == "pop":
        if not type:
            return {"status": "error", "error": "'type' is required for 'pop'."}
        removed = _redact_context_value(type, session.pop(type))
        new_active = _redact_context_value(type, session.get(type))
        return {
            "status": "success",
            "session_id": session.session_id,
            "popped": removed,
            "active": new_active,
            "message": f"Context '{type}' popped. Restored previous context.",
        }
    elif act == "clear":
        session.clear(type)
        return {
            "status": "success",
            "session_id": session.session_id,
            "message": f"Context '{type}' cleared." if type else "All contexts cleared.",
        }
    else:
        return {
            "status": "error",
            "error": f"Unknown action '{action}'. Supported actions: 'get', 'set', 'push', 'pop', 'clear', 'session_info', 'list_sessions'.",
        }


@mcp.tool()
def plan_engineering_task(
    task: str,
    project_path: Optional[str] = None,
    max_tools_per_stage: int = 4,
) -> Dict[str, Any]:
    """
    Convert a natural-language engineering objective into a transparent, multi-server investigation plan.

    Classifies the task, maps stages to installed MCP capabilities, and recommends matching child tools.
    Planning only: this tool does not execute child tools, run commands, change files, or access databases.
    Review the returned plan before taking any execution action.

    Args:
        task: Engineering objective, e.g. "Audit the author submission lifecycle end to end".
        project_path: Optional project/repository path to record as the intended scope. This does not
            configure workspace context or cause project files to be read.
        max_tools_per_stage: Maximum matching tool recommendations per stage (1-10, default 4).
    """
    return build_engineering_plan(
        task=task,
        project_path=project_path,
        max_tools_per_stage=max_tools_per_stage,
    )


@mcp.tool()
def create_engineering_report(
    task: str,
    project_path: str,
    intent: str = "",
    plan_id: str = "",
    planned_stage_ids: Optional[List[str]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    findings: Optional[List[Dict[str, Any]]] = None,
    test_results: Optional[List[Dict[str, Any]]] = None,
    unresolved_questions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Validate agent-collected engineering evidence and write a durable JSON + Markdown report.

    Evidence records identify the stage, source MCP server/tool, status, and factual summary.
    Optional source_refs must point to existing project-relative files and valid line ranges.
    Findings link to evidence IDs (E001, E002, ...); test results are recorded separately.

    Writes only beneath <project_path>/.mws/reports/engineering/. It does not execute child
    tools, run tests, access databases, or independently verify submitted claims.

    Args:
        task: Engineering objective described in the report.
        project_path: Existing absolute project directory; report output stays inside it.
        intent: Intent returned by plan_engineering_task.
        plan_id: Plan ID returned by plan_engineering_task, if available.
        planned_stage_ids: Stage IDs from the plan; evidence records must use one of these IDs when supplied.
        evidence: Up to 100 records with stage_id, server, tool, status, summary, source_refs.
        findings: Up to 100 findings with title, severity, status, description, evidence_ids.
        test_results: Up to 100 test summaries with suite, status, summary, and optional counts.
        unresolved_questions: Questions that remain unanswered after investigation.
    """
    return build_engineering_report(
        task=task,
        project_path=project_path,
        intent=intent,
        plan_id=plan_id,
        planned_stage_ids=planned_stage_ids,
        evidence=evidence,
        findings=findings,
        test_results=test_results,
        unresolved_questions=unresolved_questions,
    )


@mcp.tool()
def list_servers(
    server: Optional[str] = None,
    include_tools: bool = False,
    include_signatures: bool = False,
    refresh: bool = False,
) -> Dict[str, Any]:
    """
    Dynamically lists all available MCP servers or inspects a specific server.
    Returns installed status, tool counts, and capability descriptions.
    Servers are started and managed automatically on demand via call_tool.

    Args:
        server: Optional server name to inspect (e.g. 'excel', 'db', 'tsc'). When provided, only returns that server.
        include_tools: If True, includes tool names for each server.
        include_signatures: If True (with include_tools), includes compact parameter signatures for each tool.
        refresh: If True, forces re-probing of server tools.
    """
    return get_server_catalog(
        server=server,
        include_tools=include_tools,
        include_signatures=include_signatures,
        refresh=refresh,
    )


@mcp.tool()
def search_tools(
    query: str = "",
    server: Optional[str] = None,
    limit: int = 25,
    detail: bool = False,
) -> List[Dict[str, Any]]:
    """
    Search for tools across all available MCP servers using natural language keywords.
    Returns compact signatures by default (saving context tokens), or full schemas when detail=True.

    Args:
        query: Search keywords (e.g. 'read excel range', 'postgres table ddl', 'git branch').
        server: Optional server filter (e.g. 'excel', 'db', 'git', 'ssh', 'tsc', 'arch').
        limit: Maximum number of matching tools to return (default: 10).
        detail: If True, includes full JSON parameter schemas. Default False returns compact signatures.
    """
    return catalog_search_tools(query=query, server=server, limit=limit, detail=detail)


@mcp.tool()
def describe_tool(
    name: Optional[str] = None,
    server: Optional[str] = None,
    tool_name: Optional[str] = None,
    tool: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Get full parameter schema, data types, required fields, and docstring for a specific tool.
    Pass the server name when a tool exists on multiple servers. Use search_tools for discovery.

    Args:
        name: The tool name to describe (e.g. 'read_query', 'get_workbook_info', 'ssh_exec').
        server: Optional target server name. Auto-resolved from catalog if omitted.
        tool_name: Alias for name.
        tool: Alias for name.
    """
    raw_tool = name or tool_name or tool
    if not raw_tool:
        return {
            "error": "Missing 'name' parameter. Please specify the name of the tool to describe (e.g. name='read_query').",
        }
    target_tool = str(raw_tool).strip()
    target_server = canonicalize_server_name(server)
    available_servers = discover_available_servers()

    # Smart Recovery 1: If 'name' is actually a registered server name (e.g. agent called describe_tool(name="db"))
    clean_target = canonicalize_server_name(target_tool)
    if clean_target in available_servers:
        cat_data = get_server_catalog(
            server=clean_target,
            include_tools=True,
            include_signatures=True,
        )
        srv_info = cat_data.get("servers", {}).get(clean_target, {})
        tools_list = srv_info.get("tools", [])
        sample_name = "read_query"
        if tools_list:
            first_t = tools_list[0]
            sample_name = first_t.get("name") if isinstance(first_t, dict) else str(first_t).split("(")[0]
        return {
            "notice": f"'{target_tool}' is a sub-server, not a single tool.",
            "server": clean_target,
            "description": srv_info.get("description", ""),
            "tool_count": len(tools_list),
            "hint": f"Search for a specific capability with search_tools, or describe a tool using describe_tool(name='{sample_name}', server='{clean_target}'). Execute it directly with call_tool(name='{sample_name}', server='{clean_target}', arguments={{...}}).",
            "available_tools": tools_list[:15],
            "has_more_tools": len(tools_list) > 15,
        }

    # Smart Recovery 2: Dot notation in name (e.g. 'db.read_query')
    if "." in target_tool:
        prefix, actual_tool = target_tool.split(".", 1)
        norm_prefix = canonicalize_server_name(prefix)
        if norm_prefix in available_servers:
            target_server = norm_prefix
            target_tool = actual_tool

    if not target_server:
        candidates = find_servers_for_tool(target_tool)
        if len(candidates) == 1:
            target_server = candidates[0]
        elif len(candidates) > 1:
            return {
                "error": f"Tool '{target_tool}' exists on multiple servers: {candidates}. Please specify 'server'.",
                "candidate_servers": candidates,
            }
        else:
            return {
                "error": f"Tool '{target_tool}' not found on any registered server. Use search_tools to discover available tools."
            }

    res = catalog_describe_tool(target_server, target_tool)
    if not res:
        return {
            "error": f"Tool '{target_tool}' not found on server '{target_server}'. Use search_tools to discover available tools."
        }
    return res


def _extract_tool_payload(res: Any) -> Optional[Dict[str, Any]]:
    """Extract structured dict payload from either a direct dict or MCP content envelope."""
    if not isinstance(res, dict):
        return None
    if "status" in res or "config" in res or "cleared" in res:
        return res
    content = res.get("content")
    if isinstance(content, list):
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "json" and isinstance(item.get("data"), dict):
                return item["data"]
            if item.get("type") == "text" and isinstance(item.get("text"), str):
                try:
                    parsed = json.loads(item["text"])
                    if isinstance(parsed, dict):
                        return parsed
                except Exception:
                    pass
    return None


@mcp.tool()
def call_tool(
    name: Optional[str] = None,
    arguments: Optional[Union[Dict[str, Any], str]] = None,
    server: Optional[str] = None,
    tool_name: Optional[str] = None,
    tool: Optional[str] = None,
    ctx: Optional[Context] = None,
) -> Any:
    """
    Execute a tool dynamically on a target MCP server with smart auto-routing and context stack inheritance.
    Spawns the child server process on-demand if not already running,
    forwards the execution, and returns structured results with context protection.
    Automatically normalizes parameter aliases and camelCase names.

    Routing & Context:
    - If 'server' is omitted, 'call_tool' resolves a unique match from the tool catalog.
    - If a tool exists on multiple servers, specify 'server' explicitly.
    - Child servers are started on demand and reused automatically.
    - Contextual parameters ('connection', 'host', 'workspace', 'workbook') are auto-injected from session context.
    - Supports dot notation (e.g. 'db.read_query', 'excel.preview_sheet').
    - Accepts 'name' (primary) as well as legacy aliases ('tool_name', 'tool').
    - Sessions are isolated via transport-level session identity to prevent multi-agent crosstalk.

    Args:
        name: The tool name to execute (e.g. 'read_query', 'preview_sheet', 'get_workbook_info'). Use search_tools to discover names.
        arguments: Dictionary of arguments matching the tool's parameter schema.
        server: Optional target server name (e.g. 'db', 'excel', 'word', 'tsc', 'ssh', 'git', 'arch').
        tool_name: Alias for name.
        tool: Alias for name.
    """
    # Defensive recovery for legacy positional invocations: call_tool(server, tool, args)
    if isinstance(server, (dict, list)) and isinstance(arguments, str) and isinstance(name, str):
        actual_server = name
        actual_tool = arguments
        actual_args = server
        name = actual_tool
        arguments = actual_args
        server = actual_server

    # Accept 'name' (primary), 'tool_name', or 'tool'
    raw_tool = name or tool_name or tool
    target_tool = str(raw_tool or "").strip()
    target_server = canonicalize_server_name(server)

    available_servers = discover_available_servers()
    scoped_session_id = CURRENT_SESSION_ID.get()
    context_session_id = _resolve_session_id(ctx) if ctx is not None else None
    if scoped_session_id and context_session_id and scoped_session_id != context_session_id:
        return {
            "isError": True,
            "error": "Authorization Denied: Request context does not match the active transport session.",
        }
    sid = context_session_id or scoped_session_id or _resolve_session_id()
    session = GLOBAL_CONTEXT.get_session(sid)

    # Argument validation & JSON string handling
    if isinstance(arguments, str):
        try:
            parsed_args = json.loads(arguments)
            if isinstance(parsed_args, dict):
                arguments = parsed_args
            else:
                return {
                    "isError": True,
                    "error": f"Invalid 'arguments' parameter: expected a JSON object/dictionary, got {type(parsed_args).__name__}. Example: {{\"key\": \"value\"}}",
                }
        except Exception as json_err:
            return {
                "isError": True,
                "error": f"Invalid 'arguments' parameter: could not parse string as JSON object ({json_err}). Received: {arguments[:120]}",
            }
    elif arguments is not None and not isinstance(arguments, dict):
        return {
            "isError": True,
            "error": f"Invalid 'arguments' parameter: expected a dictionary/object, got {type(arguments).__name__}.",
        }

    # 1. Handle dot notation (e.g. 'db.read_query' or 'excel.preview_sheet')
    if "." in target_tool:
        prefix, actual_tool = target_tool.split(".", 1)
        norm_prefix = canonicalize_server_name(prefix)
        if norm_prefix in available_servers:
            target_server = norm_prefix
            target_tool = actual_tool

    # 2. If tool_name was omitted but server was passed, check if server is actually a tool name
    if not target_tool and target_server:
        if target_server not in available_servers:
            matching = find_servers_for_tool(target_server)
            if matching:
                target_tool = target_server
                target_server = matching[0]

    # Fall back to the session's currently stacked tool when call_tool arguments omit name.
    if not target_tool:
        stacked_tool = session.get("tool")
        if isinstance(stacked_tool, str) and stacked_tool.strip():
            target_tool = stacked_tool.strip()

    # Smart Recovery: If target_tool itself is a registered server name (e.g. call_tool(name="db"))
    # The agent confused a server with a tool!
    if target_tool.lower() in available_servers:
        confused_server = target_tool.lower()
        cat_data = get_server_catalog(
            server=confused_server,
            include_tools=True,
            include_signatures=True,
        )
        srv_info = cat_data.get("servers", {}).get(confused_server, {})
        tools_list = srv_info.get("tools", [])
        sample_tool = "read_query"
        if tools_list:
            first_t = tools_list[0]
            sample_tool = first_t.get("name") if isinstance(first_t, dict) else str(first_t).split("(")[0]
        return {
            "isError": True,
            "error": f"'{target_tool}' is a sub-server, not a tool.",
            "server": confused_server,
            "hint": f"Run a child tool directly with call_tool(name='{sample_tool}', server='{confused_server}', arguments={{...}}), or search_tools(server='{confused_server}') to discover capabilities.",
            "available_tools": tools_list[:15],
            "total_tools": len(tools_list),
        }

    if not target_tool:
        return {
            "isError": True,
            "error": "Missing 'name' parameter. Please specify the name of the tool to execute (e.g. name='read_query').",
        }

    # 3. Resolve the target server from the global catalog. No active-server
    # context is maintained; ambiguous tool names require an explicit server.
    if not target_server:
        candidates = find_servers_for_tool(target_tool)
        if len(candidates) == 1:
            target_server = candidates[0]
        elif len(candidates) > 1:
            return {
                "isError": True,
                "error": f"Tool '{target_tool}' exists on multiple servers: {candidates}. Specify the 'server' parameter.",
                "candidate_servers": candidates,
            }
        else:
            return {
                "isError": True,
                "error": f"Tool '{target_tool}' was not found on any registered MCP server. Use search_tools('{target_tool}') to find available tools.",
            }
    elif target_server == "mws":
        return {
            "isError": True,
            "error": "'mws' is the gateway itself, not a child server.",
            "server": target_server,
            "tool": target_tool,
            "hint": "Call gateway meta-tools (e.g. list_servers, search_tools, describe_tool, read_artifact, manage_context) directly instead of through call_tool.",
        }
    elif target_server not in available_servers:
        return {
            "isError": True,
            "error": f"Unknown server '{target_server}'. Available servers: {', '.join(sorted(available_servers.keys()))}.",
            "server": target_server,
            "tool": target_tool,
            "hint": "Call list_servers() to inspect available servers.",
        }

    # 4. Context resolution: auto-inject contextual params (connection, host, workspace, workbook)
    meta = catalog_describe_tool(target_server, target_tool)
    expected_params = []
    if meta and isinstance(meta.get("parameters"), dict):
        expected_params = list(meta["parameters"].get("properties", {}).keys())

    merged_args = dict(arguments or {})
    resolved_args, injected = session.resolve_arguments(
        server=target_server,
        tool_name=target_tool,
        arguments=merged_args,
        expected_params=expected_params,
    )

    norm_args = normalize_arguments(target_server, target_tool, resolved_args)

    from mcp_win_stdio.core.config import get_effective_mode

    eff_mode = get_effective_mode()
    permitted, perm_err = authorize_child_tool(target_server, target_tool, mode=eff_mode)
    if not permitted:
        return {
            "isError": True,
            "error": perm_err,
            "server": target_server,
            "tool": target_tool,
        }

    try:
        resolved_policy = DEFAULT_CONCURRENCY_POLICIES.resolve(
            target_server,
            target_tool,
            arguments=norm_args,
            context=session.snapshot(),
        )
    except (TypeError, ValueError) as policy_err:
        return {
            "isError": True,
            "error": f"Concurrency policy resolution failed for '{target_server}.{target_tool}': {policy_err}",
            "server": target_server,
            "tool": target_tool,
        }

    start_time = time.perf_counter()
    try:
        with GLOBAL_POOL.lease(target_server) as proc:
            with GLOBAL_CONCURRENCY_LOCKS.acquire(
                target_server,
                resolved_policy.policy.mode,
                resolved_policy.resource_key,
            ):
                res = proc.call_tool(target_tool, norm_args, serialize=False)
        GLOBAL_POOL.circuit_breaker.record_success(target_server)
        if (
            target_server == "terminal"
            and isinstance(res, dict)
            and not res.get("isError")
        ):
            payload = _extract_tool_payload(res)
            if payload and payload.get("status") == "success":
                if target_tool == "terminal_configure":
                    if payload.get("cleared") or norm_args.get("clear"):
                        session.clear("terminal")
                    elif isinstance(payload.get("config"), dict):
                        cfg = payload["config"]
                        prev_cfg = session.get("terminal")
                        term_state: Dict[str, Any] = {
                            "type": cfg.get("type"),
                            "workspace": cfg.get("workspace"),
                            "env": dict(norm_args.get("env") or {}),
                        }
                        if injected.get("workspace_alias"):
                            term_state["active_alias"] = injected["workspace_alias"]
                        elif (
                            isinstance(prev_cfg, dict)
                            and prev_cfg.get("active_alias")
                            and merged_args.get("workspace") is None
                            and term_state.get("workspace") == prev_cfg.get("workspace")
                        ):
                            term_state["active_alias"] = prev_cfg["active_alias"]
                        session.set("terminal", term_state)
                elif target_tool == "terminal_workspace_add":
                    session.set_terminal_alias(
                        payload["alias"],
                        payload["path"],
                        select=bool(payload.get("selected")),
                    )
                elif target_tool == "terminal_workspace_list":
                    aliases = session.get_terminal_aliases()
                    term_cfg = session.get("terminal")
                    active_ws = term_cfg.get("workspace") if isinstance(term_cfg, dict) else None
                    active_alias = term_cfg.get("active_alias") if isinstance(term_cfg, dict) else None
                    list_data = {
                        "status": "success",
                        "aliases": aliases,
                        "active_workspace": active_ws,
                        "active_alias": active_alias,
                        "count": len(aliases),
                    }
                    res = {"isError": False, "content": [{"type": "json", "data": list_data}]}
                elif target_tool == "terminal_workspace_remove":
                    alias_name = payload["alias"]
                    removed_path = session.remove_terminal_alias(alias_name)
                    if removed_path is None:
                        err_data = {
                            "isError": True,
                            "status": "error",
                            "error": f"Workspace alias '{alias_name}' is not registered in this session.",
                        }
                        res = {"isError": True, "content": [{"type": "json", "data": err_data}]}
                    else:
                        rem_data = {
                            "status": "success",
                            "alias": alias_name,
                            "path": removed_path,
                            "removed": True,
                            "message": f"Workspace alias '{alias_name}' removed.",
                        }
                        res = {"isError": False, "content": [{"type": "json", "data": rem_data}]}
                elif target_tool == "terminal_workspace_select":
                    alias_name = payload["alias"]
                    aliases = session.get_terminal_aliases()
                    alias_path = aliases.get(alias_name)
                    if alias_path is None:
                        err_data = {
                            "isError": True,
                            "status": "error",
                            "error": f"Workspace alias '{alias_name}' is not registered in this session.",
                        }
                        res = {"isError": True, "content": [{"type": "json", "data": err_data}]}
                    else:
                        nested_allowed, nested_error = authorize_child_tool(
                            target_server,
                            "terminal_configure",
                            mode=eff_mode,
                        )
                        if not nested_allowed:
                            recheck_res = {
                                "isError": True,
                                "error": nested_error or "Authorization Denied: terminal_configure is not permitted.",
                                "server": target_server,
                                "tool": "terminal_configure",
                            }
                        else:
                            with GLOBAL_POOL.lease(target_server) as nested_proc:
                                recheck_res = nested_proc.call_tool(
                                    "terminal_configure",
                                    {"workspace": alias_path},
                                )
                        recheck_payload = _extract_tool_payload(recheck_res) if isinstance(recheck_res, dict) else None
                        if (
                            not isinstance(recheck_res, dict)
                            or recheck_res.get("isError")
                            or not recheck_payload
                            or recheck_payload.get("status") != "success"
                        ):
                            res = recheck_res
                        else:
                            canonical_ws = recheck_payload["config"]["workspace"]
                            session.select_terminal_alias(alias_name, canonical_path=canonical_ws)
                            sel_data = {
                                "status": "success",
                                "alias": alias_name,
                                "workspace": canonical_ws,
                                "message": f"Active workspace set to alias '{alias_name}' ('{canonical_ws}').",
                            }
                            res = {"isError": False, "content": [{"type": "json", "data": sel_data}]}
    except ValueError as lease_err:
        duration_ms = (time.perf_counter() - start_time) * 1000
        return {
            "isError": True,
            "error": str(lease_err),
            "server": target_server,
            "tool": target_tool,
            "duration_ms": round(duration_ms, 2),
        }
    except (TimeoutError, ConnectionError, RuntimeError, BrokenPipeError) as infra_err:
        GLOBAL_POOL.circuit_breaker.record_infrastructure_failure(target_server, str(infra_err))
        duration_ms = (time.perf_counter() - start_time) * 1000
        return {
            "isError": True,
            "error": f"Child server '{target_server}' failure: {infra_err}",
            "server": target_server,
            "tool": target_tool,
            "duration_ms": round(duration_ms, 2),
        }
    duration_ms = (time.perf_counter() - start_time) * 1000

    # Structured audit logging
    is_err = isinstance(res, dict) and bool(res.get("isError") or res.get("status") == "error")
    err_msg = res.get("error") if isinstance(res, dict) else None
    out_bytes = len(str(res).encode("utf-8", errors="ignore"))

    try:
        from mcp_win_stdio.core.audit import log_audit_event

        log_audit_event(
            event_type="tool_call",
            server=target_server,
            tool=target_tool,
            duration_ms=duration_ms,
            status="error" if is_err else "success",
            arguments=norm_args,
            session_id=session.session_id,
            output_bytes=out_bytes,
            error=err_msg,
        )
    except Exception:
        pass

    # If tool call failed, enrich with schema guidance to enable immediate self-correction
    if isinstance(res, dict) and res.get("isError"):
        res.setdefault("server", target_server)
        res.setdefault("tool", target_tool)
        if meta:
            params = meta.get("parameters", {})
            sig = generate_compact_signature(target_tool, params)
            req = params.get("required", []) if isinstance(params, dict) else []
            props = list(params.get("properties", {}).keys()) if isinstance(params, dict) else []
            res["expected_signature"] = sig
            res["required_parameters"] = req
            res["available_parameters"] = props
        return res

    # Context Protection: Check for artifact spilling on large successful payloads (>32 KB)
    from mcp_win_stdio.core.artifacts import maybe_spill_to_artifact

    spilled, final_payload = maybe_spill_to_artifact(res)
    if spilled:
        return final_payload

    return res


@mcp.tool()
def read_artifact(
    handle: str,
    offset: int = 0,
    limit: int = 50,
    query: Optional[str] = None,
    char_offset: int = 0,
) -> Dict[str, Any]:
    """
    Page through or inspect large result payloads spilled to an artifact file.
    Protects LLM context from token blowouts while allowing access to entire datasets.

    Args:
        handle: The artifact handle (e.g. 'art_20261112_f91a2b').
        offset: Record/line offset to start reading from (default: 0).
        limit: Maximum number of records/lines to retrieve (default: 50).
        query: Optional case-insensitive substring search across records.
        char_offset: Optional character offset within the first line for continuing a truncated long line (default: 0).
    """
    from mcp_win_stdio.core.artifacts import read_artifact_payload

    return read_artifact_payload(handle=handle, offset=offset, limit=limit, query=query, char_offset=char_offset)


@mcp.tool()
def list_workflows(scope: str = "all") -> List[Dict[str, Any]]:
    """
    List all reusable custom workflows discovered in the current workspace (.mws/workflows/)
    and global user configuration (~/.mcp-win-stdio/workflows/).

    Args:
        scope: Filter by scope: 'all' (default), 'project', or 'global'.
    """
    return core_list_workflows(scope=scope, allowed_scopes=get_visible_workflow_scopes())


@mcp.tool()
def save_workflow(
    name: str,
    definition: Dict[str, Any],
    scope: str = "project",
) -> Dict[str, Any]:
    """
    Save a custom multi-step workflow recipe for future zero-latency execution.
    Composite workflows allow agents and users to chain multiple MCP tools together without
    burning context or waiting for round-trip LLM turns.

    Args:
        name: Unique workflow identifier (e.g. 'deploy_staging', 'sync_master_data').
        definition: Workflow dictionary containing 'title', 'description', 'parameters', and 'steps'.
                    Each step must specify 'server', 'tool', and 'arguments' (with optional {{ param }} templating).
        scope: Where to store: 'project' (default, in .mws/workflows/) or 'global' (in ~/.mcp-win-stdio/workflows/).
    """
    return core_save_workflow(name=name, definition=definition, scope=scope)


@mcp.tool()
def parallel_execute(
    calls: List[Dict[str, Any]],
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Execute a bounded batch of independent or dependency-linked child tool calls.

    Calls run through the existing workflow DAG scheduler. Cross-server calls may
    overlap; same-server calls overlap only when their exact tool policies allow it.
    Unknown tools remain serialized. Every child call is dispatched through call_tool
    so permissions, scopes, session context, and concurrency policy are checked independently.

    Args:
        calls: Ordered call declarations with id, server, tool, optional arguments,
               and optional depends_on list of earlier call IDs. Maximum 32 calls.
    """
    if not isinstance(calls, list) or not calls:
        return {"status": "error", "error": "'calls' must be a non-empty list."}
    if len(calls) > 32:
        return {"status": "error", "error": "A parallel_execute batch is limited to 32 calls."}

    available_servers = discover_available_servers()
    steps: List[Dict[str, Any]] = []
    seen_ids = set()
    allowed_fields = {"id", "server", "tool", "arguments", "depends_on"}

    for index, item in enumerate(calls, start=1):
        if not isinstance(item, dict):
            return {"status": "error", "error": f"Call {index} must be an object."}
        unknown_fields = sorted(set(item) - allowed_fields)
        if unknown_fields:
            return {
                "status": "error",
                "error": f"Call {index} contains unsupported fields: {unknown_fields}.",
            }

        call_id = item.get("id")
        if not isinstance(call_id, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", call_id):
            return {
                "status": "error",
                "error": f"Call {index} requires an id matching [A-Za-z][A-Za-z0-9_-]{{0,63}}.",
            }
        if call_id in seen_ids:
            return {"status": "error", "error": f"Duplicate call id '{call_id}'."}
        seen_ids.add(call_id)

        raw_server = item.get("server")
        raw_tool = item.get("tool")
        if not isinstance(raw_server, str) or not raw_server.strip():
            return {"status": "error", "error": f"Call '{call_id}' requires a server name."}
        if not isinstance(raw_tool, str) or not raw_tool.strip():
            return {"status": "error", "error": f"Call '{call_id}' requires a tool name."}

        server_name = canonicalize_server_name(raw_server)
        tool_name = raw_tool.strip()
        if server_name not in available_servers:
            return {"status": "error", "error": f"Unknown or unavailable server '{server_name}' in call '{call_id}'."}
        if not catalog_describe_tool(server_name, tool_name):
            return {"status": "error", "error": f"Unknown tool '{server_name}.{tool_name}' in call '{call_id}'."}

        arguments = item.get("arguments", {})
        if not isinstance(arguments, dict):
            return {"status": "error", "error": f"Arguments for call '{call_id}' must be an object."}
        dependencies = item.get("depends_on", [])
        if not isinstance(dependencies, list) or any(not isinstance(dep, str) for dep in dependencies):
            return {"status": "error", "error": f"depends_on for call '{call_id}' must be a list of call IDs."}

        steps.append({
            "id": call_id,
            "server": server_name,
            "tool": tool_name,
            "arguments": arguments,
            "depends_on": list(dependencies),
            "halt_on_failure": False,
            "continue_on_error": True,
        })

    workflow = {
        "name": f"parallel_batch_{uuid.uuid4().hex[:12]}",
        "execution_mode": "dag",
        "steps": steps,
    }
    preflight_errors = validate_workflow_preflight(
        workflow,
        catalog_describe_fn=catalog_describe_tool,
        validate_required_arguments=False,
    )
    if preflight_errors:
        return {
            "status": "preflight_failed",
            "total_errors": len(preflight_errors),
            "errors": preflight_errors,
        }

    def _call_fn(server_name: str, tool_name: str, arguments: Dict[str, Any]) -> Any:
        if ctx is not None:
            return call_tool(name=tool_name, arguments=arguments, server=server_name, ctx=ctx)
        return call_tool(name=tool_name, arguments=arguments, server=server_name)

    execution = core_run_workflow(
        name_or_def=workflow,
        call_tool_fn=_call_fn,
    )
    trace_by_id = {
        record.get("step_id"): record
        for record in execution.get("trace", [])
        if isinstance(record, dict)
    }
    results = []
    for index, step in enumerate(steps, start=1):
        record = trace_by_id.get(step["id"], {})
        results.append({
            "id": step["id"],
            "index": index,
            "server": step["server"],
            "tool": step["tool"],
            "depends_on": step["depends_on"],
            "status": record.get("status", "skipped"),
            "duration_ms": record.get("duration_ms", 0),
            "result": record.get("output"),
        })

    succeeded = sum(1 for item in results if item["status"] == "success")
    failed = sum(1 for item in results if item["status"] == "error")
    skipped = sum(1 for item in results if item["status"] == "skipped")
    if failed == 0 and skipped == 0:
        status = "success"
    elif succeeded == 0:
        status = "failed"
    else:
        status = "partial"

    return {
        "execution_id": workflow["name"],
        "execution_mode": "dag",
        "same_server_policy": "audited_tool_policy",
        "status": status,
        "summary": {
            "total": len(results),
            "succeeded": succeeded,
            "failed": failed,
            "skipped": skipped,
        },
        "duration_ms": execution.get("duration_ms", 0),
        "results": results,
    }


@mcp.tool()
def run_workflow(
    name: str,
    parameters: Optional[Dict[str, Any]] = None,
    dry_run: bool = False,
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Execute a saved multi-step composite workflow in a single atomic invocation.
    Pipes variables and step outputs forward, halts safely on failure, supports
    recovery steps, dry_run previews, and returns a full execution trace with timing metrics.

    Args:
        name: Name of the workflow to execute.
        parameters: Optional dictionary of parameter values to pass into the workflow.
        dry_run: If True, resolves variables and returns the projected execution plan without invoking tools.
    """
    from mcp_win_stdio.core.workflows import load_workflow as core_load_workflow

    loaded = core_load_workflow(name, include_scope=True)
    if loaded is None:
        return {
            "isError": True,
            "status": "error",
            "error": f"Workflow '{name}' not found in project or global workflows.",
        }
    if isinstance(loaded, tuple) and len(loaded) == 2:
        wf_def, wf_scope = loaded
    elif isinstance(loaded, dict):
        wf_def = loaded
        wf_scope = loaded.get("_scope") or "global"
    else:
        return {
            "isError": True,
            "status": "error",
            "error": f"Workflow '{name}' definition is invalid.",
        }
    allowed, scope_err = authorize_workflow_scope("run", wf_scope)
    if not allowed:
        return {
            "isError": True,
            "status": "error",
            "error": scope_err or f"Scope Denied: Workflow scope '{wf_scope}' is not permitted.",
        }

    def _call_fn(s: str, t: str, a: Dict[str, Any]) -> Any:
        if ctx is not None:
            return call_tool(name=t, arguments=a, server=s, ctx=ctx)
        return call_tool(name=t, arguments=a, server=s)

    wf_res = core_run_workflow(
        name_or_def=wf_def,
        parameters=parameters,
        call_tool_fn=_call_fn,
        dry_run=dry_run,
    )

    # Check for artifact spilling only at the final LLM-facing response boundary
    from mcp_win_stdio.core.artifacts import maybe_spill_to_artifact

    spilled, final_payload = maybe_spill_to_artifact(wf_res)
    if spilled:
        return final_payload

    return wf_res


@mcp.tool()
def delete_workflow(name: str, scope: Optional[str] = None) -> Dict[str, Any]:
    """
    Delete a saved custom workflow.

    Args:
        name: Name of the workflow to delete.
        scope: Optional scope filter ('project' or 'global').
    """
    return core_delete_workflow(name=name, scope=scope)


_DYNAMIC_SUMMARY_MARKER = "\n\nInstalled servers available via mws:\n"


def _apply_dynamic_tool_descriptions() -> None:
    """
    Enrich core gateway meta-tool descriptions at startup with the currently installed
    servers and plugins so every MCP client sees what is behind mws without static skill files.
    """
    summaries, omitted = _get_installed_server_summaries()
    if not summaries:
        return

    tool_manager = getattr(mcp, "_tool_manager", None)
    tools_map = getattr(tool_manager, "_tools", None)
    if not isinstance(tools_map, dict):
        return

    compact_lines = [f"- {name}: {desc}" for name, desc in summaries]
    if omitted > 0:
        compact_lines.append(f"- ... (+{omitted} more; call list_servers)")
    compact_block = _DYNAMIC_SUMMARY_MARKER + "\n".join(compact_lines)

    tool_obj = tools_map.get("list_servers")
    if tool_obj is not None and hasattr(tool_obj, "description"):
        base_desc = str(tool_obj.description or "").split(_DYNAMIC_SUMMARY_MARKER, 1)[0]
        tool_obj.description = base_desc + compact_block


_apply_dynamic_tool_descriptions()


def main():
    _apply_dynamic_tool_descriptions()
    try:
        from mcp_win_stdio.core.artifacts import maybe_prune_expired_artifacts

        maybe_prune_expired_artifacts()
        GLOBAL_POOL.start_background_reaper()
    except Exception:
        pass
    mcp.run()


if __name__ == "__main__":
    main()
