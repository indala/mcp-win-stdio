# mcp-win-stdio

mcp-name: io.github.indala/mcp-win-stdio

**A unified, on-demand MCP gateway and modular Windows-native server suite for AI IDEs, CLI agents, and web clients.**

[![PyPI Version](https://img.shields.io/pypi/v/mcp-win-stdio.svg)](https://pypi.org/project/mcp-win-stdio/)
[![Docs](https://img.shields.io/badge/docs-mcp--win--stdio.vercel.app-0ea5e9.svg)](https://mcp-win-stdio.vercel.app/docs)
[![Python: 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows-blue.svg)](https://www.microsoft.com/windows)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://github.com/indala/mcp-win-stdio/blob/main/LICENSE)

`mcp-win-stdio` (`mws`) sits between your AI clients and local or third-party Model Context Protocol (MCP) servers. Instead of configuring every server in every client and flooding model context with hundreds of tool schemas, you point your clients to one gateway (`mws server`) that discovers, authorizes, and spawns child servers on demand.

## Why MWS?

- **Eliminate tool bloat:** Expose 18 compact gateway meta-tools so agents search, describe, and invoke only the child tools they need instead of loading all 253+ schemas upfront.
- **Configure once, use everywhere:** Store server registries, database/SSH profiles, and foreign MCP definitions in `~/.mcp-win-stdio/` and `./.mws/` rather than duplicating secrets across client JSON files.
- **Windows-native process lifecycle:** Spawn child stdio servers lazily, pool active processes, reap idle workers, and terminate process trees cleanly via Windows Job Objects.
- **Built-in & foreign MCP servers:** Combine 11 modular built-in servers (`terminal`, `git`, `explorer`, `db`, `excel`, `word`, `ssh`, `tsc`, `rag`, `excel-db`, `arch`) with external stdio MCP servers (`npx`, `uvx`, `node`, `python`) and custom Python plugins.
- **Defense-in-depth controls:** Enforce `read_only` / `read_write` permission ceilings, server/tool scope filters, session-isolated context, secret redaction, JSONL audit logs, and OAuth 2.0 PKCE + optional TOTP MFA for remote tunnels.

## Installation

Requires **Python 3.11+** on Windows. Install the core gateway with one or more modular servers (or `[all]` for the full suite):

```powershell
pip install mcp-win-stdio mcp-win-stdio-explorer
```

> Install the complete 11-server suite with `pip install "mcp-win-stdio[all]"` or manage individual modules anytime via `mws install`.

## Quick Start

Verify your environment and print copy-paste configuration for your AI client (`mws guide` never edits client files automatically):

```powershell
mws doctor
mws list
mws guide copilot
```

For remote web clients (such as Claude.ai, ChatGPT, or Gemini), start an authenticated tunnel (defaults to `read_only`):

```powershell
mws tunnel --auth oauth
```

## Supported AI Clients

Use `mws guide <client>` or the [Getting Started Guide](https://mcp-win-stdio.vercel.app/docs/getting-started) for setup snippets:

- **IDEs & Editors:** GitHub Copilot (VS Code), Cursor, Windsurf, Kiro
- **Desktop & CLI Agents:** Claude Desktop, Claude Code, Gemini CLI, Codex, OpenCode
- **Web & Remote Clients:** Claude.ai, ChatGPT, Gemini (via `mws tunnel`)

## Documentation

Interactive dual-view documentation (**User View** interactive terminal menus + **Agent View** non-interactive flags, JSON schemas, and exit codes) lives on the docs site:

| Topic | Primary Reference |
| :--- | :--- |
| Getting Started & Client Setup | [Getting Started Guide](https://mcp-win-stdio.vercel.app/docs/getting-started) |
| CLI Reference & Interactive Simulators | [CLI Documentation](https://mcp-win-stdio.vercel.app/docs/cli) · [`mws tunnel` Simulator](https://mcp-win-stdio.vercel.app/docs/cli/tunnel) |
| Built-in Servers & 253 Tools Catalog | [Servers & Tools Catalog](https://mcp-win-stdio.vercel.app/docs/servers) · [Markdown Tools Reference](https://github.com/indala/mcp-win-stdio/blob/main/docs/tools-reference.md) |
| Architecture & Gateway Meta-Tools | [Architecture Guide](https://mcp-win-stdio.vercel.app/docs/architecture) · [Deep Spec](https://github.com/indala/mcp-win-stdio/blob/main/docs/architecture.md) |
| Security, Permissions & Remote Tunnels | [Security Guide](https://mcp-win-stdio.vercel.app/docs/security) · [Threat Model](https://github.com/indala/mcp-win-stdio/blob/main/docs/security-architecture.md) · [Tunnel Guide](https://github.com/indala/mcp-win-stdio/blob/main/docs/tunnel-and-remote-access.md) |
| Repository Docs Index | [`docs/README.md`](https://github.com/indala/mcp-win-stdio/blob/main/docs/README.md) |

## Development & Contributing

- [Contributing Guide](https://github.com/indala/mcp-win-stdio/blob/main/CONTRIBUTING.md) — local setup, tests, and PR workflow
- [Security Policy](https://github.com/indala/mcp-win-stdio/blob/main/SECURITY.md) — vulnerability reporting
- [Issue Tracker](https://github.com/indala/mcp-win-stdio/issues) — bug reports and feature requests

## License

MIT License. Copyright (c) 2026 Mohan Kumar Indala. See [LICENSE](https://github.com/indala/mcp-win-stdio/blob/main/LICENSE).
