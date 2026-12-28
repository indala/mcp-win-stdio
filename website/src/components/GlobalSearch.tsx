"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useRouter } from "next/navigation";
import { ArrowRight, Command, Search, Server, Sparkles, Terminal, X } from "lucide-react";
import { CLI_COMMANDS } from "@/data/cli";
import { ALL_SERVERS, SERVER_META, getCapabilityDocs } from "@/data/servers";
import { GATEWAY_META_TOOLS } from "@/data/mws";

interface SearchItem {
  id: string;
  type: "Server" | "Capability" | "CLI" | "Gateway" | "Page";
  title: string;
  subtitle: string;
  content: string;
  href: string;
  relatedIds?: string[];
  badge?: string;
}

const STATIC_PAGES: SearchItem[] = [
  {
    id: "p-home",
    type: "Page",
    title: "Overview",
    subtitle: "mcp-win-stdio landing page",
    content: "unified gateway on demand windows claude chatgpt gemini cursor copilot pip uv before after how it works",
    href: "/",
  },
  {
    id: "p-docs",
    type: "Page",
    title: "Get Started",
    subtitle: "Install, auto-PATH setup & AI client config",
    content: "install python path fix-path winget git gh ngrok cloudflared connect assistant troubleshooting",
    href: "/docs/getting-started",
  },
  {
    id: "p-cli",
    type: "Page",
    title: "CLI Reference",
    subtitle: "Interactive mws commands & menus",
    content: "guide doctor status list config install update uninstall workflow hub tunnel mcp interactive menu",
    href: "/docs/cli",
  },
  {
    id: "p-demos",
    type: "Page",
    title: "Demos & Examples",
    subtitle: "Captured MCP tool responses and outputs",
    content: "demos examples json mcp response output explorer db git terminal",
    href: "/docs/demos",
  },
  {
    id: "p-servers",
    type: "Page",
    title: "Servers Directory",
    subtitle: "Built-in packages & third-party MCP support",
    content: "git github excel word database postgres mysql ssh terminal explorer typescript tsc rag arch foreign plugins",
    href: "/docs/servers",
  },
  {
    id: "p-arch",
    type: "Page",
    title: "Architecture Guide",
    subtitle: "How MWS discovers and runs servers on demand",
    content: "gateway discovery session context child process cleanup interactive request flow workflows reports",
    href: "/docs/architecture",
  },
  {
    id: "p-sec",
    type: "Page",
    title: "Security & Tunnels",
    subtitle: "Permissions, redaction, boundaries & OAuth MFA",
    content: "read_only read_write oauth pkce totp mfa dpapi tunnel redaction sandbox boundaries limitations",
    href: "/docs/security",
  },
];

/** Returns a fuzzy subsequence score (0 = no match). Higher is tighter/better. */
function fuzzyScore(text: string, query: string): number {
  if (!query || query.length < 2) return 0;
  let ti = 0;
  let qi = 0;
  let streak = 0;
  let score = 0;

  while (ti < text.length && qi < query.length) {
    if (text[ti] === query[qi]) {
      streak += 1;
      score += 4 + streak * 3;
      if (ti === 0 || text[ti - 1] === " " || text[ti - 1] === "_" || text[ti - 1] === "-") {
        score += 6;
      }
      qi += 1;
    } else {
      streak = 0;
    }
    ti += 1;
  }

  if (qi < query.length) return 0;
  return Math.min(140, Math.round(score / Math.max(1, text.length / Math.max(6, query.length * 2))));
}

/** Extract a short readable snippet centered around the matched term inside content. */
function buildSnippet(content: string, query: string, fallback: string): string {
  if (!content) return fallback;
  const lower = content.toLowerCase();
  const idx = lower.indexOf(query);
  if (idx === -1) return fallback;

  const start = Math.max(0, idx - 32);
  const end = Math.min(content.length, idx + query.length + 68);
  const prefix = start > 0 ? "…" : "";
  const suffix = end < content.length ? "…" : "";
  return `${prefix}${content.slice(start, end).trim()}${suffix}`;
}

