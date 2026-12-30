"""Invocation-time authorization shared by all MWS gateway execution paths."""

from typing import Any, Dict, Optional, Tuple

from mcp_win_stdio.core.config import get_effective_mode
from mcp_win_stdio.core.permissions import (
    CURRENT_AUTHENTICATED,
    CURRENT_PRINCIPAL_ID,
    CURRENT_SCOPE_FILTER,
    CURRENT_SESSION_ID,
    check_capability_permission,
    check_tool_permission,
    normalize_server_name,
)

GATEWAY_TOOL_POLICIES: Dict[str, str] = {
    "list_server_resources": "capability",
    "list_server_resource_templates": "capability",
    "read_server_resource": "capability",
    "list_server_prompts": "capability",
    "get_server_prompt": "capability",
    "manage_context": "session",
    "plan_engineering_task": "discovery",
    "create_engineering_report": "write",
    "list_servers": "discovery",
    "search_tools": "discovery",
    "describe_tool": "discovery",
    "call_tool": "dispatch",
    "read_artifact": "artifact",
    "list_workflows": "workflow_list",
    "save_workflow": "workflow_write",
    "parallel_execute": "dispatch",
    "run_workflow": "workflow_run",
    "delete_workflow": "workflow_delete",
}

_WORKFLOW_SCOPES = ("project", "global")


def get_visible_workflow_scopes() -> set[str]:
    """Return workflow scopes visible to the active caller."""
    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter is None:
        return set(_WORKFLOW_SCOPES)
    return {
        s for s in _WORKFLOW_SCOPES if scope_filter.check_workflow_scope(s)[0]
    }


def authorize_workflow_scope(action: str, scope: Optional[str]) -> Tuple[bool, Optional[str]]:
    """Authorize a workflow operation against project/global scope policy.

    Separate from general read_only/read_write mode:
    - 'save' requires explicit 'project' or 'global'.
    - 'delete' under a scoped request requires explicit 'project' or 'global' (never implicit both).
    - 'list' allows 'all' (handler filters invisible scopes) or explicit 'project'/'global'.
    - 'run' checks the resolved workflow's actual scope ('project' or 'global').
    """
    scope_filter = CURRENT_SCOPE_FILTER.get()
    clean_scope = scope.lower().strip() if isinstance(scope, str) else None

    if action == "save":
        effective = "project" if clean_scope is None else clean_scope
        if effective not in _WORKFLOW_SCOPES:
            return _denied(f"Authorization Denied: Invalid workflow save scope '{scope}'. Use 'project' or 'global'.")
        if scope_filter is not None:
            return scope_filter.check_workflow_scope(effective)
        return True, None

    if action == "delete":
        if clean_scope is None or clean_scope == "all":
            if scope_filter is not None and not scope_filter.is_unrestricted():
                return _denied(
                    "Authorization Denied: Specify an explicit workflow scope ('project' or 'global') "
                    "when deleting under a scoped request."
                )
            return True, None
        if clean_scope not in _WORKFLOW_SCOPES:
            return _denied(f"Authorization Denied: Invalid workflow delete scope '{scope}'. Use 'project' or 'global'.")
        if scope_filter is not None:
            return scope_filter.check_workflow_scope(clean_scope)
        return True, None

    if action == "list":
        effective = "all" if clean_scope is None else clean_scope
        if effective == "all":
            if scope_filter is not None and not get_visible_workflow_scopes():
                return _denied("Scope Denied: No workflow scopes are accessible under the active scope.")
            return True, None
        if effective not in _WORKFLOW_SCOPES:
            return _denied(f"Authorization Denied: Invalid workflow list scope '{scope}'. Use 'all', 'project', or 'global'.")
        if scope_filter is not None:
            return scope_filter.check_workflow_scope(effective)
        return True, None

    if action == "run":
        if clean_scope not in _WORKFLOW_SCOPES:
            return _denied(f"Authorization Denied: Invalid workflow scope '{scope}'.")
        if scope_filter is not None:
            return scope_filter.check_workflow_scope(clean_scope)
        return True, None

    return _denied(f"Authorization Denied: Unsupported workflow action '{action}'.")

CAPABILITY_TOOL_POLICIES: Dict[str, Tuple[str, Optional[str]]] = {
    "list_server_resources": ("resources/list", None),
    "list_server_resource_templates": ("resources/templates/list", None),
    "read_server_resource": ("resources/read", "uri"),
    "list_server_prompts": ("prompts/list", None),
    "get_server_prompt": ("prompts/get", "name"),
}


def _denied(message: str) -> Tuple[bool, Optional[str]]:
    return False, message


