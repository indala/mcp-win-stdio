import {
  createDefaultTunnelSimState,
  formatTunnelAgentCommand,
  type TerminalFlowDef,
  type TerminalSubPrompt,
  type TunnelMfaPolicy,
  type TunnelProvider,
  type TunnelSimState,
} from "./terminal-engine.ts";

const CERTS_DIR = "C:\\Users\\<your-profile>\\.mcp-win-stdio\\certs";

function makeDirectCertSetupPrompt(): TerminalSubPrompt<TunnelSimState> {
  return {
    id: "direct-https-setup",
    prompt: "Would you like to run Direct HTTPS Setup now? [Y/n]: ",
    placeholder: "Y or n",
    onSubmit: (raw, cur) => {
      const ans = raw.toLowerCase();
      if (ans === "" || ans === "y" || ans === "yes") {
        return {
          nextState: {
            ...cur,
            host: "0.0.0.0",
            public_url: `https://203.0.113.10:${cur.port}`,
            ssl_certfile: `${CERTS_DIR}\\server.crt`,
            ssl_keyfile: `${CERTS_DIR}\\server.key`,
            saved: true,
          },
          messages: [
            {
              kind: "info",
              text: `Generated TLS certificate and key in ${CERTS_DIR} (simulated).`,
            },
            {
              kind: "info",
              text: `✅ Saved settings to ${cur.configPath}`,
            },
          ],
          subPrompt: null,
          annotation:
            "Direct HTTPS setup completed: populated public_url, ssl_certfile, and ssl_keyfile, and saved settings.",
        };
      }
      if (ans === "n" || ans === "no") {
        return {
          nextState: cur,
          messages: [
            {
              kind: "info",
              text: "Skipped Direct HTTPS Setup — continuing to pre-flight menu without TLS certificates.",
            },
          ],
          subPrompt: null,
          annotation:
            "Skipped cert setup — you can run [7] Setup / Manage Direct HTTPS Certificates from the menu at any time.",
        };
      }
      return {
        nextState: cur,
        messages: [
          {
            kind: "error",
            text: `Unrecognized response '${raw}'. Enter Y or n.`,
          },
        ],
        subPrompt: makeDirectCertSetupPrompt(),
      };
    },
  };
}

