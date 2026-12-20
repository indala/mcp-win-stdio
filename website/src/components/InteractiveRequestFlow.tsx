"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowRight, Cpu, MessageSquare, Play, ShieldCheck, Search } from "lucide-react";

const FLOW_STEPS = [
  {
    id: "ask",
    icon: MessageSquare,
    shortLabel: "1. You ask",
    title: "Your AI assistant receives a normal request",
    functional:
      "You ask Claude, Cursor, Copilot, or Gemini something ordinary—like checking failing tests, summarizing an Excel file, or comparing two database schemas.",
    technical:
      "The MCP client sends a request to the single `mws server` stdio gateway (or authenticated `mws tunnel`). It only needs to see a compact gateway surface instead of hundreds of child schemas upfront.",
  },
  {
    id: "discover",
    icon: Search,
    shortLabel: "2. Find capability",
    title: "MWS finds the right server on demand",
    functional:
      "Instead of keeping every integration loaded in every chat, MWS locates only the relevant capability so your AI stays fast and focused.",
    technical:
      "`search_tools` and `describe_tool` inspect live registries across installed built-in packages, custom Python plugins, and registered foreign stdio MCP servers.",
  },
  {
    id: "authorize",
    icon: ShieldCheck,
    shortLabel: "3. Check rules",
    title: "Your permission rules are checked before anything runs",
    functional:
      "If you're in safe read-only mode—especially over a remote tunnel—MWS blocks write actions or unverified third-party servers automatically.",
    technical:
      "Every invocation passes through `core/gateway_authorization.py`: permission ceiling (`read_only` / `read_write`), scope filters, trusted transport session identity, and principal ownership checks. Missing context fails closed.",
  },
  {
    id: "spawn",
    icon: Cpu,
    shortLabel: "4. Run separately",
    title: "The target server starts only when needed",
    functional:
      "Only the integration you actually used wakes up. When you're done, MWS cleans up child processes so nothing hangs around on Windows.",
    technical:
      "The lazy process pool acquires a lease on the target child process, tracks lifecycle generations, and uses Windows Job Objects where available to terminate child trees cleanly on shutdown.",
  },
  {
    id: "return",
    icon: Play,
    shortLabel: "5. Return safely",
    title: "Results come back clean and redacted",
    functional:
      "Known secrets from your config are masked before the answer reaches your AI chat, and large multi-step jobs stay neatly structured.",
    technical:
      "Outputs pass through structured secret redaction and MCP text-content normalization. Large results can be saved as atomic artifacts bound to the creating principal and session.",
  },
];

export function InteractiveRequestFlow() {
  const [activeId, setActiveId] = useState(FLOW_STEPS[0].id);
  const current = FLOW_STEPS.find((s) => s.id === activeId) ?? FLOW_STEPS[0];
  const CurrentIcon = current.icon;

  return (
    <div className="rounded-2xl border border-border bg-card p-5 sm:p-7">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="font-mono text-[11px] font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
            Interactive Walkthrough
          </p>
          <h3 className="mt-1 text-lg font-semibold text-foreground">
            Follow a single request end to end
          </h3>
        </div>
        <span className="text-xs text-muted-foreground">Click any step to compare views</span>
      </div>

      {/* Step selector strip */}
      <div className="mt-5 flex flex-wrap items-center gap-2" role="tablist" aria-label="Request lifecycle steps">
        {FLOW_STEPS.map((step, i) => {
          const Icon = step.icon;
          const active = step.id === activeId;
          return (
            <div key={step.id} className="flex items-center gap-2">
              <button
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setActiveId(step.id)}
                className={`relative inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-medium transition-colors ${
                  active
                    ? "border-sky-500/60 text-sky-700 dark:text-sky-300"
                    : "border-border bg-muted/50 text-muted-foreground hover:border-sky-500/40 hover:text-foreground"
                }`}
              >
                {active && (
                  <motion.span
                    layoutId="request-flow-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-xl bg-sky-500/15"
                  />
                )}
                <Icon aria-hidden="true" className="relative z-10 h-3.5 w-3.5" />
                <span className="relative z-10">{step.shortLabel}</span>
              </button>
              {i < FLOW_STEPS.length - 1 && (
                <ArrowRight aria-hidden="true" className="hidden h-3.5 w-3.5 text-slate-600 sm:block" />
              )}
            </div>
          );
        })}
      </div>

      {/* Dual functional + technical detail card */}
      <AnimatePresence mode="wait">
        <motion.div
          key={current.id}
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
          className="mt-6 rounded-xl border border-border bg-muted/35 p-5"
        >
          <div className="flex items-center gap-2.5 text-foreground">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-sky-500/30 bg-sky-500/10 text-sky-600 dark:text-sky-400">
              <CurrentIcon aria-hidden="true" className="h-4 w-4" />
            </span>
            <h4 className="text-base font-semibold">{current.title}</h4>
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-2">
            <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.06] p-4">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-wider text-emerald-700 dark:text-emerald-400">
                Plain English
              </p>
              <p className="mt-2 text-sm leading-relaxed text-foreground">{current.functional}</p>
            </div>
            <div className="rounded-xl border border-sky-500/25 bg-sky-500/[0.06] p-4">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-wider text-sky-700 dark:text-sky-400">
                Under the Hood
              </p>
              <p className="mt-2 text-sm leading-relaxed text-foreground">{current.technical}</p>
            </div>
          </div>
        </motion.div>
      </AnimatePresence>
    </div>
  );
}