export function GlobalSearch({ compact = false }: { compact?: boolean }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMounted(true);
  }, []);

  const allItems = useMemo<SearchItem[]>(() => {
    const items: SearchItem[] = [...STATIC_PAGES];

    for (const cmd of CLI_COMMANDS) {
      const subs = (cmd.subcommands ?? []).map((s) => `${s.name} ${s.description}`).join(" ");
      const flags = (cmd.flags ?? []).map((f) => `${f.flag} ${f.description}`).join(" ");
      const examples = cmd.examples.map((e) => `${e.label} ${e.code}`).join(" ");
      items.push({
        id: `cli-${cmd.slug}`,
        type: "CLI",
        title: `mws ${cmd.name}`,
        subtitle: cmd.tagline,
        content: [cmd.tagline, cmd.description, cmd.aliases?.join(" "), subs, flags, examples]
          .filter(Boolean)
          .join(" "),
        href: `/docs/cli/${cmd.slug}`,
      });
    }

    for (const srv of ALL_SERVERS) {
      const meta = SERVER_META[srv.slug];
      const capDocs = getCapabilityDocs(srv.slug);
      const examplesText = (meta?.examples ?? [])
        .map((e) => `${e.task} ${e.prompt}`)
        .join(" ");

      items.push({
        id: `srv-${srv.slug}`,
        type: "Server",
        title: meta?.name ?? srv.title,
        subtitle: meta?.shortDesc ?? srv.pkg,
        content: [
          srv.pkg,
          meta?.domain,
          meta?.shortDesc,
          meta?.purpose,
          meta?.capabilities.join(" "),
          examplesText,
        ]
          .filter(Boolean)
          .join(" "),
        href: `/docs/servers/${srv.slug}`,
        relatedIds: (meta?.related ?? []).map((r) => `srv-${r}`),
      });

      const seenCaps = new Set<string>();
      for (const cat of srv.categories) {
        for (const tool of cat.tools) {
          seenCaps.add(tool.name);
          const doc = capDocs[tool.name];
          const desc = doc?.description || doc?.summary || tool.note || "";
          items.push({
            id: `cap-${srv.slug}-${tool.name}`,
            type: "Capability",
            title: tool.name,
            subtitle: `${meta?.name ?? srv.slug} · ${cat.name}`,
            content: `${meta?.name ?? srv.slug} ${cat.name} ${desc}`,
            href: `/docs/servers/${srv.slug}#${tool.name}`,
            relatedIds: [`srv-${srv.slug}`],
          });
        }
      }

      // Include any extracted capabilities not listed in tools-reference.md
      for (const doc of Object.values(capDocs)) {
        if (seenCaps.has(doc.name)) continue;
        items.push({
          id: `cap-${srv.slug}-${doc.name}`,
          type: "Capability",
          title: doc.name,
          subtitle: meta?.name ?? srv.slug,
          content: `${meta?.name ?? srv.slug} ${doc.description || doc.summary}`,
          href: `/docs/servers/${srv.slug}#${doc.name}`,
          relatedIds: [`srv-${srv.slug}`],
        });
      }
    }

    for (const meta of GATEWAY_META_TOOLS) {
      items.push({
        id: `gw-${meta.name}`,
        type: "Gateway",
        title: meta.name,
        subtitle: `Gateway · ${meta.category}`,
        content: `${meta.category} ${meta.role}`,
        href: `/docs/architecture#meta-tools`,
      });
    }

    return items;
  }, []);

  const results = useMemo<(SearchItem & { snippet: string; isRelated?: boolean })[]>(() => {
    const raw = query.trim().toLowerCase();
    if (!raw) {
      return allItems
        .filter((i) => i.type === "Page" || i.type === "Server")
        .slice(0, 10)
        .map((item) => ({ ...item, snippet: item.subtitle }));
    }

    const tokens = raw.split(/\s+/).filter(Boolean);
    const byId = new Map(allItems.map((i) => [i.id, i]));
    const scored: { item: SearchItem; score: number; snippet: string }[] = [];

    for (const item of allItems) {
      const titleLower = item.title.toLowerCase();
      const contentLower = item.content.toLowerCase();
      let score = 0;

      // Priority scoring: exact -> prefix -> word/title -> content phrase -> multi-token -> fuzzy
      if (titleLower === raw) score += 1000;
      else if (titleLower.startsWith(raw)) score += 700;
      else if (titleLower.includes(` ${raw}`) || titleLower.includes(`_${raw}`)) score += 480;
      else if (titleLower.includes(raw)) score += 340;

      if (contentLower.includes(raw)) {
        score += 190;
      }

      if (tokens.length > 1) {
        let matchedTokens = 0;
        for (const t of tokens) {
          if (titleLower.includes(t)) {
            score += 95;
            matchedTokens += 1;
          } else if (contentLower.includes(t)) {
            score += 55;
            matchedTokens += 1;
          } else {
            const fz = fuzzyScore(titleLower, t);
            if (fz > 0) {
              score += Math.round(fz * 0.5);
              matchedTokens += 1;
            }
          }
        }
        if (matchedTokens === tokens.length) score += 180;
      } else if (score === 0) {
        const fzTitle = fuzzyScore(titleLower, raw);
        if (fzTitle > 0) score += fzTitle;
      }

      if (score > 0) {
        const snippet =
          !titleLower.includes(raw) && contentLower.includes(raw)
            ? buildSnippet(item.content, raw, item.subtitle)
            : item.subtitle;
        scored.push({ item, score, snippet });
      }
    }

    scored.sort((a, b) => b.score - a.score);
    const primary = scored.slice(0, 12);
    const includedIds = new Set(primary.map((r) => r.item.id));

    // Add related servers for the top matching items
    const related: (SearchItem & { snippet: string; isRelated?: boolean })[] = [];
    for (const r of primary.slice(0, 3)) {
      for (const relId of r.item.relatedIds ?? []) {
        if (includedIds.has(relId) || related.length >= 4) continue;
        const relItem = byId.get(relId);
        if (relItem) {
          includedIds.add(relId);
          related.push({
            ...relItem,
            snippet: `Related to ${r.item.title} · ${relItem.subtitle}`,
            isRelated: true,
          });
        }
      }
    }

    return [
      ...primary.map((r) => ({ ...r.item, snippet: r.snippet })),
      ...related,
    ];
  }, [allItems, query]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, open]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((v) => !v);
      } else if (e.key === "Escape") {
        setOpen(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (!open) return;
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, [open]);

  const go = (href: string) => {
    setOpen(false);
    setQuery("");
    router.push(href);
  };

  const handleInputKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (results.length === 0) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActiveIndex((prev) => {
        const next = (prev + 1) % results.length;
        listRef.current?.children[next]?.scrollIntoView({ block: "nearest" });
        return next;
      });
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActiveIndex((prev) => {
        const next = (prev - 1 + results.length) % results.length;
        listRef.current?.children[next]?.scrollIntoView({ block: "nearest" });
        return next;
      });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const target = results[activeIndex];
      if (target) go(target.href);
    }
  };

  const modal =
    open && mounted
      ? createPortal(
          <div
            className="fixed inset-0 z-[100] flex items-start justify-center bg-muted/60 px-4 pt-16 sm:pt-20 backdrop-blur-sm"
            onClick={() => setOpen(false)}
          >
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Search documentation"
              className="w-full max-w-xl overflow-hidden rounded-2xl border shadow-2xl"
              style={{
                backgroundColor: "var(--bg)",
                borderColor: "var(--border-strong)",
                color: "var(--text)",
              }}
              onClick={(e) => e.stopPropagation()}
            >
              <div
                className="flex items-center gap-3 border-b px-4 py-3"
                style={{ borderColor: "var(--border)" }}
              >
                <Search className="h-4 w-4 shrink-0 text-accent-text" />
                <input
                  type="text"
                  autoFocus
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  onKeyDown={handleInputKeyDown}
                  placeholder="Search by topic, command, content, or capability..."
                  className="w-full bg-transparent text-sm outline-none"
                  style={{ color: "var(--text)" }}
                />
                <button
                  type="button"
                  onClick={() => setOpen(false)}
                  aria-label="Close search"
                  className="rounded-md p-1 opacity-70 transition hover:opacity-100"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>

              <div ref={listRef} className="overscroll-contain max-h-96 overflow-y-auto p-2" role="listbox">
                {results.length === 0 ? (
                  <div className="p-6 text-center text-xs" style={{ color: "var(--muted)" }}>
                    No matches for &quot;{query}&quot;. Try a keyword like &quot;postgres&quot;,
                    &quot;excel&quot;, &quot;oauth&quot;, or &quot;fix-path&quot;.
                  </div>
                ) : (
                  results.map((item, idx) => {
                    const isActive = idx === activeIndex;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        role="option"
                        aria-selected={isActive}
                        onMouseEnter={() => setActiveIndex(idx)}
                        onClick={() => go(item.href)}
                        className={`flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left transition ${
                          isActive ? "bg-accent-text/15" : "hover:bg-accent-text/10"
                        }`}
                      >
                        <div className="flex min-w-0 items-center gap-3">
                          <span
                            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border text-accent-text"
                            style={{
                              borderColor: "var(--border)",
                              backgroundColor: "var(--surface)",
                            }}
                          >
                            {item.isRelated ? (
                              <Sparkles className="h-3.5 w-3.5 text-success" />
                            ) : item.type === "CLI" ? (
                              <Terminal className="h-3.5 w-3.5" />
                            ) : (
                              <Server className="h-3.5 w-3.5" />
                            )}
                          </span>
                          <div className="min-w-0">
                            <div className="truncate font-mono text-xs font-semibold">
                              {item.title}
                            </div>
                            <div
                              className="truncate text-[11px]"
                              style={{ color: "var(--muted)" }}
                            >
                              {item.snippet}
                            </div>
                          </div>
                        </div>
                        <div className="flex shrink-0 items-center gap-2">
                          <span
                            className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wider ${
                              item.isRelated
                                ? "bg-success/15 text-success"
                                : "bg-accent-text/10 text-accent-text"
                            }`}
                          >
                            {item.isRelated ? "Related" : item.type}
                          </span>
                          <ArrowRight className="h-3.5 w-3.5 opacity-40" />
                        </div>
                      </button>
                    );
                  })
                )}
              </div>

              <div
                className="flex items-center justify-between border-t px-4 py-2 text-[10px]"
                style={{ borderColor: "var(--border)", color: "var(--muted)" }}
              >
                <span>↑↓ navigate · Enter open · Esc close</span>
                <span>{results.length} results</span>
              </div>
            </div>
          </div>,
          document.body
        )
      : null;

  return (
    <>
      {compact ? (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="theme-toggle inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-muted/70 text-foreground transition hover:border-accent-text/50 hover:text-accent-text"
          aria-label="Open documentation search"
          title="Search documentation"
        >
          <Search className="h-3.5 w-3.5" />
        </button>
      ) : (
        <button
          type="button"
          onClick={() => setOpen(true)}
          className="theme-toggle hidden items-center gap-2 rounded-lg border border-border bg-muted/70 px-2.5 py-1.5 text-xs text-muted-foreground transition hover:border-accent-text/50 hover:text-accent-text lg:inline-flex"
          aria-label="Open documentation search"
        >
          <Search className="h-3.5 w-3.5" />
          <span>Search</span>
          <kbd className="inline-flex items-center gap-0.5 rounded border border-border px-1.5 py-0.5 font-mono text-[10px] opacity-80">
            <Command className="h-2.5 w-2.5" />K
          </kbd>
        </button>
      )}

      {modal}
    </>
  );
}