export function createTunnelFlow(
  initialOverrides: Partial<TunnelSimState> = {}
): TerminalFlowDef<TunnelSimState> {
  return {
    id: "tunnel",
    command: "mws tunnel",
    title: "MWS REMOTE TUNNEL PRE-FLIGHT CONFIGURATION",
    initialState: () => createDefaultTunnelSimState(initialOverrides),
    initialPrompt: (state) => {
      if (
        state.provider === "direct" &&
        !state.ssl_certfile &&
        !state.public_url
      ) {
        return makeDirectCertSetupPrompt();
      }
      return null;
    },
    renderHeader: (s) => {
      const scheme = s.ssl_certfile && s.ssl_keyfile ? "https" : "http";
      const lines: string[] = [
        `• Scope:            ${s.scope} (${s.configPath})`,
        `• Tunnel Type:      ${s.provider.toUpperCase()}${
          s.provider === "ngrok" && s.domain ? ` (domain: ${s.domain})` : ""
        }`,
        `• Auth Mode:        ${s.auth_mode.toUpperCase()} (${
          s.auth_mode === "none"
            ? "Unauthenticated (ChatGPT compatible)"
            : s.auth_mode === "bearer"
              ? "Bearer Token"
              : "OAuth 2.0 (Gemini/ChatGPT)"
        })`,
        s.auth_mode === "none"
          ? "• Security Mode:    READ_ONLY (Forced by unauthenticated mode)"
          : `• Security Mode:    ${s.mode.toUpperCase()} (${
              s.mode === "read_write"
                ? "Naked write protection + Safe"
                : "All mutations blocked"
            })`,
        `• Local Bridge:     ${scheme}://${s.host}:${s.port}`,
      ];

      if (s.provider === "direct") {
        lines.push(
          `• Public URL:       ${s.public_url || `${scheme}://<auto-ip>:${s.port}`}`
        );
        lines.push(
          `• TLS Certificate:  ${
            s.ssl_certfile || `None (run setup to store in ${CERTS_DIR})`
          }`
        );
      }

      if (s.auth_mode === "none") {
        lines.push("• Auth Token:       None (Public / Unauthenticated)");
      } else if (s.auth_mode === "oauth") {
        lines.push(
          "• Auth Method:      OAuth 2.0 PKCE (Dynamic Registration & Terminal PIN Verification)"
        );
        lines.push(`• MFA Policy:       ${s.mfa_policy}`);
      } else {
        lines.push(
          `• Auth Token:       ${
            s.token
              ? "Static / User-configured"
              : "Ephemeral Cryptographic Token (Auto-generated)"
          }`
        );
      }

      lines.push("• Tool Scope:       All servers");
      if (s.stateless_http) {
        lines.push("• HTTP Mode:        STATELESS (--stateless-http experimental)");
      }
      return lines;
    },
    promptText: "Select an option [1-9, Q]: ",
    toAgentCommand: formatTunnelAgentCommand,
    options: [
      {
        key: "1",
        label: () => "🚀 Start Tunnel with these settings",
        action: (s) => ({
          nextState: s,
          messages: [
            {
              kind: "output",
              text: `Starting ${s.provider.toUpperCase()} tunnel on ${
                s.ssl_certfile && s.ssl_keyfile ? "https" : "http"
              }://${s.host}:${s.port} (${s.auth_mode}/${
                s.auth_mode === "none" ? "read_only" : s.mode
              })...`,
            },
            {
              kind: "info",
              text: `Agent equivalent: ${formatTunnelAgentCommand(s)}`,
            },
          ],
          exited: true,
          annotation:
            "Tunnel started (simulated). Copy the Agent View command above to skip this menu with --yes.",
        }),
      },
      {
        key: "2",
        label: (s) => `🌍 Change Tunnel Type (currently: ${s.provider})`,
        action: (s) => ({
          nextState: s,
          messages: [
            {
              kind: "output",
              text: [
                "Select Tunnel Type:",
                "  [1] cloudflare  (Quick HTTPS tunnel via trycloudflare.com)",
                "  [2] ngrok       (HTTPS tunnel via ngrok — great when Cloudflare is blocked)",
                "  [3] direct      (Direct IP/Domain HTTP or HTTPS using ~/.mcp-win-stdio/certs/)",
              ].join("\n"),
            },
          ],
          subPrompt: {
            id: "tunnel-provider",
            prompt: "Choose [1-3]: ",
            placeholder: "1, 2, or 3",
            onSubmit: (raw, cur) => {
              const map: Record<string, TunnelProvider> = {
                "1": "cloudflare",
                cloudflare: "cloudflare",
                "2": "ngrok",
                ngrok: "ngrok",
                "3": "direct",
                direct: "direct",
              };
              const nextProvider = map[raw.toLowerCase()];
              if (!nextProvider) {
                return {
                  nextState: cur,
                  messages: [
                    {
                      kind: "error",
                      text: `Invalid selection '${raw}'. Choose 1 (cloudflare), 2 (ngrok), or 3 (direct).`,
                    },
                  ],
                  subPrompt: null,
                  annotation: "Provider unchanged.",
                };
              }
              const nextHost = nextProvider === "direct" ? "0.0.0.0" : "127.0.0.1";
              const updated: TunnelSimState = {
                ...cur,
                provider: nextProvider,
                host: nextHost,
                saved: false,
              };
              if (
                nextProvider === "direct" &&
                !updated.ssl_certfile &&
                !updated.public_url
              ) {
                return {
                  nextState: updated,
                  messages: [
                    {
                      kind: "info",
                      text: `Tunnel Type set to: DIRECT\nℹ️  No TLS certificates found in ${CERTS_DIR}.`,
                    },
                  ],
                  subPrompt: makeDirectCertSetupPrompt(),
                  annotation:
                    "Switched to direct mode without TLS certs — offering Direct HTTPS Setup (option [7] now points to cert setup).",
                };
              }
              return {
                nextState: updated,
                messages: [
                  {
                    kind: "info",
                    text: `Tunnel Type set to: ${nextProvider.toUpperCase()}`,
                  },
                ],
                subPrompt: null,
                annotation:
                  nextProvider === "cloudflare"
                    ? "Switched to cloudflare — notice option [7] is now hidden."
                    : `Switched to ${nextProvider} — host updated to ${nextHost}.`,
              };
            },
          },
        }),
      },
      {
        key: "3",
        label: (s) => `🛡️  Toggle Security Mode (currently: ${s.mode})`,
        action: (s) => {
          if (s.auth_mode === "none") {
            return {
              nextState: s,
              messages: [
                {
                  kind: "warning",
                  text: "⚠️  Security mode cannot be changed to 'read_write' in unauthenticated mode.",
                },
              ],
              annotation:
                "Guard triggered: unauthenticated tunnels are locked to read_only.",
            };
          }
          const nextMode = s.mode === "read_only" ? "read_write" : "read_only";
          return {
            nextState: { ...s, mode: nextMode, saved: false },
            messages: [
              {
                kind: "info",
                text: `Security Mode set to: ${nextMode}`,
              },
            ],
            annotation: `Security mode toggled to ${nextMode}.`,
          };
        },
      },
      {
        key: "4",
        label: (s) => `🔢 Change Local Bridge Port (currently: ${s.port})`,
        action: (s) => ({
          nextState: s,
          subPrompt: {
            id: "tunnel-port",
            prompt: `Enter local bridge port [${s.port}]: `,
            placeholder: String(s.port),
            onSubmit: (raw, cur) => {
              if (!raw) {
                return {
                  nextState: cur,
                  messages: [{ kind: "info", text: `Port unchanged (${cur.port}).` }],
                  subPrompt: null,
                };
              }
              const parsed = Number.parseInt(raw, 10);
              if (!/^\d+$/.test(raw) || Number.isNaN(parsed) || parsed < 1 || parsed > 65535) {
                return {
                  nextState: cur,
                  messages: [{ kind: "error", text: "Invalid port number." }],
                  subPrompt: null,
                  annotation: "Port must be an integer between 1 and 65535.",
                };
              }
              return {
                nextState: { ...cur, port: parsed, saved: false },
                messages: [{ kind: "info", text: `Local bridge port set to: ${parsed}` }],
                subPrompt: null,
                annotation: `Updated local bridge port to ${parsed}.`,
              };
            },
          },
        }),
      },
      {
        key: "5",
        label: (s) => `🔐 Cycle Auth Mode (currently: ${s.auth_mode})`,
        note: (s) =>
          s.auth_mode === "oauth" && s.mfa_policy !== "pin_only"
            ? `Locked while MFA policy is '${s.mfa_policy}'`
            : undefined,
        action: (s) => {
          const modes: TunnelSimState["auth_mode"][] = ["oauth", "bearer", "none"];
          const nextAuth = modes[(modes.indexOf(s.auth_mode) + 1) % modes.length];
          if (s.mfa_policy !== "pin_only" && nextAuth !== "oauth") {
            return {
              nextState: s,
              messages: [
                {
                  kind: "warning",
                  text: `⚠️  Cannot switch auth mode to '${nextAuth}' while MFA policy is '${s.mfa_policy}'.`,
                },
              ],
              annotation:
                "Guard triggered: reset MFA policy [9] to 'pin_only' before leaving oauth mode.",
            };
          }
          if (nextAuth === "none") {
            return {
              nextState: { ...s, auth_mode: "none", mode: "read_only", saved: false },
              messages: [
                {
                  kind: "info",
                  text: "Auth Mode set to: NONE (Security mode locked to 'read_only')",
                },
              ],
              annotation:
                "Switched to none — security mode is forced to read_only and option [6] is hidden.",
            };
          }
          return {
            nextState: { ...s, auth_mode: nextAuth, saved: false },
            messages: [
              {
                kind: "info",
                text: `Auth Mode set to: ${nextAuth.toUpperCase()}`,
              },
            ],
            annotation:
              nextAuth === "bearer"
                ? "Switched to bearer — notice option [6] Set Custom Bearer Token just appeared!"
                : "Switched to oauth — option [6] is hidden again and [9] MFA Policy is unlocked.",
          };
        },
      },
      {
        key: "6",
        label: (s) =>
          `🔑 Set Custom Bearer Token (currently: ${s.token ? "Set" : "Auto-generate"})`,
        visibleWhen: (s) => s.auth_mode === "bearer",
        note: () => "Only shown when auth_mode === 'bearer'",
        action: (s) => ({
          nextState: s,
          subPrompt: {
            id: "tunnel-token",
            prompt: "Enter custom bearer token (leave empty for auto-generated): ",
            placeholder: "Leave empty for auto-generated",
            onSubmit: (raw, cur) => ({
              nextState: { ...cur, token: raw, saved: false },
              messages: [
                {
                  kind: "info",
                  text: raw
                    ? "Custom bearer token set (masked in preview)."
                    : "Bearer token reset to auto-generated ephemeral token.",
                },
              ],
              subPrompt: null,
              annotation: raw
                ? "Custom bearer token configured."
                : "Cleared custom token — will auto-generate on startup.",
            }),
          },
        }),
      },
      {
        key: "7",
        label: (s) =>
          s.provider === "direct"
            ? "🔒 Setup / Manage Direct HTTPS Certificates"
            : `🏷️  Set ngrok Custom Domain (currently: ${s.domain || "Auto"})`,
        visibleWhen: (s) => s.provider === "direct" || s.provider === "ngrok",
        note: (s) =>
          s.provider === "direct"
            ? "Direct mode only"
            : "ngrok mode only (hidden for cloudflare)",
        action: (s) => {
          if (s.provider === "direct") {
            return {
              nextState: s,
              subPrompt: makeDirectCertSetupPrompt(),
            };
          }
          return {
            nextState: s,
            subPrompt: {
              id: "ngrok-domain",
              prompt: "Enter custom ngrok domain (leave empty for auto): ",
              placeholder: "my-mws.ngrok-free.app",
              onSubmit: (raw, cur) => ({
                nextState: { ...cur, domain: raw, saved: false },
                messages: [
                  {
                    kind: "info",
                    text: raw
                      ? `ngrok custom domain set to: ${raw}`
                      : "ngrok custom domain cleared (Auto).",
                  },
                ],
                subPrompt: null,
                annotation: raw
                  ? `Custom domain set to ${raw}.`
                  : "Using auto-assigned ngrok domain.",
              }),
            },
          };
        },
      },
      {
        key: "8",
        label: () => "💾 Save current tunnel settings to config",
        action: (s) => ({
          nextState: { ...s, saved: true },
          messages: [
            {
              kind: "info",
              text: `✅ Saved tunnel configuration to ${s.configPath}`,
            },
          ],
          annotation: "Settings persisted to config.json (simulated).",
        }),
      },
      {
        key: "9",
        label: (s) => `🔒 Change MFA Policy (currently: ${s.mfa_policy})`,
        action: (s) => {
          if (s.auth_mode !== "oauth") {
            return {
              nextState: s,
              messages: [
                {
                  kind: "warning",
                  text: `⚠️  MFA policy '${s.mfa_policy}' cannot be changed when auth_mode is '${s.auth_mode}'. Switch Auth Mode [5] to 'oauth' first.`,
                },
              ],
              annotation:
                "Guard triggered: MFA policy applies only to oauth mode.",
            };
          }
          return {
            nextState: s,
            messages: [
              {
                kind: "output",
                text: [
                  "Select MFA Policy:",
                  "  [1] pin_only      — PIN only (default)",
                  "  [2] pin_or_totp   — PIN or TOTP",
                  "  [3] totp_required — TOTP required",
                  "  [4] pin_and_totp  — PIN and TOTP required",
                ].join("\n"),
              },
            ],
            subPrompt: {
              id: "tunnel-mfa",
              prompt: "Choose [1-4]: ",
              placeholder: "1, 2, 3, or 4",
              onSubmit: (raw, cur) => {
                const map: Record<string, TunnelMfaPolicy> = {
                  "1": "pin_only",
                  pin_only: "pin_only",
                  "2": "pin_or_totp",
                  pin_or_totp: "pin_or_totp",
                  "3": "totp_required",
                  totp_required: "totp_required",
                  "4": "pin_and_totp",
                  pin_and_totp: "pin_and_totp",
                };
                const nextPolicy = map[raw.toLowerCase()];
                if (!nextPolicy) {
                  return {
                    nextState: cur,
                    messages: [
                      {
                        kind: "error",
                        text: `Invalid MFA policy '${raw}'. Choose 1-4.`,
                      },
                    ],
                    subPrompt: null,
                  };
                }
                return {
                  nextState: { ...cur, mfa_policy: nextPolicy, saved: false },
                  messages: [
                    {
                      kind: "info",
                      text: `MFA Policy set to: ${nextPolicy}`,
                    },
                  ],
                  subPrompt: null,
                  annotation:
                    nextPolicy === "pin_only"
                      ? "MFA policy reset to pin_only — auth mode [5] can now switch away from oauth."
                      : `MFA policy set to ${nextPolicy} — auth mode [5] is now locked to oauth until reset.`,
                };
              },
            },
          };
        },
      },
      {
        key: "Q",
        label: () => "❌ Cancel & Exit",
        action: (s) => ({
          nextState: s,
          messages: [{ kind: "info", text: "Operation cancelled." }],
          exited: true,
          annotation: "Exited pre-flight menu. Click Reset to restart the simulator.",
        }),
      },
    ],
  };
}

