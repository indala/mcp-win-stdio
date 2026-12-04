#!/usr/bin/env python3
"""
Workspace Terminal MCP Server for mcp-win-stdio (mws).
Stateless, session-isolated local command execution across PowerShell, pwsh, cmd, Git Bash, and WSL.
Active terminal configuration (shell type, workspace, env) is owned by the MWS gateway's
SessionContext and injected per call—never stored in process-global state.
"""

from typing import Annotated, Any, Dict, List, Literal, Optional

from pydantic import Field
from typing_extensions import TypedDict

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except (ImportError, ModuleNotFoundError):
    from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

from .executor import (
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    MAX_ALLOWED_OUTPUT_BYTES,
    MAX_TIMEOUT_SECONDS,
    StepSpec,
    execute_steps,
)
from .shells import (
    resolve_shell_adapter,
    summarize_env_safely,
    validate_alias_name,
    validate_env,
    validate_workspace,
)

mcp = FastMCP("terminal-mcp")

ShellType = Literal["powershell", "pwsh", "cmd", "bash", "wsl"]


class _TerminalStepRequired(TypedDict):
    command: str


class TerminalStep(_TerminalStepRequired, total=False):
    args: Optional[List[str]]
    shell: bool
    timeout_seconds: Annotated[float, Field(gt=0, le=MAX_TIMEOUT_SECONDS)]


def _normalize_args_list(raw_args: Any) -> List[str]:
    """Validate and normalize command argument array while preserving argument boundaries."""
    if raw_args is None:
        return []
    if not isinstance(raw_args, list):
        raise ValueError("'args' must be a list of strings (e.g. ['tests/', '-q']).")
    out: List[str] = []
    for item in raw_args:
        if not isinstance(item, (str, int, float)):
            raise ValueError(f"Command argument must be a string or number, got {type(item).__name__}.")
        s = str(item)
        if "\x00" in s:
            raise ValueError("Command argument contains invalid null byte.")
        out.append(s)
    return out


@mcp.tool()
def terminal_configure(
    type: Optional[ShellType] = None,
    workspace: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    clear: bool = False,
) -> Dict[str, Any]:
    """
    Establish or update the session-persistent terminal configuration for this MWS gateway session.
    Once configured, subsequent terminal_run calls in the same session automatically inherit type,
    workspace, and env until changed or cleared (clear=True). Standalone calls without the MWS
    gateway validate inputs only and do not persist state.

    Args:
        type: Shell runtime ('powershell', 'pwsh', 'cmd', 'bash', 'wsl'). Defaults to platform default.
        workspace: Active workspace directory path (absolute path or registered workspace alias).
        env: Optional environment variable overrides. Omit to keep existing values; provide a dictionary
            to replace them, or an empty dictionary ({}) to clear them. Values from secret-like variable
            names are redacted from captured output.
        clear: If True, clears the active terminal configuration for this session.
    """
    if clear:
        return {
            "status": "success",
            "cleared": True,
            "message": "Terminal configuration cleared.",
        }

    try:
        adapter = resolve_shell_adapter(type)
        ws_path = validate_workspace(workspace, require_absolute=True)
        clean_env = validate_env(env)
    except (ValueError, PermissionError) as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    env_summary = summarize_env_safely(clean_env)
    return {
        "status": "success",
        "config": {
            "type": adapter.name,
            "shell_executable": adapter.executable,
            "workspace": str(ws_path),
            **env_summary,
        },
        "message": (
            f"Terminal configured: shell='{adapter.name}', workspace='{ws_path}'"
            + (f", env_keys={env_summary['env_keys']}" if env_summary["env_count"] else "")
        ),
    }


@mcp.tool()
def terminal_workspace_add(
    alias: str,
    path: str,
    select: bool = False,
) -> Dict[str, Any]:
    """
    Register a named workspace directory alias for the current MWS session.
    The path is canonicalized and checked against allowed workspace roots.

    Args:
        alias: Short alias name (e.g. 'frontend', 'backend', 'root').
        path: Absolute directory path for this workspace alias.
        select: If True, also selects this alias as the active session workspace.
    """
    try:
        clean_alias = validate_alias_name(alias)
        ws_path = validate_workspace(path, require_absolute=True)
    except (ValueError, PermissionError) as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    return {
        "status": "success",
        "alias": clean_alias,
        "path": str(ws_path),
        "selected": bool(select),
        "message": (
            f"Workspace alias '{clean_alias}' registered for '{ws_path}'"
            + (" and selected as active workspace." if select else ".")
        ),
    }


@mcp.tool()
def terminal_workspace_list() -> Dict[str, Any]:
    """
    List all workspace aliases and the active workspace for the current MWS session.
    """
    return {
        "status": "success",
        "aliases": {},
        "active_workspace": None,
        "active_alias": None,
        "count": 0,
    }


@mcp.tool()
def terminal_workspace_remove(alias: str) -> Dict[str, Any]:
    """
    Remove a registered workspace alias from the current MWS session.
    Never deletes directories or files on disk.

    Args:
        alias: Registered workspace alias name to remove.
    """
    try:
        clean_alias = validate_alias_name(alias)
    except ValueError as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    return {
        "status": "success",
        "alias": clean_alias,
        "removed": True,
        "message": f"Workspace alias '{clean_alias}' removed.",
    }


