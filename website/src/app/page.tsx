import Link from "next/link";
import {
  ArrowRight,
  Cpu,
  ExternalLink,
  Layers,
  Lock,
  Plug,
  Server,
  ShieldCheck,
  Sparkles,
  Workflow,
  Zap,
} from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { SystemArchitectureDiagram } from "@/components/ArchitectureDiagram";
import { BUILTIN_SERVERS, SITE_INFO } from "@/data/mws";

const STATS = [
  { label: "Gateway Meta-Tools", value: `${SITE_INFO.totalMetaTools}` },
  { label: "Built-in MCP Packages", value: `${SITE_INFO.totalBuiltinServers}` },
  { label: "Documented Tools", value: `${SITE_INFO.totalBuiltinTools}` },
  { label: "Max Parallel Calls", value: `${SITE_INFO.maxParallelCalls}` },
];

const HIGHLIGHTS = [
  {
    icon: Layers,
    title: "Stop MCP Tool Bloat",
    body: "Expose 18 compact gateway meta-tools at startup instead of stuffing 243+ schemas into every LLM turn. Search and describe tools strictly on demand.",
  },
  {
    icon: Plug,
    title: "One Config Hub, Every Client",
    body: "Configure MWS once and point Claude, ChatGPT, Gemini, Cursor, Windsurf, Kiro, OpenCode, and GitHub Copilot at mws server.",
  },
  {
    icon: Cpu,
    title: "Lazy Pool & Clean Shutdown",
    body: "Child servers spawn only on first call, reuse pooled stdio processes with tracked leases, and terminate cleanly via Windows Job Objects.",
  },
  {
    icon: ShieldCheck,
    title: "Policy & Permission Ceilings",
    body: "Enforce read_only / read_write modes, allow/disallow scope filters, structured secret redaction, and fail-closed checks on third-party servers.",
  },
  {
    icon: Workflow,
    title: "Workflows & Parallel DAG",
    body: "Save reusable multi-step workflows and run up to 32 dependency-linked calls with parallel_execute while respecting per-tool safety contracts.",
  },
  {
    icon: Lock,
    title: "Local-First, Tunnel When Needed",
    body: "Runs over local stdio with zero open network listeners by default. Opt in to remote access via mws tunnel with OAuth 2.0 PKCE & TOTP MFA.",
  },
];