export const tunnelFlow = createTunnelFlow();

// ---------------------------------------------------------------------------
// mws config interactive hub flow (cli.py)
// ---------------------------------------------------------------------------

export interface ConfigSimState {
  scope: "global" | "workspace";
  selectedDomain: string;
}

export function createConfigFlow(): TerminalFlowDef<ConfigSimState> {
  return {
    id: "config",
    command: "mws config",
    title: "mcp-win-stdio Interactive Configuration Hub",
    initialState: () => ({ scope: "global", selectedDomain: "5" }),
    renderHeader: (s) => [
      `• Central location: ~/.mcp-win-stdio/ (Zero environment variables)`,
      `• Active scope:     ${s.scope === "workspace" ? "Workspace (./.mws/config.json)" : "Global (~/.mcp-win-stdio/config.json)"}`,
    ],
    promptText: "Enter choice (1-6) [default: 5]: ",
    toAgentCommand: (s) => {
      const domainMap: Record<string, string> = {
        "1": "db",
        "2": "ssh",
        "3": "tsc",
        "4": "gateway",
        "5": "view",
      };
      const action = domainMap[s.selectedDomain] ?? "view";
      const scopeFlag = s.scope === "workspace" ? " --workspace" : "";
      return `mws config ${action}${scopeFlag}`;
    },
    options: [
      {
        key: "1",
        label: () => "Database Connections (PostgreSQL, MySQL, SQLite)",
        action: (s) => ({
          nextState: { ...s, selectedDomain: "1" },
          messages: [
            {
              kind: "info",
              text: "Opens DB profile wizard (add, test, or switch named connections in ~/.mcp-win-stdio/config.json).",
            },
          ],
          annotation: "Direct Agent View equivalent: mws config db",
        }),
      },
      {
        key: "2",
        label: () => "SSH Remote Hosts & Private PEM Keys",
        action: (s) => ({
          nextState: { ...s, selectedDomain: "2" },
          messages: [
            {
              kind: "info",
              text: "Opens SSH host manager (hosts, usernames, ports, and PEM key paths).",
            },
          ],
          annotation: "Direct Agent View equivalent: mws config ssh",
        }),
      },
      {
        key: "3",
        label: () => "TypeScript Watcher Projects & tsconfig.json",
        action: (s) => ({
          nextState: { ...s, selectedDomain: "3" },
          messages: [
            {
              kind: "info",
              text: "Opens TSC project wizard (project roots and tsconfig.json paths).",
            },
          ],
          annotation: "Direct Agent View equivalent: mws config tsc",
        }),
      },
      {
        key: "4",
        label: () => "Gateway Server Settings (Idle reaper, custom MCPs)",
        action: (s) => ({
          nextState: { ...s, selectedDomain: "4" },
          messages: [
            {
              kind: "info",
              text: "Opens gateway settings menu (idle worker reaper, permission mode, custom MCPs).",
            },
          ],
          annotation: "Direct Agent View equivalent: mws config gateway",
        }),
      },
      {
        key: "5",
        label: () => "View all saved configurations",
        action: (s) => ({
          nextState: { ...s, selectedDomain: "5" },
          messages: [
            {
              kind: "output",
              text: "Displays active global (~/.mcp-win-stdio/config.json) and workspace (./.mws/config.json) settings (read-only).",
            },
          ],
          annotation: "Default choice when pressing Enter. Read-only inspection.",
        }),
      },
      {
        key: "6",
        label: () => "Exit",
        action: (s) => ({
          nextState: s,
          messages: [{ kind: "info", text: "Exited configuration hub." }],
          exited: true,
          annotation: "Exited mws config cleanly (exit code 0).",
        }),
      },
    ],
  };
}

