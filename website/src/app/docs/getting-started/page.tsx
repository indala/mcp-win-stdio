"use client";

import Link from "next/link";
import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, CheckCircle2, FolderTree } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { InstallTabs } from "@/components/InstallTabs";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { SITE_INFO } from "@/data/mws";
import { cn } from "@/lib/utils";

type ClientConfig = {
  id: string;
  label: string;
  format: "json" | "toml";
  cmd: string;
  file: string;
  altFile?: string;
  snippet: string;
  tip: string;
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

const TOML_SNIPPET = `[mcp_servers.mws]
command = "mws"
args = ["server"]`;

const CLIENT_TABS: ClientConfig[] = [
  {
    id: "vscode",
    label: "VS Code",
    format: "json",
    cmd: "mws guide vscode",
    file: "%APPDATA%\\Code\\User\\mcp.json",
    altFile: "<workspace>\\.vscode\\mcp.json",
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
    tip: "Merge the \"mws\" entry into \"servers\", then reload the VS Code window.",
  },
  {
    id: "copilot",
    label: "GitHub Copilot CLI",
    format: "json",
    cmd: "mws guide copilot",
    file: "%USERPROFILE%\\.copilot\\mcp-config.json",
    altFile: "<workspace>\\.mcp.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then start a new Copilot CLI session.",
  },
  {
    id: "claude",
    label: "Claude Desktop",
    format: "json",
    cmd: "mws guide claude",
    file: "%APPDATA%\\Claude\\claude_desktop_config.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then fully quit and restart Claude Desktop.",
  },
  {
    id: "claude-code",
    label: "Claude Code",
    format: "json",
    cmd: "mws guide claude-code",
    file: "%USERPROFILE%\\.claude.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Or run claude mcp add mws mws server, then restart your Claude Code session.",
  },
  {
    id: "codex",
    label: "Codex",
    format: "toml",
    cmd: "mws guide codex",
    file: "%USERPROFILE%\\.codex\\config.toml",
    altFile: "<workspace>\\.codex\\config.toml",
    snippet: TOML_SNIPPET,
    tip: "Append the TOML table (not JSON), then verify with codex mcp list.",
  },
  {
    id: "chatgpt-desktop",
    label: "ChatGPT Desktop",
    format: "toml",
    cmd: "mws guide codex",
    file: "%USERPROFILE%\\.codex\\config.toml",
    snippet: TOML_SNIPPET,
    tip: "Or add a STDIO server in Settings → MCP servers with command mws and args server, then restart.",
  },
  {
    id: "gemini",
    label: "Gemini / Antigravity",
    format: "json",
    cmd: "mws guide gemini",
    file: "%USERPROFILE%\\.gemini\\config\\mcp_config.json",
    altFile: "<workspace>\\.agents\\mcp_config.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then restart Gemini / Antigravity.",
  },
  {
    id: "cursor",
    label: "Cursor",
    format: "json",
    cmd: "mws guide cursor",
    file: "%APPDATA%\\Cursor\\User\\mcp.json",
    altFile: "<workspace>\\.cursor\\mcp.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then reload Cursor.",
  },
  {
    id: "windsurf",
    label: "Windsurf",
    format: "json",
    cmd: "mws guide windsurf",
    file: "%USERPROFILE%\\.codeium\\windsurf\\mcp_config.json",
    altFile: "<workspace>\\.mcp.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then reload Windsurf.",
  },
  {
    id: "kiro",
    label: "Kiro",
    format: "json",
    cmd: "mws guide kiro",
    file: "%APPDATA%\\Kiro\\mcp.json",
    altFile: "<workspace>\\.kiro\\mcp.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then restart Kiro.",
  },
  {
    id: "opencode",
    label: "OpenCode",
    format: "json",
    cmd: "mws guide opencode",
    file: "%USERPROFILE%\\.opencode\\mcp.json",
    altFile: "<workspace>\\.opencode\\mcp.json",
    snippet: JSON_MCP_SERVERS_SNIPPET,
    tip: "Merge the \"mws\" entry into \"mcpServers\", then restart your OpenCode session.",
  },
];

export default function DocsPage() {
  const [activeTab, setActiveTab] = useState(CLIENT_TABS[0].id);
  const current = CLIENT_TABS.find((t) => t.id === activeTab) ?? CLIENT_TABS[0];

  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs font-semibold uppercase tracking-wider text-accent-text ">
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
          <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-xl text-accent-text ">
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
          Pick your app, copy the snippet, paste it into the file shown, then restart the app.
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
                    ? "text-primary-foreground"
                    : "border border-border bg-card text-muted-foreground hover:border-accent-text/40 hover:text-foreground"
                )}
              >
                {isActive && (
                  <motion.span
                    layoutId="docs-client-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-lg bg-primary shadow-sm"
                  />
                )}
                <span className="relative z-10 inline-flex items-center gap-1.5">
                  {tab.label}
                  {tab.format === "toml" && (
                    <span
                      className={cn(
                        "rounded px-1 font-mono text-[9px] uppercase",
                        isActive ? "bg-white/20 text-primary-foreground" : "bg-muted text-foreground"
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
            className="mt-4 space-y-3"
          >
            <CodeBlock
              label={`${current.label} · ${current.format.toUpperCase()}`}
              language={current.format}
              code={current.snippet}
            />
            <Card className="border-border bg-card">
              <CardContent className="space-y-2 pt-4 text-xs">
                <p className="text-muted-foreground">
                  <span className="font-semibold text-foreground">Paste into:</span>{" "}
                  <code className="break-all rounded bg-muted px-1.5 py-0.5 font-mono text-foreground">
                    {current.file}
                  </code>
                  {current.altFile && (
                    <>
                      {" "}
                      <span className="text-muted-foreground">(or project:</span>{" "}
                      <code className="break-all rounded bg-muted px-1.5 py-0.5 font-mono text-foreground">
                        {current.altFile}
                      </code>
                      <span className="text-muted-foreground">)</span>
                    </>
                  )}
                </p>
                <p className="text-muted-foreground">{current.tip}</p>
              </CardContent>
            </Card>
          </motion.div>
        </AnimatePresence>
        <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
          Not working? Run{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-accent-text ">
            {current.cmd}
          </code>{" "}
          to print a snippet with your exact full{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">python.exe</code>{" "}
          path.
        </p>

        <Card className="mt-6 border-accent-text/30 bg-accent-text/5">
          <CardContent className="flex items-start gap-3 pt-5 text-sm">
            <CheckCircle2
              aria-hidden="true"
              className="mt-0.5 h-4 w-4 shrink-0 text-accent-text "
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
          <FolderTree className="h-5 w-5 text-success " />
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
            "gap-2 bg-primary text-primary-foreground hover:bg-primary"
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