@mcp.tool()
def terminal_workspace_select(alias: str) -> Dict[str, Any]:
    """
    Select a previously registered workspace alias as the active session workspace.
    Does not alter shell type or environment overrides.

    Args:
        alias: Registered workspace alias name to activate.
    """
    try:
        clean_alias = validate_alias_name(alias)
    except ValueError as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    return {
        "status": "success",
        "alias": clean_alias,
        "message": f"Workspace alias '{clean_alias}' selected.",
    }


@mcp.tool()
def terminal_run(
    command: Optional[str] = None,
    args: Optional[List[str]] = None,
    steps: Optional[List[TerminalStep]] = None,
    type: Optional[ShellType] = None,
    workspace: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    continue_on_error: bool = False,
    timeout_seconds: Annotated[float, Field(gt=0, le=MAX_TIMEOUT_SECONDS)] = DEFAULT_TIMEOUT_SECONDS,
    max_output_bytes: Annotated[int, Field(ge=1, le=MAX_ALLOWED_OUTPUT_BYTES)] = DEFAULT_MAX_OUTPUT_BYTES,
    shell: bool = False,
) -> Dict[str, Any]:
    """
    Execute a single command or a sequential list of command steps in the session's workspace.

    Session Persistence & Overrides:
    - Shell runtime (type), workspace, and env configured via terminal_configure or
      terminal_workspace_select persist for the current MWS gateway session and are inherited
      automatically when omitted. Do not repeat them on every call.
    - Supplying type, workspace, or env on terminal_run overrides that setting for this invocation
      only (env merges on top of session env) and never mutates the session's saved configuration.

    Execution Rules:
    - Provide either 'command' or 'steps' (not both).
    - Each call runs in a fresh foreground process ('cd' and shell variables do not persist across
      separate terminal_run calls; use 'steps' for sequential commands or 'workspace' for directory).
    - Uses direct process execution with 'args' by default; set shell=True only when shell syntax
      (pipes, redirection, shell builtins) is required.

    Args:
        command: Executable or command name for single-command execution (e.g. 'pytest', 'git', 'ruff').
        args: Argument array for single-command execution (preserves argument boundaries).
        steps: Non-empty sequential list of step objects: [{'command': '...', 'args': [...], 'shell': false, 'timeout_seconds': 120}].
        type: Per-call shell runtime override ('powershell', 'pwsh', 'cmd', 'bash', 'wsl'). Omit to use
            the session's configured shell; does not change the session default.
        workspace: Per-call workspace override (absolute directory path or registered alias from
            terminal_workspace_add). Omit to use the active session workspace; does not change it.
        env: Per-call environment variable overrides (merged on top of session env). Omit to inherit
            session env as-is. Values from secret-like variable names are redacted from output.
        continue_on_error: If False (default), stops on the first failed step and marks remaining steps skipped.
        timeout_seconds: Per-step execution timeout in seconds (default: 120, max: 600).
        max_output_bytes: Maximum captured bytes per stream (default: 65536, max: 1048576 / 1 MiB).
        shell: If True, interpret 'command' through the configured shell adapter instead of direct exec.
    """
    try:
        adapter = resolve_shell_adapter(type)
        ws_path = validate_workspace(workspace, require_absolute=True)
        clean_env = validate_env(env)
    except (ValueError, PermissionError) as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    if steps is not None and command is not None:
        return {
            "isError": True,
            "status": "error",
            "error": "Provide either 'command' (single command) or 'steps' (multi-step list), not both.",
        }

    parsed_steps: List[StepSpec] = []
    try:
        if steps is not None:
            if not isinstance(steps, list) or len(steps) == 0:
                raise ValueError("'steps' must be a non-empty list of step objects.")
            for idx, item in enumerate(steps):
                if not isinstance(item, dict):
                    raise ValueError(f"Step {idx} must be an object with at least a 'command' field.")
                step_cmd = item.get("command")
                if not isinstance(step_cmd, str) or not step_cmd.strip():
                    raise ValueError(f"Step {idx} is missing a valid 'command' string.")
                step_args = _normalize_args_list(item.get("args"))
                step_shell = bool(item.get("shell", shell))
                step_timeout = float(item.get("timeout_seconds", timeout_seconds))
                parsed_steps.append(
                    StepSpec(
                        command=step_cmd.strip(),
                        args=step_args,
                        shell=step_shell,
                        timeout_seconds=step_timeout,
                    )
                )
        elif command is not None:
            if not isinstance(command, str) or not command.strip():
                raise ValueError("'command' must be a non-empty string.")
            parsed_steps.append(
                StepSpec(
                    command=command.strip(),
                    args=_normalize_args_list(args),
                    shell=bool(shell),
                    timeout_seconds=float(timeout_seconds),
                )
            )
        else:
            raise ValueError("Either 'command' or 'steps' must be provided.")
    except (ValueError, TypeError) as exc:
        return {
            "isError": True,
            "status": "error",
            "error": str(exc),
        }

    return execute_steps(
        steps=parsed_steps,
        adapter=adapter,
        workspace=ws_path,
        env_overrides=clean_env,
        continue_on_error=bool(continue_on_error),
        max_output_bytes=max_output_bytes,
    )