export const configFlow = createConfigFlow();

// ---------------------------------------------------------------------------
// mws mcp / foreign interactive manager flow (cli.py:4322-4345)
// ---------------------------------------------------------------------------

export interface McpSimState {
  lastAction: string;
}

export function createMcpFlow(): TerminalFlowDef<McpSimState> {
  return {
    id: "mcp",
    command: "mws mcp",
    title: "Foreign MCP Server Manager",
    initialState: () => ({ lastAction: "view" }),
    renderHeader: () => [
      "• Config file: ~/.mcp-win-stdio/foreign_mcp.json (standard mcpServers shape)",
      "• Alias:       mws foreign",
    ],
    promptText: "Enter choice (1-6) [default: 1]: ",
    toAgentCommand: (s) => `mws mcp ${s.lastAction}`,
    options: [
      {
        key: "1",
        label: () => "View registered foreign MCPs",
        action: () => ({
          nextState: { lastAction: "view" },
          messages: [
            {
              kind: "output",
              text: "Lists all third-party stdio MCP servers configured in foreign_mcp.json.",
            },
          ],
          annotation: "Default choice. Non-interactive equivalent: mws mcp view (alias: list).",
        }),
      },
      {
        key: "2",
        label: () => "Add a foreign MCP (auto-tests before saving)",
        action: () => ({
          nextState: { lastAction: "add" },
          messages: [
            {
              kind: "info",
              text: "Prompts for server name, command/args, or JSON snippet; runs initialize + list_tools before saving.",
            },
          ],
          annotation: "Auto-test rejects broken servers and canonical name collisions.",
        }),
      },
      {
        key: "3",
        label: () => "Edit a foreign MCP (auto-tests before saving)",
        note: () => "Interactive-only",
        action: () => ({
          nextState: { lastAction: "edit" },
          messages: [
            {
              kind: "warning",
              text: "Note: `mws mcp edit` is interactive-only in 0.6.2 (prompts for fields and re-tests before saving).",
            },
          ],
          annotation: "Agents cannot pass raw replacement JSON flags to `mws mcp edit` in 0.6.2.",
        }),
      },
      {
        key: "4",
        label: () => "Enable / Disable a foreign MCP",
        action: () => ({
          nextState: { lastAction: "disable <name>" },
          messages: [
            {
              kind: "info",
              text: "Toggles enabled state without deleting the server definition.",
            },
          ],
          annotation: "Non-interactive equivalents: mws mcp enable <name> | mws mcp disable <name>.",
        }),
      },
      {
        key: "5",
        label: () => "Remove a foreign MCP",
        action: () => ({
          nextState: { lastAction: "remove <name>" },
          messages: [
            {
              kind: "info",
              text: "Removes the selected server entry from foreign_mcp.json.",
            },
          ],
          annotation: "Non-interactive equivalent: mws mcp remove <name>.",
        }),
      },
      {
        key: "6",
        label: () => "Exit",
        action: (s) => ({
          nextState: s,
          messages: [{ kind: "info", text: "Exiting." }],
          exited: true,
          annotation: "Exited Foreign MCP Server Manager cleanly.",
        }),
      },
    ],
  };
}

