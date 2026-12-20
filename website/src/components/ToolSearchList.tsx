"use client";

import { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ChevronDown, ChevronRight, Search } from "lucide-react";
import type { CapabilityDoc, GeneratedCategory } from "@/data/servers";

function inferAccessBadge(name: string): { label: string; cls: string } {
  const lower = name.toLowerCase();
  if (
    lower.startsWith("list_") ||
    lower.startsWith("get_") ||
    lower.startsWith("read_") ||
    lower.startsWith("search_") ||
    lower.startsWith("find_") ||
    lower.startsWith("fuzzy_") ||
    lower.startsWith("grep_") ||
    lower.startsWith("describe_") ||
    lower.startsWith("preview_") ||
    lower.startsWith("query_") ||
    lower.startsWith("profile_") ||
    lower.startsWith("compare_") ||
    lower.startsWith("summarize_") ||
    lower.startsWith("audit_") ||
    lower.startsWith("analyze_") ||
    lower.startsWith("explain_") ||
    lower.startsWith("inspect_") ||
    lower.startsWith("diff_") ||
    lower.startsWith("suggest_") ||
    lower.startsWith("test_") ||
    lower.includes("overview") ||
    lower.includes("status") ||
    lower.includes("stats") ||
    lower.includes("tree") ||
    lower.includes("outline") ||
    lower.includes("check_") ||
    lower.includes("tail_logs") ||
    lower.includes("blame") ||
    lower.includes("log") ||
    lower.includes("view")
  ) {
    return {
      label: "Read",
      cls: "border-emerald-500/30 bg-emerald-500/10 text-emerald-300",
    };
  }
  if (
    lower.startsWith("delete_") ||
    lower.startsWith("drop_") ||
    lower.startsWith("remove_") ||
    lower.startsWith("terminate_") ||
    lower.startsWith("kill_") ||
    lower.startsWith("clean_") ||
    lower.startsWith("prune_") ||
    lower.startsWith("reset")
  ) {
    return {
      label: "Destructive",
      cls: "border-rose-500/30 bg-rose-500/10 text-rose-300",
    };
  }
  return {
    label: "Write / Exec",
    cls: "border-amber-500/30 bg-amber-500/10 text-amber-300",
  };
}

interface MergedItem {
  name: string;
  summary: string;
  description: string;
  parameters: CapabilityDoc["parameters"];
}

