"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { motion } from "motion/react";
import { ArrowRight, Plug, Search, Server } from "lucide-react";
import { ALL_SERVERS, SERVER_DOMAINS, SERVER_META } from "@/data/servers";

export default function ServersPage() {
  const [query, setQuery] = useState("");
  const [domain, setDomain] = useState<string>("All");

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return ALL_SERVERS.filter((srv) => {
      const meta = SERVER_META[srv.slug];
      if (!meta) return false;
      if (domain !== "All" && meta.domain !== domain) return false;
      if (!q) return true;
      return (
        meta.name.toLowerCase().includes(q) ||
        srv.pkg.toLowerCase().includes(q) ||
        meta.shortDesc.toLowerCase().includes(q) ||
        srv.categories.some(
          (c) =>
            c.name.toLowerCase().includes(q) ||
            c.tools.some((t) => t.name.toLowerCase().includes(q))
        )
      );
    });
  }, [query, domain]);

  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider text-accent-text">
          What You Can Connect
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          Built-in &amp; Third-Party Servers
        </h1>
        <p className="mt-4 text-base leading-relaxed text-foreground">
          Pick only the built-in integrations you actually use—from Git and spreadsheets to
          databases and SSH—or plug in your own third-party MCP servers and Python scripts.
          Click any card to see example prompts and its full capability reference.
        </p>
      </div>

      {/* Unified Gateway (12th server) callout */}
      <div className="mt-10 flex flex-col items-start justify-between gap-4 rounded-2xl border border-accent-text/25 bg-accent-text/5 p-5 sm:flex-row sm:items-center">
        <div>
          <div className="flex items-center gap-2">
            <span className="rounded-full border border-accent-text/30 bg-accent-text/10 px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider text-accent-text">
              Unified Gateway
            </span>
            <h2 className="text-sm font-semibold text-foreground">
              mws server (Unified On-Demand Gateway)
            </h2>
          </div>
          <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
            <code className="text-accent-text">mws list</code> shows 12 servers total: the 11 modular
            child packages below plus this built-in gateway that discovers and routes them on demand.
          </p>
        </div>
        <Link
          href="/docs/architecture#meta-tools"
          className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-accent-text/30 bg-accent-text/10 px-3.5 py-2 text-xs font-semibold text-accent-text transition hover:bg-accent-text/20"
        >
          View meta-tools
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      {/* Filters */}
      <div className="mt-10 flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div className="relative w-full max-w-md">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            type="search"
            name="server-search"
            aria-label="Search servers, packages, or capabilities"
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search servers, packages, or capabilities…"
            className="w-full rounded-xl border border-border bg-card py-2.5 pl-10 pr-4 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-ring"
          />
        </div>

        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Filter by domain">
          {["All", ...SERVER_DOMAINS].map((d) => {
            const isActive = domain === d;
            return (
              <button
                key={d}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setDomain(d)}
                className={`relative rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                  isActive
                    ? "text-primary-foreground"
                    : "border border-border bg-muted/50 text-muted-foreground hover:border-accent-text/40 hover:text-foreground"
                }`}
              >
                {isActive && (
                  <motion.span
                    layoutId="servers-domain-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-lg bg-primary shadow-sm shadow-sky-500/25"
                  />
                )}
                <span className="relative z-10">{d}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Cards */}
      <div className="mt-8 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        {filtered.map((srv) => {
          const meta = SERVER_META[srv.slug];
          return (
            <Link
              key={srv.slug}
              href={`/docs/servers/${srv.slug}`}
              className="card card-hover group flex flex-col justify-between p-6"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <Server className="h-4 w-4 text-accent-text" />
                    <h2 className="text-lg font-semibold text-foreground">{meta.name}</h2>
                  </div>
                  <span className="rounded-full border border-border bg-muted px-2.5 py-0.5 font-mono text-[10px] text-muted-foreground">
                    {meta.domain}
                  </span>
                </div>
                <p className="mt-1 font-mono text-[11px] text-muted-foreground">{srv.pkg}</p>
                <p className="mt-3 text-xs leading-relaxed text-foreground">{meta.shortDesc}</p>
              </div>

              <div className="mt-5 flex items-center justify-between border-t border-border pt-3">
                <span className="font-mono text-[11px] text-muted-foreground">
                  {meta.domain}
                </span>
                <span className="inline-flex items-center gap-1 text-xs font-medium text-accent-text transition group-hover:translate-x-0.5">
                  View capabilities
                  <ArrowRight className="h-3.5 w-3.5" />
                </span>
              </div>
            </Link>
          );
        })}
      </div>

      {filtered.length === 0 && (
        <div className="mt-8 rounded-xl border border-border bg-muted/30 p-8 text-center text-sm text-muted-foreground">
          No servers matched &quot;{query}&quot;.
        </div>
      )}

      {/* Foreign MCP Servers */}
      <section className="mt-16 rounded-2xl border border-success/25 bg-success/15 p-6 sm:p-8">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-start">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-success/30 bg-success/10 text-success">
            <Plug className="h-5 w-5" />
          </span>
          <div>
            <h2 className="text-xl font-bold text-foreground">
              Bring Your Own MCP Servers &amp; Plugins
            </h2>
            <p className="mt-2 max-w-3xl text-sm leading-relaxed text-foreground">
              Connect any third-party stdio MCP server (<code className="text-success">npx</code>,{" "}
              <code className="text-success">uvx</code>,{" "}
              <code className="text-success">node</code>,{" "}
              <code className="text-success">python</code>) with{" "}
              <code className="text-success">mws mcp add</code>. Your config stays cleanly in{" "}
              <code className="text-foreground">%USERPROFILE%\.mcp-win-stdio\foreign_mcp.json</code>.
              Drop custom Python scripts into <code className="text-foreground">plugins\</code> and
              MWS picks them up automatically as separate child processes.
            </p>
            <div className="mt-4 flex flex-wrap gap-3">
              <Link
                href="/docs/cli/mcp"
                className="inline-flex items-center gap-1.5 rounded-lg bg-success px-3.5 py-2 text-xs font-semibold text-primary-foreground transition hover:bg-success"
              >
                Read mws mcp reference
                <ArrowRight className="h-3.5 w-3.5" />
              </Link>
              <Link
                href="/docs/architecture"
                className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3.5 py-2 text-xs font-medium text-foreground hover:border-accent-text/50"
              >
                How the Gateway Works
              </Link>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