export const mcpFlow = createMcpFlow();

// ---------------------------------------------------------------------------
// mws install interactive package installer (cli.py:499-520)
// ---------------------------------------------------------------------------

export interface PackageSimState {
  target: string;
}

const INSTALL_TARGETS: { key: string; slug: string; desc: string; note?: string }[] = [
  { key: "1", slug: "excel", desc: "excel     -> pip install mcp-win-stdio-excel (Pandas, OpenPyXL, RapidFuzz, Office COM)" },
  { key: "2", slug: "word", desc: "word      -> pip install mcp-win-stdio-word (python-docx, Typography, Office COM)" },
  { key: "3", slug: "explorer", desc: "explorer  -> pip install mcp-win-stdio-explorer (PathSpec, RapidFuzz, AST outlines)" },
  { key: "4", slug: "tsc", desc: "tsc       -> pip install mcp-win-stdio-tsc (TypeScript diagnostic watcher)" },
  { key: "5", slug: "db", desc: "db        -> pip install mcp-win-stdio-db (PostgreSQL & MySQL DBA manager)" },
  { key: "6", slug: "git", desc: "git       -> pip install mcp-win-stdio-git (Local Git + GitHub CLI)", note: "May prompt winget for git/gh" },
  { key: "7", slug: "ssh", desc: "ssh       -> pip install mcp-win-stdio-ssh (Multi-host SSH, PTY, SFTP, Tunnels)" },
  { key: "8", slug: "rag", desc: "rag       -> pip install mcp-win-stdio-rag (Playwright crawler, graph trees, hybrid search)" },
  { key: "9", slug: "excel-db", desc: "excel-db  -> pip install mcp-win-stdio-excel-db (Zero-context streaming, cross-joins, diff auditor)" },
  { key: "10", slug: "terminal", desc: "terminal -> pip install mcp-win-stdio-terminal (Workspace Terminal: multi-shell & session-isolated)" },
  { key: "11", slug: "all", desc: 'all      -> pip install "mcp-win-stdio[all]" (All servers)', note: "Default" },
];

