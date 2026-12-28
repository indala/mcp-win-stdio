# Remote Access & Secure Tunneling

`mcp-win-stdio` includes a remote bridge (`mws tunnel`) for connecting web-based AI clients (such as **Claude Web / Artifacts**, **ChatGPT Custom GPTs / Web**, **Cursor**, **Gemini**, and **MCP Inspector**) to your MCP tools. Choose **Cloudflare Tunnel**, **ngrok**, or **direct HTTPS/HTTP**; direct mode binds on your host and requires particular care with network exposure.

---

## 🌟 Key Architecture & Security Highlights

* **Three Tunnel Types (`--type cloudflare | ngrok | direct`)**:
  * **`cloudflare` (Default)**: Creates an encrypted outbound-only tunnel via `cloudflared` to Cloudflare's edge network—no public IP or port-forwarding required.
  * **`ngrok`**: Provisions an ngrok HTTPS tunnel (with optional static `--domain`) and, for first-time users missing an authtoken, displays the dashboard URL and waits for explicit Enter confirmation before opening the browser (with a manual URL fallback if browser launch fails).
  * **`direct`**: Binds directly on your host/VM (`0.0.0.0` by default) with automatic TLS certificate management in `~/.mcp-win-stdio/certs/`.
* **Flexible Authentication (`bearer`, `oauth`, `none`)**:
  * Global `config.json` (`tunnel.auth_mode`) defaults to `bearer`; use `mws tunnel --auth oauth` for the recommended OAuth 2.0 PKCE flow (or set `tunnel.auth_mode` to `"oauth"`).
  * OAuth 2.0 mode is compliant with **RFC 8414** (Authorization Server Metadata), **RFC 9728** (Protected Resource Metadata), **RFC 7591** (Dynamic Client Registration), **RFC 7636** (PKCE with mandatory `S256` transform), **RFC 7009** (Token Revocation), and **RFC 8252** (OAuth 2.0 for Native Apps).
  * A new OAuth authorization requires **Host-Owner Terminal Approval**: a 6-digit PIN displayed in your terminal, with optional TOTP MFA according to the selected policy. This is separate from reconnecting an already-authorized client.
* **Granular Permission Ceilings**:
  * `--mode read_only` (default): Strictly forbids any filesystem writes, command execution, database mutations, Git commits/pushes, and remote SSH modifications.
  * Clamps effective scopes such that client tokens can never exceed the host server's permission ceiling ($\text{effective\_mode} = \min(\text{server\_mode}, \text{token\_scope})$).
* **Multi-Layer Defensive Hardening**:
  * Token-bucket rate limiting (60 requests/minute per client).
  * CORS preflight support (`OPTIONS` $\to$ `204 No Content`) with `Access-Control-Allow-Origin: *` for browser-based MCP clients.
  * In-memory HMAC-SHA256 signature verification for issued tokens and revocation requests.

---

## 🚀 Quick Start

### 1. Launch a Tunnel with OAuth 2.0 (Recommended)

To start the tunnel with OAuth 2.0 PKCE authentication in read-only mode:

```powershell
mws tunnel --auth oauth
```

For OAuth MFA, `pin_or_totp`, `totp_required`, and `pin_and_totp` all require an active TOTP credential. If one is missing, `mws tunnel` pauses before starting the local bridge and guides you through enrollment in the same terminal session. Enrollment cancellation or failure aborts startup; the selected policy is never downgraded. `pin_only` does not require TOTP enrollment.

When launched:
1. `mws` runs an interactive pre-flight review displaying active safety limits.
2. It provisions your selected endpoint (`cloudflare`, `ngrok`, or `direct` HTTPS) and displays your public URL:
   ```text
   ╭────────────────────────────────────────────────────────────────────────╮
   │ 🌐 PUBLIC MCP TUNNEL ONLINE                                            │
   │ Endpoint:  https://<your-tunnel-url>/mcp                               │
   │ Auth Mode: OAuth 2.0 (PKCE + DCR)                                      │
   │ Access:    READ ONLY (Protected by lexical & engine transaction limits)│
   ╰────────────────────────────────────────────────────────────────────────╯
   ```
3. When a remote client (e.g. Claude Web or MCP Inspector) initiates an authorization request, `mws tunnel` prints a 6-digit PIN in your terminal:
   ```text
   [OAuth] 🔑 HOST OWNER APPROVAL PIN: 849201
   [OAuth] Enter this PIN in the browser to authorize client: MCP Inspector
   ```
4. Enter the PIN in the web consent UI to authorize the client.

### 2. Launch with a Static Cryptographic Bearer Token

