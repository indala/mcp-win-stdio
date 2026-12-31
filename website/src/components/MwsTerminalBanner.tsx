"use client";

import { useState } from "react";
import { Check, Copy, Terminal } from "lucide-react";
import { SITE_INFO } from "@/data/mws";
import { getServerToolCounts } from "@/lib/tool-counts";

const COUNTS = getServerToolCounts().bySlug;

const BANNER_ROWS = [
  { name: "excel", status: "Installed", tools: String(COUNTS.excel ?? 45), desc: `${COUNTS.excel ?? 45} tools: Pandas queries, RapidFu...` },
  { name: "word", status: "Installed", tools: String(COUNTS.word ?? 30), desc: `${COUNTS.word ?? 30} tools: multi-unit margins (in,...` },
  { name: "explorer", status: "Installed", tools: String(COUNTS.explorer ?? 18), desc: `${COUNTS.explorer ?? 18} tools: token-safe collapsible ...` },
  { name: "tsc", status: "Installed", tools: String(COUNTS.tsc ?? 12), desc: `${COUNTS.tsc ?? 12} tools: background tsc compiler...` },
  { name: "db", status: "Not installed", tools: String(COUNTS.db ?? 37), desc: `${COUNTS.db ?? 37} tools: dynamic connection mana...` },
  { name: "git", status: "Installed", tools: String(COUNTS.git ?? 46), desc: `${COUNTS.git ?? 46} tools: Local Git init/remotes/...` },
  { name: "ssh", status: "Not installed", tools: String(COUNTS.ssh ?? 34), desc: `${COUNTS.ssh ?? 34} tools: multi-host pooling, SSH...` },
  { name: "rag", status: "Not installed", tools: String(COUNTS.rag ?? 11), desc: `${COUNTS.rag ?? 11} tools: web crawling, increment...` },
  { name: "excel-db", status: "Not installed", tools: String(COUNTS["excel-db"] ?? 11), desc: `${COUNTS["excel-db"] ?? 11} tools: out-of-band DB-to-Exce...` },
  { name: "arch", status: "Installed", tools: String(COUNTS.arch ?? 5), desc: `${COUNTS.arch ?? 5} tools: vertical full-stack blue...` },
  { name: "terminal", status: "Installed", tools: String(COUNTS.terminal ?? 11), desc: `${COUNTS.terminal ?? 11} tools: session-isolated termina...` },
  { name: "server", status: "Installed", tools: "18", desc: "18 meta-tools: Unified on-demand ..." },
];

