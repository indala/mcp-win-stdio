"use client";

import { useMemo, useState } from "react";
import { Plug, Search, Server, Sparkles } from "lucide-react";
import {
  BUILTIN_SERVERS,
  GATEWAY_META_TOOLS,
  SITE_INFO,
} from "@/data/mws";
import { CodeBlock } from "@/components/CodeBlock";

const SERVER_CATEGORIES = [
  "All",
  "Core Dev",
  "Data & Office",
  "Infrastructure",
  "Knowledge & Design",
] as const;

const META_CATEGORIES = [
  "All",
  "Discovery",
  "Execution",
  "Context & Artifacts",
  "Engineering",
  "Workflows",
  "Resources & Prompts",
] as const;

export default function ServersPage() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<string>("All");
  const [metaCategory, setMetaCategory] = useState<string>("All");

  const filteredServers = useMemo(() => {
    const q = query.trim().toLowerCase();
    return BUILTIN_SERVERS.filter((srv) => {
      const catOk = category === "All" || srv.category === category;
      if (!catOk) return false;
      if (!q) return true;
      return (
        srv.name.toLowerCase().includes(q) ||
        srv.pkg.toLowerCase().includes(q) ||
        srv.summary.toLowerCase().includes(q) ||
        srv.capabilities.some((c) => c.toLowerCase().includes(q))
      );
    });
  }, [query, category]);

  const filteredMetaTools = useMemo(() => {
    return GATEWAY_META_TOOLS.filter(
      (t) => metaCategory === "All" || t.category === metaCategory
    );
  }, [metaCategory]);

  return (
    <div className="mx-auto max-w-7xl px-4 py-14 sm:px-6 lg:px-8">
      {/* Header */}
      <div className="max-w-3xl">
        <p className="font-mono text-xs uppercase tracking-wider text-sky-400">
          Modular Capability Portfolio
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
          Servers &amp; Tools Explorer
        </h1>
        <p className="mt-4 text-base leading-relaxed text-slate-400">
          MWS ships {SITE_INFO.totalBuiltinServers} independently packaged child MCP servers
          ({SITE_INFO.totalBuiltinTools} documented tools in the current release snapshot) plus{" "}
          {SITE_INFO.totalMetaTools} gateway meta-tools. Live MCP schemas are authoritative for any
          running installation.
        </p>
      </div>

      {/* Filters */}
      <div className="mt-10 flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
        <div className="relative w-full max-w-md">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search servers, packages, or capabilities..."
            className="w-full rounded-xl border border-slate-700/80 bg-[#050811] py-2.5 pl-10 pr-4 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-400 focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap gap-1.5">
          {SERVER_CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setCategory(cat)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                category === cat
                  ? "bg-sky-500 text-slate-950"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              {cat}
            </button>
          ))}
        </div>
      </div>

      {/* Built-in Servers Grid */}
      <div className="mt-8 grid gap-5 lg:grid-cols-2">
        {filteredServers.map((srv) => (
          <article
            key={srv.id}
            id={srv.id}
            className="card scroll-mt-24 p-6 transition hover:border-sky-500/40"
          >
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div className="flex items-center gap-2">
                  <Server className="h-4 w-4 text-sky-400" />
                  <h2 className="text-lg font-semibold text-slate-100">{srv.name}</h2>
                  <span className="rounded-md bg-slate-800/80 px-2 py-0.5 text-[11px] text-slate-400">
                    {srv.category}
                  </span>
                </div>
                <p className="mt-1 font-mono text-xs text-slate-500">{srv.pkg}</p>
              </div>
              <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-3 py-1 font-mono text-xs font-medium text-sky-300">
                {srv.tools} tools
              </span>
            </div>

            <p className="mt-3 text-sm leading-relaxed text-slate-300">{srv.summary}</p>

            <ul className="mt-4 grid grid-cols-1 gap-1.5 sm:grid-cols-2">
              {srv.capabilities.map((cap) => (
                <li key={cap} className="flex items-center gap-2 text-xs text-slate-400">
                  <span className="h-1.5 w-1.5 rounded-full bg-emerald-400/80" />
                  {cap}
                </li>
              ))}
            </ul>

            <div className="mt-4 rounded-lg border border-slate-800/90 bg-slate-900/40 px-3 py-2 text-xs text-slate-400">
              <strong className="text-slate-300">Requirements:</strong> {srv.requirements}
            </div>

            <div className="mt-4 grid gap-2 sm:grid-cols-2">
              <CodeBlock code={`pip install ${srv.pkg}`} compact />
              <CodeBlock code={`mws run ${srv.id}`} compact />
            </div>
          </article>
        ))}
      </div>

      {filteredServers.length === 0 && (
        <div className="mt-8 rounded-xl border border-slate-800 bg-slate-900/30 p-8 text-center text-sm text-slate-400">
          No built-in servers matched &quot;{query}&quot;. Try clearing your search filter.
        </div>
      )}

      {/* Foreign MCPs & Custom Plugins */}
      <section className="mt-16 rounded-2xl border border-emerald-500/25 bg-emerald-950/15 p-6 sm:p-8">
        <div className="flex items-start gap-3">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-emerald-500/30 bg-emerald-500/10 text-emerald-400">
            <Plug className="h-5 w-5" />
          </span>
          <div>
            <h2 className="text-xl font-bold text-slate-100">
              Foreign MCP Servers &amp; Custom Python Plugins
            </h2>
            <p className="mt-2 max-w-3xl text-sm leading-relaxed text-slate-300">
              Extend MWS without modifying the repository. Add any stdio MCP server (
              <code className="text-emerald-300">npx</code>,{" "}
              <code className="text-emerald-300">uvx</code>,{" "}
              <code className="text-emerald-300">node</code>,{" "}
              <code className="text-emerald-300">python</code>) to{" "}
              <code className="text-slate-200">%USERPROFILE%\.mcp-win-stdio\foreign_mcp.json</code>{" "}
              via <code className="text-emerald-300">mws mcp add</code>, or place standalone Python
              MCP scripts inside <code className="text-slate-200">plugins\</code>.
            </p>
            <p className="mt-2 text-xs text-slate-400">
              Add/edit validates MCP initialization and tool discovery before saving. Canonical name
              collisions are rejected, and foreign tools fail closed in{" "}
              <code className="text-slate-300">read_only</code> mode.
            </p>
          </div>
        </div>
      </section>

      {/* 18 Meta-tools Section */}
      <section id="meta-tools" className="mt-16 scroll-mt-24">
        <div className="flex items-center gap-2 text-sky-400">
          <Sparkles className="h-4 w-4" />
          <span className="font-mono text-xs uppercase tracking-wider">Gateway Surface</span>
        </div>
        <h2 className="mt-2 text-2xl font-bold tracking-tight text-slate-100">
          The {SITE_INFO.totalMetaTools} Gateway Meta-Tools
        </h2>
        <p className="mt-2 max-w-3xl text-sm text-slate-400">
          Every MCP client sees only these 18 lightweight operations instead of hundreds of child
          tool schemas.
        </p>

        <div className="mt-6 flex flex-wrap gap-1.5">
          {META_CATEGORIES.map((cat) => (
            <button
              key={cat}
              type="button"
              onClick={() => setMetaCategory(cat)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition ${
                metaCategory === cat
                  ? "bg-emerald-500 text-slate-950"
                  : "border border-slate-800 bg-slate-900/60 text-slate-400 hover:border-slate-700 hover:text-slate-200"
              }`}
            >
              {cat}
            </button>
          ))}
        </div>

        <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {filteredMetaTools.map((tool) => (
            <div key={tool.name} className="card p-4">
              <div className="flex items-center justify-between gap-2">
                <code className="font-mono text-sm font-semibold text-sky-300">
                  {tool.name}
                </code>
                <span className="rounded-md bg-slate-800/80 px-2 py-0.5 text-[10px] uppercase tracking-wider text-slate-400">
                  {tool.category}
                </span>
              </div>
              <p className="mt-2 text-xs leading-relaxed text-slate-400">{tool.role}</p>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
