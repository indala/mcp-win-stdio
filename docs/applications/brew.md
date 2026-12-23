# `brew` (Homebrew)

> macOS/Linux package manager used by `mws tunnel` as the non-Windows auto-installer fallback for `cloudflared` and `ngrok`.

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Package Manager |
| **Platform** | macOS / Linux |
| **Install / Prerequisite** | Homebrew installed and `brew` on `PATH` |
| **Used By (`mcp-win-stdio`)** | `src/mcp_win_stdio/cli.py`, `src/mcp_win_stdio/core/tunnel.py` |

## Commands & Flags Used

| Command / Flag | Attributes & Description |
| :--- | :--- |
| `brew install cloudflared` | Auto-installs Cloudflare Tunnel CLI (`timeout=180.0`) in `tunnel.py`. |
| `brew install ngrok/ngrok/ngrok` | Auto-installs ngrok CLI (`timeout=180.0`) in `tunnel.py`. |
