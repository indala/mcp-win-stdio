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
from typing import Annotated, Any, Dict, List, Optional, Union, cast

from pydantic import Field
from typing_extensions import NotRequired, TypedDict

try:
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:
    try:
        from mcp.server.fastmcp import (
            Context,  # type: ignore[import-not-found]
            FastMCP,  # type: ignore[import-not-found]
        )
    except ImportError:
        Context = Any  # type: ignore[assignment]
        from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

try:
    from mcp.types import CallToolResult, TextContent, ToolAnnotations
except ImportError:
    from mcp.types import CallToolResult, TextContent

    ToolAnnotations = None  # type: ignore[assignment,misc]

from mcp_win_stdio.core.context import GLOBAL_CONTEXT
from mcp_win_stdio.core.errors import make_error_envelope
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
    CURRENT_SCOPE_FILTER,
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
    normalize_and_validate_arguments,
    search_tools_paginated,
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


class SourceRefItem(TypedDict):
    path: str
    line_start: NotRequired[int]
    line_end: NotRequired[int]
    note: NotRequired[str]


class EvidenceItem(TypedDict):
    stage_id: str
    server: str
    tool: str
    status: str
    summary: str
    source_refs: NotRequired[List[SourceRefItem]]


class FindingItem(TypedDict):
    title: str
    severity: str
    status: str
    description: str
    evidence_ids: List[str]


class TestResultItem(TypedDict):
    suite: str
    status: str
    summary: str
    passed: NotRequired[int]
    failed: NotRequired[int]
    skipped: NotRequired[int]


class WorkflowStepSpec(TypedDict):
    server: str
    tool: str
    id: NotRequired[str]
    arguments: NotRequired[Dict[str, Any]]
    depends_on: NotRequired[List[str]]


class WorkflowDefinition(TypedDict):
    steps: List[WorkflowStepSpec]
    title: NotRequired[str]
    description: NotRequired[str]
    parameters: NotRequired[Dict[str, Any]]


class ParallelCallSpec(TypedDict):
    id: str
    server: str
    tool: str
    arguments: NotRequired[Dict[str, Any]]
    depends_on: NotRequired[List[str]]
_CONTEXT_SESSION_CLEANUP_LOCK = threading.Lock()
_CONTEXT_SESSION_CLEANUP_STATE_KEY = "_mws_context_cleanup_session_id"
_MODERN_STREAM_SESSIONS_LOCK = threading.Lock()
_MODERN_STREAM_SESSIONS: "weakref.WeakKeyDictionary[Any, str]" = weakref.WeakKeyDictionary()

try:
    from mcp.server.connection import NotifyOnlyOutbound as _MCPNotifyOnlyOutbound
except Exception:
    _MCPNotifyOnlyOutbound = None  # type: ignore[assignment]


def _sanitize_summary_text(text: Any, max_len: int = _MAX_DESC_CHARS) -> str:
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
            "   - Oversized tool responses automatically spill to durable artifacts; page through them with `read_artifact(handle=..., offset=..., limit=...)`.",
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
    except (TimeoutError, ConnectionError, RuntimeError) as exc:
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