export default function HomePage() {
  return (
    <div className="relative">
      {/* Hero */}
      <section className="relative overflow-hidden border-b border-slate-800/80">
        <div className="glow-top pointer-events-none absolute inset-0" />
        <div className="bg-grid pointer-events-none absolute inset-0 opacity-60" />
        <div className="relative mx-auto max-w-7xl px-4 pb-20 pt-16 sm:px-6 sm:pb-24 sm:pt-24 lg:px-8">
          <div className="mx-auto max-w-3xl text-center">
            <div className="inline-flex items-center gap-2 rounded-full border border-sky-500/30 bg-sky-500/10 px-3.5 py-1 text-xs font-medium text-sky-300">
              <Sparkles className="h-3.5 w-3.5" />
              <span>Open Source · MIT · Python {SITE_INFO.pythonVersion} · Windows 10/11</span>
            </div>

            <h1 className="mt-6 text-4xl font-bold tracking-tight text-slate-50 sm:text-6xl">
              One MCP Gateway for{" "}
              <span className="bg-gradient-to-r from-sky-400 via-cyan-300 to-emerald-400 bg-clip-text text-transparent">
                Every AI Client
              </span>
            </h1>

            <p className="mt-6 text-base leading-relaxed text-slate-400 sm:text-lg">
              <code className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-sm text-sky-300">
                mcp-win-stdio
              </code>{" "}
              (<strong className="font-semibold text-slate-200">mws</strong>) unifies{" "}
              {SITE_INFO.totalBuiltinServers} built-in MCP server packages ({SITE_INFO.totalBuiltinTools}{" "}
              tools) and your third-party stdio MCP servers behind one lightweight, on-demand gateway—cutting
              context bloat while keeping process lifecycle, session state, and permissions in one place.
            </p>

            <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
              <Link
                href="/docs"
                className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-5 py-3 text-sm font-semibold text-slate-950 transition hover:bg-sky-400"
              >
                Get Started
                <ArrowRight className="h-4 w-4" />
              </Link>
              <Link
                href="/architecture"
                className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-900/70 px-5 py-3 text-sm font-semibold text-slate-200 transition hover:border-sky-400/60 hover:text-white"
              >
                Explore Architecture
              </Link>
              <a
                href={SITE_INFO.githubUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-slate-800 px-4 py-3 text-sm font-medium text-slate-400 transition hover:border-slate-700 hover:text-slate-100"
              >
                GitHub
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            </div>
          </div>

          {/* Quick install box */}
          <div className="mx-auto mt-12 max-w-2xl">
            <CodeBlock
              label="Quick Start (PowerShell)"
              language="powershell"
              code={`pip install mcp-win-stdio mcp-win-stdio-explorer
mws doctor
mws guide copilot`}
            />
            <p className="mt-3 text-center text-xs text-slate-500">
              Install the full suite with{" "}
              <code className="rounded bg-slate-900 px-1.5 py-0.5 font-mono text-slate-300">
                pip install &quot;mcp-win-stdio[all]&quot;
              </code>{" "}
              or pick only the server packages you need.
            </p>
          </div>

          {/* Key Stats */}
          <div className="mx-auto mt-14 grid max-w-4xl grid-cols-2 gap-3 sm:grid-cols-4">
            {STATS.map((stat) => (
              <div
                key={stat.label}
                className="rounded-xl border border-slate-800/90 bg-slate-900/50 px-4 py-4 text-center"
              >
                <div className="font-mono text-2xl font-bold text-slate-50 sm:text-3xl">
                  {stat.value}
                </div>
                <div className="mt-1 text-xs text-slate-400">{stat.label}</div>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* Why MWS */}
      <section className="mx-auto max-w-7xl px-4 py-20 sm:px-6 lg:px-8">
        <div className="max-w-2xl">
          <p className="font-mono text-xs uppercase tracking-wider text-sky-400">
            Why mcp-win-stdio
          </p>
          <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-100">
            Built to solve real MCP friction on Windows
          </h2>
          <p className="mt-3 text-slate-400">
            Connecting a dozen MCP servers directly to every AI IDE wastes context tokens, duplicates
            configs, and leaves orphan processes behind. MWS centralizes orchestration while keeping
            every child server cleanly isolated.
          </p>
        </div>

        <div className="mt-10 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
          {HIGHLIGHTS.map((item) => {
            const Icon = item.icon;
            return (
              <div key={item.title} className="card card-hover p-6">
                <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-sky-500/25 bg-sky-500/10 text-sky-400">
                  <Icon className="h-5 w-5" />
                </div>
                <h3 className="mt-4 text-base font-semibold text-slate-100">{item.title}</h3>
                <p className="mt-2 text-sm leading-relaxed text-slate-400">{item.body}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Architecture Preview */}
      <section className="border-y border-slate-800/80 bg-[#060912]">
        <div className="mx-auto max-w-7xl px-4 py-20 sm:px-6 lg:px-8">
          <div className="mb-8 flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
            <div className="max-w-2xl">
              <p className="font-mono text-xs uppercase tracking-wider text-emerald-400">
                Architecture
              </p>
              <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-100">
                Gateway orchestration, independent child processes
              </h2>
            </div>
            <Link
              href="/architecture"
              className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-400 transition hover:text-sky-300"
            >
              Read full architecture guide
              <ArrowRight className="h-4 w-4" />
            </Link>
          </div>

          <SystemArchitectureDiagram />
        </div>
      </section>

      {/* Built-in Servers Preview */}
      <section className="mx-auto max-w-7xl px-4 py-20 sm:px-6 lg:px-8">
        <div className="mb-8 flex flex-col justify-between gap-4 sm:flex-row sm:items-end">
          <div className="max-w-2xl">
            <p className="font-mono text-xs uppercase tracking-wider text-sky-400">
              Modular Suite
            </p>
            <h2 className="mt-2 text-3xl font-bold tracking-tight text-slate-100">
              11 independently packaged built-in servers
            </h2>
            <p className="mt-2 text-sm text-slate-400">
              Install only what you use. Every package works through the MWS gateway or standalone via{" "}
              <code className="rounded bg-slate-800/80 px-1.5 py-0.5 font-mono text-xs text-slate-200">
                mws run &lt;server&gt;
              </code>
              .
            </p>
          </div>
          <Link
            href="/servers"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-400 transition hover:text-sky-300"
          >
            Browse all servers &amp; 18 meta-tools
            <ArrowRight className="h-4 w-4" />
          </Link>
        </div>

        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {BUILTIN_SERVERS.map((srv) => (
            <Link
              key={srv.id}
              href={`/servers#${srv.id}`}
              className="card card-hover flex flex-col justify-between p-5"
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Server className="h-4 w-4 text-sky-400" />
                    <h3 className="font-semibold text-slate-100">{srv.name}</h3>
                  </div>
                  <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 font-mono text-[11px] text-sky-300">
                    {srv.tools} tools
                  </span>
                </div>
                <p className="mt-2.5 text-sm leading-relaxed text-slate-400">{srv.summary}</p>
              </div>
              <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                <code className="font-mono text-[11px] text-slate-500">{srv.pkg}</code>
                <span className="text-[11px] text-slate-400">{srv.category}</span>
              </div>
            </Link>
          ))}
        </div>
      </section>

      {/* Bottom CTA */}
      <section className="border-t border-slate-800/80 bg-[#050811]">
        <div className="mx-auto max-w-4xl px-4 py-20 text-center sm:px-6 lg:px-8">
          <div className="inline-flex h-12 w-12 items-center justify-center rounded-2xl border border-sky-500/30 bg-sky-500/10 text-sky-400">
            <Zap className="h-6 w-6" />
          </div>
          <h2 className="mt-5 text-3xl font-bold tracking-tight text-slate-100">
            Ready to simplify your MCP setup?
          </h2>
          <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-slate-400">
            Install from PyPI in seconds, verify with <code className="text-slate-200">mws doctor</code>,
            and generate clean configuration snippets for any supported AI client without touching
            your files unexpectedly.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/docs"
              className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-5 py-3 text-sm font-semibold text-slate-950 transition hover:bg-sky-400"
            >
              Read Setup Guide
              <ArrowRight className="h-4 w-4" />
            </Link>
            <a
              href={SITE_INFO.pypiUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-900/70 px-5 py-3 text-sm font-semibold text-slate-200 transition hover:border-sky-400/60"
            >
              View on PyPI
              <ExternalLink className="h-4 w-4" />
            </a>
          </div>
        </div>
      </section>
    </div>
  );
}
