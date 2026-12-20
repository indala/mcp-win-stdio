"use client";

import Link from "next/link";
import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, FolderTree } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { InstallTabs } from "@/components/InstallTabs";
import { SITE_INFO } from "@/data/mws";

const CLIENT_TABS = [
  {
    id: "copilot",
    label: "VS Code / Copilot",
    cmd: "mws guide copilot",
    paths: [
      "%APPDATA%\\Code\\User\\mcp.json (VS Code)",
      "%USERPROFILE%\\.copilot\\mcp-config.json (GitHub Copilot CLI)",
      "<workspace>\\.mcp.json",
    ],
    snippet: `{
  "servers": {
    "mws": {
      "type": "stdio",
      "command": "mws",
      "args": ["server"]
    }
  }
}`,
  },
  {
    id: "claude",
    label: "Claude Desktop & Code",
    cmd: "mws guide claude",
    paths: [
      "%APPDATA%\\Claude\\claude_desktop_config.json (Claude Desktop)",
      "%USERPROFILE%\\.claude.json (Claude Code CLI)",
    ],
    snippet: `{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}`,
  },
  {
    id: "cursor",
    label: "Cursor / Windsurf",
    cmd: "mws guide cursor",
    paths: [
      "%APPDATA%\\Cursor\\User\\mcp.json (Cursor)",
      "%USERPROFILE%\\.codeium\\windsurf\\mcp_config.json (Windsurf)",
    ],
    snippet: `{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}`,
  },
  {
    id: "gemini",
    label: "Gemini / Kiro / CLI",
    cmd: "mws guide gemini",
    paths: [
      "%USERPROFILE%\\.gemini\\config\\mcp_config.json (Gemini / Antigravity)",
      "%APPDATA%\\Kiro\\mcp.json (Kiro IDE)",
      "%USERPROFILE%\\.opencode\\mcp.json (OpenCode)",
      "%USERPROFILE%\\.codex\\config.toml (ChatGPT / Codex)",
    ],
    snippet: `{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}`,
  },
];