export function MwsTerminalBanner() {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText("mws");
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className="mx-auto w-full max-w-4xl">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2 text-muted-foreground">
          <Terminal className="h-3.5 w-3.5 text-accent-text" />
          <span>Example <code className="rounded bg-muted px-1.5 py-0.5 font-mono text-accent-text">mws</code> output</span>
        </div>
      </div>

      <div className="terminal-dark overflow-hidden rounded-2xl border border-border bg-muted shadow-[0_30px_100px_-30px_rgba(14,165,233,0.28)]">
        {/* Windows Terminal chrome */}
        <div className="terminal-bar flex items-center justify-between border-b border-border bg-muted px-4 py-2.5">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-1.5">
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-muted" />
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-muted" />
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-muted" />
            </div>
            <div className="terminal-tab rounded-t-md border border-b-0 border-border bg-muted px-3 py-1 font-mono text-[11px] text-foreground">
              Command Prompt — mws
            </div>
          </div>
          <button
            type="button"
            onClick={handleCopy}
            className="terminal-btn inline-flex items-center gap-1.5 rounded-md border border-border bg-muted px-2.5 py-1 font-mono text-[11px] text-foreground transition hover:border-accent-text/50 hover:text-accent-text"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3 text-success" />
                Copied
              </>
            ) : (
              <>
                <Copy className="h-3 w-3" />
                Copy mws
              </>
            )}
          </button>
        </div>

        {/* Scrollable monospaced output */}
        <div className="overflow-x-auto p-4 sm:p-6">
          <pre className="min-w-[680px] font-mono text-[11.5px] leading-[1.6] text-foreground sm:text-[12.5px]">
            <span className="text-muted-foreground">{"C:\\Users\\<your-profile>>"}</span>
            <span className="font-semibold text-accent-text">mws</span>
            {"\n\n"}
            <span className="text-muted-foreground">
              {"============================================================================"}
            </span>
            {"\n"}
            <span className="font-semibold text-foreground">
              {"   mcp-win-stdio — Universal Windows MCP Suite"}
            </span>
            {"\n"}
            <span className="text-muted-foreground">
              {"============================================================================"}
            </span>
            {"\n"}
            <span className="text-muted-foreground">{" Single-Source Hub:      "}</span>
            <span className="text-foreground">{"C:\\Users\\<your-profile>\\.mcp-win-stdio"}</span>
            {"\n"}
            <span className="text-muted-foreground">{" Supported AI Clients:   "}</span>
            <span className="text-foreground">
              {"Gemini / Antigravity, Claude Desktop & Code,"}
            </span>
            {"\n"}
            <span className="text-foreground">
              {"                         ChatGPT Desktop / OpenAI Codex, Cursor, Kiro,"}
            </span>
            {"\n"}
            <span className="text-foreground">
              {"                         OpenCode, Windsurf, GitHub Copilot"}
            </span>
            {"\n"}
            <span className="text-muted-foreground">{" Architecture:           "}</span>
            <span className="text-success">
              {"Non-invasive (zero automatic config file mutations)"}
            </span>
            {"\n"}
            <span className="text-muted-foreground">
              {"----------------------------------------------------------------------------"}
            </span>
            {"\n"}
            <span className="font-semibold text-muted-foreground">
              {"SERVER       STATUS           TOOLS    DESCRIPTION"}
            </span>
            {"\n"}
            <span className="text-muted-foreground">
              {"----------------------------------------------------------------------------"}
            </span>
            {"\n"}
            {BANNER_ROWS.map((row) => {
              const isInstalled = row.status === "Installed";
              const namePad = row.name.padEnd(13, " ");
              const statusText = `[${row.status}]`.padEnd(17, " ");
              const toolsPad = row.tools.padEnd(9, " ");
              return (
                <span key={row.name}>
                  <span className={row.name === "server" ? "font-semibold text-accent-text" : "text-foreground"}>
                    {namePad}
                  </span>
                  <span className={isInstalled ? "text-success" : "text-muted-foreground"}>
                    {statusText}
                  </span>
                  <span className="text-foreground">{toolsPad}</span>
                  <span className="text-muted-foreground">{row.desc}</span>
                  {"\n"}
                </span>
              );
            })}
            <span className="text-muted-foreground">
              {"----------------------------------------------------------------------------"}
            </span>
            {"\n"}
            <span className="font-semibold text-foreground">{" Quick Commands:"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws guide [server] [client] "}</span>
            <span className="text-muted-foreground">{"-> Copy-paste configs & instructions for any agent"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws server                  "}</span>
            <span className="text-muted-foreground">{"-> Route discovered child-server tools through the gateway"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws run <server>            "}</span>
            <span className="text-muted-foreground">{"-> Launch individual MCP server over stdio"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws config [db|ssh|tsc]     "}</span>
            <span className="text-muted-foreground">{"-> Interactive wizard for DBs, SSH keys, & TS projects"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws doctor [--fix-path]     "}</span>
            <span className="text-muted-foreground">{"-> Run health checks (COM, Python, DB, Git, PATH)"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws list                    "}</span>
            <span className="text-muted-foreground">{"-> Show concise server inventory"}</span>
            {"\n"}
            <span className="text-accent-text">{"   mws update [server|all]     "}</span>
            <span className="text-muted-foreground">{"-> Check & upgrade to latest PyPI version"}</span>
            {"\n"}
            <span className="text-muted-foreground">
              {"============================================================================"}
            </span>
          </pre>
        </div>
      </div>
    </div>
  );
}
