"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, Copy } from "lucide-react";

const INSTALL_OPTIONS = [
  {
    id: "pip",
    label: "pip",
    cmd: "pip install mcp-win-stdio",
    full: 'pip install "mcp-win-stdio[all]"',
    hint: "Standard Python install, or add [all] for every built-in server.",
  },
  {
    id: "uv",
    label: "uv",
    cmd: "uv tool install mcp-win-stdio",
    full: "uv pip install mcp-win-stdio",
    hint: "Isolated CLI install with uv tool, or uv pip inside a virtualenv.",
  },
] as const;

export function InstallTabs() {
  const [active, setActive] = useState<"pip" | "uv">("pip");
  const [copied, setCopied] = useState<"main" | "extra" | null>(null);

  const current = INSTALL_OPTIONS.find((o) => o.id === active) ?? INSTALL_OPTIONS[0];

  const copy = async (text: string, which: "main" | "extra") => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(which);
      setTimeout(() => setCopied(null), 1600);
    } catch {
      // Clipboard unavailable
    }
  };

  return (
    <div className="terminal-dark mx-auto w-full max-w-2xl overflow-hidden rounded-2xl border border-slate-700/70 bg-[#0b1120] shadow-[0_24px_80px_-24px_rgba(2,132,199,0.22)]">
      {/* Header tabs */}
      <div className="terminal-bar flex items-center justify-between border-b border-slate-800/90 bg-slate-900/80 px-4 py-2">
        <div className="flex items-center gap-1" role="tablist" aria-label="Package manager">
          {INSTALL_OPTIONS.map((opt) => {
            const isActive = active === opt.id;
            return (
              <button
                key={opt.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                onClick={() => setActive(opt.id)}
                className={`relative rounded-md px-3 py-1 font-mono text-xs font-medium transition-colors ${
                  isActive
                    ? "text-sky-300"
                    : "text-slate-400 hover:text-slate-200"
                }`}
              >
                {isActive && (
                  <motion.span
                    layoutId="install-active-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-md bg-sky-500/20 ring-1 ring-inset ring-sky-400/40"
                  />
                )}
                <span className="relative z-10">{opt.label}</span>
              </button>
            );
          })}
        </div>
        <span className="font-mono text-[11px] text-slate-500">PowerShell · CMD</span>
      </div>

      {/* Main command */}
      <div className="flex items-center justify-between gap-3 px-4 py-4 sm:px-5">
        <div className="flex min-w-0 flex-1 items-center gap-2.5 overflow-x-auto font-mono text-sm sm:text-[15px]">
          <span aria-hidden="true" className="select-none font-semibold text-emerald-400">
            &gt;
          </span>
          <AnimatePresence mode="wait">
            <motion.code
              key={current.id}
              initial={{ opacity: 0, y: 5 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -5 }}
              transition={{ duration: 0.16 }}
              translate="no"
              className="whitespace-nowrap text-slate-100"
            >
              {current.cmd}
            </motion.code>
          </AnimatePresence>
        </div>
        <button
          type="button"
          onClick={() => copy(current.cmd, "main")}
          aria-label={`Copy ${current.cmd}`}
          className="terminal-btn inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-slate-700/80 bg-slate-900 text-slate-400 transition hover:border-sky-400/60 hover:text-sky-300"
        >
          {copied === "main" ? (
            <Check aria-hidden="true" className="h-4 w-4 text-emerald-400" />
          ) : (
            <Copy aria-hidden="true" className="h-4 w-4" />
          )}
        </button>
      </div>

      {/* Secondary / full suite row */}
      <div className="terminal-footer flex flex-col justify-between gap-2 border-t border-slate-800/80 bg-slate-950/60 px-4 py-2.5 sm:flex-row sm:items-center sm:px-5">
        <p className="text-[11px] text-slate-400">{current.hint}</p>
        <button
          type="button"
          onClick={() => copy(current.full, "extra")}
          aria-live="polite"
          className="terminal-btn inline-flex shrink-0 items-center gap-1.5 rounded-md border border-slate-800 bg-slate-900/90 px-2.5 py-1 font-mono text-[11px] text-slate-300 transition hover:border-sky-400/50 hover:text-sky-300"
        >
          {copied === "extra" ? (
            <>
              <Check aria-hidden="true" className="h-3 w-3 text-emerald-400" />
              Copied
            </>
          ) : (
            <>
              <Copy aria-hidden="true" className="h-3 w-3 opacity-70" />
              {current.full}
            </>
          )}
        </button>
      </div>
    </div>
  );
}