export function ToolSearchList({
  serverName,
  categories,
  capabilityDocs,
  allCapabilities,
}: {
  serverName: string;
  declaredCount?: number;
  categories: GeneratedCategory[];
  capabilityDocs: Record<string, CapabilityDoc>;
  allCapabilities: CapabilityDoc[];
}) {
  const [query, setQuery] = useState("");
  const [openCats, setOpenCats] = useState<Record<string, boolean>>(() => {
    const initial: Record<string, boolean> = {};
    categories.forEach((c) => {
      initial[c.name] = true;
    });
    initial["Additional capabilities"] = true;
    return initial;
  });
  const [expandedItem, setExpandedItem] = useState<string | null>(null);

  const grouped = useMemo(() => {
    const seen = new Set<string>();
    const result: { name: string; items: MergedItem[] }[] = [];

    for (const cat of categories) {
      const items: MergedItem[] = [];
      for (const t of cat.tools) {
        seen.add(t.name);
        const doc = capabilityDocs[t.name];
        items.push({
          name: t.name,
          summary: doc?.summary || t.note || "No description provided.",
          description: doc?.description || doc?.summary || t.note || "",
          parameters: doc?.parameters ?? [],
        });
      }
      if (items.length > 0) {
        result.push({ name: cat.name, items });
      }
    }

    // Include any extracted capabilities not explicitly listed in docs/tools-reference.md (e.g. db's 37th)
    const extras = allCapabilities.filter((c) => !seen.has(c.name));
    if (extras.length > 0) {
      result.push({
        name: "Additional capabilities",
        items: extras.map((c) => ({
          name: c.name,
          summary: c.summary || "No description provided.",
          description: c.description || c.summary || "",
          parameters: c.parameters ?? [],
        })),
      });
    }

    return result;
  }, [categories, capabilityDocs, allCapabilities]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return grouped
      .map((cat) => {
        const items = q
          ? cat.items.filter(
              (t) =>
                t.name.toLowerCase().includes(q) ||
                t.summary.toLowerCase().includes(q) ||
                t.description.toLowerCase().includes(q) ||
                cat.name.toLowerCase().includes(q) ||
                t.parameters.some((p) => p.name.toLowerCase().includes(q))
            )
          : cat.items;
        return { ...cat, items };
      })
      .filter((c) => c.items.length > 0);
  }, [grouped, query]);

  const toggleCat = (name: string) =>
    setOpenCats((prev) => ({ ...prev, [name]: !prev[name] }));

  const totalTools = useMemo(
    () => grouped.reduce((sum, cat) => sum + cat.items.length, 0),
    [grouped]
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-xl font-bold text-slate-100">
            What This Server Can Do{" "}
            <span className="font-mono text-sm font-normal text-slate-500">
              ({totalTools} capabilities)
            </span>
          </h2>
          <p className="text-xs text-slate-400">
            Click any capability to inspect its full description and parameters. Access badges are inferred from tool names; live gateway policy is authoritative.
          </p>
        </div>
        <div className="relative w-full sm:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="search"
            name="capability-search"
            aria-label={`Search ${serverName} capabilities`}
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={`Search ${serverName} capabilities…`}
            className="w-full rounded-xl border border-slate-700/80 bg-[#050811] py-2 pl-9 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus-visible:border-sky-400"
          />
        </div>
      </div>

      {grouped.length > 1 && !query.trim() && (
        <div className="flex flex-wrap gap-1.5">
          {grouped.map((cat) => {
            const catId = `cat-${cat.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
            return (
              <a
                key={cat.name}
                href={`#${catId}`}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-800 bg-slate-900/50 px-2.5 py-1 text-[11px] font-medium text-slate-300 transition hover:border-sky-400/50 hover:text-sky-300"
              >
                {cat.name}
                <span className="font-mono text-[10px] text-slate-500">{cat.items.length}</span>
              </a>
            );
          })}
        </div>
      )}

      {filtered.length === 0 ? (
        <div className="rounded-xl border border-slate-800 bg-slate-900/30 p-6 text-center text-xs text-slate-400">
          No capabilities matched &quot;{query}&quot;.
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map((cat) => {
            const isOpen = query.trim().length > 0 || (openCats[cat.name] ?? true);
            const catId = `cat-${cat.name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
            return (
              <div
                key={cat.name}
                id={catId}
                className="scroll-mt-24 overflow-hidden rounded-xl border border-slate-800 bg-[#050811]"
              >
                <button
                  type="button"
                  onClick={() => toggleCat(cat.name)}
                  className="flex w-full items-center justify-between gap-3 bg-slate-900/60 px-4 py-3 text-left transition hover:bg-slate-900"
                >
                  <div className="flex items-center gap-2">
                    {isOpen ? (
                      <ChevronDown className="h-4 w-4 text-sky-400" />
                    ) : (
                      <ChevronRight className="h-4 w-4 text-slate-500" />
                    )}
                    <span className="text-sm font-semibold text-slate-100">{cat.name}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="rounded-full border border-slate-700/70 bg-slate-900 px-2 py-0.5 font-mono text-[10px] text-slate-400">
                      {cat.items.length}
                    </span>
                    <span className="font-mono text-[11px] text-slate-500">
                      {isOpen ? "Hide" : "Show"}
                    </span>
                  </div>
                </button>

                {isOpen && (
                  <div className="divide-y divide-slate-800/70">
                    {cat.items.map((item) => {
                      const badge = inferAccessBadge(item.name);
                      const isExpanded = expandedItem === item.name;
                      return (
                        <div key={item.name} id={item.name} className="scroll-mt-24">
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedItem(isExpanded ? null : item.name)
                            }
                            className="flex w-full flex-col justify-between gap-2 px-4 py-3.5 text-left transition hover:bg-slate-900/40 sm:flex-row sm:items-start sm:gap-4"
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex items-center gap-2">
                                {isExpanded ? (
                                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                                ) : (
                                  <ChevronRight className="h-3.5 w-3.5 shrink-0 text-slate-500" />
                                )}
                                <code className="font-mono text-xs font-semibold text-sky-300">
                                  {item.name}
                                </code>
                              </div>
                              <p className="mt-1 pl-5 text-xs leading-relaxed text-slate-400">
                                {item.summary}
                              </p>
                            </div>
                            <div className="flex shrink-0 items-center gap-2 pl-5 sm:pl-0">
                              <span
                                className={`rounded-md border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wider ${badge.cls}`}
                              >
                                {badge.label}
                              </span>
                            </div>
                          </button>

                          <AnimatePresence initial={false}>
                            {isExpanded && (
                              <motion.div
                                initial={{ opacity: 0, y: -4 }}
                                animate={{ opacity: 1, y: 0 }}
                                exit={{ opacity: 0, y: -4 }}
                                transition={{ duration: 0.16 }}
                                className="space-y-4 border-t border-slate-800/70 bg-slate-950/60 px-6 py-4 sm:px-9"
                              >
                                <p className="text-xs leading-relaxed text-slate-300">
                                  {item.description || item.summary}
                                </p>

                                {item.parameters.length > 0 ? (
                                  <div>
                                    <h4 className="mb-2 font-mono text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                                      Parameters ({item.parameters.length})
                                    </h4>
                                    <div className="overflow-x-auto rounded-lg border border-slate-800/80">
                                      <table className="w-full text-left text-xs">
                                        <thead>
                                          <tr className="border-b border-slate-800/80 bg-slate-900/60 text-[10px] uppercase tracking-wider text-slate-400">
                                            <th className="px-3 py-2 font-semibold">Name</th>
                                            <th className="px-3 py-2 font-semibold">Type</th>
                                            <th className="px-3 py-2 font-semibold">Default</th>
                                            <th className="px-3 py-2 font-semibold">Description</th>
                                          </tr>
                                        </thead>
                                        <tbody className="divide-y divide-slate-800/70">
                                          {item.parameters.map((param) => (
                                            <tr key={param.name}>
                                              <td className="whitespace-nowrap px-3 py-2 font-mono text-sky-300">
                                                {param.name}
                                                {param.required && (
                                                  <span className="ml-1.5 rounded border border-rose-500/30 bg-rose-500/10 px-1 py-0.5 text-[9px] uppercase text-rose-300">
                                                    req
                                                  </span>
                                                )}
                                              </td>
                                              <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-emerald-300">
                                                {param.type || "any"}
                                              </td>
                                              <td className="whitespace-nowrap px-3 py-2 font-mono text-[11px] text-slate-400">
                                                {param.default !== undefined && param.default !== null && param.default !== ""
                                                  ? String(param.default)
                                                  : param.required
                                                    ? "—"
                                                    : "none"}
                                              </td>
                                              <td className="px-3 py-2 leading-relaxed text-slate-300">
                                                {param.description || "—"}
                                              </td>
                                            </tr>
                                          ))}
                                        </tbody>
                                      </table>
                                    </div>
                                  </div>
                                ) : (
                                  <p className="font-mono text-[11px] text-slate-500">
                                    No parameters.
                                  </p>
                                )}
                              </motion.div>
                            )}
                          </AnimatePresence>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