For automated webhooks, headless agents, or clients that only support Bearer header authentication:

```powershell
# Auto-generate a secure 32-byte cryptographic token
mws tunnel --auth bearer

# Or supply your own pre-shared token
mws tunnel --auth bearer --token "my-secure-pre-shared-token-secret"
```

Configure your remote client with the HTTP Header:
```http
Authorization: Bearer my-secure-pre-shared-token-secret
```

### 3. Read-Write Access (Interactive Review Required)

If you need the remote client to execute mutations (e.g., editing files, running SQL `INSERT`/`UPDATE`, or staging Git commits):

```powershell
mws tunnel --mode read_write
```

> [!WARNING]
> In `read_write` mode, the client is granted write capabilities according to your configured tool permissions. Always ensure you are connecting trusted clients and using OAuth 2.0 or strong Bearer tokens.

---

## 🌐 Tunnel Types (`--type`)

### 1. Cloudflare Tunnel (Default)
```powershell
mws tunnel
# Equivalent to:
mws tunnel --type cloudflare
```
If `cloudflared` is not in your `PATH`, `mws tunnel` offers to install it on demand via `winget` (Windows) or `brew` (macOS).

### 2. ngrok Tunnel (with Automatic First-Time Login Redirect)
```powershell
mws tunnel --type ngrok
# Or with a static ngrok domain:
mws tunnel --type ngrok --domain your-name.ngrok-free.app
```
* **On-demand install**: If `ngrok` is missing, `mws tunnel` offers to install it via `winget` (`Ngrok.Ngrok`) or `brew`.
* **Automatic first-time setup**: If no ngrok authtoken is found in `NGROK_AUTHTOKEN` or your ngrok config file (`%LOCALAPPDATA%\ngrok\ngrok.yml`, `~/.config/ngrok/ngrok.yml`, etc.), `mws tunnel` automatically opens `https://dashboard.ngrok.com/get-started/your-authtoken` in your browser, prompts you to paste the token inline, saves it with `ngrok config add-authtoken`, and launches the tunnel in the same run.

### 3. Direct HTTPS / HTTP (with `~/.mcp-win-stdio/certs/` Setup)
```powershell
mws tunnel --type direct
```
* **Certificate Discovery & Interactive Wizard**: `mws tunnel` checks `~/.mcp-win-stdio/certs/` (`direct_cert.pem` & `direct_key.pem`) or explicit `--ssl-certfile` / `--ssl-keyfile` overrides. In interactive runs, if no certificates exist yet in `~/.mcp-win-stdio/certs/`, `mws tunnel` offers the **Direct HTTPS Setup** wizard to:
  1. **Generate a 90-day self-signed certificate** (`direct_cert.pem` & `direct_key.pem`) into `~/.mcp-win-stdio/certs/` using `openssl` CLI (with a pure-Python `cryptography` fallback).
  2. **Import your existing 90-day ZeroSSL / Let's Encrypt cert & key** into `~/.mcp-win-stdio/certs/`.
  3. **Use plain HTTP** (for local LAN or reverse-proxy setups).
  In non-interactive runs (`--yes`), `mws tunnel` automatically uses stored/explicit certificates if present, or falls back to plain HTTP if none are configured.
* **Saved Preferences**: `mws tunnel` saves your chosen tunnel type, port, `public_url`, and certificate paths to `~/.mcp-win-stdio/config.json`, so subsequent `mws tunnel` runs need no extra flags.
* You can also manage certificates anytime from the interactive menu via **`[7] Setup / Manage Direct HTTPS Certificates`**, or pass explicit overrides (`--host`, `--port`, `--public-url`, `--ssl-certfile`, `--ssl-keyfile`).

---

## ⚙️ CLI Flags & Options

