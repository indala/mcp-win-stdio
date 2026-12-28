export type CliGroup =
  | "Setup & diagnostics"
  | "Configuration & packages"
  | "Automation & extensibility";

export interface CliFlag {
  flag: string;
  description: string;
}

export interface CliSubcommand {
  name: string;
  aliases?: string[];
  description: string;
}

export interface CliConditionalNote {
  condition: string;
  detail: string;
}

export interface CliExitCode {
  code: number;
  meaning: string;
}

export interface CliCommandDoc {
  slug: string;
  name: string;
  aliases?: string[];
  group: CliGroup;
  tagline: string;
  description: string;
  usage: string;
  flags?: CliFlag[];
  subcommands?: CliSubcommand[];
  examples: { label: string; code: string }[];
  notes: string[];
  hasInteractiveMenu?: boolean;
  terminalFlowId?: string;
  defaultView?: "user" | "agent";
  conditionalNotes?: CliConditionalNote[];
  exitCodes?: CliExitCode[];
  jsonOutputExample?: string;
}

export const CLI_GROUPS: CliGroup[] = [
  "Setup & diagnostics",
  "Configuration & packages",
  "Automation & extensibility",
];

/**
 * 12 user-facing management commands extracted from src/mcp_win_stdio/cli.py.
 * Runtime stdio entrypoints (`server`, `run`) are intentionally kept separate
 * in RUNTIME_ENTRYPOINTS below.
 */
