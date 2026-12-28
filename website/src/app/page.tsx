import type { Metadata } from "next";
import Link from "next/link";
import { CodeBlock } from "@/components/CodeBlock";
import { SwitchboardHero } from "@/components/SwitchboardHero";
import { getServerToolCounts } from "@/lib/tool-counts";
import { SITE_INFO } from "@/data/mws";

export const metadata: Metadata = { alternates: { canonical: "/" } };

const jsonLd = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: SITE_INFO.name,
  applicationCategory: "DeveloperApplication",
  operatingSystem: "Windows 10, Windows 11",
  softwareVersion: SITE_INFO.version,
  url: SITE_INFO.url,
  description: SITE_INFO.description,
};

const FEATURES = [
  {
    title: "Connect your AI client",
    gain: "Get the exact file path and snippet for your client. mws never edits client configs for you.",
    code: "mws guide claude\nmws guide cursor\nmws guide codex",
    href: "/docs/getting-started",
    link: "Setup by client",
  },
  {
    title: "Configure once, use everywhere",
    gain: "Keep database, SSH and TypeScript settings in one place, globally or per project.",
    code: "mws config\nmws config db\nmws config ssh\nmws config tsc",
    href: "/docs/cli/config",
    link: "Configuration",
  },
  {
    title: "Reach your tools remotely",
    gain: "Open a Cloudflare, ngrok or direct tunnel. It starts read-only with OAuth, and you choose which servers are exposed.",
    code: "mws tunnel\nmws tunnel --type ngrok\nmws tunnel --allow-servers git,rag",
    href: "/docs/security",
    link: "Tunnel security",
  },
  {
    title: "Check and maintain from the CLI",
    gain: "See what is installed, find PATH or dependency problems, and upgrade.",
    code: "mws doctor\nmws status\nmws list\nmws update",
    href: "/docs/cli",
    link: "All commands",
  },
];

const SERVER_COUNTS = getServerToolCounts();

const BUILT_IN = [
  ["git", SERVER_COUNTS.bySlug.git ?? 0, "Commits, diffs, pull requests"],
  ["excel", SERVER_COUNTS.bySlug.excel ?? 0, "Query, edit and export workbooks"],
  ["db", SERVER_COUNTS.bySlug.db ?? 0, "Schemas, queries, health audits"],
  ["ssh", SERVER_COUNTS.bySlug.ssh ?? 0, "Linux hosts, services, files"],
  ["word", SERVER_COUNTS.bySlug.word ?? 0, "Edit documents, export PDF"],
  ["explorer", SERVER_COUNTS.bySlug.explorer ?? 0, "Search and edit project files"],
  ["tsc", SERVER_COUNTS.bySlug.tsc ?? 0, "Watch TypeScript errors"],
  ["rag", SERVER_COUNTS.bySlug.rag ?? 0, "Index docs and repositories"],
  ["excel-db", SERVER_COUNTS.bySlug["excel-db"] ?? 0, "Move and reconcile data"],
  ["terminal", SERVER_COUNTS.bySlug.terminal ?? 0, "Run commands in PowerShell or WSL"],
  ["arch", SERVER_COUNTS.bySlug.arch ?? 0, "Trace code and draw diagrams"],
] as const;

export default function HomePage() {
  return (
    <div className="home">
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }} />
      <SwitchboardHero />

      <div className="fx-marquee border-b border-border py-4">
        <p className="sr-only">Works with Claude, ChatGPT and Codex, Gemini, Cursor, Windsurf, GitHub Copilot, Kiro and OpenCode.</p>
        <div className="fx-track" aria-hidden="true">
          {[0, 1].map((n) => (
            <ul key={n}>
              {["Claude", "ChatGPT / Codex", "Gemini", "Cursor", "Windsurf", "GitHub Copilot", "Kiro", "OpenCode"].map((c) => (
                <li key={c}>{c}</li>
              ))}
            </ul>
          ))}
        </div>
      </div>
<section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <h2 className="text-3xl font-bold tracking-tight sm:text-4xl"><span className="fx-mark">What you can do with mws</span></h2>
        {FEATURES.map((f) => (
          <div key={f.title} className="grid gap-5 border-b border-border py-10 md:grid-cols-2 md:items-center">
            <div className="min-w-0">
              <h3 className="text-xl font-bold">{f.title}</h3>
              <p className="mt-2 max-w-md leading-relaxed text-muted-foreground">{f.gain}</p>
              <Link href={f.href} className="mt-3 inline-block text-sm font-semibold underline underline-offset-4">{f.link}</Link>
            </div>
            <div className="min-w-0">
              <CodeBlock label={f.title} language="powershell" code={f.code} />
            </div>
          </div>
        ))}
      </section>

      <section className="surface-band border-y border-border">
        <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
          <h2 className="text-3xl font-bold tracking-tight"><span className="fx-mark">Built-in MCP servers</span></h2>
          <p className="mt-2 text-muted-foreground">Ready behind the one gateway connection.</p>
          <ul className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {BUILT_IN.map(([name, tools, use]) => (
              <li key={name} className="card card-hover p-4">
                <div className="flex justify-between gap-2 font-bold">
                  <span>{name}</span>
                  <span className="text-xs font-medium text-muted-foreground">{tools} tools</span>
                </div>
                <p className="mt-1 text-sm text-muted-foreground">{use}</p>
              </li>
            ))}
          </ul>
          <Link href="/docs/servers" className="sb-secondary mt-8 inline-block">Browse servers</Link>
        </div>
      </section>

      <section className="mx-auto grid max-w-6xl gap-6 px-4 py-16 sm:px-6 md:grid-cols-2 md:items-center lg:px-8">
        <div className="min-w-0">
          <h2 className="text-3xl font-bold tracking-tight"><span className="fx-mark">Bring your own MCP servers</span></h2>
          <svg className="fx-sketch" viewBox="0 0 320 90" role="img" aria-label="Your server plugging into the mws gateway">
            <path pathLength={1} d="M8 22 H92 V68 H8 Z" />
            <path pathLength={1} d="M92 45 C130 45 130 20 165 30 S200 62 228 45" />
            <path pathLength={1} d="M216 34 L230 45 L216 56" />
            <path pathLength={1} d="M232 18 H312 V72 H232 Z" />
            <text x="50" y="50">yours</text>
            <text x="272" y="50">mws</text>
          </svg>
          <p className="mt-3 max-w-md leading-relaxed text-muted-foreground">
            Add a foreign MCP server once. mws tests it before saving, then serves it through the same connection.
          </p>
          <Link href="/docs/getting-started" className="sb-primary mt-6 inline-block">Install guide</Link>
        </div>
        <div className="min-w-0">
          <CodeBlock label="Foreign MCP setup" language="powershell" code={"mws mcp add fetch --command uvx --args mcp-server-fetch\nmws mcp list\nmws mcp disable fetch"} />
        </div>
      </section>
    </div>
  );
}
