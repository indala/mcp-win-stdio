import {
  ArrowDown,
  ArrowRight,
  Cpu,
  Globe,
  Laptop,
  Layers,
  Lock,
  Plug,
  Server,
  ShieldCheck,
  Workflow,
} from "lucide-react";

export function SystemArchitectureDiagram() {
  return (
    <div className="rounded-2xl border border-border bg-card p-5 sm:p-8">
      <div className="mb-6 flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
            System at a Glance
          </p>
          <h3 className="mt-1 text-lg font-semibold text-foreground">
            Client-facing gateway orchestration vs. child-server execution
          </h3>
        </div>
        <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-3 py-1 font-mono text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
          local-first stdio
        </span>
      </div>

      {/* Layer 1: Clients */}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-border bg-muted/40 p-4">
          <div className="flex items-center gap-2 text-foreground">
            <Laptop className="h-4 w-4 text-sky-600 dark:text-sky-400" />
            <span className="text-sm font-semibold">Local AI Clients / IDEs / Agents</span>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Claude, ChatGPT, Gemini, Cursor, Windsurf, Kiro, OpenCode, GitHub Copilot
          </p>
          <div className="mt-3 flex items-center gap-2 font-mono text-[11px] font-medium text-sky-700 dark:text-sky-300">
            <span>local stdio</span>
            <ArrowDown className="h-3.5 w-3.5" />
          </div>
        </div>

        <div className="rounded-xl border border-border bg-muted/40 p-4">
          <div className="flex items-center gap-2 text-foreground">
            <Globe className="h-4 w-4 text-emerald-600 dark:text-emerald-400" />
            <span className="text-sm font-semibold">Remote Web MCP Clients</span>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Explicit <code className="font-mono text-foreground">mws tunnel</code> mode with Bearer or OAuth 2.0 PKCE + TOTP MFA
          </p>
          <div className="mt-3 flex items-center gap-2 font-mono text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
            <span>Streamable HTTP bridge</span>
            <ArrowDown className="h-3.5 w-3.5" />
          </div>
        </div>
      </div>

      {/* Layer 2 connector */}
      <div className="my-3 flex justify-center">
        <div className="flex items-center gap-2 rounded-full border border-sky-500/30 bg-sky-500/10 px-4 py-1 font-mono text-[11px] text-sky-300">
          <span>mws server · unified on-demand gateway</span>
        </div>
      </div>

      {/* Layer 2: Gateway Runtime */}
      <div className="rounded-xl border border-sky-500/35 bg-gradient-to-b from-sky-950/35 to-slate-900/50 p-4 sm:p-5">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-sky-200">
          <Layers className="h-4 w-4 text-sky-400" />
          <span>MWS Core Gateway Runtime</span>
        </div>

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg border border-slate-700/70 bg-[#070b14]/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <Server className="h-3.5 w-3.5 text-sky-400" />
              On-Demand Discovery
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
              Finds the right server only when needed—keeps chats fast and avoids name conflicts.
            </p>
          </div>
          <div className="rounded-lg border border-slate-700/70 bg-[#070b14]/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
              Policy &amp; Scope
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
              <code className="text-slate-300">read_only</code> / <code className="text-slate-300">read_write</code> ceilings, allow/disallow filters, redaction.
            </p>
          </div>
          <div className="rounded-lg border border-slate-700/70 bg-[#070b14]/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <Lock className="h-3.5 w-3.5 text-amber-400" />
              Session Context
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
              Transport-derived session identity, active DB/SSH/workbook, artifacts.
            </p>
          </div>
          <div className="rounded-lg border border-slate-700/70 bg-[#070b14]/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-200">
              <Workflow className="h-3.5 w-3.5 text-violet-400" />
              Orchestration
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-slate-400">
              Saved workflows, DAG <code className="text-slate-300">parallel_execute</code> (≤32), planning &amp; reports.
            </p>
          </div>
        </div>

        {/* Pool strip */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-700/80 bg-slate-900/80 px-3.5 py-2.5">
          <div className="flex items-center gap-2 text-xs font-medium text-slate-200">
            <Cpu className="h-3.5 w-3.5 text-sky-400" />
            <span>On-Demand Child Processes</span>
          </div>
          <span className="font-mono text-[11px] text-slate-400">
            starts only on use · clean shutdown on Windows
          </span>
        </div>
      </div>

      {/* Connector */}
      <div className="my-3 flex items-center justify-center gap-2 font-mono text-[11px] text-slate-400">
        <ArrowDown className="h-3.5 w-3.5 text-sky-400" />
        <span>spawned lazily on first call over stdio</span>
        <ArrowDown className="h-3.5 w-3.5 text-emerald-400" />
      </div>

      {/* Layer 3: Child Servers */}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-slate-700/80 bg-slate-900/50 p-4">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-100">
              Built-in MCP Packages
            </span>
            <span className="font-mono text-[11px] text-sky-300">modular</span>
          </div>
          <div className="mt-2.5 flex flex-wrap gap-1.5">
            {[
              "terminal",
              "git",
              "explorer",
              "excel",
              "word",
              "db",
              "ssh",
              "tsc",
              "rag",
              "excel-db",
              "arch",
            ].map((srv) => (
              <span
                key={srv}
                className="rounded-md border border-slate-700/80 bg-[#070b14] px-2 py-0.5 font-mono text-[11px] text-slate-300"
              >
                {srv}
              </span>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-slate-700/80 bg-slate-900/50 p-4">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-sm font-semibold text-slate-100">
              <Plug className="h-4 w-4 text-emerald-400" />
              Foreign MCPs &amp; Plugins
            </span>
            <span className="font-mono text-[11px] text-emerald-300">extensible</span>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-slate-400">
            Any user-configured stdio MCP server (<code className="text-slate-300">npx</code>,{" "}
            <code className="text-slate-300">uvx</code>, <code className="text-slate-300">node</code>,{" "}
            <code className="text-slate-300">python</code>) in{" "}
            <code className="text-slate-300">foreign_mcp.json</code> plus custom Python scripts in{" "}
            <code className="text-slate-300">plugins/</code>.
          </p>
        </div>
      </div>
    </div>
  );
}

export function CallLifecycleStrip() {
  const steps = [
    {
      num: "01",
      title: "Resolve Target",
      detail: "Catalog matches canonical server & tool metadata; rejects name collisions.",
    },
    {
      num: "02",
      title: "Authorize & Scope",
      detail: "Checks invocation-time policy, mode ceiling, scope filters & trusted session ID.",
    },
    {
      num: "03",
      title: "Acquire Process",
      detail: "Reuses a healthy pooled child or lazily spawns one with a tracked lease.",
    },
    {
      num: "04",
      title: "Execute & Normalize",
      detail: "Routes MCP request, normalizes content blocks, bounds size & redacts secrets.",
    },
  ];

  return (
    <div className="grid gap-3 md:grid-cols-4">
      {steps.map((step, idx) => (
        <div key={step.num} className="relative rounded-xl border border-slate-800 bg-[#050811] p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-xs font-semibold text-sky-400">{step.num}</span>
            {idx < steps.length - 1 && (
              <ArrowRight className="hidden h-4 w-4 text-slate-600 md:block" />
            )}
          </div>
          <h4 className="mt-2 text-sm font-semibold text-slate-100">{step.title}</h4>
          <p className="mt-1.5 text-xs leading-relaxed text-slate-400">{step.detail}</p>
        </div>
      ))}
    </div>
  );
}