export const CLI_COMMANDS: CliCommandDoc[] = [
  {
    slug: "guide",
    name: "guide",
    group: "Setup & diagnostics",
    tagline: "Print copy-paste MCP config & instructions for any AI client.",
    description:
      "Universal setup instructions, copy-paste configuration snippets, and server guidance tailored to Gemini / Antigravity, Claude Desktop & Code, ChatGPT Desktop / OpenAI Codex, Cursor, Kiro, OpenCode, Windsurf, and GitHub Copilot.",
    usage: "mws guide [target] [client]",
    flags: [
      {
        flag: "[target]",
        description:
          "Server name ('server', 'tsc', 'excel', ...) or client name ('gemini', 'claude', 'openai'/'chatgpt'/'codex', 'cursor', 'kiro', 'opencode', 'windsurf', 'copilot', 'all').",
      },
      {
        flag: "[client]",
        description:
          "Optional client name to tailor the snippet when targeting a specific server.",
      },
    ],
    examples: [
      { label: "Gateway config for VS Code / Copilot", code: "mws guide copilot" },
      { label: "Gateway config for Claude Desktop", code: "mws guide claude" },
      { label: "Single server snippet for Cursor", code: "mws guide git cursor" },
      { label: "Show guidance for all supported clients", code: "mws guide all" },
    ],
    notes: [
      "Non-invasive by design: prints configuration snippets to your terminal and never edits AI client files automatically.",
    ],
    exitCodes: [
      { code: 0, meaning: "Snippet printed successfully." },
      { code: 2, meaning: "Invalid command or unknown argument." },
    ],
  },
  {
    slug: "doctor",
    name: "doctor",
    group: "Setup & diagnostics",
    tagline: "Check Python, dependencies, COM readiness, and Windows PATH.",
    description:
      "Runs diagnostic checks across your Python environment, installed MCP server packages, external CLIs (Git, Node/tsc, DB clients), Office COM readiness, and PATH availability. Can optionally self-heal missing Windows User PATH entries.",
    usage: "mws doctor [--fix-path] [--yes]",
    flags: [
      {
        flag: "--fix-path",
        description: "Configure Python Scripts directory in Windows User PATH.",
      },
      {
        flag: "--yes, -y",
        description:
          "Automatically accept adding missing directories to PATH without prompting.",
      },
    ],
    examples: [
      { label: "Run full environment health check", code: "mws doctor" },
      { label: "Diagnose and repair Windows User PATH", code: "mws doctor --fix-path" },
      { label: "Non-interactive PATH repair", code: "mws doctor --fix-path --yes" },
    ],
    notes: [
      "Recommended immediately after installing mcp-win-stdio or upgrading Python versions.",
      "Read-only unless --fix-path is explicitly passed.",
    ],
    exitCodes: [
      { code: 0, meaning: "Diagnostic check completed." },
      { code: 1, meaning: "Unexpected environment or PATH repair error." },
    ],
  },
  {
    slug: "status",
    name: "status",
    group: "Setup & diagnostics",
    tagline: "Inspect current environment readiness without modifying files.",
    description:
      "Displays a concise snapshot of environment readiness, installed capabilities, and configuration state for the current project directory and user hub.",
    usage: "mws status",
    examples: [{ label: "Check readiness in current workspace", code: "mws status" }],
    notes: [
      "Safe to run at any time; performs zero file or configuration mutations.",
    ],
    exitCodes: [
      { code: 0, meaning: "Status report printed." },
      { code: 1, meaning: "Unable to read workspace or user hub state." },
    ],
  },
  {
    slug: "list",
    name: "list",
    group: "Setup & diagnostics",
    tagline: "Show built-in servers and custom plugins with install status.",
    description:
      "Lists every built-in MWS server package and discovered custom Python plugins along with their current installation status and availability.",
    usage: "mws list",
    examples: [{ label: "View installed server inventory", code: "mws list" }],
    notes: [
      "Reflects your live Python environment rather than a static catalog.",
    ],
    exitCodes: [
      { code: 0, meaning: "Inventory printed." },
    ],
  },
  {
    slug: "config",
    name: "config",
    aliases: ["cfg", "configure"],
    group: "Configuration & packages",
    tagline: "Hierarchical configuration manager & interactive setup wizard.",
    description:
      "Manages both global user settings (~/.mcp-win-stdio/config.json) and workspace-local settings (./.mws/config.json). Run with no arguments to launch the interactive hub, or pass a domain ('db', 'ssh', 'tsc', 'gateway') or key/value action.",
    usage: "mws config [action|domain] [key] [value] [--workspace | --global]",
    flags: [
      {
        flag: "--workspace, -w",
        description: "Target the workspace configuration (.mws/config.json).",
      },
      {
        flag: "--global",
        description: "Target the global user configuration (~/.mcp-win-stdio/config.json).",
      },
    ],
    subcommands: [
      { name: "db", description: "Database Connections (PostgreSQL, MySQL, SQLite)." },
      { name: "ssh", description: "SSH Remote Hosts & Private PEM Keys." },
      { name: "tsc", description: "TypeScript Watcher Projects & tsconfig.json." },
      { name: "gateway", description: "Gateway Server Settings (idle reaper, custom MCPs)." },
      { name: "view / get / set / enable / disable", description: "Inspect or update saved configuration keys." },
    ],
    examples: [
      { label: "Open interactive configuration hub", code: "mws config" },
      { label: "Configure database connections", code: "mws config db" },
      { label: "Configure SSH hosts", code: "mws config ssh" },
      { label: "Set workspace-scoped mode", code: "mws config set mode read_only --workspace" },
    ],
    notes: [
      "Aliases: cfg, configure.",
      "Stores connection profiles and settings in ~/.mcp-win-stdio/ or ./.mws/ so secrets are not duplicated across AI client JSON files.",
    ],
    hasInteractiveMenu: true,
    terminalFlowId: "config",
    exitCodes: [
      { code: 0, meaning: "Configuration inspected, updated, or exited cleanly." },
      { code: 1, meaning: "Invalid configuration key/value or I/O error." },
    ],
  },
  {
    slug: "install",
    name: "install",
    group: "Configuration & packages",
    tagline: "Install standalone built-in MCP server package(s) from PyPI.",
    description:
      "Installs one or all of the independently published MWS child-server packages into your active Python environment directly through the mws CLI.",
    usage: "mws install [server|all]",
    flags: [
      {
        flag: "[server]",
        description:
          "Server slug ('excel', 'word', 'explorer', 'tsc', 'db', 'git', 'ssh', 'rag', 'excel-db', 'arch', 'terminal') or 'all'.",
      },
    ],
    examples: [
      { label: "Install Explorer server", code: "mws install explorer" },
      { label: "Install Git & GitHub server", code: "mws install git" },
      { label: "Install all built-in servers", code: "mws install all" },
    ],
    notes: [
      "Equivalent to installing mcp-win-stdio-<server> via pip or uv.",
    ],
    hasInteractiveMenu: true,
    terminalFlowId: "install",
    conditionalNotes: [
      {
        condition: "Windows git / gh winget prompts",
        detail: "Selecting 'git' (or 'all') on Windows may offer winget prompts if git or gh CLI is not found in PATH.",
      },
    ],
    exitCodes: [
      { code: 0, meaning: "Package(s) installed or cancelled cleanly." },
      { code: 1, meaning: "pip/uv install failed or unknown target." },
    ],
  },
  {
    slug: "update",
    name: "update",
    aliases: ["upgrade"],
    group: "Configuration & packages",
    tagline: "Check PyPI and upgrade the suite or a specific server.",
    description:
      "Checks PyPI for newer releases of the core gateway or installed built-in server packages and upgrades them cleanly without touching your configuration.",
    usage: "mws update [server|all]",
    flags: [
      {
        flag: "[server]",
        description: "Specific server slug or 'all' (default: 'all').",
      },
    ],
    examples: [
      { label: "Upgrade core + installed built-in servers", code: "mws update all" },
      { label: "Upgrade a single server package", code: "mws update git" },
    ],
    notes: [
      "Alias: upgrade.",
      "Preserves ~/.mcp-win-stdio/, foreign_mcp.json, OAuth/MFA state, custom plugins, and project-local ./.mws/ files.",
    ],
    exitCodes: [
      { code: 0, meaning: "Check/upgrade completed." },
      { code: 1, meaning: "PyPI lookup or package upgrade failed." },
    ],
  },
  {
    slug: "uninstall",
    name: "uninstall",
    group: "Configuration & packages",
    tagline: "Remove server package(s) or all mcp-win-stdio distributions.",
    description:
      "Cleanly uninstalls an individual built-in server package, all standalone server packages, or every mcp-win-stdio* distribution from your Python environment.",
    usage: "mws uninstall <server|all|self>",
    flags: [
      {
        flag: "<target>",
        description:
          "Server slug, 'all' (all standalone server packages), or 'self' (atomically remove all mcp-win-stdio* packages).",
      },
    ],
    examples: [
      { label: "Remove one server package", code: "mws uninstall word" },
      { label: "Remove all standalone servers", code: "mws uninstall all" },
      { label: "Completely uninstall all mws packages", code: "mws uninstall self" },
    ],
    notes: [
      "Your ~/.mcp-win-stdio/ and ./.mws/ configuration directories are never deleted automatically, preventing accidental loss of profiles or keys.",
    ],
    hasInteractiveMenu: true,
    terminalFlowId: "uninstall",
    conditionalNotes: [
      {
        condition: "0.6.2 menu omits `terminal` (cli.py:685-698)",
        detail: "The interactive menu lists 9 standalone servers (default 10 = all, 11 = self, 12 = Exit). To uninstall terminal directly, run `pip uninstall mcp-win-stdio-terminal`.",
      },
    ],
    exitCodes: [
      { code: 0, meaning: "Package(s) removed or cancelled cleanly." },
      { code: 1, meaning: "pip uninstall failed or unknown target." },
    ],
  },
  {
    slug: "workflow",
    name: "workflow",
    aliases: ["wf"],
    group: "Automation & extensibility",
    tagline: "List, inspect, run, and delete saved multi-step workflows.",
    description:
      "Manages reusable composite workflows defined through MWS. Workflow executions still pass through normal gateway authorization, permission ceilings, and scope filters.",
    usage: "mws workflow [list|run|view|delete] [name] [--params JSON]",
    flags: [
      {
        flag: "--params",
        description: "JSON string of parameter key/value overrides when running a workflow.",
      },
    ],
    subcommands: [
      { name: "list", description: "List saved workflow definitions (default action)." },
      { name: "view <name>", description: "Inspect a workflow definition and its steps." },
      { name: "run <name>", description: "Execute a saved workflow with optional --params overrides." },
      { name: "delete <name>", description: "Remove a saved workflow definition." },
    ],
    examples: [
      { label: "List available workflows", code: "mws workflow list" },
      { label: "Inspect a saved workflow", code: "mws workflow view daily-audit" },
      {
        label: "Run with JSON parameter overrides",
        code: `mws workflow run release-check --params '{"branch":"main"}'`,
      },
    ],
    notes: [
      "Alias: wf.",
      "Workflows never elevate permissions or bypass tool scope policies.",
    ],
    exitCodes: [
      { code: 0, meaning: "Workflow listed, inspected, run, or deleted." },
      { code: 1, meaning: "Workflow not found, invalid --params JSON, or step error." },
    ],
    jsonOutputExample: `{
  "name": "daily-audit",
  "description": "Example saved workflow definition",
  "steps": [
    { "server": "git", "tool": "git_status", "arguments": {} }
  ]
}`,
  },
  {
    slug: "hub",
    name: "hub",
    group: "Automation & extensibility",
    tagline: "Manage and operate the background MCP Hub orchestrator.",
    description:
      "Starts, checks, stops, or restarts the background MCP Hub orchestrator that supervises long-running gateway operations and reports server health.",
    usage: "mws hub <start|status|stop|restart>",
    subcommands: [
      { name: "start", description: "Start the MCP Hub orchestrator." },
      { name: "status", description: "Show Hub operational status and server health (default)." },
      { name: "stop", description: "Stop the running MCP Hub orchestrator." },
      { name: "restart", description: "Restart the running MCP Hub orchestrator." },
    ],
    examples: [
      { label: "Check hub status", code: "mws hub status" },
      { label: "Start the hub orchestrator", code: "mws hub start" },
      { label: "Restart the hub", code: "mws hub restart" },
      { label: "Stop the hub", code: "mws hub stop" },
    ],
    notes: [
      "Running `mws hub` with no action defaults to showing hub status.",
    ],
    exitCodes: [
      { code: 0, meaning: "Hub action completed." },
      { code: 1, meaning: "Hub failed to start, stop, or respond." },
    ],
    jsonOutputExample: `{
  "running": true,
  "pid": 18420,
  "servers": [
    { "name": "explorer", "status": "ready" },
    { "name": "git", "status": "ready" }
  ]
}`,
  },
  {
    slug: "tunnel",
    name: "tunnel",
    group: "Automation & extensibility",
    tagline: "Expose MWS to remote web MCP clients over Streamable HTTP.",
    description:
      "Starts an explicit remote-access bridge using Streamable HTTP and a configured tunnel provider (Cloudflare, ngrok, or direct HTTP/HTTPS). Defaults to read_only mode and supports Bearer auth or OAuth 2.0 PKCE with optional TOTP MFA and per-request scope filters.",
    usage: "mws tunnel [--type cloudflare|ngrok|direct] [--auth oauth|bearer|none] [--mode read_only|read_write] | mws tunnel mfa <action>",
    flags: [
      { flag: "--type, --provider, -P", description: "Tunnel provider: 'cloudflare' (default), 'ngrok', or 'direct' (bind host/port directly)." },
      { flag: "--mode, -m", description: "Access security mode: 'read_only' (default) or 'read_write'." },
      { flag: "--auth, -a", description: "Authentication mechanism: 'oauth' (OAuth 2.0 PKCE), 'bearer', or 'none' (unauthenticated read-only)." },
      { flag: "--port, -p", description: "Local bridge port (default: 8080)." },
      { flag: "--host", description: "Local bind host (default: 127.0.0.1 for tunnels, 0.0.0.0 for direct)." },
      { flag: "--domain", description: "Custom domain for ngrok (--domain)." },
      { flag: "--public-url", description: "Explicit public URL for direct mode (e.g. https://123.45.67.89:3000)." },
      { flag: "--ssl-certfile / --ssl-keyfile", description: "Paths to TLS certificate (.pem/.crt) and private key (.pem/.key) for direct HTTPS mode." },
      { flag: "--oauth-issuer / --no-oauth-issuer", description: "Set a custom canonical HTTPS OAuth issuer URL, or disable configured/env oauth_issuer." },
      { flag: "--token, -t", description: "Custom Bearer token (default: auto-generated cryptographic token)." },
      { flag: "--mfa-policy", description: "OAuth approval MFA policy: 'pin_only', 'pin_or_totp', 'totp_required', or 'pin_and_totp'." },
      { flag: "--refresh-policy", description: "OAuth refresh-token lifecycle policy: 'rotating' (default) or 'sliding' (for explicitly trusted persistent-linking clients)." },
      { flag: "--client-refresh-policies <JSON>", description: "JSON mapping of trusted OAuth client IDs to 'rotating' or 'sliding'; overrides tunnel.client_refresh_policies in config." },
      { flag: "--stateless-http", description: "Opt in to experimental stateless Streamable HTTP mode (disables cross-request MCP sessions). One-way flag (action='store_true', default=None): no --no-stateless-http flag exists." },
      { flag: "--allow-sensitive-reads", description: "In --auth none mode, allow sensitive reads (explorer file reads, db queries, ssh). Default: false." },
      { flag: "--allow-servers / --disallow-servers", description: "Comma-separated allowlist or denylist of server domains (e.g. 'excel,rag,git')." },
      { flag: "--allow-tools / --disallow-tools", description: "Comma-separated allowlist or denylist of tool names." },
      { flag: "--allow-capabilities / --disallow-capabilities", description: "Comma-separated capability allowlist or denylist; denies override allows." },
      { flag: "--yes, -y", description: "Bypass the interactive pre-flight review and launch the tunnel immediately." },
    ],
    subcommands: [
      { name: "mfa enroll", description: "Interactive first-time TOTP MFA enrollment (DPAPI-protected on Windows)." },
      { name: "mfa status", description: "Display current MFA enrollment and policy status (supports --json)." },
      { name: "mfa regenerate-codes", aliases: ["regen"], description: "Regenerate MFA recovery codes." },
      { name: "mfa reset", description: "Reset stored TOTP MFA state." },
    ],
    examples: [
      { label: "Start OAuth-protected remote tunnel", code: "mws tunnel --auth oauth" },
      { label: "Read-only tunnel scoped to specific servers", code: "mws tunnel --type cloudflare --mode read_only --allow-servers git,explorer" },
      { label: "Direct HTTPS bridge with Bearer token", code: "mws tunnel --type direct --auth bearer --ssl-certfile cert.pem --ssl-keyfile key.pem" },
      { label: "Enroll TOTP MFA", code: "mws tunnel mfa enroll" },
      { label: "Check MFA status", code: "mws tunnel mfa status" },
    ],
    notes: [
      "Remote tunnels default to read_only mode. Enabling read_write requires authentication.",
      "TOTP secrets are protected with Windows DPAPI on Windows.",
      "Requires the corresponding tunnel provider binary (e.g., cloudflared or ngrok).",
      "--stateless-http is one-way in 0.6.2 (no --no-stateless-http negating flag); omit it or set tunnel.stateless_http=false in config to stay stateful.",
    ],
    hasInteractiveMenu: true,
    terminalFlowId: "tunnel",
    exitCodes: [
      { code: 0, meaning: "Tunnel stopped cleanly or cancelled by user." },
      { code: 1, meaning: "Missing provider binary (ngrok/cloudflared), TLS error, or startup failure." },
      { code: 2, meaning: "Invalid CLI flag or unknown subcommand (argparse error)." },
    ],
    conditionalNotes: [
      {
        condition: "Option [6] hidden in oauth/none mode",
        detail: "Option [6] Set Custom Bearer Token is only shown when auth_mode is 'bearer'. In 'oauth' or 'none' mode, numbering jumps from [5] to [7].",
      },
      {
        condition: "Option [7] depends on tunnel provider",
        detail: "Shows Direct HTTPS certificate setup for 'direct', custom domain setup for 'ngrok', and is hidden for 'cloudflare'.",
      },
      {
        condition: "Option [9] MFA policy requires oauth",
        detail: "Changing MFA policy in the interactive menu requires auth_mode to be 'oauth'; switch [5] to 'oauth' first.",
      },
    ],
  },
  {
    slug: "mcp",
    name: "mcp",
    aliases: ["foreign"],
    group: "Automation & extensibility",
    tagline: "Register, test, enable, disable, or remove foreign stdio MCP servers.",
    description:
      "Manages external third-party stdio MCP server definitions in ~/.mcp-win-stdio/foreign_mcp.json (standard mcpServers shape). Automatically tests MCP initialization and tool discovery before saving new or edited servers.",
    usage: "mws mcp <add|edit|view|enable|disable|remove>",
    subcommands: [
      { name: "add", description: "Add a foreign MCP server (auto-tests before saving)." },
      { name: "edit", description: "Edit an existing foreign MCP server (auto-tests before saving)." },
      { name: "view", aliases: ["list"], description: "View registered foreign MCP servers." },
      { name: "enable", description: "Enable a disabled foreign MCP server." },
      { name: "disable", description: "Disable a foreign MCP server without removing its config." },
      { name: "remove", description: "Remove a foreign MCP server definition." },
    ],
    examples: [
      { label: "View registered foreign servers", code: "mws mcp view" },
      { label: "Add a foreign stdio server", code: "mws mcp add" },
      { label: "Disable a server temporarily", code: "mws mcp disable my-server" },
      { label: "Re-enable a server", code: "mws mcp enable my-server" },
    ],
    notes: [
      "Alias: foreign.",
      "Canonical name collisions with built-in servers, plugins, or existing foreign servers are rejected.",
      "Foreign MCP tool calls fail closed in read_only mode because MWS cannot statically prove third-party side effects.",
    ],
    hasInteractiveMenu: true,
    terminalFlowId: "mcp",
    conditionalNotes: [
      {
        condition: "`mws mcp edit` is interactive-only in 0.6.2",
        detail: "Use the interactive menu [3] to edit and re-test an existing foreign server definition.",
      },
    ],
    exitCodes: [
      { code: 0, meaning: "Foreign MCP action succeeded." },
      { code: 1, meaning: "Initialization probe failed, name collision, or server not found." },
    ],
  },
];

export interface RuntimeEntrypoint {
  command: string;
  title: string;
  role: string;
  usedBy: string;
  snippet: string;
  notes: string;
}

export const RUNTIME_ENTRYPOINTS: RuntimeEntrypoint[] = [
  {
    command: "mws server",
    title: "Unified Gateway Runtime Entrypoint",
    role: "Starts the client-facing dynamic MCP gateway over local stdio, exposing compact gateway meta-tools and routing discovered child-server calls on demand.",
    usedBy: "AI IDEs, desktop clients, and CLI agents via MCP config JSON (not meant for interactive terminal typing).",
    snippet: `{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}`,
    notes: "Opens no network listener. Run `mws guide <client>` to get the exact config format for your client.",
  },
  {
    command: "mws run <server>",
    title: "Direct Child-Server Entrypoint",
    role: "Launches one individual built-in or plugin MCP server directly over stdio, bypassing gateway routing and meta-tool discovery.",
    usedBy: "Advanced single-server client configs or standalone diagnostics.",
    snippet: `{
  "mcpServers": {
    "mws-git": {
      "command": "mws",
      "args": ["run", "git"]
    }
  }
}`,
    notes: "Supports optional `--env-file <path>` (defaults to `.env` in the current directory).",
  },
];