| Option | Flag | Description | Default |
| :--- | :--- | :--- | :--- |
| **Tunnel Type** | `--type, --provider, -P {cloudflare,ngrok,direct}` | Tunnel provider or direct host/port bind. | `cloudflare` |
| **Local Host** | `--host <HOST>` | Local bind host (`127.0.0.1` for tunnels, `0.0.0.0` for `direct`). | `127.0.0.1` / `0.0.0.0` |
| **ngrok Domain** | `--domain <DOMAIN>` | Optional custom static domain for `ngrok`. | `None` |
| **Public URL** | `--public-url <URL>` | Explicit public URL (e.g. `https://123.45.67.89:3000`) for `direct` mode. | Auto-detected |
| **OAuth Issuer** | `--oauth-issuer <URL>` | Custom OAuth Authorization Server issuer origin (e.g. `https://auth.example.com`), separate from the MCP resource URL. | `None` (uses resource origin) |
| **Disable OAuth Issuer** | `--no-oauth-issuer` | Explicitly disables any configured `MWS_OAUTH_ISSUER` or `tunnel.oauth_issuer` for this invocation. | `False` |
| **SSL Cert** | `--ssl-certfile <PATH>` | Path to TLS certificate (`.pem`/`.crt`) for `direct` HTTPS mode. | `~/.mcp-win-stdio/certs/direct_cert.pem` |
| **SSL Key** | `--ssl-keyfile <PATH>` | Path to TLS private key (`.pem`/`.key`) for `direct` HTTPS mode. | `~/.mcp-win-stdio/certs/direct_key.pem` |
| **Auth Mode** | `--auth, -a {oauth,bearer,none}` | Authentication mechanism required by the tunnel bridge (`--auth` > `tunnel.auth_mode` > `oauth`). | `bearer` (via `config.json`) |
| **MFA Policy** | `--mfa-policy {pin_only,pin_or_totp,totp_required,pin_and_totp}` | OAuth approval policy (`pin_only` needs no TOTP; all other policies require an active TOTP credential and automatically guide enrollment during interactive startup). | `pin_only` (or `tunnel.mfa_policy`) |
| **Access Mode** | `--mode, -m {read_only,read_write}` | Global permission ceiling for tool execution. | `read_only` |
| **Port** | `--port, -p <PORT>` | Local bridge port for the internal Streamable HTTP server. | `8080` |
| **Token** | `--token, -t <TOKEN>` | Custom Bearer token (when `--auth bearer` is active). | Auto-generated |
| **Bypass Preflight**| `--yes, -y` | Bypass interactive terminal confirmation and launch immediately. | `False` |
| **Sensitive Reads** | `--allow-sensitive-reads` | In `--auth none` mode, allow sensitive content reads across restricted built-in domains (`db`, `excel`, `excel_db`, `explorer`, `git`, `rag`, `ssh`, `terminal`, `word`, including `resources/read` and `prompts/get`). | `False` |
| **Server Scope** | `--allow-servers` / `--disallow-servers` | Comma-separated server allowlist or denylist (e.g. `excel,git` / `ssh,db`). | All servers |
| **Tool Scope** | `--allow-tools` / `--disallow-tools` | Comma-separated tool allowlist or denylist. | All tools |

---

## 🔗 Connecting Major Clients

### 1. Claude Web & Claude Desktop (Remote)
1. In Claude settings, add a Custom MCP Server over Streamable HTTP.
2. Enter the URL: `https://<your-tunnel-url>/mcp` (the root path `/` also maps to `/mcp`).
3. Claude will open the OAuth consent window (when `--auth oauth` is active).
4. Check your Windows terminal running `mws tunnel`, copy the 6-digit **Host-Owner Approval PIN** (and/or enter your TOTP code), paste it into the prompt, and approve.

### 2. MCP Inspector
To test your tunnel interactively using the official MCP Inspector:
```bash
npx @modelcontextprotocol/inspector
```
1. Set Transport to `Streamable HTTP`.
2. Enter URL: `https://<your-tunnel-url>/mcp`.
3. If using Bearer mode, add custom header: `Authorization: Bearer <your-token>`.
4. If using OAuth mode, the Inspector will navigate the PKCE handshake and prompt for authorization.

### 3. ChatGPT Custom GPTs / Web Actions
1. In ChatGPT GPT Builder, configure an Action pointing to the OpenAPI schema or MCP endpoint.
2. Choose Authentication Type:
   - **OAuth**: Point to `https://<your-tunnel-url>/.well-known/oauth-authorization-server`
   - **API Key**: Choose `Bearer` and supply the token printed by `mws tunnel --auth bearer`.

---

## 🔒 Security Architecture of the OAuth Engine

