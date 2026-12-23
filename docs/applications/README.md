# External Applications & CLIs Reference (`mcp-win-stdio`)

Reference index for every external application, desktop COM app, package manager, OS utility, shell runtime, AI IDE/CLI, and remote host tool used or detected by `mcp-win-stdio` (v0.6.1).

> For Python PyPI packages and dev/build libraries, see [`docs/packages/README.md`](../packages/README.md).

## 1. Package Managers & Python Toolchain

| Application | Scope & Purpose |
| :--- | :--- |
| [`winget`](./winget.md) | Windows Package Manager used to auto-install `git`, `gh`, `cloudflared`, and `ngrok`. |
| [`brew`](./brew.md) | Homebrew fallback used on macOS/Linux to auto-install `cloudflared` and `ngrok`. |
| [`uv` / `uvx`](./uv.md) | Preferred Python package manager and isolated tool runner for installs and self-updates. |
| [`pip`](./pip.md) | Standard Python package installer checked via `sys.executable -m pip`. |

## 2. Tunnel, Security & Networking CLIs

| Application | Scope & Purpose |
| :--- | :--- |
| [`cloudflared`](./cloudflared.md) | Default HTTPS tunnel provider (`*.trycloudflare.com`) for `mws tunnel`. |
| [`ngrok`](./ngrok.md) | Alternative HTTPS tunnel provider (`--provider ngrok`) with optional `--domain`. |
| [`openssl`](./openssl.md) | Optional CLI for 90-day self-signed HTTPS certs (falls back to Python `cryptography`). |
| [`ssh`](./ssh-client.md) | Local OpenSSH client checked by `mws` diagnostics and `mws-ssh` setup. |

## 3. Developer, VCS & Database CLIs

| Application | Scope & Purpose |
| :--- | :--- |
| [`git`](./git.md) | Local Git CLI for repository inspection, diffs, commits, branches, stashes, and worktrees. |
| [`gh`](./gh.md) | GitHub CLI for PRs, issues, CI runs, releases, gists, code search, and API queries. |
| [`Node.js & tsc`](./nodejs-tsc.md) | Background `tsc --watch` compiler diagnostics and Node-based child MCP servers. |
| [`PostgreSQL CLI`](./postgresql-cli.md) | Optional native `pg_dump` / `psql` utilities for database dump and restore. |
| [`MySQL CLI`](./mysql-cli.md) | Optional native `mysqldump` / `mysql` utilities for database dump and restore. |

## 4. Shells & OS Utilities

| Application | Scope & Purpose |
| :--- | :--- |
| [`Shell Runtimes`](./shells.md) | `powershell`, `pwsh`, `cmd`, `bash` (Git Bash), `wsl`, `sh`, and `zsh` used by `mcp-win-stdio-terminal`. |
| [`cmd.exe`](./cmd.md) | Built-in Windows command interpreter used for detached installer commands. |
| [`taskkill`](./taskkill.md) | Built-in Windows utility for terminating background PIDs and child MCP process trees. |

## 5. Desktop Applications (COM Automation)

| Application | Scope & Purpose |
| :--- | :--- |
| [`Microsoft Excel`](./microsoft-excel.md) | Windows COM automation (`Excel.Application`) for PDF export, recalc, pivot tables, and macros. |
| [`Microsoft Word`](./microsoft-word.md) | Windows COM automation (`Word.Application`) for native rendering, layout checks, and PDF export. |

## 6. AI IDEs, CLI Agents & Remote Host Tools

| Application | Scope & Purpose |
| :--- | :--- |
| [`AI IDEs & CLIs`](./ai-ides-and-clis.md) | `claude`, `codex`, `cursor`, `windsurf`, and `code` (VS Code) detected/configured by `mws`. |
| [`Remote SSH Tools`](./ssh-remote-tools.md) | `systemctl`, `docker`, `pm2`, `journalctl`, and remote package managers executed over SSH. |