export function createInstallFlow(): TerminalFlowDef<PackageSimState> {
  return {
    id: "install",
    command: "mws install",
    title: "📦 mcp-win-stdio Package Installer",
    initialState: () => ({ target: "all" }),
    renderHeader: () => ["Select an MCP server package to install from PyPI:"],
    promptText: "Enter choice (1-12) [default: 11]: ",
    toAgentCommand: (s) => `mws install ${s.target}`,
    options: [
      ...INSTALL_TARGETS.map((item) => ({
        key: item.key,
        label: () => item.desc,
        note: item.note ? () => item.note : undefined,
        action: () => ({
          nextState: { target: item.slug },
          messages: [
            {
              kind: "output" as const,
              text:
                item.slug === "all"
                  ? 'Would run: pip install "mcp-win-stdio[all]"'
                  : `Would run: pip install mcp-win-stdio-${item.slug}`,
            },
            ...(item.slug === "git" || item.slug === "all"
              ? [
                  {
                    kind: "info" as const,
                    text: "Note: On Windows, installing 'git' may offer winget prompts if git or gh CLI is missing.",
                  },
                ]
              : []),
          ],
          annotation:
            item.slug === "all"
              ? "Default selection [11] installs all built-in server packages."
              : `Selected '${item.slug}'. Agent equivalent: mws install ${item.slug}`,
        }),
      })),
      {
        key: "12",
        label: () => "Exit",
        action: (s) => ({
          nextState: s,
          messages: [{ kind: "info", text: "Installation cancelled." }],
          exited: true,
          annotation: "Exited installer without modifying installed packages.",
        }),
      },
    ],
  };
}