```mermaid
sequenceDiagram
    autonumber
    actor User as Machine Owner (Terminal)
    actor Remote as Remote Agent (Web Client)
    participant Edge as Tunnel / HTTPS Edge
    participant Tunnel as MWS Tunnel Server
    
    Remote->>Edge: POST /oauth/register (RFC 7591)
    Edge->>Tunnel: Forward DCR Request
    Tunnel-->>Remote: client_id, client_secret (if confidential)
    
    Remote->>Tunnel: GET /oauth/authorize?response_type=code&code_challenge=...&state=...
    Tunnel->>User: 🔑 Print 6-Digit Host-Owner Approval PIN in Terminal
    Tunnel-->>Remote: HTML Consent Form (CSRF Token Bound)
    
    Remote->>Tunnel: POST /oauth/approve (PIN + CSRF + decision=approve)
    Note over Tunnel: Verify CSRF Token & Terminal PIN
    Tunnel-->>Remote: 302 Redirect to redirect_uri?code=...&state=...
    
    Remote->>Tunnel: POST /oauth/token (code + code_verifier + client_id)
    Note over Tunnel: Constant-time S256 PKCE & Single-Use Code Burn
    Tunnel-->>Remote: 200 OK: access_token (HMAC-SHA256 signed)
    
    Remote->>Tunnel: POST /mcp (Authorization: Bearer <token>)
    Note over Tunnel: Clamp token scope: min(server_mode, token_scope)
    Tunnel-->>Remote: MCP Tool Execution Result
```

### RFC Compliance Endpoints

The tunnel server automatically serves all standard discovery and token endpoints:

* `GET /.well-known/oauth-authorization-server`: RFC 8414 metadata announcing PKCE `S256` support, `authorization_code` and `refresh_token` grant types, `offline_access` scope, `token_endpoint_auth_methods_supported` (`["none", "private_key_jwt"]`), `client_id_metadata_document_supported: true`, and registration/authorization/token/revocation URIs.
* `GET /.well-known/oauth-protected-resource` (and `/.well-known/oauth-protected-resource/mcp`): RFC 9728 resource metadata linking to the authorization server and resource scopes (`mcp:read`, `mcp:write`).
* `POST /oauth/register`: Dynamic Client Registration (RFC 7591) with loopback redirect URI validation (RFC 8252), grant/auth-method validation (`none` or `private_key_jwt` with `jwks` / `jwks_uri`).
* `GET /oauth/authorize`: Interactive consent page with reflected XSS escaping (`html.escape`), CSRF tokens, PIN/MFA challenge (according to the active MFA policy), and HTTPS Client ID Metadata Document (CIMD) resolution displaying the metadata ASCII domain separately from the declared `client_name`.
* `POST /oauth/approve`: Validates host-owner proof (PIN and/or TOTP or one-time recovery code per transaction policy) and issues short-lived single-use authorization codes.
* `POST /oauth/token`: PKCE `code_verifier` validation, RFC 7523 `private_key_jwt` assertion verification (with persistent `jti` replay protection), single-use code burning, `refresh_token` issuance (when `offline_access` is granted to an eligible client), and `grant_type=refresh_token` exchange.
* `POST /oauth/revoke`: Token revocation endpoint (RFC 7009) supporting both access tokens and refresh tokens (including family revocation).

### TOTP Multi-Factor Authentication (MFA)

Remote OAuth approvals (`mws tunnel --auth oauth`) support local TOTP (RFC 6238) Multi-Factor Authentication with one-time recovery codes. On Windows, the TOTP shared secret is encrypted at rest using Windows DPAPI (`CryptProtectData` / `CryptUnprotectData`) in `~/.mcp-win-stdio/tunnel_mfa_state.json`.

#### MFA Policies & Precedence

| Policy | Behavior at `/oauth/authorize` & `/oauth/approve` |
| :--- | :--- |
| `pin_only` (default) | Host-owner 6-digit terminal PIN only (existing default behavior). |
| `pin_or_totp` | Requires an enrolled TOTP credential. Generates a terminal PIN; operator may approve with **either** the PIN **or** a TOTP/recovery code (no PIN fallback if an invalid MFA code is submitted). |
| `totp_required` | **No terminal PIN is generated.** Operator must approve using a live 6-digit TOTP code or one-time recovery code. |
| `pin_and_totp` | Requires **both** the 6-digit terminal PIN **and** a live TOTP/recovery code. PIN is verified before any MFA check or cooldown state update. |

`totp_required` and `pin_and_totp` also require enrollment before startup. When any of these three policies is selected without an active credential, the interactive pre-flight and direct `mws tunnel` startup use the same guided enrollment flow before creating the local bridge or exposing a tunnel. If no interactive terminal is available, startup fails closed; run the command interactively rather than weakening the policy.

Configuration precedence is strictly:
1. Explicit CLI flag (`--mfa-policy`)
2. `config.json` (`tunnel.mfa_policy`)
3. Default (`pin_only`)

Invalid configured values fail explicitly at startup instead of silently falling back to `pin_only`. Non-`pin_only` policies require `--auth oauth` and are rejected when paired with `--auth none` or `--auth bearer`.

#### Operator MFA Commands (`mws tunnel mfa`)

