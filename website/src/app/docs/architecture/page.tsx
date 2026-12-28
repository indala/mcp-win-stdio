import type { Metadata } from "next";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Cpu,
  FileCode2,
  Layers,
  Lock,
  Workflow,
} from "lucide-react";
import {
  CallLifecycleStrip,
  SystemArchitectureDiagram,
} from "@/components/ArchitectureDiagram";
import { InteractiveRequestFlow } from "@/components/InteractiveRequestFlow";
import { SectionReveal } from "@/components/MotionPrimitives";
import {
  ARCHITECTURAL_INVARIANTS,
  GATEWAY_META_TOOLS,
  SITE_INFO,
} from "@/data/mws";

export const metadata: Metadata = {
  title: "Architecture",
  description:
    "How mcp-win-stdio (MWS) works: single-gateway orchestration, on-demand discovery, separate child processes, session-scoped context, workflows, and engineering reports.",
  alternates: {
    canonical: "/docs/architecture",
  },
};

export default function ArchitecturePage() {
  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      {/* Header */}
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider text-accent-text">
          Architecture
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          MWS Architecture Guide
        </h1>
        <p className="mt-4 text-base leading-relaxed text-muted-foreground">
          MWS separates <strong className="text-foreground">client-facing gateway orchestration</strong>{" "}
          from <strong className="text-foreground">child-server capability execution</strong>. An MCP
          client connects to one gateway (<code className="text-accent-text">mws server</code>), which
          discovers capabilities, exposes a compact set of meta-tools, and starts the selected built-in or
          foreign MCP server only when needed.
        </p>
      </div>

      {/* Important boundary note */}
      <div className="mt-8 rounded-xl border border-warning/30 bg-warning/5 p-4 sm:p-5">
        <div className="flex items-start gap-3">
          <AlertTriangle className="mt-0.5 h-5 w-5 shrink-0 text-warning" />
          <div className="text-sm leading-relaxed text-foreground">
            <strong className="text-warning">Orchestration boundary, not a kernel sandbox.</strong>{" "}
            When write-capable tools are enabled, child processes operate with the host user&apos;s
            OS privileges. Gateway permission modes and scope filters constrain which MCP operations
            are exposed; they do not virtualize operating-system permissions.
          </div>
        </div>
      </div>

      {/* System Diagram */}
      <SectionReveal className="mt-12">
        <SystemArchitectureDiagram />
      </SectionReveal>

      {/* Main Architectural Properties */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          Core Architectural Properties
        </h2>
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {[
            {
              icon: Layers,
              title: "One connection, many servers",
              desc: "Clients connect to the single MWS gateway instead of configuring every child server separately.",
            },
            {
              icon: Cpu,
              title: "On-demand discovery & startup",
              desc: "Schemas are searched and inspected lazily; child servers spawn only on first use and are pooled.",
            },
            {
              icon: FileCode2,
              title: "Independent packages & processes",
              desc: "Each built-in server is separately packaged and can run standalone with mws run <server>.",
            },
            {
              icon: Lock,
              title: "Session-scoped context",
              desc: "Active DB connections, SSH hosts, workspaces, and workbooks bind to a trusted transport session.",
            },
            {
              icon: Workflow,
              title: "Explicit operational limits",
              desc: "Permission ceilings, scope filters, timeouts, concurrency limits, and output redaction bound behavior.",
            },
            {
              icon: CheckCircle2,
              title: "Local-first transport",
              desc: "mws server uses stdio with no open network listener. Remote access requires explicit mws tunnel mode.",
            },
          ].map((prop) => {
            const Icon = prop.icon;
            return (
              <div key={prop.title} className="card p-5">
                <Icon className="h-5 w-5 text-accent-text" />
                <h3 className="mt-3 text-sm font-semibold text-foreground">{prop.title}</h3>
                <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">{prop.desc}</p>
              </div>
            );
          })}
        </div>
      </section>

      {/* Call Lifecycle */}
      <section className="mt-16 space-y-6">
        <div>
          <h2 className="text-2xl font-bold tracking-tight text-foreground">
            How a Request Flows Through MWS
          </h2>
          <p className="mt-2 max-w-3xl text-sm leading-relaxed text-foreground">
            Every registered gateway operation checks invocation-time policy in{" "}
            <code className="text-foreground">core/gateway_authorization.py</code> before running.
            Missing policies, permission modes, or trusted session identity fail closed.
          </p>
        </div>
        <InteractiveRequestFlow />
        <CallLifecycleStrip />
      </section>

      {/* Runtime Subsystems */}
      <section className="mt-16 grid gap-6 md:grid-cols-2">
        <div className="card p-6">
          <h3 className="text-lg font-semibold text-foreground">
            Child Process Pool &amp; Supervision
          </h3>
          <ul className="mt-4 space-y-2.5 text-sm leading-relaxed text-muted-foreground">
            <li>• Child processes start on demand and are reused across subsequent calls.</li>
            <li>• Active process leases prevent idle reaping while an operation is running.</li>
            <li>• Lifecycle generations prevent late startups from registering after shutdown begins.</li>
            <li>• Windows cleanup uses Job Objects where available so child trees terminate cleanly.</li>
            <li>• Foreign MCP servers run behind the same routing and policy boundary.</li>
          </ul>
        </div>

        <div className="card p-6">
          <h3 className="text-lg font-semibold text-foreground">
            Parallel Execution &amp; Workflows
          </h3>
          <ul className="mt-4 space-y-2.5 text-sm leading-relaxed text-muted-foreground">
            <li>
              • <code className="text-accent-text">parallel_execute</code> runs bounded batches of up to{" "}
              {SITE_INFO.maxParallelCalls} calls with dependency ordering.
            </li>
            <li>• Independent calls to different servers can overlap concurrently.</li>
            <li>• Same-server calls overlap only for tools explicitly audited as parallel-safe.</li>
            <li>• Unknown tools stay serialized; soft failures return <code className="text-foreground">isError: true</code> so dependents halt.</li>
            <li>• Saved workflows preflight-validate and honor active permission and scope rules.</li>
          </ul>
        </div>

        <div className="card p-6">
          <h3 className="text-lg font-semibold text-foreground">
            Session Context &amp; Artifacts
          </h3>
          <ul className="mt-4 space-y-2.5 text-sm leading-relaxed text-muted-foreground">
            <li>• Identity is derived from trusted transport state—never caller-supplied session IDs.</li>
            <li>• Tracks active DB connection, SSH host, workspace, workbook, and shell environment.</li>
            <li>• Artifacts are atomic JSON files with 128-bit random handles.</li>
            <li>• <code className="text-accent-text">read_artifact</code> verifies stored principal and session ownership before reading.</li>
          </ul>
        </div>

        <div className="card p-6">
          <h3 className="text-lg font-semibold text-foreground">
            Engineering Planning &amp; Reports
          </h3>
          <ul className="mt-4 space-y-2.5 text-sm leading-relaxed text-muted-foreground">
            <li>
              • <code className="text-accent-text">plan_engineering_task</code> maps an objective to staged,
              capability-aware recommendations. Planning only—never executes tools.
            </li>
            <li>
              • Returns <code className="text-foreground">needs_clarification</code> when intent is ambiguous.
            </li>
            <li>
              • <code className="text-accent-text">create_engineering_report</code> validates project-relative
              paths and line ranges, linking findings to evidence IDs.
            </li>
            <li>• Writes paired Markdown and JSON artifacts under <code className="text-foreground">.mws/reports/engineering/</code>.</li>
          </ul>
        </div>
      </section>

      {/* Gateway Meta-tools Table */}
      <SectionReveal className="mt-16">
        <section id="meta-tools" className="scroll-mt-24">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 className="text-2xl font-bold tracking-tight text-foreground">
              Gateway API: Meta-Tools
            </h2>
            <p className="mt-1.5 text-sm text-muted-foreground">
              A small, stable surface exposed at startup. Child-server tools are invoked through{" "}
              <code className="text-accent-text">call_tool</code>,{" "}
              <code className="text-accent-text">parallel_execute</code>, or saved workflows.
            </p>
          </div>
          <Link
            href="/docs/cli#runtime-entrypoints"
            className="inline-flex items-center gap-1 text-sm font-medium text-accent-text hover:text-accent-text"
          >
            Gateway entrypoints
            <ArrowRight className="h-4 w-4" />
          </Link>
        </div>

        <div className="mt-6 overflow-x-auto rounded-xl border border-border bg-card">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-border bg-muted/60 text-xs uppercase tracking-wider text-muted-foreground">
                <th className="px-4 py-3 font-semibold">Tool</th>
                <th className="px-4 py-3 font-semibold">Category</th>
                <th className="px-4 py-3 font-semibold">Role</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {GATEWAY_META_TOOLS.map((tool) => (
                <tr key={tool.name} className="transition hover:bg-muted/40">
                  <td className="whitespace-nowrap px-4 py-3 font-mono text-xs text-accent-text">
                    {tool.name}
                  </td>
                  <td className="whitespace-nowrap px-4 py-3 text-xs text-muted-foreground">
                    {tool.category}
                  </td>
                  <td className="px-4 py-3 text-xs leading-relaxed text-foreground">
                    {tool.role}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      </SectionReveal>

      {/* Architectural Invariants */}
      <section className="mt-16">
        <h2 className="text-2xl font-bold tracking-tight text-foreground">
          Architectural Invariants
        </h2>
        <p className="mt-2 text-sm text-muted-foreground">
          Design guarantees that changes to MWS are expected to preserve:
        </p>
        <div className="mt-6 grid gap-3 sm:grid-cols-2">
          {ARCHITECTURAL_INVARIANTS.map((inv) => (
            <div
              key={inv}
              className="flex items-start gap-2.5 rounded-xl border border-border bg-muted/40 p-4"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
              <p className="text-xs leading-relaxed text-foreground">{inv}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Next links */}
      <div className="mt-16 flex flex-wrap gap-3 border-t border-border pt-8">
        <Link
          href="/docs/servers"
          className="inline-flex items-center gap-2 rounded-xl bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground transition hover:bg-primary"
        >
          Browse Built-in Servers
          <ArrowRight className="h-4 w-4" />
        </Link>
        <Link
          href="/docs/security"
          className="inline-flex items-center gap-2 rounded-xl border border-border bg-muted/60 px-4 py-2.5 text-sm font-semibold text-foreground transition hover:border-accent-text/60"
        >
          Security &amp; Remote Access
        </Link>
        <a
          href={`${SITE_INFO.githubUrl}/blob/main/docs/architecture.md`}
          target="_blank"
          rel="noopener noreferrer"
          className="inline-flex items-center gap-2 rounded-xl border border-border px-4 py-2.5 text-sm font-medium text-muted-foreground transition hover:text-foreground"
        >
          View source on GitHub
        </a>
      </div>
    </div>
  );
}