export default function DocsPage() {
  const [activeTab, setActiveTab] = useState(CLIENT_TABS[0].id);
  const current = CLIENT_TABS.find((t) => t.id === activeTab) ?? CLIENT_TABS[0];

  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider text-sky-400">
          Get Started
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
          Up and running in 3 simple steps
        </h1>
        <p className="mt-4 text-base leading-relaxed text-slate-300">
          <code className="text-sky-300">mws</code> never edits your AI app&apos;s config files
          behind your back. Install once, check your environment, and paste one short snippet into
          the assistant you already use.
        </p>
      </div>

      {/* Step 1: Install */}
      <section className="mt-12 space-y-5">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          1. Install <code className="text-sky-300">mcp-win-stdio</code>
        </h2>
        <p className="text-sm text-slate-300">
          You need <strong className="text-slate-100">Windows 10 or 11</strong> (some servers
          like Terminal also work on macOS/Linux) and{" "}
          <strong className="text-slate-100">Python 3.11+</strong>.
        </p>
        <InstallTabs />
      </section>

      {/* Step 2: Check */}
      <section className="mt-14 space-y-4">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          2. Check your environment
        </h2>
        <p className="text-sm text-slate-300">
          Run a quick health check to make sure <code className="text-sky-300">mws</code> is on
          your PATH and see which built-in servers are ready.
        </p>
        <CodeBlock
          label="Run Diagnostics"
          language="powershell"
          code={`mws doctor
mws doctor --fix-path
mws status`}
        />
      </section>

      {/* Step 3: Connect client */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          3. Connect your AI assistant
        </h2>
        <p className="mt-2 text-sm text-slate-300">
          Run <code className="text-sky-300">mws guide &lt;client&gt;</code> for exact config file
          paths and tailored copy-paste instructions.
        </p>

        <div className="mt-6 flex flex-wrap gap-2" role="tablist" aria-label="AI client configuration">
          {CLIENT_TABS.map((tab) => {
            const isActive = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActiveTab(tab.id)}
                className={`relative rounded-lg px-3.5 py-2 text-xs font-medium transition-colors ${
                  isActive
                    ? "text-white"
                    : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
                }`}
              >
                {isActive && (
                  <motion.span
                    layoutId="docs-client-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-lg bg-sky-500 shadow-sm shadow-sky-500/25"
                  />
                )}
                <span className="relative z-10">{tab.label}</span>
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
              <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-4">
                <p className="font-mono text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                  Config File Locations (Windows)
                </p>
                <ul className="mt-2 space-y-1.5 font-mono text-[11px] text-slate-300">
                  {current.paths.map((p) => (
                    <li key={p} className="break-all">
                      • {p}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
            <CodeBlock
              label={`Client Config Snippet (${current.label})`}
              language="json"
              code={current.snippet}
            />
          </motion.div>
        </AnimatePresence>
        <p className="mt-3 text-xs leading-relaxed text-slate-400">
          If your desktop AI app can&apos;t find <code className="text-slate-200">mws</code> on PATH,
          run <code className="text-sky-300">{current.cmd}</code> to print a copy-paste snippet with
          your exact full <code className="text-slate-200">python.exe</code> path.
        </p>
      </section>

      {/* Configuration Layout */}
      <section className="mt-14">
        <div className="flex items-center gap-2">
          <FolderTree className="h-5 w-5 text-emerald-400" />
          <h2 className="text-2xl font-bold tracking-tight text-slate-100">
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
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">Troubleshooting</h2>
        <div className="mt-5 grid gap-4 md:grid-cols-3">
          <div className="card p-5">
            <h3 className="text-sm font-semibold text-slate-100">
              &quot;mws&quot; is not recognized
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              Run <code className="text-slate-200">python -m mcp_win_stdio doctor --fix-path</code>{" "}
              and restart your terminal or IDE so Windows User PATH refreshes.
            </p>
          </div>
          <div className="card p-5">
            <h3 className="text-sm font-semibold text-slate-100">
              Server shows [Not installed]
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              Built-in servers are independently packaged. Install only what you need with{" "}
              <code className="text-slate-200">mws install &lt;server&gt;</code>.
            </p>
          </div>
          <div className="card p-5">
            <h3 className="text-sm font-semibold text-slate-100">
              Third-party server blocked remotely
            </h3>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">
              Remote tunnels default to safe <code className="text-slate-200">read_only</code> mode,
              so unverified third-party capabilities stay blocked unless you explicitly opt in.
            </p>
          </div>
        </div>
      </section>

      <div className="mt-14 flex flex-wrap items-center gap-3 border-t border-slate-800 pt-8">
        <Link
          href="/cli"
          className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-4 py-2.5 text-sm font-semibold text-slate-950 transition hover:bg-sky-400"
        >
          Explore mws Commands
          <ArrowRight className="h-4 w-4" />
        </Link>
        <Link
          href="/servers"
          className="inline-flex items-center gap-2 rounded-xl border border-slate-700 px-4 py-2.5 text-sm font-semibold text-slate-200 transition hover:border-sky-400/60"
        >
          Browse Built-in Servers
        </Link>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/docs/tunnel-and-remote-access.md`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-2 rounded-xl border border-slate-800 px-4 py-2.5 text-xs font-medium text-slate-400 transition hover:border-sky-400/50 hover:text-slate-200"
        >
          Remote Tunnel Guide
        </a>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/docs/project_auto_config_guide.md`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-2 rounded-xl border border-slate-800 px-4 py-2.5 text-xs font-medium text-slate-400 transition hover:border-sky-400/50 hover:text-slate-200"
        >
          Auto-Config Guide
        </a>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/CHANGELOG.md`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-2 rounded-xl border border-slate-800 px-4 py-2.5 text-xs font-medium text-slate-400 transition hover:border-sky-400/50 hover:text-slate-200"
        >
          Changelog
        </a>
      </div>
    </div>
  );
}