* **Enroll a TOTP authenticator:**
  ```powershell
  mws tunnel mfa enroll
  ```
  Renders a scannable ASCII QR code directly in your interactive terminal (generated locally from the `otpauth://` provisioning URI without external services) for compatible authenticator apps such as Google Authenticator, Microsoft Authenticator, or 2FAS. The Base32 secret and provisioning URI are also displayed for manual setup. If QR rendering is unavailable, the command clearly falls back to those manual setup details. It verifies a live 6-digit code, activates enrollment, and prints one-time recovery codes **once**. Store those recovery codes securely offline—they are not shown again and are required for emergency recovery if you lose access to your authenticator device.
* **Check MFA status:**
  ```powershell
  mws tunnel mfa status
  mws tunnel mfa status --json
  ```
  Reports enrollment status, configured policy, remaining recovery codes, and active cooldowns (never exposes secrets or recovery codes).
* **Regenerate recovery codes:**
  ```powershell
  mws tunnel mfa regenerate-codes
  ```
  Verifies a live 6-digit TOTP code and replaces all prior recovery codes with a fresh set (printed once).
* **Reset local MFA state (recovery / corrupted or unreadable state):**
  ```powershell
  mws tunnel mfa reset
  mws tunnel mfa reset --reason corrupt_state
  mws tunnel mfa reset --reason dpapi_unreadable
  ```
  Requires an interactive terminal (TTY) and exact typed confirmation (`RESET MFA`). Removes `~/.mcp-win-stdio/tunnel_mfa_state.json` while **preserving** `tunnel.mfa_policy` in `config.json`. If `pin_or_totp`, `totp_required`, or `pin_and_totp` is configured, tunnel startup automatically guides enrollment in an interactive terminal.

### Client ID Metadata Documents (CIMD) & `private_key_jwt`

MWS supports **Client ID Metadata Documents (`draft-ietf-oauth-client-id-metadata-document`)** for clients such as ChatGPT (`https://chatgpt.com/oauth/client.json` or callback-specific URLs) and customer-owned HTTPS domains, while preserving RFC 7591 Dynamic Client Registration (DCR):

* **HTTPS-only & SSRF-safe retrieval:** CIMD `client_id` values must use `https://` with a non-root path and no userinfo, fragments, dot segments, or query strings. Outbound metadata and `jwks_uri` fetches use a DNS-pinned `httpx.AsyncBaseTransport` + `httpcore.AsyncConnectionPool` backend that validates every resolved A/AAAA IP against an explicit IANA special-purpose IP deny list (blocking loopback, RFC 1918 private, CGNAT, link-local / cloud metadata `169.254.169.254`, ULA, multicast, and IPv4-mapped IPv6), connects directly to the validated IP while preserving the original hostname for TLS SNI/certificate checks, disables HTTP redirects (`max_redirects=0`) and ambient proxy environment variables, and enforces streaming byte limits (`5 KB` for metadata, `64 KB` for JWKS).
* **Caching & isolation:** Validated CIMD documents are cached in memory (respecting `Cache-Control` `max-age`, `Age`, `no-cache`, `no-store`, and `max-age=0`) with single-flight request deduplication and are **never** written into the persisted DCR `clients` registry.
* **Client authentication (`none` and `private_key_jwt`):** Clients advertising `private_key_jwt` (including alongside `none` in `token_endpoint_auth_methods_supported`) must authenticate at `/oauth/token` using an asymmetric RFC 7523 `client_assertion` (`RS256`/`RS384`/`RS512`/`ES256`/`ES384`/`ES512`/`EdDSA`) verified against their `jwks_uri` or inline `jwks`, with `iss == sub == client_id`, exact token-endpoint `aud`, bounded lifetime, and cross-process `jti` replay persistence (`used_client_assertion_jtis` in `tunnel_oauth_state.json`).

### Refresh-Token Lifecycle & Provider Policies

