"use client";

import { useState } from "react";
import { FolderTree, Terminal } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { CLI_COMMANDS } from "@/data/mws";

const CLIENT_TABS = [
  {
    id: "copilot",
    label: "VS Code / Copilot",
    cmd: "mws guide copilot",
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
    label: "Claude Desktop",
    cmd: "mws guide claude",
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
          Documentation &amp; Setup
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
          Getting Started &amp; CLI Reference
        </h1>
        <p className="mt-4 text-base leading-relaxed text-slate-400">
          <code className="text-sky-300">mws</code> follows a non-invasive philosophy: it prints
          client configuration guidance via <code className="text-slate-200">mws guide</code>{" "}
          instead of silently modifying your IDE or desktop client files.
        </p>
      </div>

      {/* Step 1: Install */}
      <section className="mt-12 space-y-5">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          1. Install mcp-win-stdio
        </h2>
        <p className="text-sm text-slate-400">
          Requires Python 3.11+ (Windows 10/11 primary target; selected servers such as Terminal
          also support POSIX shells).
        </p>
        <div className="grid gap-4 md:grid-cols-2">
          <CodeBlock
            label="Core + Selected Servers"
            language="powershell"
            code={`pip install mcp-win-stdio mcp-win-stdio-explorer mcp-win-stdio-git`}
          />
          <CodeBlock
            label="Full Built-in Suite (11 servers)"
            language="powershell"
            code={`pip install "mcp-win-stdio[all]"`}
          />
        </div>
        <CodeBlock
          label="Verify Environment & PATH"
          language="powershell"
          code={`mws doctor
mws doctor --fix-path
mws status`}
        />
      </section>

      {/* Step 2: Connect client */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          2. Connect Your AI Client
        </h2>
        <p className="mt-2 text-sm text-slate-400">
          Run <code className="text-sky-300">mws guide &lt;client&gt;</code> for exact paths and
          copy-paste instructions tailored to your environment.
        </p>

        <div className="mt-6 flex flex-wrap gap-2">
          {CLIENT_TABS.map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveTab(tab.id)}
              className={`rounded-lg px-3.5 py-2 text-xs font-medium transition ${
                activeTab === tab.id
                  ? "bg-sky-500 text-slate-950"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        <div className="mt-4 grid gap-4 md:grid-cols-2">
          <CodeBlock
            label={`Generate Guide (${current.label})`}
            language="powershell"
            code={current.cmd}
          />
          <CodeBlock
            label={`Example MCP Config (${current.label})`}
            language="json"
            code={current.snippet}
          />
        </div>
      </section>

      {/* Step 3: CLI Reference */}
      <section className="mt-16">
        <div className="flex items-center gap-2">
          <Terminal className="h-5 w-5 text-sky-400" />
          <h2 className="text-2xl font-bold tracking-tight text-slate-100">
            CLI Command Reference
          </h2>
        </div>
        <div className="mt-6 overflow-x-auto rounded-xl border border-slate-800 bg-[#050811]">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-slate-800 bg-slate-900/60 text-xs uppercase tracking-wider text-slate-400">
                <th className="px-4 py-3 font-semibold">Command</th>
                <th className="px-4 py-3 font-semibold">Purpose</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/70">
              {CLI_COMMANDS.map((item) => (
                <tr key={item.command} className="hover:bg-slate-900/40">
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-sky-300">
                    {item.command}
                  </td>
                  <td className="px-4 py-3 text-xs leading-relaxed text-slate-300">
                    {item.purpose}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Update & Uninstall */}
      <section className="mt-16 grid gap-6 md:grid-cols-2">
        <div className="card p-6">
          <h3 className="text-lg font-semibold text-slate-100">Updating Packages</h3>
          <p className="mt-1.5 text-xs text-slate-400">
            Upgrades packages from PyPI while preserving <code className="text-slate-200">~/.mcp-win-stdio/</code>,
            foreign server configs, MFA state, plugins, and <code className="text-slate-200">./.mws/</code>.
          </p>
          <div className="mt-4">
            <CodeBlock
              language="powershell"
              code={`mws update           # core only
mws update all       # core + installed servers
mws update terminal  # single server`}
            />
          </div>
        </div>

        <div className="card p-6">
          <h3 className="text-lg font-semibold text-slate-100">Uninstalling Packages</h3>
          <p className="mt-1.5 text-xs text-slate-400">
            Removes Python distributions cleanly. User and project config directories are never
            deleted automatically.
          </p>
          <div className="mt-4">
            <CodeBlock
              language="powershell"
              code={`mws uninstall terminal  # single server
mws uninstall all       # all server packages
mws uninstall self      # all mcp-win-stdio*`}
            />
          </div>
        </div>
      </section>

      {/* Configuration Layout */}
      <section className="mt-16">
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
├── foreign_mcp.json       # External stdio MCP server definitions (mcpServers format)
├── plugins\\               # Custom standalone Python MCP scripts
└── logs\\
    └── audit.jsonl        # Gateway audit logs

<project-root>\\.mws\\
└── reports\\
    └── engineering\\       # Paired Markdown & JSON evidence reports`}
          />
        </div>
      </section>

      {/* End-to-End Patterns */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-slate-100">
          Common End-to-End Workflows
        </h2>
        <div className="mt-6 grid gap-4 md:grid-cols-2">
          <div className="card p-5">
            <h3 className="text-sm font-semibold text-sky-300">Discover &amp; call a tool</h3>
            <ol className="mt-3 list-decimal space-y-1.5 pl-4 text-xs leading-relaxed text-slate-400">
              <li>Use <code className="text-slate-200">list_servers</code> or <code className="text-slate-200">search_tools</code>.</li>
              <li>Inspect exact live arguments with <code className="text-slate-200">describe_tool</code>.</li>
              <li>Invoke via <code className="text-slate-200">call_tool(server, tool, arguments)</code>.</li>
              <li>Gateway enforces policy/scope and lazily spawns or reuses the child process.</li>
            </ol>
          </div>
          <div className="card p-5">
            <h3 className="text-sm font-semibold text-emerald-300">Evidence-backed investigation</h3>
            <ol className="mt-3 list-decimal space-y-1.5 pl-4 text-xs leading-relaxed text-slate-400">
              <li>Submit the objective to <code className="text-slate-200">plan_engineering_task</code> (planning only).</li>
              <li>Review staged recommendations and safety boundaries.</li>
              <li>Run approved tool calls through normal gateway routing.</li>
              <li>Record evidence, findings, and test outcomes via <code className="text-slate-200">create_engineering_report</code>.</li>
            </ol>
          </div>
        </div>
      </section>
    </div>
  );
}
