import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, Cpu, Terminal } from "lucide-react";
import { CLI_COMMANDS, CLI_GROUPS, RUNTIME_ENTRYPOINTS } from "@/data/cli";
import { CodeBlock } from "@/components/CodeBlock";
import { InteractiveCliPreview } from "@/components/InteractiveCliPreview";

export const metadata: Metadata = {
  title: "CLI Reference",
  description:
    "Reference for all 12 user-facing mws management commands (guide, doctor, status, list, config, install, update, uninstall, workflow, hub, tunnel, mcp) plus gateway runtime entrypoints.",
  alternates: {
    canonical: "/docs/cli",
  },
};

export default function CliIndexPage() {
  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider" style={{ color: "var(--accent-text)" }}>
          mws Command Line
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          Everyday Commands
        </h1>
        <p className="mt-4 text-base leading-relaxed text-muted-foreground">
          Manage your AI connections, profiles, built-in servers, workflows, and remote access
          from one short <code className="font-mono" style={{ color: "var(--accent-text)" }}>mws</code> command (or{" "}
          <code className="font-mono" style={{ color: "var(--accent-text)" }}>mcp-win-stdio</code>; check installed version with{" "}
          <code className="font-mono" style={{ color: "var(--accent-text)" }}>mws --version</code> / <code className="font-mono" style={{ color: "var(--accent-text)" }}>-v</code>).
          Click any command for copy-paste examples, options, and safety notes.
        </p>
      </div>

      {/* Interactive menu selector preview */}
      <section className="mt-12">
        <InteractiveCliPreview />
      </section>

      {/* Grouped management commands */}
      <div className="mt-16 space-y-12">
        {CLI_GROUPS.map((group) => {
          const cmds = CLI_COMMANDS.filter((c) => c.group === group);
          return (
            <section key={group}>
              <h2 className="mb-4 font-mono text-xs font-semibold uppercase tracking-wider" style={{ color: "var(--accent-text)" }}>
                {group}
              </h2>
              <div className="grid gap-4 sm:grid-cols-2">
                {cmds.map((cmd) => (
                  <Link
                    key={cmd.slug}
                    href={`/docs/cli/${cmd.slug}`}
                    className="card card-hover group flex min-w-0 flex-col justify-between p-5"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2">
                          <Terminal className="h-4 w-4" style={{ color: "var(--accent-text)" }} />
                          <code className="font-mono text-base font-semibold text-foreground">
                            mws {cmd.name}
                          </code>
                          {cmd.aliases && (
                            <span className="rounded bg-muted px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                              alias: {cmd.aliases.join(", ")}
                            </span>
                          )}
                        </div>
                        <ArrowRight className="h-4 w-4 text-muted-foreground transition group-hover:translate-x-0.5 group-hover:text-foreground" />
                      </div>
                      <p className="mt-2.5 text-xs leading-relaxed text-muted-foreground">
                        {cmd.tagline}
                      </p>
                    </div>
                    <code className="mt-4 block truncate rounded-lg bg-muted px-3 py-1.5 font-mono text-[11px] text-muted-foreground">
                      {cmd.usage}
                    </code>
                  </Link>
                ))}
              </div>
            </section>
          );
        })}
      </div>

      {/* Separate Gateway Runtime & Entrypoints section */}
      <section
        id="runtime-entrypoints"
        className="mt-20 scroll-mt-24 rounded-2xl border border-border bg-card p-6 sm:p-8"
      >
        <div className="flex items-center gap-2" style={{ color: "var(--amber-text)" }}>
          <Cpu className="h-5 w-5" />
          <span className="font-mono text-xs uppercase tracking-wider">
            Separate from Interactive Commands
          </span>
        </div>
        <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground">
          Gateway Runtime &amp; Entrypoints
        </h2>
        <p className="mt-2 max-w-3xl text-sm leading-relaxed text-muted-foreground">
          These two entrypoints are stdio transports launched by AI clients and MCP hosts—they are
          intentionally separated from the 12 interactive management commands above.
        </p>

        <div className="mt-6 grid gap-5 md:grid-cols-2">
          {RUNTIME_ENTRYPOINTS.map((ep) => (
            <div key={ep.command} className="min-w-0 rounded-xl border border-border bg-muted/40 p-5">
              <code className="font-mono text-sm font-semibold" style={{ color: "var(--accent-text)" }}>{ep.command}</code>
              <h3 className="mt-1 text-sm font-semibold text-foreground">{ep.title}</h3>
              <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{ep.role}</p>
              <p className="mt-2 text-[11px] text-muted-foreground">
                <strong className="text-foreground">Used by:</strong> {ep.usedBy}
              </p>
              <div className="mt-4">
                <CodeBlock label="MCP client config" language="json" code={ep.snippet} compact />
              </div>
              <p className="mt-3 text-[11px] text-muted-foreground">{ep.notes}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