* **Eligibility, `client_id`, & Scope Separation:** `offline_access` is always requested by the MCP client—MWS never appends it automatically or forces refresh-token issuance. Refresh tokens are issued only when **both** conditions hold: (1) the client requests `offline_access` in the authorization request `scope`, and (2) the client permits `refresh_token` in its registered/CIMD `grant_types`. If a client requests `offline_access` without permitting `grant_type=refresh_token`, MWS rejects the request with `invalid_scope` (at `/oauth/authorize`, or at `/oauth/token` if CIMD metadata changes between steps) rather than silently omitting the refresh token. Access tokens carry only resource scopes (`mcp:read` / `mcp:write`) and cannot be used as refresh tokens; refresh tokens carry `typ="refresh"` and are rejected if presented as Bearer access tokens on `/mcp`. Public clients must include their `client_id` on `grant_type=refresh_token` requests.
* **Diagnosing Missing Refresh Tokens:** Check the structured `mcp_win_stdio.tunnel.oauth` log lines (`OAuth offline_access diagnostic:`), which record non-sensitive fields only: `stage`, `outcome`, `client_type` (`dcr` or `cimd`), `requested_scopes`, `offline_access_requested`, `client_allows_refresh`, `refresh_token_issued`, and `refresh_policy`. Tokens, authorization codes, client assertions, PINs, and secrets are never logged. If `offline_access_requested=false` even though MWS advertises `offline_access` in its metadata, the client likely cached older OAuth discovery metadata (for example, recreate the custom MCP app connection rather than pressing Reconnect).
* **No Scope Escalation & Persistent Downscoping:** `grant_type=refresh_token` rejects requests that attempt to escalate scopes (e.g., requesting `mcp:write` on an `mcp:read` grant) or specify `offline_access` without a resource permission with `invalid_scope`. Downscoping (`mcp:write` to `mcp:read`) is permitted and permanently narrows both the returned access token and any rotated replacement refresh token.
* **Lifecycle Policies (Explicit Server-Side Configuration):**
  * **`rotating` (Default for Public Clients, RFC 9700):** Each `grant_type=refresh_token` request atomically issues a new refresh token, marks the previous token `rotated`, and persists the replacement before responding. Reusing a rotated token fails with `invalid_grant` and revokes all active tokens in the token family. Note: if a network response is lost after successful persistence, the client will need a new authorization grant.
  * **`sliding` (Gemini Connected Apps Persistent Linking):** Configured explicitly server-side—either scoped per client via `OAuthProvider(client_refresh_policies={"<client_id>": "sliding"})` (keeping all other public clients on `rotating`) or server-wide for a dedicated instance via `OAuthProvider(refresh_policy="sliding")`. Returns the same refresh token on refresh and extends its backend `expires_at` up to `refresh_token_max_lifetime_seconds` (90 days by default). **Security note:** Because MWS public clients use `token_endpoint_auth_method: "none"` without sender-constraining, `sliding` trades RFC 9700 replay detection for Google's documented Persistent Linking compatibility. Policy selection is never inferred from redirect URI domains or untrusted DCR metadata.

The normal `mws tunnel` startup path exposes these server-owned settings in `config.json` under `tunnel`: `refresh_policy` (default `"rotating"`) and `client_refresh_policies` (trusted OAuth `client_id` values mapped to `"rotating"` or `"sliding"`). Example:

```json
{
  "tunnel": {
    "refresh_policy": "rotating",
    "client_refresh_policies": {
      "https://trusted-client.example/oauth/client.json": "sliding"
    }
  }
}
```

Per-client settings override the global policy. Only add independently verified client IDs. These settings govern refresh-token lifecycle only; a refresh token is issued only when the authorization request includes `offline_access` and the client declares the `refresh_token` grant.

### Persistent OAuth State & Operations

To keep registered clients, token verification, and token revocations intact across tunnel restarts, `OAuthProvider` persists security-critical state under `~/.mcp-win-stdio/`:

* **Directory & files:**
  * State file: `~/.mcp-win-stdio/tunnel_oauth_state.json` (overrideable via `MWS_OAUTH_STATE_FILE` or `OAuthProvider(state_path=...)`).
  * Cross-process lock file: `~/.mcp-win-stdio/tunnel_oauth_state.json.lock`.
  * Persisted fields (`schema_version: 1`): 32-byte HMAC signing key (`signing_key_b64`), RFC 7591 dynamically registered `clients` (capped at 200), `revoked_tokens` (`jti` -> expiration timestamp, capped at 1000), and `refresh_tokens` (`jti` -> SHA-256 `token_hash` + lifecycle metadata, capped at 500). Short-lived consent PINs, authorization codes, and plaintext access or refresh tokens are **never** written to disk.
* **Secret protection & filesystem permissions:**
  * State is stored **unencrypted** on disk and protected by OS-level permissions rather than encryption at rest.
  * On Windows, the parent directory and state/lock files use protected explicit DACLs (inheritance disabled, granting access only to the current user, `SYSTEM`, and `Administrators`). On POSIX systems, permissions are enforced as `0o700` on the directory and `0o600` on the files. Symlinks and junctions on the parent directory, state file, or lock file are rejected.