def _tool_annotations(
    *,
    read_only_hint: bool = False,
    destructive_hint: bool = False,
    idempotent_hint: bool = False,
    open_world_hint: bool = False,
) -> Any:
    """Build MCP ToolAnnotations when supported by the installed SDK."""
    if ToolAnnotations is None:
        return None
    return ToolAnnotations(
        read_only_hint=read_only_hint,
        destructive_hint=destructive_hint,
        idempotent_hint=idempotent_hint,
        open_world_hint=open_world_hint,
    )


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def list_server_resources(
    server: Annotated[
        str,
        Field(description="Target child MCP server name (e.g. 'rag', 'db'). Use list_servers to discover valid names."),
    ],
    cursor: Annotated[
        Optional[str],
        Field(description="Optional opaque pagination cursor returned as nextCursor by a previous list_server_resources call."),
    ] = None,
) -> Dict[str, Any]:
    """
    List concrete resources exposed by a child MCP server (read-only, paginated).

    Starts or reuses the child server on demand via the process pool and requires capability
    permission for resources/list. Returns the server's page and an optional nextCursor; when
    nextCursor is absent, pagination is complete.

    Use list_server_resource_templates instead to inspect parameterized URI patterns, and use
    read_server_resource to fetch the contents of a URI returned here. Returns
    {'isError': True, 'error': ...} for an unknown server, permission denial, or transport/MCP failure.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "resources/list", params)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def list_server_resource_templates(
    server: Annotated[
        str,
        Field(description="Target child MCP server name. Use list_servers to discover valid names."),
    ],
    cursor: Annotated[
        Optional[str],
        Field(description="Optional opaque pagination cursor returned as nextCursor by a previous call."),
    ] = None,
) -> Dict[str, Any]:
    """
    List parameterized resource URI templates exposed by a child MCP server (read-only, paginated).

    Starts or reuses the child server on demand and requires capability permission for
    resources/templates/list. Returns the server's page and an optional nextCursor; pagination ends
    when nextCursor is absent.

    Use list_server_resources instead for concrete resource URIs, and read_server_resource to fetch
    a specific resolved URI. Returns {'isError': True, 'error': ...} for an unknown server,
    permission denial, or transport/MCP failure.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "resources/templates/list", params)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def read_server_resource(
    server: Annotated[
        str,
        Field(description="Target child MCP server name. Use list_servers to discover valid names."),
    ],
    uri: Annotated[
        str,
        Field(description="Resource URI to fetch (from list_server_resources or expanded from a template in list_server_resource_templates)."),
    ],
) -> Dict[str, Any]:
    """
    Read a resource URI from a child MCP server (read-only).

    Starts or reuses the child server on demand via the process pool (no pre-connection required)
    and requires capability permission for resources/read. Preserves the child server's MCP
    contents payload (text or base64 blob depending on MIME/content type); oversized payloads are
    spilled to an artifact handle readable with read_artifact.

    Use list_server_resources first to discover available URIs, and use read_artifact instead when
    paging through a spilled gateway artifact handle. Returns {'isError': True, 'error': ...} for
    an unknown server, invalid/missing URI, permission denial, or transport/MCP failure.
    """
    return _proxy_server_capability(server, "resources/read", {"uri": uri})


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def list_server_prompts(
    server: Annotated[
        str,
        Field(description="Target child MCP server name. Use list_servers to discover valid names."),
    ],
    cursor: Annotated[
        Optional[str],
        Field(description="Optional opaque pagination cursor returned as nextCursor by a previous list_server_prompts call."),
    ] = None,
) -> Dict[str, Any]:
    """
    List prompt templates exposed by a child MCP server (read-only, paginated).

    Starts or reuses the child server on demand and requires capability permission for prompts/list.
    Returns the server's page and an optional nextCursor; pagination ends when nextCursor is absent.

    Use get_server_prompt to fetch and render a specific prompt once you have its name here. Do not
    use this tool for resources (use list_server_resources or list_server_resource_templates).
    Returns {'isError': True, 'error': ...} for an unknown server, permission denial, or
    transport/MCP failure.
    """
    params = {"cursor": cursor} if cursor else {}
    return _proxy_server_capability(server, "prompts/list", params)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=True,
    )
)
def get_server_prompt(
    server: Annotated[
        str,
        Field(description="Target child MCP server name. Use list_servers to discover valid names."),
    ],
    name: Annotated[
        str,
        Field(description="Prompt name returned by list_server_prompts."),
    ],
    arguments: Annotated[
        Optional[Dict[str, str]],
        Field(description="Optional prompt template arguments as string key/value pairs."),
    ] = None,
) -> Dict[str, Any]:
    """
    Fetch and render a named prompt template from a child MCP server (read-only).

    Use list_server_prompts first to discover available prompt names and required arguments.
    Starts or reuses the child server on demand and requires capability permission for prompts/get.
    Do not use this tool to execute child tools (use call_tool) or read resources (use
    read_server_resource).

    Returns {'isError': True, 'error': ...} for an unknown server, unknown prompt name, invalid
    arguments, permission denial, or transport/MCP failure.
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=False,
    )
)
def manage_context(
    action: Annotated[
        str,
        Field(description="Action: 'get' (default), 'set', 'push', 'pop', 'clear', 'session_info', or 'list_sessions'."),
    ] = "get",
    type: Annotated[
        Optional[str],
        Field(description="Context type: 'db_connection', 'ssh_host', 'workspace', 'workbook', or 'terminal'. Required for set/push/pop; optional for get/clear (omitting targets all)."),
    ] = None,
    value: Annotated[
        Optional[Union[str, Dict[str, Any]]],
        Field(description="Value to store (required for set/push). Use a string alias/path for db_connection, ssh_host, workspace, or workbook; use a JSON object (or JSON string) for terminal."),
    ] = None,
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Manage scoped session context stacks for this MWS gateway session.

    Context values are auto-injected into eligible child tool calls when parameters are omitted,
    eliminating repetition. Independent stacks isolate each type, and session identity is derived
    from the transport connection. Do not use this to select a default 'server' or 'tool' — pass
    those directly to call_tool.

    Actions & permissions:
      - 'get' (read_only allowed): Return active value for 'type', or all contexts if omitted.
      - 'session_info' / 'list_sessions' (read_only allowed): Caller's own session status and idle time.
      - 'set' / 'push' (requires read_write; both 'type' and 'value' required): Replace top or push onto stack.
      - 'pop' (requires read_write; 'type' required): Remove top value and restore the previous one.
      - 'clear' (requires read_write; 'type' optional): Clear one stack or ALL stacks when 'type' is omitted.

    Supported Types & Injection Scope:
      - 'db_connection': Active database connection alias ('db', 'excel-db').
      - 'ssh_host':      Active remote SSH host alias ('ssh').
      - 'workspace':     Active project/workspace directory (tools with workspace/directory params & terminal fallback).
      - 'workbook':      Active Excel workbook path ('excel', 'excel-db').
      - 'terminal':      Terminal config object (shell, workspace, optional env overrides; env values are redacted in responses).

    Invalid actions, missing required parameters, unsupported types ('server'/'tool'), malformed
    terminal JSON, or session mismatches return {'status': 'error', 'error': ...} (or isError=True).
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def plan_engineering_task(
    task: Annotated[
        str,
        Field(description="Natural-language engineering objective, e.g. 'Audit the author submission lifecycle end to end'."),
    ],
    project_path: Annotated[
        Optional[str],
        Field(description="Optional project/repository path recorded as intended scope; does not read files or change workspace context."),
    ] = None,
    max_tools_per_stage: Annotated[
        int,
        Field(description="Maximum recommended child tools per plan stage (1-10, default: 4)."),
    ] = 4,
) -> Dict[str, Any]:
    """
    Convert a natural-language engineering objective into a staged, multi-server investigation plan.

    Read-only planning step: classifies the task, maps stages to installed MCP capabilities, and
    recommends matching child tools. Does not execute child tools, run commands, modify files, or
    access databases. Review the returned plan before taking any execution action.

    Skip this tool if you already have a plan or only need a single known tool call (use call_tool
    directly, parallel_execute for batches, or create_engineering_report after collecting evidence).
    """
    return build_engineering_plan(
        task=task,
        project_path=project_path,
        max_tools_per_stage=max_tools_per_stage,
    )


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    )
)
def create_engineering_report(
    task: Annotated[
        str,
        Field(description="Engineering objective summarized in the report."),
    ],
    project_path: Annotated[
        str,
        Field(description="Existing absolute project directory; report files are written strictly under <project_path>/.mws/reports/engineering/."),
    ],
    intent: Annotated[
        str,
        Field(description="Intent string returned by plan_engineering_task (optional)."),
    ] = "",
    plan_id: Annotated[
        str,
        Field(description="Plan ID returned by plan_engineering_task (optional)."),
    ] = "",
    planned_stage_ids: Annotated[
        Optional[List[str]],
        Field(description="Stage IDs from the plan; when supplied, every evidence record's stage_id must be in this list."),
    ] = None,
    evidence: Annotated[
        Optional[List[EvidenceItem]],
        Field(description="Up to 100 evidence objects: {stage_id, server, tool, status, summary, source_refs?}. Each source_refs entry (max 20) is {path, line_start?, line_end?, note?} with project-relative path (no '..'), 1-based line bounds within file length, and line_start required when line_end is set."),
    ] = None,
    findings: Annotated[
        Optional[List[FindingItem]],
        Field(description="Up to 100 finding objects: {title, severity, status, description, evidence_ids} referencing generated evidence IDs (E001, E002, ...)."),
    ] = None,
    test_results: Annotated[
        Optional[List[TestResultItem]],
        Field(description="Up to 100 test result summaries: {suite, status, summary, passed?, failed?, skipped?}."),
    ] = None,
    unresolved_questions: Annotated[
        Optional[List[str]],
        Field(description="List of open questions remaining after investigation."),
    ] = None,
) -> Dict[str, Any]:
    """
    Validate agent-collected engineering evidence and write a durable JSON + Markdown report.

    Requires read_write mode. Writes only beneath <project_path>/.mws/reports/engineering/ and
    validates that all source_refs point to existing project-relative files with valid 1-based line
    ranges. Does not execute child tools, run tests, access databases, or independently verify
    submitted claims.

    Do not call this tool until evidence collection is complete (use plan_engineering_task to plan
    and call_tool/parallel_execute to gather evidence first). Validation failures raise/return an
    error without writing partial report files.
    """
    return build_engineering_report(
        task=task,
        project_path=project_path,
        intent=intent,
        plan_id=plan_id,
        planned_stage_ids=planned_stage_ids,
        evidence=cast(Any, evidence),
        findings=cast(Any, findings),
        test_results=cast(Any, test_results),
        unresolved_questions=unresolved_questions,
    )


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def list_servers(
    server: Annotated[
        Optional[str],
        Field(description="Optional server name to inspect (e.g. 'excel', 'db', 'tsc'). Omit to list all available servers."),
    ] = None,
    include_tools: Annotated[
        bool,
        Field(description="If True, include tool names for each returned server (default: False)."),
    ] = False,
    include_signatures: Annotated[
        bool,
        Field(description="If True (requires include_tools=True), include compact parameter signatures (default: False)."),
    ] = False,
    refresh: Annotated[
        bool,
        Field(description="If True, refresh tool schemas for the selected server(s); may start child servers."),
    ] = False,
    refresh_discovery: Annotated[
        bool,
        Field(description="If True, refresh server, plugin, and foreign MCP configuration metadata without probing tool schemas."),
    ] = False,
) -> Dict[str, Any]:
    """
    List available MCP servers or inspect a single server's tool count and capabilities (read-only).

    Servers are started and reused automatically on demand via call_tool. Supplying an unknown or
    disallowed server name returns an empty/error response depending on active scope policy.
    Normal listing uses cached metadata and does not start child servers. Set refresh_discovery=True
    to reload server/configuration metadata, or refresh=True to re-probe tool schemas.

    Use search_tools instead to find tools by keyword across servers, and describe_tool to fetch a
    single tool's full JSON schema.
    """
    return get_server_catalog(
        server=server,
        include_tools=include_tools,
        include_signatures=include_signatures,
        refresh=refresh,
        refresh_discovery=refresh_discovery,
    )


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def search_tools(
    query: Annotated[
        str,
        Field(description="Natural-language search keywords (e.g. 'read excel range', 'postgres table ddl', 'git branch'). Empty or '*' lists tools."),
    ] = "",
    server: Annotated[
        Optional[str],
        Field(description="Optional server filter (e.g. 'excel', 'db', 'git', 'ssh', 'tsc', 'arch')."),
    ] = None,
    limit: Annotated[
        int,
        Field(description="Maximum number of matching tools to return (default: 25)."),
    ] = 25,
    detail: Annotated[
        bool,
        Field(description="If True, include full JSON parameter schemas; default False returns compact signatures."),
    ] = False,
    offset: Annotated[
        int,
        Field(description="0-based result offset for paginating large catalogs (default: 0)."),
    ] = 0,
    include_pagination: Annotated[
        bool,
        Field(description="If True, return {results, total, offset, limit, has_more, next_offset}; default False returns the results list."),
    ] = False,
) -> Union[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Search for child tools across available MCP servers by keyword (read-only).

    Returns compact signatures by default to conserve context tokens (up to 25 matches). Set
    detail=True to include full JSON parameter schemas. Use offset/limit to paginate larger
    catalogs and set include_pagination=True for total/has_more/next_offset metadata. Returns an
    empty list (or empty paginated results) if no tools match or if the filtered server is unknown.

    Use list_servers to browse available servers and tool counts, and use describe_tool once you
    already know a tool's name and want its complete parameter schema.
    """
    if include_pagination:
        return search_tools_paginated(query=query, server=server, limit=limit, offset=offset, detail=detail)
    return catalog_search_tools(query=query, server=server, limit=limit, offset=offset, detail=detail)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def describe_tool(
    name: Annotated[
        Optional[str],
        Field(description="Tool name to describe (e.g. 'read_query', 'get_workbook_info'), or dot notation ('db.read_query')."),
    ] = None,
    server: Annotated[
        Optional[str],
        Field(description="Optional target server name. Auto-resolved when unique; required when a tool name exists on multiple servers or under a restricted tool allowlist."),
    ] = None,
    tool_name: Annotated[
        Optional[str],
        Field(description="Legacy alias for 'name'."),
    ] = None,
    tool: Annotated[
        Optional[str],
        Field(description="Legacy alias for 'name'."),
    ] = None,
) -> Dict[str, Any]:
    """
    Get the full parameter schema, data types, required fields, and docstring for one child tool (read-only).

    Use search_tools first when you do not yet know the tool name. Skip this call if the tool's
    schema is already in context, and use call_tool to execute it.

    Error & ambiguity behavior:
      - Missing name returns {'error': ...}.
      - Passing a server name as 'name' returns a notice with sample tools for that server.
      - Ambiguous tool name with omitted 'server' returns {'error': ..., 'candidate_servers': [...]}.
      - Unknown tool or server returns {'error': ...} pointing back to search_tools.
    """
    raw_tool = name or tool_name or tool
    if not raw_tool:
        return {
            "error": "Missing 'name' parameter. Please specify the name of the tool to describe (e.g. name='read_query').",
        }
    target_tool = raw_tool.strip()
    target_server = canonicalize_server_name(server) if server else ""
    available_servers = discover_available_servers()

    # Smart Recovery 1: If 'name' is actually a registered server name (e.g. agent called describe_tool(name="db"))
    scope_filter = CURRENT_SCOPE_FILTER.get()
    clean_target = canonicalize_server_name(target_tool)
    if clean_target in available_servers:
        if scope_filter is not None and not scope_filter.is_server_allowed(clean_target):
            return {
                "error": f"Scope Denied: Discovery of server '{clean_target}' is outside the active scope.",
            }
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

    if scope_filter is not None:
        permitted, scope_err = scope_filter.check_scope(target_server, target_tool)
        if not permitted:
            return {
                "error": scope_err or f"Scope Denied: Tool '{target_server}.{target_tool}' is outside the active scope.",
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=True,
    )
)
def call_tool(
    name: Annotated[
        Optional[str],
        Field(description="Child tool name (e.g. 'read_query', 'preview_sheet') or dot notation ('db.read_query'). Use search_tools to discover names."),
    ] = None,
    arguments: Annotated[
        Optional[Union[Dict[str, Any], str]],
        Field(description="Dictionary of tool arguments (or a JSON object string) matching the child tool's schema."),
    ] = None,
    server: Annotated[
        Optional[str],
        Field(description="Optional target server name (e.g. 'db', 'excel', 'git', 'ssh', 'tsc', 'arch'). Required when a tool exists on multiple servers."),
    ] = None,
    tool_name: Annotated[
        Optional[str],
        Field(description="Legacy alias for 'name'."),
    ] = None,
    tool: Annotated[
        Optional[str],
        Field(description="Legacy alias for 'name'."),
    ] = None,
    ctx: Optional[Context] = None,
) -> Any:
    """
    Execute a single child tool on a target MCP server with auto-routing and session context injection.

    Starts or reuses the child server on demand, normalizes parameter aliases/camelCase, and enforces
    per-tool permission mode (read_only vs read_write) and active scope rules before dispatch. Side
    effects, idempotency, and destructiveness depend on the invoked child tool.

    Return shape & errors:
      - Returns the child server's MCP tool result (dict with content/structuredContent/isError).
      - Oversized results automatically spill to a durable artifact handle (read with read_artifact).
      - Authorization denials, invalid JSON arguments, unknown servers/tools, or child transport
        failures return {'isError': True, 'error': ...}.

    Routing & siblings:
      - Omitting 'server' auto-resolves only when the tool name matches a single server.
      - Use parallel_execute instead to run multiple independent or dependency-linked calls in one
        round trip, and use run_workflow for saved multi-step recipes.
      - Use search_tools / describe_tool to discover names and schemas before calling unfamiliar tools.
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
    target_tool = (raw_tool or "").strip()
    target_server = canonicalize_server_name(server) if server else ""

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
        scope_filter = CURRENT_SCOPE_FILTER.get()
        if scope_filter is not None and not scope_filter.is_server_allowed(confused_server):
            return {
                "isError": True,
                "error": f"Scope Denied: Server '{confused_server}' is outside the active scope.",
                "server": confused_server,
            }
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

    # 4. Early authorization check BEFORE schema introspection or child-process startup.
    # Final authorization is retained immediately before dispatch as defense in depth.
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

    # 5. Context resolution: auto-inject contextual params (connection, host, workspace, workbook)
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

    norm_args, val_err = normalize_and_validate_arguments(
        target_server,
        target_tool,
        resolved_args,
        tool_meta=meta,
    )
    if val_err is not None:
        return make_error_envelope(
            "invalid_arguments",
            val_err,
            server=target_server,
            tool=target_tool,
        )

    # 6. Final defense-in-depth authorization immediately before dispatch.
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
    except (TimeoutError, ConnectionError, RuntimeError) as infra_err:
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def read_artifact(
    handle: Annotated[
        str,
        Field(description="Artifact handle matching 'art_YYYYMMDD_<token>' returned by an oversized tool result."),
    ],
    offset: Annotated[
        int,
        Field(description="0-based record/line offset to start reading from (negative values clamp to 0; out-of-range returns empty items)."),
    ] = 0,
    limit: Annotated[
        int,
        Field(description="Maximum records/lines to return (default: 50; clamped to 1-100)."),
    ] = 50,
    query: Annotated[
        Optional[str],
        Field(description="Optional case-insensitive substring filter applied across records/lines."),
    ] = None,
    char_offset: Annotated[
        int,
        Field(description="0-based character offset within the first returned line to resume a truncated long line (default: 0)."),
    ] = 0,
) -> Dict[str, Any]:
    """
    Page through or search a large tool result payload spilled to a gateway artifact file (read-only).

    Requires an authenticated principal matching the owning session and principal. Use this only for
    gateway artifact handles (not child server URIs — use read_server_resource for those).

    Error & edge-case behavior:
      - Invalid handle format, missing/expired artifacts, or ownership mismatch return {'isError': True, 'error': ...}.
      - Out-of-range offset returns an empty items list with returned_items=0 and has_more=False.
    """
    from mcp_win_stdio.core.artifacts import read_artifact_payload

    return read_artifact_payload(handle=handle, offset=offset, limit=limit, query=query, char_offset=char_offset)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def list_workflows(
    scope: Annotated[
        str,
        Field(description="Scope filter: 'all' (default), 'project' (.mws/workflows/), or 'global' (~/.mcp-win-stdio/workflows/)."),
    ] = "all",
) -> List[Dict[str, Any]]:
    """
    List reusable custom workflows saved in project and/or global scope (read-only).

    Filters out scopes not visible under the caller's active scope policy. An invalid scope or a
    request with no accessible scopes is denied by gateway authorization before execution.

    Use this tool to discover workflow names before calling run_workflow, save_workflow, or
    delete_workflow.
    """
    return core_list_workflows(scope=scope, allowed_scopes=get_visible_workflow_scopes())


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def save_workflow(
    name: Annotated[
        str,
        Field(description="Unique workflow identifier (normalized to lowercase [a-z0-9_-]; e.g. 'deploy_staging')."),
    ],
    definition: Annotated[
        WorkflowDefinition,
        Field(description="Workflow dict with required non-empty 'steps' list (each step needs 'server', 'tool', and optional 'arguments' with {{ param }} templating) plus optional 'title', 'description', and 'parameters'."),
    ],
    scope: Annotated[
        str,
        Field(description="Target scope: 'project' (default, .mws/workflows/<name>.json) or 'global' (~/.mcp-win-stdio/workflows/<name>.json)."),
    ] = "project",
) -> Dict[str, Any]:
    """
    Save a custom multi-step workflow recipe to disk for reuse with run_workflow.

    Requires read_write mode and explicit authorization for the target scope ('project' or 'global').
    Overwrite warning: saving under an existing workflow name silently replaces the existing JSON
    file in that scope without prompting. Invalid names, definitions, or missing step fields raise
    ValueError.

    Use list_workflows first to inspect existing names, use run_workflow to execute a saved recipe,
    and use parallel_execute instead for one-off ad-hoc batches that do not need persistence.
    """
    return core_save_workflow(name=name, definition=cast(Any, definition), scope=scope)


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=True,
    )
)
def parallel_execute(
    calls: Annotated[
        List[ParallelCallSpec],
        Field(description="Ordered list of 1-32 call objects: {id, server, tool, arguments?, depends_on?}. 'id' must match [A-Za-z][A-Za-z0-9_-]{0,63} and be unique; 'depends_on' lists earlier call IDs."),
    ],
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Execute a bounded DAG batch (1-32 calls) of independent or dependency-linked child tool calls.

    Cross-server calls may overlap; same-server calls overlap only when their exact tool policies
    are audited parallel-safe (unknown tools stay serialized). Every child call is dispatched
    through call_tool, enforcing permissions, scopes, session context, and concurrency policy.

    Failure & partial-execution behavior:
      - Preflight validation rejects unknown servers/tools, duplicate IDs, unsupported fields, or
        invalid dependencies before any call runs (status='preflight_failed').
      - At runtime, independent calls continue if another call fails (halt_on_failure=False).
      - Calls whose depends_on target failed are NOT dispatched and are marked status='skipped'.
      - Top-level status is 'success', 'partial', or 'failed', with per-call results retained.

    Use call_tool for a single call, and use run_workflow for executing a saved reusable workflow.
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
        scope_filter = CURRENT_SCOPE_FILTER.get()
        if scope_filter is not None:
            scope_ok, scope_err = scope_filter.check_scope(server_name, tool_name)
            if not scope_ok:
                return {"status": "error", "error": scope_err or f"Scope Denied for '{server_name}.{tool_name}' in call '{call_id}'."}
        permitted, _ = authorize_child_tool(server_name, tool_name)
        if permitted and not catalog_describe_tool(server_name, tool_name):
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
    def _authorized_describe_tool(s: str, t: str) -> Optional[Dict[str, Any]]:
        if not authorize_child_tool(s, t)[0]:
            return None
        return catalog_describe_tool(s, t)

    preflight_errors = validate_workflow_preflight(
        workflow,
        catalog_describe_fn=_authorized_describe_tool,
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=False,
        open_world_hint=True,
    )
)
def run_workflow(
    name: Annotated[
        str,
        Field(description="Name of the saved workflow to execute. Use list_workflows to discover available names."),
    ],
    parameters: Annotated[
        Optional[Dict[str, Any]],
        Field(description="Optional dictionary of parameter values substituted into {{ param }} placeholders."),
    ] = None,
    dry_run: Annotated[
        bool,
        Field(description="If True, resolve variables and return the projected execution plan without invoking any child tools."),
    ] = False,
    ctx: Optional[Context] = None,
) -> Dict[str, Any]:
    """
    Execute a saved multi-step composite workflow and return its execution trace and timing metrics.

    Pipes variables and step outputs forward, halts safely on failure, supports recovery steps, and
    checks scope authorization against the resolved workflow's scope ('project' or 'global'). Each
    step dispatches through call_tool, so permissions, side effects, and idempotency depend on the
    underlying tools. Oversized traces spill to an artifact readable with read_artifact.

    Returns {'isError': True, 'status': 'error', 'error': ...} if the workflow is not found,
    invalid, or denied by scope policy. Use call_tool or parallel_execute instead for ad-hoc calls
    that are not saved with save_workflow.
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


