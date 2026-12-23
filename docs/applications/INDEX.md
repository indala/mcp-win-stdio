# `mcp-win-stdio` Applications & External CLIs Index

Master index of all **20** external applications, desktop COM apps, package managers, OS utilities, AI IDEs/CLIs, shell runtimes, and remote host tools used or detected across `mcp-win-stdio` (v0.6.1).

> For Python PyPI dependencies, see [`docs/packages/INDEX.md`](../packages/INDEX.md). Also see [`docs/applications/README.md`](./README.md) for category-grouped tables.

---

## 1. Master Index (All Applications & External CLIs)

| Application / CLI | Category | Platform / Prerequisite | Used By (`mcp-win-stdio`) | Key Commands / ProgIDs |
| :--- | :--- | :--- | :--- | :--- |
| [`winget`](./winget.md) | Package Manager | Windows 10/11 (App Installer) | `core` (`cli.py`, `tunnel.py`) | `winget install --id Git.Git`, `GitHub.cli`, `Cloudflare.cloudflared`, `Ngrok.Ngrok` |
| [`brew`](./brew.md) | Package Manager | macOS / Linux | `core` (`cli.py`, `tunnel.py`) | `brew install cloudflared`, `brew install ngrok/ngrok/ngrok` |
| [`uv` / `uvx`](./uv.md) | Python Toolchain | Cross-platform | `core` (`installer.py`, `external_updater.py`) | `uv`, `uvx` |
| [`pip`](./pip.md) | Python Toolchain | Cross-platform (with Python) | `core` (`installer.py`) | `python -m pip --version` |
| [`cloudflared`](./cloudflared.md) | Tunnel CLI | Cross-platform (`winget`/`brew`) | `core` (`tunnel.py`, `cli.py`) | `cloudflared tunnel --url`, `--version` |
| [`ngrok`](./ngrok.md) | Tunnel CLI | Cross-platform (`winget`/`brew`) | `core` (`tunnel.py`, `cli.py`) | `ngrok http`, `--domain`, `ngrok config add-authtoken` |
| [`git`](./git.md) | Dev / VCS CLI | Cross-platform (`winget`) | `git`, `explorer`, `core` | `git status`, `diff`, `log`, `commit`, `branch`, `worktree` |
| [`gh`](./gh.md) | Dev / VCS CLI | Cross-platform (`winget`) | `git`, `core` | `gh pr`, `gh issue`, `gh run`, `gh api`, `gh auth` |
| [`Node.js & tsc`](./nodejs-tsc.md) | Runtime / Compiler | Cross-platform (`winget`/`npm`) | `tsc`, `core` (`process_pool.py`) | `node`, `tsc --watch --noEmit`, `npx tsc` |
| [`openssl`](./openssl.md) | Security / TLS CLI | Optional (on `PATH`) | `core` (`tunnel.py`, `cli.py`) | `openssl req -x509 ... -addext subjectAltName=...` |
| [`ssh`](./ssh-client.md) | Networking CLI | Cross-platform (OpenSSH) | `ssh`, `core` (`cli.py`) | `shutil.which("ssh")`, `~/.ssh/config` |
| [`PostgreSQL CLI`](./postgresql-cli.md) | Database CLI | PostgreSQL bin on `PATH` | `db`, `core` (`cli.py`) | `pg_dump`, `psql`, `PGPASSWORD` |
| [`MySQL CLI`](./mysql-cli.md) | Database CLI | MySQL/MariaDB on `PATH` | `db`, `core` (`cli.py`) | `mysqldump`, `mysql` |
| [`Shell Runtimes`](./shells.md) | Shell Runtimes | OS shells / optional installs | `terminal` | `powershell`, `pwsh`, `cmd`, `bash`, `wsl`, `sh`, `zsh` |
| [`cmd.exe`](./cmd.md) | OS Shell | Windows built-in (`ComSpec`) | `core` (`installer.py`, `command_resolver.py`), `terminal` | `cmd.exe /c <cmd>` |
| [`taskkill`](./taskkill.md) | OS Utility | Windows built-in | `core` (`cli.py`, `process_pool.py`) | `taskkill /F /PID`, `taskkill /F /T /PID` |
| [`Microsoft Excel`](./microsoft-excel.md) | Desktop App (COM) | Windows (optional) | `excel`, `core` (`cli.py`) | `Excel.Application` (`DispatchEx`) |
| [`Microsoft Word`](./microsoft-word.md) | Desktop App (COM) | Windows (optional) | `word`, `core` (`cli.py`) | `Word.Application` (`Dispatch`) |
| [`AI IDEs & CLIs`](./ai-ides-and-clis.md) | AI Clients | Optional installs | `core` (`cli.py`, `installer.py`), subpackage CLIs | `claude`, `codex`, `cursor`, `windsurf`, `code` |
| [`Remote SSH Tools`](./ssh-remote-tools.md) | Remote Host CLIs | Target SSH hosts | `ssh` | `systemctl`, `docker`, `pm2`, `journalctl`, package managers |

---

## 2. Reverse Lookup: By `mcp-win-stdio` Workspace Package

| Workspace Package | External Applications & CLIs Used |
| :--- | :--- |
| **`mcp-win-stdio`** *(core CLI, Hub, Tunnel)* | [`winget`](./winget.md), [`brew`](./brew.md), [`uv`](./uv.md), [`pip`](./pip.md), [`cloudflared`](./cloudflared.md), [`ngrok`](./ngrok.md), [`git`](./git.md), [`gh`](./gh.md), [`openssl`](./openssl.md), [`ssh`](./ssh-client.md), [`taskkill`](./taskkill.md), [`cmd.exe`](./cmd.md), [`Node.js & tsc`](./nodejs-tsc.md), [`Microsoft Excel`](./microsoft-excel.md), [`Microsoft Word`](./microsoft-word.md), [`AI IDEs & CLIs`](./ai-ides-and-clis.md) |
| **`mcp-win-stdio-arch`** | *None (Python-only; see [`docs/packages/INDEX.md`](../packages/INDEX.md))* |
| **`mcp-win-stdio-db`** | [`PostgreSQL CLI`](./postgresql-cli.md), [`MySQL CLI`](./mysql-cli.md) |
| **`mcp-win-stdio-excel`** | [`Microsoft Excel`](./microsoft-excel.md) |
| **`mcp-win-stdio-excel-db`** | *None (Python-only; uses `pandas`/`openpyxl`/`sqlalchemy` — see [`docs/packages/INDEX.md`](../packages/INDEX.md))* |
| **`mcp-win-stdio-explorer`** | [`git`](./git.md) |
| **`mcp-win-stdio-git`** | [`git`](./git.md), [`gh`](./gh.md) |
| **`mcp-win-stdio-rag`** | *None (Python-only; uses `sqlite3`/`playwright`/`numpy` — see [`docs/packages/INDEX.md`](../packages/INDEX.md))* |
| **`mcp-win-stdio-ssh`** | [`ssh`](./ssh-client.md), [`Remote SSH Tools`](./ssh-remote-tools.md) |
| **`mcp-win-stdio-terminal`** | [`Shell Runtimes`](./shells.md), [`cmd.exe`](./cmd.md) |
| **`mcp-win-stdio-tsc`** | [`Node.js & tsc`](./nodejs-tsc.md) |
| **`mcp-win-stdio-word`** | [`Microsoft Word`](./microsoft-word.md) |
