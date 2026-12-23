# `AI IDEs & CLI Agents` (`claude`, `codex`, `cursor`, `windsurf`, `code`)

> Local AI coding IDEs and CLI agents detected and configured by `mws` setup/installer commands to register `mcp-win-stdio` MCP servers.

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | AI IDE / CLI Agent |
| **Platform** | Windows / macOS / Linux |
| **Install / Prerequisite** | Optional — install any supported client you want `mws` to detect and configure |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/cli.py`, `src/mcp_win_stdio/core/installer.py`, `packages/*/src/mcp_win_stdio/*/cli.py` |

## Detected Applications & Commands

| Application / CLI | Detection & Integration |
| :--- | :--- |
| `claude` (Claude Code CLI) | Detected via `shutil.which("claude")` or `~/.claude`; configured via `claude mcp add -s user <name> -- ...` and `claude mcp remove -s user <name>`. |
| `codex` (OpenAI Codex CLI) | Detected via `shutil.which("codex")` or `~/.codex` in `src/mcp_win_stdio/cli.py`. |
| `cursor` (Cursor IDE) | Detected via `%APPDATA%\Cursor`, `~/.cursor`, or `shutil.which("cursor")`. |
| `windsurf` (Windsurf IDE) | Detected via `~/.codeium/windsurf`, `%APPDATA%\Windsurf`, or `shutil.which("windsurf")`. |
| `code` / `code.cmd` (VS Code) | Detected via `shutil.which("code")`, `shutil.which("code.cmd")`, or `gh`. |
