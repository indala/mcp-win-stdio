"use client";

import Link from "next/link";
import { useState } from "react";

import { SITE_INFO } from "@/data/mws";

const SERVERS = ["git", "explorer", "tsc", "terminal", "db", "excel", "excel-db", "word", "ssh", "rag", "arch"];

const ROUTES = [
  { ask: "Why is my build failing?", use: ["explorer", "tsc", "git"] },
  { ask: "Export this schema diff to Excel", use: ["db", "excel-db", "excel"] },
  { ask: "Check the service on my Linux box", use: ["ssh", "terminal"] },
  { ask: "Draw this repo’s architecture", use: ["rag", "arch", "explorer"] },
];

export function SwitchboardHero() {
  const [i, setI] = useState(0);
  const route = ROUTES[i];

  return (
    <section className="sb-hero relative isolate overflow-hidden border-b border-border">
      <div className="fx-grid" aria-hidden="true" />
      <svg className="fx-traces" viewBox="0 0 1200 600" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
        {["M-20 90H260L320 150H520", "M-20 520H180L250 450V390H420", "M1220 70H980L920 130H760", "M1220 540H900L840 480H640"].map((d) => (
          <g key={d}>
            <path d={d} pathLength={1} className="fx-draw" />
            <path d={d} pathLength={1} className="fx-pulse" />
          </g>
        ))}
      </svg>
      <div className="mx-auto grid max-w-6xl gap-10 px-4 py-14 sm:px-6 lg:grid-cols-[1fr_1.05fr] lg:items-center lg:px-8 lg:py-20">
        <div className="min-w-0">
          <h1 className="text-5xl font-bold leading-[1.02] tracking-tighter sm:text-6xl">One connection. <span className="fx-mark">Your whole workspace.</span></h1>
          <p className="mt-5 max-w-md text-lg leading-relaxed text-muted-foreground">
            mws is a local MCP gateway for Windows. Your AI client adds one server and finds the right tools when it needs them.
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <Link href="/docs/getting-started" className="sb-primary">Install guide</Link>
            <Link href="/docs/servers" className="sb-secondary">Browse servers</Link>
          </div>
          <p className="mt-5 text-xs text-muted-foreground">
            Version {SITE_INFO.version}, {SITE_INFO.license} license, Python {SITE_INFO.pythonVersion}
          </p>
        </div>

        <div className="sb-board min-w-0">
          <p className="mb-3 text-sm font-semibold">Try a request</p>
          <div className="grid gap-2 sm:grid-cols-2">
            {ROUTES.map((r, n) => (
              <button key={r.ask} type="button" aria-pressed={n === i} onClick={() => setI(n)} className="sb-ask">
                {r.ask}
              </button>
            ))}
          </div>
          <div key={i} className="sb-wire" aria-hidden="true" />
          <div className="sb-gateway">mws gateway</div>
          <div key={`w${i}`} className="sb-wire" aria-hidden="true" />
          <ul className="grid grid-cols-3 gap-2 sm:grid-cols-4" aria-live="polite">
            {SERVERS.map((s) => {
              const on = route.use.includes(s);
              return (
                <li key={s} data-on={on} className="sb-server">
                  {s}
                  {on && <span className="sr-only"> (used)</span>}
                </li>
              );
            })}
          </ul>
          <p className="mt-3 text-xs text-muted-foreground">Example routing. Only the servers a request needs are started.</p>
        </div>
      </div></section>
  );
}
