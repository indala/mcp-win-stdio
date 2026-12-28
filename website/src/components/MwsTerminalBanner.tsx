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
  { name: "excel-db", status: "Not installed", tools: String(COUNTS["excel-db"] ?? 11), desc: `${COUNTS["excel-db"] ?? 11} tools: zero-context DB-to-Exce...` },
  { name: "arch", status: "Installed", tools: String(COUNTS.arch ?? 5), desc: `${COUNTS.arch ?? 5} tools: vertical full-stack blue...` },
  { name: "terminal", status: "Installed", tools: String(COUNTS.terminal ?? 6), desc: `${COUNTS.terminal ?? 6} tools: session-isolated termina...` },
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
        <div className="flex items-center gap-2 text-slate-400">
          <Terminal className="h-3.5 w-3.5 text-sky-400" />
          <span>Example <code className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-sky-300">mws</code> output</span>
        </div>
      </div>

      <div className="terminal-dark overflow-hidden rounded-2xl border border-slate-700/80 bg-[#0b1120] shadow-[0_30px_100px_-30px_rgba(14,165,233,0.28)]">
        {/* Windows Terminal chrome */}
        <div className="terminal-bar flex items-center justify-between border-b border-slate-800 bg-[#0c1220] px-4 py-2.5">
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-1.5">
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-700" />
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-700" />
              <span className="window-dot h-2.5 w-2.5 rounded-full bg-slate-700" />
            </div>
            <div className="terminal-tab rounded-t-md border border-b-0 border-slate-700/70 bg-[#0b1120] px-3 py-1 font-mono text-[11px] text-slate-300">
              Command Prompt — mws
            </div>
          </div>
          <button
            type="button"
            onClick={handleCopy}
            className="terminal-btn inline-flex items-center gap-1.5 rounded-md border border-slate-700/80 bg-slate-900 px-2.5 py-1 font-mono text-[11px] text-slate-300 transition hover:border-sky-400/50 hover:text-sky-300"
          >
            {copied ? (
              <>
                <Check className="h-3 w-3 text-emerald-400" />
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
          <pre className="min-w-[680px] font-mono text-[11.5px] leading-[1.6] text-slate-300 sm:text-[12.5px]">
            <span className="text-slate-500">{"C:\\Users\\<your-profile>>"}</span>
            <span className="font-semibold text-sky-300">mws</span>
            {"\n\n"}
            <span className="text-slate-600">
              {"============================================================================"}
            </span>
            {"\n"}
            <span className="font-semibold text-slate-100">
              {`   mcp-win-stdio — Universal Windows MCP Suite (v${SITE_INFO.version})`}
            </span>
            {"\n"}
            <span className="text-slate-600">
              {"============================================================================"}
            </span>
            {"\n"}
            <span className="text-slate-400">{" Single-Source Hub:      "}</span>
            <span className="text-slate-100">{"C:\\Users\\<your-profile>\\.mcp-win-stdio"}</span>
            {"\n"}
            <span className="text-slate-400">{" Supported AI Clients:   "}</span>
            <span className="text-slate-200">
              {"Gemini / Antigravity, Claude Desktop & Code,"}
            </span>
            {"\n"}
            <span className="text-slate-200">
              {"                         ChatGPT Desktop / OpenAI Codex, Cursor, Kiro,"}
            </span>
            {"\n"}
            <span className="text-slate-200">
              {"                         OpenCode, Windsurf, GitHub Copilot"}
            </span>
            {"\n"}
            <span className="text-slate-400">{" Architecture:           "}</span>
            <span className="text-emerald-300">
              {"Non-invasive (zero automatic config file mutations)"}
            </span>
            {"\n"}
            <span className="text-slate-700">
              {"----------------------------------------------------------------------------"}
            </span>
            {"\n"}
            <span className="font-semibold text-slate-400">
              {"SERVER       STATUS           TOOLS    DESCRIPTION"}
            </span>
            {"\n"}
            <span className="text-slate-700">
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
                  <span className={row.name === "server" ? "font-semibold text-sky-300" : "text-slate-100"}>
                    {namePad}
                  </span>
                  <span className={isInstalled ? "text-emerald-400" : "text-slate-500"}>
                    {statusText}
                  </span>
                  <span className="text-slate-300">{toolsPad}</span>
                  <span className="text-slate-400">{row.desc}</span>
                  {"\n"}
                </span>
              );
            })}
            <span className="text-slate-700">
              {"----------------------------------------------------------------------------"}
            </span>
            {"\n"}
            <span className="font-semibold text-slate-200">{" Quick Commands:"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws guide [server] [client] "}</span>
            <span className="text-slate-400">{"-> Copy-paste configs & instructions for any agent"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws server                  "}</span>
            <span className="text-slate-400">{"-> Route discovered child-server tools through the gateway"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws run <server>            "}</span>
            <span className="text-slate-400">{"-> Launch individual MCP server over stdio"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws config [db|ssh|tsc]     "}</span>
            <span className="text-slate-400">{"-> Interactive wizard for DBs, SSH keys, & TS projects"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws doctor [--fix-path]     "}</span>
            <span className="text-slate-400">{"-> Run health checks (COM, Python, DB, Git, PATH)"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws list                    "}</span>
            <span className="text-slate-400">{"-> Show concise server inventory"}</span>
            {"\n"}
            <span className="text-sky-300">{"   mws update [server|all]     "}</span>
            <span className="text-slate-400">{"-> Check & upgrade to latest PyPI version"}</span>
            {"\n"}
            <span className="text-slate-600">
              {"============================================================================"}
            </span>
          </pre>
        </div>
      </div>
    </div>
  );
}
