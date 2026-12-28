"use client";

import Link from "next/link";
import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, CheckCircle2, FolderTree } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { InstallTabs } from "@/components/InstallTabs";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SITE_INFO } from "@/data/mws";
import { cn } from "@/lib/utils";

type ClientConfig = {
  id: string;
  label: string;
  format: "json" | "toml";
  cmd: string;
  paths: string[];
  snippet: string;
  instructions: string[];
};

const JSON_MCP_SERVERS_SNIPPET = `{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": [
        "server"
      ]
    }
  }
}`;

const CLIENT_TABS: ClientConfig[] = [
  {
    id: "vscode",
    label: "VS Code",
    format: "json",
    cmd: "mws guide vscode",
    paths: [
      "%APPDATA%\\Code\\User\\mcp.json (global)",
      "<workspace>\\.vscode\\mcp.json (project)",
    ],
    snippet: `{
  "servers": {
    "mws": {
      "type": "stdio",
      "command": "mws",
      "args": [
        "server"
      ]
    }
  }
}`,
    instructions: [
      "Open %APPDATA%\\Code\\User\\mcp.json (global) or <workspace>\\.vscode\\mcp.json.",
      'If creating a new file, use the full snippet above as the root object. If the file already exists, merge only the "mws" entry inside its existing "servers" object—never nest a second "servers" key.',
      "Reload the VS Code window or restart MCP servers from the Command Palette.",
    ],
  },
  {
    id: "copilot",
    label: "GitHub Copilot CLI",
    format: "json",
    cmd: "mws guide copilot",
    paths: [
      "%USERPROFILE%\\.copilot\\mcp-config.json (global)",
      "<workspace>\\.mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Create or edit %USERPROFILE%\\.copilot\\mcp-config.json (or <workspace>\\.mcp.json).",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Start a new GitHub Copilot CLI session to load MWS.",
    ],
  },
  {
    id: "claude",
    label: "Claude Desktop",
    format: "json",
    cmd: "mws guide claude",
    paths: ["%APPDATA%\\Claude\\claude_desktop_config.json"],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open Claude Desktop → Settings → Developer → Edit Config (or open %APPDATA%\\Claude\\claude_desktop_config.json).",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Fully quit and restart Claude Desktop.",
    ],
  },
  {
    id: "claude-code",
    label: "Claude Code",
    format: "json",
    cmd: "mws guide claude-code",
    paths: ["%USERPROFILE%\\.claude.json"],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open %USERPROFILE%\\.claude.json in your editor.",
      'Merge only the "mws" entry into your existing "mcpServers" object (never nest a second "mcpServers" key), or run: claude mcp add mws mws server.',
      "Restart your Claude Code CLI session.",
    ],
  },
  {
    id: "codex",
    label: "Codex",
    format: "toml",
    cmd: "mws guide codex",
    paths: [
      "%USERPROFILE%\\.codex\\config.toml (global)",
      "<workspace>\\.codex\\config.toml (trusted project)",
    ],
    snippet: `[mcp_servers.mws]
command = "mws"
args = ["server"]`,
    instructions: [
      "Open %USERPROFILE%\\.codex\\config.toml (or <workspace>\\.codex\\config.toml for a trusted project).",
      "Append the TOML [mcp_servers.mws] table—Codex uses TOML, not JSON.",
      "Verify with: codex mcp list",
    ],
  },
  {
    id: "chatgpt-desktop",
    label: "ChatGPT Desktop",
    format: "toml",
    cmd: "mws guide codex",
    paths: [
      "Settings → MCP servers → Add server (UI)",
      "%USERPROFILE%\\.codex\\config.toml (shared Codex host config)",
    ],
    snippet: `[mcp_servers.mws]
command = "mws"
args = ["server"]`,
    instructions: [
      "Open ChatGPT Desktop → Settings → MCP servers → Add server and choose STDIO.",
      "Enter command: mws and args: server, then save and restart ChatGPT.",
      "ChatGPT Desktop shares %USERPROFILE%\\.codex\\config.toml on the same Codex host if you prefer editing TOML directly.",
    ],
  },
  {
    id: "gemini",
    label: "Gemini / Antigravity",
    format: "json",
    cmd: "mws guide gemini",
    paths: [
      "%USERPROFILE%\\.gemini\\config\\mcp_config.json (global)",
      "<workspace>\\.agents\\mcp_config.json (project)",
      "<workspace>\\.mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open or create %USERPROFILE%\\.gemini\\config\\mcp_config.json (or .agents\\mcp_config.json in your workspace).",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Restart Gemini / Antigravity or reload MCP servers.",
    ],
  },
  {
    id: "cursor",
    label: "Cursor",
    format: "json",
    cmd: "mws guide cursor",
    paths: [
      "%APPDATA%\\Cursor\\User\\mcp.json (global)",
      "<workspace>\\.cursor\\mcp.json (project)",
      "<workspace>\\.mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open Cursor Settings → Features → MCP, or edit %APPDATA%\\Cursor\\User\\mcp.json.",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Reload Cursor or toggle the server on in MCP settings.",
    ],
  },
  {
    id: "windsurf",
    label: "Windsurf",
    format: "json",
    cmd: "mws guide windsurf",
    paths: [
      "%USERPROFILE%\\.codeium\\windsurf\\mcp_config.json (global)",
      "<workspace>\\.mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open %USERPROFILE%\\.codeium\\windsurf\\mcp_config.json in your editor.",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Reload Windsurf to discover MWS.",
    ],
  },
  {
    id: "kiro",
    label: "Kiro",
    format: "json",
    cmd: "mws guide kiro",
    paths: [
      "%APPDATA%\\Kiro\\mcp.json (global)",
      "<workspace>\\.kiro\\mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open %APPDATA%\\Kiro\\mcp.json or your project's .kiro\\mcp.json.",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Restart Kiro.",
    ],
  },
  {
    id: "opencode",
    label: "OpenCode",
    format: "json",
    cmd: "mws guide opencode",
    paths: [
      "%USERPROFILE%\\.opencode\\mcp.json (global)",
      "<workspace>\\.opencode\\mcp.json (project)",
    ],
    snippet: JSON_MCP_SERVERS_SNIPPET,
    instructions: [
      "Open %USERPROFILE%\\.opencode\\mcp.json or your project's .opencode\\mcp.json.",
      'If creating a new file, use the full snippet above as the root object. If it already exists, merge only the "mws" entry into the existing "mcpServers" object—never nest a second "mcpServers" key.',
      "Restart your OpenCode session.",
    ],
  },
];

