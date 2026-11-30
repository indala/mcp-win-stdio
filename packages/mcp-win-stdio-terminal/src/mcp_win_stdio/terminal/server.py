#!/usr/bin/env python3
"""
Workspace Terminal MCP Server for mcp-win-stdio (mws).
Stateless, session-isolated local command execution across PowerShell, pwsh, cmd, Git Bash, and WSL.
Active terminal configuration (shell type, workspace, env) is owned by the MWS gateway's
SessionContext and injected per call—never stored in process-global state.
"""

from typing import Any, Dict, List, Optional

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except (ImportError, ModuleNotFoundError):
    from mcp.server.fastmcp import FastMCP  # type: ignore[import-not-found]

from .executor import (
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_TIMEOUT_SECONDS,
    StepSpec,
    execute_steps,
)
from .shells import (
    resolve_shell_adapter,
    summarize_env_safely,
    validate_env,
    validate_workspace,
)

mcp = FastMCP("terminal-mcp")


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
    type: Optional[str] = None,
    workspace: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    clear: bool = False,
) -> Dict[str, Any]:
    """
    Validate and establish or update the active terminal execution configuration for this session.
    The MWS gateway associates this configuration with your authenticated session so subsequent
    terminal_run calls inherit type, workspace, and env automatically.

    Args:
        type: Shell runtime ('powershell', 'pwsh', 'cmd', 'bash', 'wsl'). Defaults to platform default.
        workspace: Active workspace directory path (validated to exist and be a directory).
        env: Optional environment variable overrides. Omit to keep existing values; provide a dictionary
            to replace them, or an empty dictionary to clear them. Values from secret-like variable names
            are redacted from captured output; inherited process environment values are not identified.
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
        ws_path = validate_workspace(workspace)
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
def terminal_run(
    command: Optional[str] = None,
    args: Optional[List[str]] = None,
    steps: Optional[List[Dict[str, Any]]] = None,
    type: Optional[str] = None,
    workspace: Optional[str] = None,
    env: Optional[Dict[str, str]] = None,
    continue_on_error: bool = False,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    shell: bool = False,
) -> Dict[str, Any]:
    """
    Execute a single command or a sequential list of command steps in the session's workspace.
    Uses direct process execution with argument arrays by default; set shell=True only when
    shell-specific syntax (pipes, redirection, shell builtins) is required.

    Args:
        command: Executable or command name for single-command execution (e.g. 'pytest', 'git', 'ruff').
        args: Argument array for single-command execution (preserves argument boundaries).
        steps: Sequential list of step objects: [{'command': '...', 'args': [...], 'shell': false, 'timeout_seconds': 120}].
        type: Optional shell type override (normally injected from session configuration).
        workspace: Optional workspace directory override (normally injected from session configuration).
        env: Optional environment variable overrides (merged with session env if configured). Values from
            secret-like variable names are redacted from captured output; inherited process environment
            values are not identified.
        continue_on_error: If False (default), stops on the first failed step and marks remaining steps skipped.
        timeout_seconds: Per-step execution timeout in seconds (default: 120, max: 600).
        max_output_bytes: Maximum captured bytes per stream (default: 65536).
        shell: If True, interpret 'command' through the configured shell adapter instead of direct exec.
    """
    try:
        adapter = resolve_shell_adapter(type)
        ws_path = validate_workspace(workspace)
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
