import Link from "next/link";
import {
  ArrowRight,
  Code2,
  ExternalLink,
  FileSpreadsheet,
  Plug,
  Server,
  Terminal,
} from "lucide-react";
import { InstallTabs } from "@/components/InstallTabs";
import { MwsTerminalBanner } from "@/components/MwsTerminalBanner";
import {
  HeroEntrance,
  SectionReveal,
  StaggerGrid,
  StaggerItem,
} from "@/components/MotionPrimitives";
import { CLI_COMMANDS, CLI_GROUPS } from "@/data/cli";
import { SERVER_META } from "@/data/servers";
import { SITE_INFO } from "@/data/mws";

const SUPPORTED_CLIENTS = [
  "Claude Desktop & Code",
  "ChatGPT / Codex",
  "Gemini / Antigravity",
  "Cursor",
  "Windsurf",
  "GitHub Copilot",
  "Kiro",
  "OpenCode",
];

const USE_CASES = [
  {
    icon: Code2,
    accent: "text-sky-400 border-sky-500/25 bg-sky-500/10",
    title: "Code & Git",
    desc: "Explore repos, manage Git & GitHub PRs, catch TypeScript errors, and run commands.",
    servers: ["git", "explorer", "tsc", "terminal"],
  },
  {
    icon: FileSpreadsheet,
    accent: "text-emerald-400 border-emerald-500/25 bg-emerald-500/10",
    title: "Office & Data",
    desc: "Query Excel workbooks, edit Word docs & export PDFs, run safe SQL, and stream DB tables.",
    servers: ["excel", "word", "db", "excel-db"],
  },
  {
    icon: Server,
    accent: "text-violet-400 border-violet-500/25 bg-violet-500/10",
    title: "Servers & Knowledge",
    desc: "Manage Linux hosts over SSH, index docs/repos for search, and generate architecture diagrams.",
    servers: ["ssh", "rag", "arch"],
  },
];

const jsonLd = {
  "@context": "https://schema.org",
  "@type": "SoftwareApplication",
  name: SITE_INFO.name,
  applicationCategory: "DeveloperApplication",
  operatingSystem: "Windows 10, Windows 11",
  softwareVersion: SITE_INFO.version,
  license: "https://opensource.org/licenses/MIT",
  url: SITE_INFO.url,
  description: SITE_INFO.description,
  author: {
    "@type": "Person",
    name: SITE_INFO.author,
  },
};