export const installFlow = createInstallFlow();

// ---------------------------------------------------------------------------
// mws uninstall interactive uninstaller (cli.py:684-705)
// Note: 'terminal' is intentionally omitted here to match current 0.6.2 cli.py!
// ---------------------------------------------------------------------------

const UNINSTALL_TARGETS: { key: string; slug: string; desc: string; note?: string }[] = [
  { key: "1", slug: "excel", desc: "excel     -> Uninstall mcp-win-stdio-excel" },
  { key: "2", slug: "word", desc: "word      -> Uninstall mcp-win-stdio-word" },
  { key: "3", slug: "explorer", desc: "explorer  -> Uninstall mcp-win-stdio-explorer" },
  { key: "4", slug: "tsc", desc: "tsc       -> Uninstall mcp-win-stdio-tsc" },
  { key: "5", slug: "db", desc: "db        -> Uninstall mcp-win-stdio-db" },
  { key: "6", slug: "git", desc: "git       -> Uninstall mcp-win-stdio-git" },
  { key: "7", slug: "ssh", desc: "ssh       -> Uninstall mcp-win-stdio-ssh" },
  { key: "8", slug: "rag", desc: "rag       -> Uninstall mcp-win-stdio-rag" },
  { key: "9", slug: "excel-db", desc: "excel-db  -> Uninstall mcp-win-stdio-excel-db" },
  { key: "10", slug: "all", desc: "all      -> Uninstall all 9 standalone MCP servers (keeps mws CLI)", note: "Default" },
  { key: "11", slug: "self", desc: "self     -> Completely uninstall mws CLI & all mcp-win-stdio-* packages", note: "Removes CLI" },
];