const FIRST_FIVE_MINUTES = [
  {
    step: "1",
    title: "Install",
    code: "pip install mcp-win-stdio",
    note: "Adds the mws CLI and unified stdio gateway.",
  },
  {
    step: "2",
    title: "Check readiness",
    code: "mws doctor",
    note: "Confirms PATH, Python version, and installed components.",
  },
  {
    step: "3",
    title: "Inspect servers",
    code: "mws list",
    note: "Shows which of the 11 built-in servers are installed.",
  },
  {
    step: "4",
    title: "Connect your AI client",
    code: "mws guide <client>",
    note: "Prints the exact config file path and snippet for your client.",
  },
];

export default function DocsPage() {
  const [activeTab, setActiveTab] = useState(CLIENT_TABS[0].id);
  const current = CLIENT_TABS.find((t) => t.id === activeTab) ?? CLIENT_TABS[0];

  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
          Get Started
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          Up and running in 3 simple steps
        </h1>
        <p className="mt-4 text-base leading-relaxed text-muted-foreground">
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm text-foreground">
            mws
          </code>{" "}
          never edits your AI app&apos;s config files behind your back. Install once, check your
          environment, and paste the verified snippet for the client you already use.
        </p>
      </div>

      {/* Step 1: Install */}
      <section className="mt-12 space-y-5">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          1. Install{" "}
          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xl text-sky-600 dark:text-sky-400">
            mcp-win-stdio
          </code>
        </h2>
        <p className="text-sm text-muted-foreground">
          You need <strong className="text-foreground">Windows 10 or 11</strong> (some servers like
          Terminal also work on macOS/Linux) and{" "}
          <strong className="text-foreground">Python 3.11+</strong>.
        </p>
        <InstallTabs />
      </section>

      {/* Step 2: Check */}
      <section className="mt-14 space-y-4">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          2. Check your environment
        </h2>
        <p className="text-sm text-muted-foreground">
          Run a quick health check to make sure{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground">
            mws
          </code>{" "}
          is on your PATH and see which built-in servers are ready.
        </p>
        <CodeBlock
          label="Run Diagnostics"
          language="powershell"
          code={`mws doctor
mws doctor --fix-path
mws list`}
        />
        <CodeBlock
          label="Expected human output (mws doctor / mws list)"
          language="text"
          code={`$ mws doctor
[OK] Python 3.11+ detected
[OK] mws CLI found in PATH
[OK] ~/.mcp-win-stdio/ hub directory ready

$ mws list
git         Installed      46 tools
excel       Installed      45 tools
db          Installed      37 tools
... (11 built-in servers + discovered plugins)`}
          compact
        />
      </section>

      {/* Step 3: Connect client */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          3. Connect your AI assistant
        </h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Select your client below—each snippet matches{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground">
            mws guide &lt;client&gt;
          </code>{" "}
          with the exact file format (including TOML for ChatGPT / Codex and separate configs for VS
          Code vs GitHub Copilot CLI).
        </p>

        <div
          className="mt-6 flex flex-wrap gap-2"
          role="tablist"
          aria-label="AI client configuration"
        >
          {CLIENT_TABS.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  "relative rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                  isActive
                    ? "text-white"
                    : "border border-border bg-card text-muted-foreground hover:border-sky-500/40 hover:text-foreground"
                )}
              >
                {isActive && (
                  <motion.span
                    layoutId="docs-client-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-lg bg-sky-600 shadow-sm"
                  />
                )}
                <span className="relative z-10 inline-flex items-center gap-1.5">
                  {tab.label}
                  {tab.format === "toml" && (
                    <span
                      className={cn(
                        "rounded px-1 font-mono text-[9px] uppercase",
                        isActive ? "bg-white/20 text-white" : "bg-muted text-foreground"
                      )}
                    >
                      toml
                    </span>
                  )}
                </span>
              </button>
            );
          })}
        </div>

        <AnimatePresence mode="wait">
          <motion.div
            key={current.id}
            initial={{ opacity: 0, y: 6 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -6 }}
            transition={{ duration: 0.16 }}
            className="mt-4 grid gap-4 md:grid-cols-2"
          >
            <div className="space-y-4">
              <CodeBlock
                label={`Generate Guide (${current.label})`}
                language="powershell"
                code={current.cmd}
              />
              <Card className="border-border bg-card">
                <CardHeader className="pb-2">
                  <CardTitle className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                    Config File Locations (Windows)
                  </CardTitle>
                </CardHeader>
                <CardContent className="space-y-3">
                  <ul className="space-y-1.5 font-mono text-[11px] text-foreground">
                    {current.paths.map((p) => (
                      <li key={p} className="break-all">
                        • {p}
                      </li>
                    ))}
                  </ul>
                  <div className="border-t border-border pt-3">
                    <p className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                      Setup &amp; Restart
                    </p>
                    <ol className="mt-1.5 space-y-1 text-xs leading-relaxed text-muted-foreground">
                      {current.instructions.map((line, i) => (
                        <li key={line}>
                          {i + 1}. {line}
                        </li>
                      ))}
                    </ol>
                  </div>
                </CardContent>
              </Card>
            </div>
            <CodeBlock
              label={`Client Config (${current.label} · ${current.format.toUpperCase()})`}
              language={current.format}
              code={current.snippet}
            />
          </motion.div>
        </AnimatePresence>
        <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
          If your desktop AI app can&apos;t find{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">mws</code> on
          PATH, run{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sky-600 dark:text-sky-400">
            {current.cmd}
          </code>{" "}
          to print a copy-paste snippet with your exact full{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">python.exe</code>{" "}
          path.
        </p>
      </section>

      {/* First 5 minutes milestone */}
      <section className="mt-16">
        <Badge
          variant="outline"
          className="mb-2 border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
        >
          First milestone
        </Badge>
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          Your first five minutes with MWS
        </h2>
        <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {FIRST_FIVE_MINUTES.map((item) => (
            <Card key={item.step} className="border-border bg-card">
              <CardHeader className="pb-2">
                <span className="font-mono text-[11px] font-semibold text-muted-foreground">
                  {item.step}. {item.title}
                </span>
                <code className="mt-1.5 block rounded border border-border bg-muted px-2 py-1 font-mono text-xs text-foreground">
                  {item.code}
                </code>
              </CardHeader>
              <CardContent>
                <p className="text-xs leading-relaxed text-muted-foreground">{item.note}</p>
              </CardContent>
            </Card>
          ))}
        </div>
        <Card className="mt-4 border-sky-500/30 bg-sky-500/5">
          <CardContent className="flex items-start gap-3 pt-5 text-sm">
            <CheckCircle2
              aria-hidden="true"
              className="mt-0.5 h-4 w-4 shrink-0 text-sky-600 dark:text-sky-400"
            />
            <div className="space-y-1">
              <p className="font-semibold text-foreground">Try your first request</p>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Ask your connected AI assistant:{" "}
                <em className="font-medium text-foreground">
                  &ldquo;Use MWS to list the available MCP servers and explain what each one can
                  do.&rdquo;
                </em>
              </p>
            </div>
          </CardContent>
        </Card>
      </section>

      {/* Configuration Layout */}
      <section className="mt-14">
        <div className="flex items-center gap-2">
          <FolderTree className="h-5 w-5 text-emerald-600 dark:text-emerald-400" />
          <h2 className="text-2xl font-bold tracking-tight text-foreground">
            Configuration &amp; State Layout
          </h2>
        </div>
        <div className="mt-5">
          <CodeBlock
            label="User & Project Directories"
            language="text"
            code={`%USERPROFILE%\\.mcp-win-stdio\\
├── config.json            # Global user preferences & settings
├── foreign_mcp.json       # External stdio MCP server definitions
├── plugins\\               # Custom standalone Python MCP scripts
└── logs\\
    └── audit.jsonl        # Gateway audit logs

<project-root>\\.mws\\
├── config.json            # Workspace-scoped overrides
└── reports\\
    └── engineering\\       # Paired Markdown & JSON evidence reports`}
          />
        </div>
      </section>

      {/* Troubleshooting */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">Troubleshooting</h2>
        <div className="mt-5 grid gap-4 md:grid-cols-3">
          <Card className="border-border bg-card">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold text-foreground">
                &quot;mws&quot; is not recognized
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Run{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
                  python -m mcp_win_stdio doctor --fix-path
                </code>{" "}
                and restart your terminal or IDE so Windows User PATH refreshes.
              </p>
            </CardContent>
          </Card>
          <Card className="border-border bg-card">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold text-foreground">
                Server shows [Not installed]
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Built-in servers are independently packaged. Install only what you need with{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
                  mws install &lt;server&gt;
                </code>
                .
              </p>
            </CardContent>
          </Card>
          <Card className="border-border bg-card">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm font-semibold text-foreground">
                Third-party server blocked remotely
              </CardTitle>
            </CardHeader>
            <CardContent>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Remote tunnels default to safe{" "}
                <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
                  read_only
                </code>{" "}
                mode, so unverified third-party capabilities stay blocked unless you explicitly opt
                in.
              </p>
            </CardContent>
          </Card>
        </div>
      </section>

      <div className="mt-14 flex flex-wrap items-center gap-3 border-t border-border pt-8">
        <Link
          href="/docs/cli"
          className={cn(
            buttonVariants({ size: "default" }),
            "gap-2 bg-sky-600 text-white hover:bg-sky-500"
          )}
        >
          Explore mws Commands
          <ArrowRight className="h-4 w-4" />
        </Link>
        <Link
          href="/docs/servers"
          className={cn(buttonVariants({ variant: "outline" }), "text-foreground")}
        >
          Browse Built-in Servers
        </Link>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/docs/tunnel-and-remote-access.md`}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(buttonVariants({ variant: "ghost", size: "sm" }), "text-foreground")}
        >
          Remote Tunnel Guide
        </a>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/docs/project_auto_config_guide.md`}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(buttonVariants({ variant: "ghost", size: "sm" }), "text-foreground")}
        >
          Auto-Config Guide
        </a>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/CHANGELOG.md`}
          target="_blank"
          rel="noopener noreferrer"
          className={cn(buttonVariants({ variant: "ghost", size: "sm" }), "text-foreground")}
        >
          Changelog
        </a>
      </div>
    </div>
  );
}