@mcp.tool(
    annotations=_tool_annotations(
        read_only_hint=False,
        destructive_hint=True,
        idempotent_hint=True,
        open_world_hint=False,
    )
)
def delete_workflow(
    name: Annotated[
        str,
        Field(description="Exact workflow name (case-insensitive) whose <name>.json file will be permanently deleted."),
    ],
    scope: Annotated[
        Optional[str],
        Field(description="Scope to delete from: 'project' or 'global'. Required for scoped/restricted callers; when omitted (or 'all') by an unrestricted caller, matching files in BOTH project and global scopes are permanently deleted."),
    ] = None,
) -> Dict[str, Any]:
    """
    PERMANENTLY delete a saved custom workflow JSON file from disk (IRREVERSIBLE).

    Warning: removal uses file unlink with no recycle bin or undo. If a workflow name is missing,
    the call is a no-op returning {'deleted': False, ...}. In-flight executions already loaded into
    memory are not aborted, but subsequent run_workflow calls will fail with not found.

    Permissions & scope resolution:
      - Requires read_write mode (denied in read_only mode).
      - Scoped/restricted callers MUST pass explicit scope='project' or scope='global' (omitting
        scope or passing 'all' is denied).
      - Unrestricted callers omitting scope (or passing 'all') delete matching <name>.json files
        from BOTH project (.mws/workflows/) and global (~/.mcp-win-stdio/workflows/) directories.

    Confirm the workflow name and scope with list_workflows before deleting. Use save_workflow to
    replace an existing workflow in place, or run_workflow to execute one.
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