* **Corrupted or inaccessible state:**
  * If `tunnel_oauth_state.json` exists and is unreadable, invalid JSON, has an unsupported `schema_version`, has an invalid signing key, or has insecure permissions, `OAuthProvider` **fails closed** with `OAuthStateError` and never silently regenerates a new signing key or overwrites the file.
  * Individual malformed client records are skipped with a non-sensitive warning without discarding valid registrations or rewriting the state file on load.
* **Migration & backup/restore:**
  * Existing installations without `tunnel_oauth_state.json` automatically initialize `schema_version: 1` on first startup.
  * To back up or restore OAuth state, copy `tunnel_oauth_state.json` while preserving restrictive owner-only permissions (`0o600` / protected Windows DACL); restoring it preserves the signing key, registered clients, and unexpired revocations.
* **Multi-instance concurrency & performance:**
  * Concurrent reads/writes across processes are serialized via `interprocess_file_lock` (`msvcrt.locking` on Windows, `fcntl.flock` on POSIX) and atomic temp-file replacement (`write_secure_json_file`).
  * `_verify_token()` reloads revocation state from disk under the lock after fast-fail signature, expiry, and audience checks so revocations made by one tunnel process are immediately enforced by all other processes sharing the same state file. This adds one locked JSON read per valid, unexpired token check (bounded to <=200 clients and <=1000 revocations).
  * Expired revocations are pruned on writes, while unexpired revocations are **never** evicted; if 1000 unexpired revocations are active, `/oauth/revoke` fails closed with HTTP `503` (`temporarily_unavailable`) rather than dropping existing revocations.

### Custom OAuth Issuer Domain (`--oauth-issuer`)

By default, `mws tunnel` uses a single origin for both the MCP protected resource and the OAuth 2.0 authorization server. For custom-domain deployments, you can separate the OAuth issuer from the MCP resource URL.

#### Configuration & Precedence

* **CLI flags:** `--oauth-issuer https://auth.example.com` and `--no-oauth-issuer` (mutually exclusive).
* **Environment variable:** `MWS_OAUTH_ISSUER`
* **Configuration file:** `tunnel.oauth_issuer` in `~/.mcp-win-stdio/config.json` (or workspace config, defaulting to `null` / unset).

Resolution order:

1. **Explicit CLI option** (`--oauth-issuer` or `--no-oauth-issuer`)
2. **Environment variable** (`MWS_OAUTH_ISSUER`)
3. **Configuration file** (`tunnel.oauth_issuer`)

Passing `--no-oauth-issuer` explicitly disables the custom issuer for that invocation, overriding both `MWS_OAUTH_ISSUER` and `tunnel.oauth_issuer`. Omitting the issuer preserves the default single-domain behavior. Interactive `[8] Save current tunnel settings to config` persists or clears `tunnel.oauth_issuer` accordingly.

#### OAuth Issuer vs. MCP Resource

The OAuth issuer and MCP resource do not need to share the same domain:

* **OAuth issuer** (e.g., `https://auth.example.com`): Owns authorization-server discovery (`/.well-known/oauth-authorization-server`) and the OAuth endpoints (`/oauth/register`, `/oauth/authorize`, `/oauth/approve`, `/oauth/token`, `/oauth/revoke`).
* **MCP resource** (e.g., `https://mcp.example.com/mcp`): Identifies the protected MCP server (`/mcp`).

Discovery and token validation remain bound to their respective identities:

* **RFC 8414** (`GET /.well-known/oauth-authorization-server`) sets `issuer` and its endpoint URLs from the OAuth issuer.
* **RFC 9728** (`GET /.well-known/oauth-protected-resource` and `GET /.well-known/oauth-protected-resource/mcp`) identifies `resource` (`https://mcp.example.com/mcp`) and links `authorization_servers` to the OAuth issuer (`["https://auth.example.com"]`). Unauthenticated `401` `WWW-Authenticate` challenges on `/mcp` point `resource_metadata` to the MCP resource base.
* Issued access and refresh tokens bind both `iss` (the OAuth issuer) and `aud` (the canonical MCP resource URI), and `private_key_jwt` `client_assertion` `aud` validation expects the issuer's `/oauth/token` URL.

#### TLS Deployment Options

1. **Reverse-Proxy TLS Termination (Recommended):**
   * Terminate HTTPS for both `auth.example.com` and `mcp.example.com` at a reverse proxy (e.g., Caddy, nginx, or Cloudflare) and forward requests to the MWS tunnel bridge.
   * Configure `--public-url https://mcp.example.com` and `--oauth-issuer https://auth.example.com` so MWS preserves the intended public URLs for discovery, token claims, and redirect validation.
