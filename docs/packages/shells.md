# `Shell Runtimes (`powershell`, `pwsh`, `cmd`, `bash`, `wsl`)`

> Local shell runtimes resolved and invoked by `mcp-win-stdio-terminal` for session-isolated workspace command execution and sequential steps.

## Tool Metadata

| Property | Details |
| :--- | :--- |
| **Category** | External CLI & Binary |
| **Install / Prerequisite** | Built-in OS shells (`powershell`, `cmd`) or optional installs (`pwsh`, Git Bash, WSL) on `PATH` |
| **Used By (`mcp-win-stdio`)** | `packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/shells.py`, `packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/server.py`, `packages/mcp-win-stdio-terminal/src/mcp_win_stdio/terminal/executor.py` |

## Subcommands, Flags & Environment Variables

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `powershell` / `powershell.exe` | `shell` · Default Windows PowerShell 5.1 runtime; scripts are passed via `-Command` with single-quoted argument escaping. |
| `pwsh` / `pwsh.exe` | `shell` · PowerShell 7+ cross-platform runtime (optional install); also supported on POSIX hosts. |
| `cmd` / `ComSpec` | `shell` · Windows Command Prompt (`cmd.exe`), resolved from `PATH` or the `ComSpec` environment variable. |
| `bash` (Git Bash) | `shell` · On Windows, searches `Git/bin/bash.exe` and `Programs/Git/bin/bash.exe` while avoiding the `System32/bash.exe` WSL stub. |
| `wsl` / `wsl.exe` | `shell` · Windows Subsystem for Linux guest shell; direct invocations pass the command name via `wsl --exec`. |
| `sh` / `zsh` | `shell` · POSIX shell runtimes resolved via `shutil.which` on non-Windows platforms. |
