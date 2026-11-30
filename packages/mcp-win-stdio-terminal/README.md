# mcp-win-stdio-terminal

Workspace Terminal MCP server for **mcp-win-stdio (`mws`)**.

Provides session-isolated local workspace command execution across **PowerShell**, **pwsh**, **cmd**, **Git Bash**, and **WSL** with bounded foreground execution, multi-step pipelines, and MWS Tunnel security integration.

## Installation

```bash
pip install mcp-win-stdio-terminal
# or via mws CLI:
mws install terminal
```

## Shell Support

- **Windows**: `powershell` (default), `pwsh`, `cmd`, `bash` (Git Bash), `wsl`
- **POSIX (Linux/macOS)**: `bash` (default), `sh`, `zsh`, `pwsh`

## Tools

### `terminal_configure`

Establish, update, or clear the active terminal configuration for your authenticated MWS session.

```json
{
  "type": "powershell",
  "workspace": "Z:/projects/youtube",
  "env": { "PYTHONUTF8": "1" }
}
```

- `type`: Optional shell runtime (`powershell`, `pwsh`, `cmd`, `bash`, `wsl`).
- `workspace`: Workspace directory path (validated to exist and be a directory; never silently falls back to process cwd).
- `env`: Optional environment variable overrides (values are never echoed in responses or audit logs).
- `clear`: Set `true` to clear the active session terminal configuration.

### `terminal_run`

Execute a single command or a sequential `steps` list in the session's configured workspace, shell, and environment.

**Single command:**

```json
{
  "command": "pytest",
  "args": ["tests/", "-q"]
}
```

**Multi-step execution:**

```json
{
  "steps": [
    { "command": "ruff", "args": ["check", "."] },
    { "command": "pytest", "args": ["tests/", "-q"] },
    { "command": "python", "args": ["scripts/build_all.py"] }
  ],
  "continue_on_error": false
}
```

- Uses direct process execution (`shell: false`) with argument arrays by default to preserve argument boundaries and avoid shell injection.
- Set `shell: true` only when shell-specific syntax (pipes, redirection, shell builtins) is needed.
- Stops on the first failed step by default (`continue_on_error: false`) and reports remaining steps as `skipped`.
- Enforces bounded timeouts (`timeout_seconds`, default 120s, max 600s) and per-stream output caps (`max_output_bytes`, default 64 KiB) with full process-tree cleanup on timeout.

## Security & Session Isolation

- **Session Isolation**: Active terminal configuration is stored in the MWS gateway's `SessionContext`, keyed by transport-derived session identity. Child `terminal` processes are stateless and never share configuration across agents or tunnel clients.
- **Permission Ceiling**: Arbitrary command execution is classified as high-risk/mutating. Both `terminal_configure` and `terminal_run` are **blocked in `read_only` mode** and **blocked on unauthenticated (`--auth none`) tunnels** by default.
- **Scope Filtering**: Respects `ToolScopeFilter` (`--allow-servers`, `--disallow-servers`, `--allow-tools`, `--disallow-tools`).
- **Workspace Boundaries**: Optional `MWS_TERMINAL_ALLOWED_ROOTS` environment variable restricts allowed workspace directories.
- **Secret Redaction**: Environment variable values are never returned by `terminal_configure` or `manage_context`, and are redacted from audit logs and diagnostics.