2. **Direct MWS TLS (`--type direct`):**
   * Direct mode automatically adds both the `public_url` and `oauth_issuer` hostnames to `TransportSecuritySettings.allowed_hosts`.
   * When generating a self-signed certificate via the Direct HTTPS Setup wizard, MWS embeds both the resource and issuer DNS/IP Subject Alternative Names (SANs) into `direct_cert.pem`. Self-signed certificates are **not** automatically trusted by external clients (such as ChatGPT or Claude Web).
   * If you supply your own CA-signed certificate (`--ssl-certfile` / `--ssl-keyfile` or wizard import), ensure the certificate covers **both** hostnames.

#### Issuer Changes & Reauthorization

* Authorization codes, access tokens, and refresh tokens are bound to the `iss` value active when they were issued.
* Changing `oauth_issuer` requires clients to reauthorize; refresh tokens issued for a different issuer are rejected (`invalid_grant`).
* Cross-issuer refresh or revocation attempts never revoke or mutate the other issuer's refresh-token family, and `/oauth/revoke` preserves RFC 7009 `200 {"status": "revoked"}` responses without exposing whether a token belongs to another issuer.
* Existing persisted state in `tunnel_oauth_state.json` (`schema_version: 1`) does not undergo an automatic schema migration when the issuer changes. Legacy tokens without an `iss` claim remain accepted only in default single-domain mode when `oauth_issuer` is unset.

#### Readiness & Fail-Closed Behavior

When a custom `oauth_issuer` is configured but the canonical MCP resource URL (`public_url`) is not yet resolved, MWS **fails closed** with HTTP `503 Service Unavailable` (`{"error": "temporarily_unavailable"}`) instead of inferring the resource identity from arbitrary `Host` or `X-Forwarded-Proto` headers:

* Normal (`GET`/`POST`) OAuth endpoint requests (`/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource`, `/.well-known/oauth-protected-resource/mcp`, `/oauth/register`, `/oauth/authorize`, `/oauth/approve`, `/oauth/token`, `/oauth/revoke`) return `503` (CORS `OPTIONS` preflight requests retain their existing `204` behavior).
* Protected MCP requests return `503` in `authenticate()` before emitting a `401` `WWW-Authenticate` challenge.

Configuring `--public-url` (or `tunnel.public_url`) or completing tunnel public URL discovery restores normal operation.

---

## 🛑 Prerequisites & Troubleshooting

### 1. Modern Windows Environment Requirement
`mcp-win-stdio` targets modern Windows environments (Windows 10 Build 19041+ / Windows 11) where Windows Package Manager (`winget`) is natively supported. Legacy Windows builds without `winget` are not supported.

### 2. On-Demand Tunnel Binary Installation (`cloudflared` / `ngrok`)
`mws install` only installs the Python MCP server packages. Tunnel binaries are installed on demand by `mws tunnel` for whichever provider you choose:
* **`cloudflare`**: If `cloudflared` is missing, `mws tunnel` offers to install it via `winget install --id Cloudflare.cloudflared -e --accept-source-agreements --accept-package-agreements` (or `brew install cloudflared` on macOS).
* **`ngrok`**: If `ngrok` is missing, `mws tunnel` offers to install it via `winget install --id Ngrok.Ngrok -e --accept-source-agreements --accept-package-agreements` (or `brew install ngrok/ngrok/ngrok` on macOS).
* **`direct`**: No external tunnel binary is required; certificates are managed in `~/.mcp-win-stdio/certs/`.
* After installing a new CLI binary, restart your PowerShell/terminal session if prompted so the updated `PATH` is loaded.

### 3. Invalid Approval PIN (403 Forbidden)
If an approval submission fails, ensure you entered the exact 6-digit PIN displayed in the terminal where `mws tunnel` is running. PINs expire after 5 minutes or upon failed attempts.

### 4. Permission Denied on Tool Call
In `--mode read_only`, mutating operations (e.g., `execute_query` with DDL/DML, `git_commit`, `update_cells`, `write_file`) are blocked by the security middleware before the tool is invoked. To allow write actions, restart the tunnel with `--mode read_write`.

### 5. Why am I asked for an approval PIN again after a break?
The PIN approves a new OAuth authorization; it is not a routine reconnect code. If a client starts a fresh authorization because its local credentials were cleared, its refresh token expired or was revoked, or it cannot refresh its session, MWS may request a new PIN. Access tokens are short-lived, and refresh behavior depends on the client and whether it requests the required offline access. An idle period alone does not necessarily require a new authorization.

MWS also expires idle in-memory transport sessions after one hour. That can require a client to reconnect, but it is separate from OAuth authorization and does not by itself mean a new PIN is needed. Exact reconnect behavior varies by client.