export function createUninstallFlow(): TerminalFlowDef<PackageSimState> {
  return {
    id: "uninstall",
    command: "mws uninstall",
    title: "🗑️  mcp-win-stdio Uninstaller",
    initialState: () => ({ target: "all" }),
    renderHeader: () => [
      "Preserves ~/.mcp-win-stdio/ and ./.mws/ user configurations.",
      "Note: In 0.6.2, 'terminal' is omitted from this interactive menu (cli.py:685-698).",
    ],
    promptText: "Enter choice (1-12) [default: 10]: ",
    toAgentCommand: (s) => `mws uninstall ${s.target}`,
    options: [
      ...UNINSTALL_TARGETS.map((item) => ({
        key: item.key,
        label: () => item.desc,
        note: item.note ? () => item.note : undefined,
        action: () => ({
          nextState: { target: item.slug },
          messages: [
            {
              kind: (item.slug === "self" ? "warning" : "output") as "warning" | "output",
              text:
                item.slug === "self"
                  ? "Would uninstall mws CLI and all mcp-win-stdio-* distributions (user config preserved)."
                  : item.slug === "all"
                    ? "Would uninstall all 9 listed standalone MCP servers while keeping the mws CLI."
                    : `Would run: pip uninstall mcp-win-stdio-${item.slug}`,
            },
          ],
          annotation:
            item.slug === "all"
              ? "Default selection [10]. Note that 'terminal' is omitted from the 0.6.2 menu."
              : `Selected '${item.slug}'. Agent equivalent: mws uninstall ${item.slug}`,
        }),
      })),
      {
        key: "12",
        label: () => "Exit",
        action: (s) => ({
          nextState: s,
          messages: [{ kind: "info", text: "Uninstall cancelled." }],
          exited: true,
          annotation: "Exited uninstaller without removing any packages.",
        }),
      },
    ],
  };
}

export const uninstallFlow = createUninstallFlow();