def authorize_child_tool(server: str, tool: str, mode: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Authorize one canonical child-tool invocation at its final dispatch boundary."""
    norm_server = normalize_server_name(server)
    if not norm_server or not isinstance(tool, str) or not tool.strip():
        return _denied("Authorization Denied: Missing or invalid child server/tool identity.")

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter is not None:
        permitted, error = scope_filter.check_scope(norm_server, tool)
        if not permitted:
            return _denied(error or "Scope Denied: Child tool is outside the active scope.")

    effective_mode = mode or get_effective_mode()
    if effective_mode not in ("read_only", "read_write"):
        return _denied("Authorization Denied: Effective permission mode is missing or invalid.")

    return check_tool_permission(norm_server, tool, mode=effective_mode)


def authorize_gateway_tool(name: str, arguments: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Authorize a registered gateway operation before its handler can have side effects."""
    policy = GATEWAY_TOOL_POLICIES.get(name)
    if policy is None:
        return _denied(f"Authorization Denied: No policy is registered for gateway operation '{name}'.")

    session_id = CURRENT_SESSION_ID.get()
    if not isinstance(session_id, str) or not session_id.strip():
        return _denied("Authorization Denied: Trusted transport session identity is missing.")

    scope_filter = CURRENT_SCOPE_FILTER.get()
    if scope_filter is not None and not scope_filter.is_active:
        return _denied("Authorization Denied: Request authorization scope has expired.")

    # Honor explicit disallow rules targeting gateway tools (e.g. 'save_workflow' or 'gateway.save_workflow').
    if scope_filter is not None:
        lower_name = name.lower().strip()
        if lower_name in scope_filter.disallow_tools or f"gateway.{lower_name}" in scope_filter.disallow_tools:
            return _denied(f"Scope Denied: Gateway operation '{name}' is explicitly denied.")

    mode = get_effective_mode()
    if mode not in ("read_only", "read_write"):
        return _denied("Authorization Denied: Effective permission mode is missing or invalid.")

    if policy == "write" and mode != "read_write":
        return _denied(f"Permission Denied: Gateway operation '{name}' requires read_write mode.")

    if policy == "workflow_write":
        if mode != "read_write":
            return _denied(f"Permission Denied: Gateway operation '{name}' requires read_write mode.")
        return authorize_workflow_scope("save", arguments.get("scope", "project"))

    if policy == "workflow_delete":
        if mode != "read_write":
            return _denied(f"Permission Denied: Gateway operation '{name}' requires read_write mode.")
        return authorize_workflow_scope("delete", arguments.get("scope"))

    if policy == "workflow_list":
        return authorize_workflow_scope("list", arguments.get("scope", "all"))

    if policy == "workflow_run":
        if scope_filter is not None and not get_visible_workflow_scopes():
            return _denied("Scope Denied: No workflow scopes are accessible under the active scope.")
        return True, None

    if policy == "session":
        action = arguments.get("action", "get")
        if not isinstance(action, str) or not action.strip():
            return _denied("Authorization Denied: Session action is missing or invalid.")
        action = action.lower().strip()
        if action in {"get", "session_info", "list_sessions"}:
            return True, None
        if action in {"set", "push", "pop", "clear"}:
            if mode != "read_write":
                return _denied(f"Permission Denied: Session action '{action}' requires read_write mode.")
            return True, None
        return _denied(f"Authorization Denied: Unsupported session action '{action}'.")

    if policy == "artifact":
        principal_id = CURRENT_PRINCIPAL_ID.get()
        if not CURRENT_AUTHENTICATED.get() or not isinstance(principal_id, str) or not principal_id:
            return _denied("Authorization Denied: Artifact access requires an authenticated principal.")

    if policy == "capability":
        server = arguments.get("server")
        if not isinstance(server, str) or not server.strip():
            return _denied("Authorization Denied: Capability target server is missing or invalid.")
        capability_method, identity_arg = CAPABILITY_TOOL_POLICIES[name]
        identity = arguments.get(identity_arg) if identity_arg else None
        if identity is not None and not isinstance(identity, str):
            return _denied("Authorization Denied: Capability identity is missing or invalid.")
        return check_capability_permission(
            server,
            capability_method,
            capability_identity=identity,
        )

    if policy == "discovery" and scope_filter is not None:
        server = arguments.get("server")
        if isinstance(server, str) and server.strip() and not scope_filter.is_server_allowed(server):
            return _denied(f"Scope Denied: Discovery of server '{server}' is outside the active scope.")

        if name == "describe_tool":
            tool = arguments.get("name") or arguments.get("tool_name") or arguments.get("tool")
            effective_server = server.strip() if isinstance(server, str) and server.strip() else None
            effective_tool = tool.strip() if isinstance(tool, str) and tool.strip() else None

            if not effective_server and effective_tool:
                # Handle Smart Recovery where caller passed a server name as 'name' (e.g. describe_tool(name="db"))
                norm_target = normalize_server_name(effective_tool)
                if (
                    norm_target in scope_filter.KNOWN_SERVERS
                    or norm_target in scope_filter.disallow_servers
                ) and not scope_filter.is_server_allowed(norm_target):
                    return _denied(f"Scope Denied: Discovery of server '{effective_tool}' is outside the active scope.")

                # Handle dot-notation (e.g. describe_tool(name="db.read_query")) before handler dispatch
                if "." in effective_tool:
                    prefix, actual_tool = effective_tool.split(".", 1)
                    norm_prefix = normalize_server_name(prefix)
                    if (
                        norm_prefix in scope_filter.KNOWN_SERVERS
                        or norm_prefix in scope_filter.disallow_servers
                    ):
                        if not scope_filter.is_server_allowed(norm_prefix):
                            return _denied(
                                f"Scope Denied: Discovery of server '{prefix}' is outside the active scope."
                            )
                        effective_server = norm_prefix
                        effective_tool = actual_tool.strip()

            if scope_filter.allow_tools is not None and not effective_server:
                return _denied(
                    "Scope Denied: Specify both server and tool to describe a tool under an active tool allowlist."
                )
            if effective_server and effective_tool:
                permitted, error = scope_filter.check_scope(effective_server, effective_tool)
                if not permitted:
                    return _denied(error or "Scope Denied: Tool description is outside the active scope.")

    return True, None
