"use client";

import { useState } from "react";
import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, Terminal } from "lucide-react";

type TabId = "config" | "tunnel" | "guide";

const TABS: { id: TabId; cmd: string; caption: string; output: string }[] = [
  {
    id: "config",
    cmd: "mws config",
    caption: "No need to memorize flags—just run mws config and pick a number.",
    output: `C:\\Users\\<your-profile>>mws config

=================================================================
   mcp-win-stdio Interactive Configuration Hub
=================================================================
Central location: ~/.mcp-win-stdio/ (Zero environment variables)

Select configuration domain:
  [1] Database Connections (PostgreSQL, MySQL, SQLite)
  [2] SSH Remote Hosts & Private PEM Keys
  [3] TypeScript Watcher Projects & tsconfig.json
  [4] Gateway Server Settings (Idle reaper, custom MCPs)
  [5] View all saved configurations
  [6] Exit

Enter choice (1-6) [default: 5]:`,
  },
  {
    id: "tunnel",
    cmd: "mws tunnel",
    caption: "Review and adjust tunnel provider, security mode, port, and auth in one menu.",
    output: `C:\\Users\\<your-profile>>mws tunnel

============================================================
         MWS REMOTE TUNNEL PRE-FLIGHT CONFIGURATION
============================================================
 • Scope:            Workspace (C:\\Users\\<your-profile>\\.mcp-win-stdio\\config.json)
 • Tunnel Type:      NGROK
 • Auth Mode:        OAUTH (OAuth 2.0 (Gemini/ChatGPT))
 • Security Mode:    READ_WRITE (Protected + explicit auth)
 • Local Bridge:     http://127.0.0.1:8080
 • Auth Method:      OAuth 2.0 PKCE (Dynamic Registration & Terminal PIN Verification)
 • MFA Policy:       pin_only
 • Tool Scope:       All servers
------------------------------------------------------------
 [1] Start Tunnel with these settings
 [2] Change Tunnel Type (currently: ngrok)
 [3] Toggle Security Mode (currently: read_write)
 [4] Change Local Bridge Port (currently: 8080)
 [5] Cycle Auth Mode (currently: oauth)
 [7] Set ngrok Custom Domain (currently: Auto)
 [8] Save current tunnel settings to config
 [9] Change MFA Policy (currently: pin_only)
 [Q] Cancel & Exit
------------------------------------------------------------
Select an option [1-9, Q]:`,
  },
  {
    id: "guide",
    cmd: "mws guide",
    caption: "Prints ready-to-paste snippets for every AI client—including the full Python path fallback.",
    output: `C:\\Users\\<your-profile>>mws guide

================================================================================
   mws Universal MCP Guide — Multi-Agent Configuration Hub
================================================================================

Zero-Mutation Philosophy: mws never modifies your agent's config files automatically.
Simply copy and paste the snippet below into your AI client of choice!

--------------------------------------------------------------------------------
 RECOMMENDED: Unified On-Demand Gateway (Single Entry Point)
--------------------------------------------------------------------------------
{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}

(Recommended full Python path if 'mws' is not on your AI app's PATH):
{
  "mcpServers": {
    "mws": {
      "command": "C:/Users/<your-profile>/AppData/Local/Programs/Python/Python314/python.exe",
      "args": ["-m", "mcp_win_stdio.server"]
    }
  }
}

--------------------------------------------------------------------------------
 Supported AI Clients & Windows Configuration Paths:
--------------------------------------------------------------------------------
  1. Gemini & Antigravity IDE    -> %USERPROFILE%\\.gemini\\config\\mcp_config.json
  2. Claude Desktop              -> %APPDATA%\\Claude\\claude_desktop_config.json
  3. Claude Code CLI             -> %USERPROFILE%\\.claude.json
  4. ChatGPT Desktop & Codex     -> %USERPROFILE%\\.codex\\config.toml
  5. Cursor AI IDE               -> %APPDATA%\\Cursor\\User\\mcp.json
  6. Kiro IDE                    -> %APPDATA%\\Kiro\\mcp.json
  7. OpenCode                    -> %USERPROFILE%\\.opencode\\mcp.json
  8. Codeium Windsurf            -> %USERPROFILE%\\.codeium\\windsurf\\mcp_config.json
  9. GitHub Copilot (VS Code)    -> %APPDATA%\\Code\\User\\mcp.json
================================================================================`,
  },
];

export function InteractiveCliPreview() {
  const [active, setActive] = useState<TabId>("config");
  const current = TABS.find((t) => t.id === active) ?? TABS[0];

  const handleKeyDown = (e: React.KeyboardEvent, idx: number) => {
    let nextIdx = idx;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % TABS.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + TABS.length) % TABS.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TABS.length - 1;
    else return;
    e.preventDefault();
    setActive(TABS[nextIdx].id);
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold text-foreground">Interactive Menus</h2>
        <Link
          href="/docs/cli/tunnel"
          className="inline-flex items-center gap-1.5 text-xs font-medium transition-colors hover:underline"
          style={{ color: "var(--accent-text)" }}
        >
          <span>Try full mws tunnel simulator</span>
          <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>

      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Interactive CLI previews">
        {TABS.map((t, idx) => {
          const isActive = active === t.id;
          return (
            <button
              key={t.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              tabIndex={isActive ? 0 : -1}
              onClick={() => setActive(t.id)}
              onKeyDown={(e) => handleKeyDown(e, idx)}
              className={`relative inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 font-mono text-xs font-medium transition-colors ${
                isActive
                  ? "border-sky-500/60 text-sky-700 dark:text-sky-300"
                  : "border-border bg-muted/50 text-muted-foreground hover:border-sky-500/40 hover:text-foreground"
              }`}
            >
              {isActive && (
                <motion.span
                  layoutId="cli-preview-tab"
                  transition={{ type: "spring", stiffness: 420, damping: 34 }}
                  className="absolute inset-0 rounded-xl bg-sky-500/15"
                />
              )}
              <Terminal aria-hidden="true" className="relative z-10 h-3.5 w-3.5" />
              <span className="relative z-10">{t.cmd}</span>
            </button>
          );
        })}
      </div>

      <p className="text-xs text-muted-foreground">{current.caption}</p>

      <div className="terminal-dark overflow-hidden rounded-2xl border border-slate-700/80 bg-[#0b1120]">
        <div className="terminal-bar flex items-center gap-2 border-b border-slate-800 bg-[#0c1220] px-4 py-2 font-mono text-[11px] text-slate-300">
          <Terminal aria-hidden="true" className="h-3.5 w-3.5 text-sky-400" />
          Command Prompt — {current.cmd}
        </div>
        <div className="p-3 sm:p-5">
          <AnimatePresence mode="wait">
            <motion.pre
              key={current.id}
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.18 }}
              className="whitespace-pre-wrap break-words font-mono text-[11px] leading-[1.6] text-slate-300 sm:text-[11.5px]"
            >
              {current.output}
            </motion.pre>
          </AnimatePresence>
        </div>
      </div>
    </div>
  );
}
