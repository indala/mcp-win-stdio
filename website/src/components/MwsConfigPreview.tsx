"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Copy, Terminal } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

interface ConfigDomain {
  key: string;
  label: string;
  command: string;
  summary: string;
  stores: string;
}

const CONFIG_DOMAINS: ConfigDomain[] = [
  {
    key: "1",
    label: "Database Connections (PostgreSQL, MySQL, SQLite)",
    command: "mws config db",
    summary:
      "Add, test, or switch named database connection profiles without putting passwords in AI client JSON files.",
    stores: "~/.mcp-win-stdio/config.json → db",
  },
  {
    key: "2",
    label: "SSH Remote Hosts & Private PEM Keys",
    command: "mws config ssh",
    summary:
      "Register remote servers, usernames, ports, and PEM key paths for the SSH MCP server.",
    stores: "~/.mcp-win-stdio/config.json → ssh",
  },
  {
    key: "3",
    label: "TypeScript Watcher Projects & tsconfig.json",
    command: "mws config tsc",
    summary:
      "Point the TypeScript compiler server at one or more project roots and tsconfig.json files.",
    stores: "~/.mcp-win-stdio/config.json → tsc",
  },
  {
    key: "4",
    label: "Gateway Server Settings (Idle reaper, custom MCPs)",
    command: "mws config gateway",
    summary:
      "Configure gateway defaults such as idle worker reaping, permission mode, and registered custom MCP servers.",
    stores: "~/.mcp-win-stdio/config.json → gateway",
  },
  {
    key: "5",
    label: "View all saved configurations",
    command: "mws config view",
    summary:
      "Inspect your currently active global and workspace settings in one place (read-only).",
    stores: "~/.mcp-win-stdio/ & ./.mws/config.json",
  },
];

export function MwsConfigPreview() {
  const [selected, setSelected] = useState<string>("5");
  const [copied, setCopied] = useState(false);

  const active =
    CONFIG_DOMAINS.find((d) => d.key === selected) ?? CONFIG_DOMAINS[4];

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(active.command);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard blocked in non-secure context
    }
  };

  return (
    <div className="terminal-dark overflow-hidden rounded-2xl border border-border shadow-sm">
      {/* Window bar */}
      <div
        className="terminal-bar flex items-center justify-between border-b border-border px-4 py-2.5"
        style={{ backgroundColor: "var(--surface-terminal-bar)" }}
      >
        <div className="flex items-center gap-2">
          <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-500/70" />
          <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-500/70" />
          <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-500/70" />
          <span className="ml-2 inline-flex items-center gap-1.5 font-mono text-[11px] font-medium text-foreground">
            <Terminal className="h-3 w-3" />
            Interactive hub — click an option (1–5)
          </span>
        </div>
        <Badge variant="outline" className="hidden font-mono text-[10px] sm:inline-flex">
          Zero env vars
        </Badge>
      </div>

      {/* Terminal body */}
      <div className="p-4 font-mono text-xs leading-relaxed sm:p-5">
        <div style={{ color: "var(--text-muted)" }}>
          <span style={{ color: "var(--accent-text)" }}>PS C:\&gt;</span>{" "}
          <span className="font-semibold text-foreground">mws config</span>
        </div>

        <div className="mt-3 border-y border-border py-2">
          <p className="font-semibold text-foreground">
            mcp-win-stdio Interactive Configuration Hub
          </p>
          <p className="mt-0.5 text-[11px]" style={{ color: "var(--text-muted)" }}>
            Central location: ~/.mcp-win-stdio/ (Zero environment variables)
          </p>
        </div>

        <p className="mt-3 text-[11px] font-medium text-foreground/80">
          Select configuration domain:
        </p>

        <div
          className="mt-1.5 flex flex-col gap-1"
          role="listbox"
          aria-label="Configuration domains"
        >
          {CONFIG_DOMAINS.map((domain) => {
            const isSelected = domain.key === selected;
            return (
              <button
                key={domain.key}
                type="button"
                role="option"
                aria-selected={isSelected}
                onClick={() => setSelected(domain.key)}
                className="flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left transition-colors"
                style={{
                  backgroundColor: isSelected ? "var(--accent-soft)" : "transparent",
                  borderColor: isSelected ? "var(--accent-border)" : "transparent",
                  color: isSelected ? "var(--text)" : "var(--text-secondary)",
                }}
              >
                <span
                  className="shrink-0 font-semibold tabular-nums"
                  style={{
                    color: isSelected ? "var(--accent-text)" : "var(--text-muted)",
                  }}
                >
                  [{domain.key}]
                </span>
                <span className={isSelected ? "font-semibold" : ""}>
                  {domain.label}
                </span>
              </button>
            );
          })}
          <div
            className="flex items-center gap-2 px-2.5 py-1 text-[11px]"
            style={{ color: "var(--text-muted)" }}
          >
            <span className="font-semibold tabular-nums">[6]</span>
            <span>Exit</span>
          </div>
        </div>

        <div className="mt-3 text-[11px]" style={{ color: "var(--text-muted)" }}>
          Enter choice (1-6) [default: 5]:{" "}
          <span className="font-semibold" style={{ color: "var(--accent-text)" }}>
            {selected}
          </span>
        </div>
      </div>

      {/* Interactive detail footer */}
      <div
        className="terminal-footer border-t border-border px-4 py-3.5 sm:px-5"
        style={{ backgroundColor: "var(--surface-terminal-bar)" }}
      >
        <AnimatePresence mode="wait">
          <motion.div
            key={active.key}
            initial={{ opacity: 0, y: 4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -4 }}
            transition={{ duration: 0.16 }}
            className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between"
          >
            <div className="min-w-0">
              <p className="text-xs leading-relaxed text-foreground">
                {active.summary}
              </p>
              <p
                className="mt-1 font-mono text-[11px]"
                style={{ color: "var(--text-muted)" }}
              >
                Saved in: {active.stores}
              </p>
            </div>

            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={handleCopy}
              className="shrink-0 font-mono text-xs"
              aria-label={`Copy ${active.command}`}
            >
              <span>{active.command}</span>
              {copied ? (
                <Check className="h-3.5 w-3.5" style={{ color: "var(--emerald-text)" }} />
              ) : (
                <Copy className="h-3.5 w-3.5 opacity-70" />
              )}
            </Button>
          </motion.div>
        </AnimatePresence>
      </div>
    </div>
  );
}
