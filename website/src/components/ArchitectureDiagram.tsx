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
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-accent-text ">
            System at a Glance
          </p>
          <h3 className="mt-1 text-lg font-semibold text-foreground">
            Client-facing gateway orchestration vs. child-server execution
          </h3>
        </div>
        <span className="rounded-full border border-success/30 bg-success/10 px-3 py-1 font-mono text-[11px] font-medium text-success ">
          local-first stdio
        </span>
      </div>

      {/* Layer 1: Clients */}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-border bg-muted/40 p-4">
          <div className="flex items-center gap-2 text-foreground">
            <Laptop className="h-4 w-4 text-accent-text " />
            <span className="text-sm font-semibold">Local AI Clients / IDEs / Agents</span>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Claude, ChatGPT, Gemini, Cursor, Windsurf, Kiro, OpenCode, GitHub Copilot
          </p>
          <div className="mt-3 flex items-center gap-2 font-mono text-[11px] font-medium text-accent-text ">
            <span>local stdio</span>
            <ArrowDown className="h-3.5 w-3.5" />
          </div>
        </div>

        <div className="rounded-xl border border-border bg-muted/40 p-4">
          <div className="flex items-center gap-2 text-foreground">
            <Globe className="h-4 w-4 text-success " />
            <span className="text-sm font-semibold">Remote Web MCP Clients</span>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            Explicit <code className="font-mono text-foreground">mws tunnel</code> mode with Bearer or OAuth 2.0 PKCE + TOTP MFA
          </p>
          <div className="mt-3 flex items-center gap-2 font-mono text-[11px] font-medium text-success ">
            <span>Streamable HTTP bridge</span>
            <ArrowDown className="h-3.5 w-3.5" />
          </div>
        </div>
      </div>

      {/* Layer 2 connector */}
      <div className="my-3 flex justify-center">
        <div className="flex items-center gap-2 rounded-full border border-accent-text/30 bg-accent-text/10 px-4 py-1 font-mono text-[11px] text-accent-text">
          <span>mws server · unified on-demand gateway</span>
        </div>
      </div>

      {/* Layer 2: Gateway Runtime */}
      <div className="rounded-xl border border-accent-text/35 bg-gradient-to-b from-accent-text/35 to-muted/50 p-4 sm:p-5">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-accent-text">
          <Layers className="h-4 w-4 text-accent-text" />
          <span>MWS Core Gateway Runtime</span>
        </div>

        <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg border border-border bg-muted/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Server className="h-3.5 w-3.5 text-accent-text" />
              On-Demand Discovery
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
              Finds the right server only when needed—keeps chats fast and avoids name conflicts.
            </p>
          </div>
          <div className="rounded-lg border border-border bg-muted/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <ShieldCheck className="h-3.5 w-3.5 text-success" />
              Policy &amp; Scope
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
              <code className="text-foreground">read_only</code> / <code className="text-foreground">read_write</code> ceilings, allow/disallow filters, redaction.
            </p>
          </div>
          <div className="rounded-lg border border-border bg-muted/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Lock className="h-3.5 w-3.5 text-warning" />
              Session Context
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
              Transport-derived session identity, active DB/SSH/workbook, artifacts.
            </p>
          </div>
          <div className="rounded-lg border border-border bg-muted/90 p-3">
            <div className="flex items-center gap-1.5 text-xs font-semibold text-foreground">
              <Workflow className="h-3.5 w-3.5 text-violet" />
              Orchestration
            </div>
            <p className="mt-1 text-[11px] leading-relaxed text-muted-foreground">
              Saved workflows, DAG <code className="text-foreground">parallel_execute</code> (≤32), planning &amp; reports.
            </p>
          </div>
        </div>

        {/* Pool strip */}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-border bg-muted/80 px-3.5 py-2.5">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <Cpu className="h-3.5 w-3.5 text-accent-text" />
            <span>On-Demand Child Processes</span>
          </div>
          <span className="font-mono text-[11px] text-muted-foreground">
            starts only on use · clean shutdown on Windows
          </span>
        </div>
      </div>

      {/* Connector */}
      <div className="my-3 flex items-center justify-center gap-2 font-mono text-[11px] text-muted-foreground">
        <ArrowDown className="h-3.5 w-3.5 text-accent-text" />
        <span>spawned lazily on first call over stdio</span>
        <ArrowDown className="h-3.5 w-3.5 text-success" />
      </div>

      {/* Layer 3: Child Servers */}
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-border bg-muted/50 p-4">
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-foreground">
              Built-in MCP Packages
            </span>
            <span className="font-mono text-[11px] text-accent-text">modular</span>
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
                className="rounded-md border border-border bg-muted px-2 py-0.5 font-mono text-[11px] text-foreground"
              >
                {srv}
              </span>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-border bg-muted/50 p-4">
          <div className="flex items-center justify-between">
            <span className="flex items-center gap-1.5 text-sm font-semibold text-foreground">
              <Plug className="h-4 w-4 text-success" />
              Foreign MCPs &amp; Plugins
            </span>
            <span className="font-mono text-[11px] text-success">extensible</span>
          </div>
          <p className="mt-2 text-xs leading-relaxed text-muted-foreground">
            Any user-configured stdio MCP server (<code className="text-foreground">npx</code>,{" "}
            <code className="text-foreground">uvx</code>, <code className="text-foreground">node</code>,{" "}
            <code className="text-foreground">python</code>) in{" "}
            <code className="text-foreground">foreign_mcp.json</code> plus custom Python scripts in{" "}
            <code className="text-foreground">plugins/</code>.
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
        <div key={step.num} className="relative rounded-xl border border-border bg-card p-4">
          <div className="flex items-center justify-between">
            <span className="font-mono text-xs font-semibold text-accent-text">{step.num}</span>
            {idx < steps.length - 1 && (
              <ArrowRight className="hidden h-4 w-4 text-muted-foreground md:block" />
            )}
          </div>
          <h4 className="mt-2 text-sm font-semibold text-foreground">{step.title}</h4>
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">{step.detail}</p>
        </div>
      ))}
    </div>
  );
}