export default function HomePage() {
  return (
    <div className="relative">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(jsonLd) }}
      />

      {/* Hero */}
      <section className="relative overflow-hidden border-b border-slate-800/80">
        <div className="glow-top pointer-events-none absolute inset-0" />
        <div className="bg-grid pointer-events-none absolute inset-0 opacity-45" />

        <div className="relative mx-auto max-w-6xl px-4 pb-16 pt-14 sm:px-6 sm:pb-20 sm:pt-20 lg:px-8">
          <HeroEntrance className="mx-auto max-w-3xl text-center">
            <div className="inline-flex items-center gap-2 rounded-full border border-sky-500/30 bg-sky-500/10 px-3.5 py-1 text-xs font-medium text-sky-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" aria-hidden="true" />
              <span className="font-mono tabular-nums">v{SITE_INFO.version}</span>
              <span className="text-slate-500">·</span>
              <span>MIT</span>
              <span className="text-slate-500">·</span>
              <span>Windows 10/11</span>
            </div>

            <h1 className="mt-6 text-4xl font-bold tracking-tight text-white sm:text-6xl">
              One MCP gateway for{" "}
              <span className="text-gradient-brand">Windows AI clients</span>
            </h1>

            <p className="mx-auto mt-4 max-w-2xl text-base leading-relaxed text-slate-300 sm:text-lg">
              Connect Claude, Cursor, Gemini, Copilot, and ChatGPT to Git, Excel, Word, databases,
              SSH, and custom MCP servers through a single config.
            </p>
          </HeroEntrance>

          <HeroEntrance delay={0.1} className="mt-8">
            <InstallTabs />
          </HeroEntrance>

          <HeroEntrance delay={0.18} className="mt-7 flex flex-wrap items-center justify-center gap-3">
            <Link
              href="/docs"
              className="inline-flex items-center gap-2 rounded-xl bg-sky-500 px-5 py-2.5 text-sm font-semibold text-white shadow-sm shadow-sky-500/25 transition hover:-translate-y-0.5 hover:bg-sky-400"
            >
              Get Started
              <ArrowRight aria-hidden="true" className="h-4 w-4" />
            </Link>
            <Link
              href="/servers"
              className="inline-flex items-center gap-2 rounded-xl border border-slate-700 bg-slate-900/70 px-5 py-2.5 text-sm font-semibold text-slate-200 transition hover:-translate-y-0.5 hover:border-sky-400/60"
            >
              Browse Servers
            </Link>
            <a
              href={SITE_INFO.releasesUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 rounded-xl border border-slate-800 px-4 py-2.5 text-xs font-medium text-slate-400 transition hover:border-slate-700 hover:text-slate-100"
            >
              Releases
              <ExternalLink aria-hidden="true" className="h-3 w-3" />
            </a>
          </HeroEntrance>

          <HeroEntrance delay={0.24} className="mx-auto mt-10 flex max-w-4xl flex-wrap items-center justify-center gap-2">
            {SUPPORTED_CLIENTS.map((client) => (
              <span
                key={client}
                className="rounded-full border border-slate-800/90 bg-slate-900/50 px-3 py-1 text-xs text-slate-300"
              >
                {client}
              </span>
            ))}
          </HeroEntrance>
        </div>
      </section>

      {/* Terminal Preview */}
      <section className="surface-band border-b border-slate-800/80">
        <SectionReveal className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
          <MwsTerminalBanner />
        </SectionReveal>
      </section>

      {/* Built-in Servers by Domain */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
          <div>
            <h2 className="text-2xl font-bold tracking-tight text-white">
              Modular built-in servers
            </h2>
            <p className="mt-1 text-sm text-slate-400">
              Install only what you need—or add third-party MCP servers with{" "}
              <code className="font-mono text-xs text-emerald-300">mws mcp add</code>.
            </p>
          </div>
          <Link
            href="/servers"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-400 hover:text-sky-300"
          >
            All 11 servers
            <ArrowRight aria-hidden="true" className="h-4 w-4" />
          </Link>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-5 lg:grid-cols-3">
          {USE_CASES.map((group) => {
            const Icon = group.icon;
            return (
              <StaggerItem key={group.title} className="card card-hover flex flex-col justify-between p-5">
                <div>
                  <div className="flex items-center gap-3">
                    <div
                      className={`inline-flex h-9 w-9 items-center justify-center rounded-xl border ${group.accent}`}
                    >
                      <Icon aria-hidden="true" className="h-4 w-4" />
                    </div>
                    <h3 className="text-base font-semibold text-white">{group.title}</h3>
                  </div>
                  <p className="mt-3 text-sm leading-relaxed text-slate-400">{group.desc}</p>
                </div>

                <div className="mt-5 flex flex-wrap gap-2 border-t border-slate-800/80 pt-3.5">
                  {group.servers.map((slug) => {
                    const meta = SERVER_META[slug];
                    if (!meta) return null;
                    return (
                      <Link
                        key={slug}
                        href={`/servers/${slug}`}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs font-medium text-slate-200 transition hover:border-sky-400/50 hover:text-sky-300"
                      >
                        {meta.name}
                      </Link>
                    );
                  })}
                </div>
              </StaggerItem>
            );
          })}
        </StaggerGrid>

        <SectionReveal delay={0.08} className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/25 bg-emerald-950/15 px-5 py-3.5">
          <div className="flex items-center gap-2.5 text-sm text-slate-300">
            <Plug aria-hidden="true" className="h-4 w-4 shrink-0 text-emerald-400" />
            <span>
              Bring your own stdio MCP servers (<code className="font-mono text-xs text-emerald-300">npx</code>,{" "}
              <code className="font-mono text-xs text-emerald-300">uvx</code>,{" "}
              <code className="font-mono text-xs text-emerald-300">python</code>) with{" "}
              <code className="font-mono text-xs text-emerald-300">mws mcp add</code>.
            </span>
          </div>
          <Link
            href="/cli/mcp"
            className="text-xs font-semibold text-emerald-300 hover:underline"
          >
            Docs →
          </Link>
        </SectionReveal>
      </section>

      {/* Everyday CLI */}
      <section className="surface-band border-t border-slate-800/80">
        <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
          <SectionReveal className="mb-8 flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
            <h2 className="text-2xl font-bold tracking-tight text-white">CLI commands</h2>
            <Link
              href="/cli"
              className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-400 hover:text-sky-300"
            >
              Full reference
              <ArrowRight aria-hidden="true" className="h-4 w-4" />
            </Link>
          </SectionReveal>

          <div className="space-y-6">
            {CLI_GROUPS.map((group) => {
              const cmds = CLI_COMMANDS.filter((c) => c.group === group);
              return (
                <div key={group}>
                  <h3 className="mb-2.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    {group}
                  </h3>
                  <StaggerGrid className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    {cmds.map((cmd) => (
                      <StaggerItem key={cmd.slug}>
                        <Link
                          href={`/cli/${cmd.slug}`}
                          className="card card-hover group block h-full p-3.5"
                        >
                          <div className="flex items-center justify-between">
                            <code className="flex items-center gap-1.5 font-mono text-sm font-semibold text-sky-300">
                              <Terminal aria-hidden="true" className="h-3.5 w-3.5 opacity-80" />
                              {cmd.name}
                            </code>
                            <ArrowRight aria-hidden="true" className="h-3.5 w-3.5 text-slate-600 transition group-hover:translate-x-0.5 group-hover:text-sky-400" />
                          </div>
                          <p className="mt-1.5 line-clamp-2 text-xs leading-relaxed text-slate-400">
                            {cmd.tagline}
                          </p>
                        </Link>
                      </StaggerItem>
                    ))}
                  </StaggerGrid>
                </div>
              );
            })}
          </div>
        </div>
      </section>
    </div>
  );
}
