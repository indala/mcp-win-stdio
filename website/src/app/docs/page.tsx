import type { Metadata } from "next";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  Blocks,
  Code2,
  ExternalLink,
  EyeOff,
  FileSpreadsheet,
  Layers,
  Lock,
  Plug,
  Server,
  ShieldCheck,
  Terminal,
  Workflow,
  Zap,
} from "lucide-react";
import { InstallTabs } from "@/components/InstallTabs";
import { InteractiveRequestFlow } from "@/components/InteractiveRequestFlow";
import { MwsTerminalBanner } from "@/components/MwsTerminalBanner";
import {
  HeroEntrance,
  SectionReveal,
  StaggerGrid,
  StaggerItem,
} from "@/components/MotionPrimitives";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { GATEWAY_META_TOOLS, SITE_INFO } from "@/data/mws";
import { SERVER_META } from "@/data/servers";
import { cn } from "@/lib/utils";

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

const PROBLEM_SOLUTION = [
  {
    icon: Zap,
    problem: "Schema bloat",
    solution: "On-demand discovery",
    desc: "Instead of loading hundreds of tool schemas into every prompt, search_tools and describe_tool pull only what the current task needs.",
    accent: "text-sky-600 dark:text-sky-400",
  },
  {
    icon: Layers,
    problem: "Fragmented configs & hung processes",
    solution: "Single hub & lazy pool",
    desc: "One local config under ~/.mcp-win-stdio/. Target servers start only when used and shut down cleanly via Windows Job Objects.",
    accent: "text-emerald-600 dark:text-emerald-400",
  },
  {
    icon: ShieldCheck,
    problem: "Unbounded agent access",
    solution: "Gateway policy ceiling",
    desc: "Enforce read_only / read_write ceilings, server/tool scope filters, session-scoped context, and secret redaction at invocation time.",
    accent: "text-violet-600 dark:text-violet-400",
  },
];

const CAPABILITY_GROUPS = [
  {
    icon: Code2,
    title: "Code & Git",
    desc: "Explore large repos, manage Git & GitHub PRs, catch TypeScript errors, and run isolated terminal sessions.",
    servers: ["git", "explorer", "tsc", "terminal"],
  },
  {
    icon: FileSpreadsheet,
    title: "Office & Data",
    desc: "Query Excel workbooks, edit Word docs & export PDFs, run safe SQL, and stream database tables without context overflow.",
    servers: ["excel", "word", "db", "excel-db"],
  },
  {
    icon: Server,
    title: "Infra & Knowledge",
    desc: "Manage Linux hosts over SSH, index docs and repos for search, and generate architecture blueprints.",
    servers: ["ssh", "rag", "arch"],
  },
  {
    icon: Workflow,
    title: "Gateway Infrastructure",
    desc: "Meta-tools for discovery, parallel execution (up to 32 calls), session context, planning, reports, and reusable workflows.",
    servers: [],
    metaTools: [
      "search_tools",
      "describe_tool",
      "parallel_execute",
      "manage_context",
      "plan_engineering_task",
      "run_workflow",
    ],
  },
];

const TRUST_ITEMS = [
  {
    icon: Lock,
    title: "Local-first stdio",
    desc: "Zero open network ports by default. Remote access only runs when you explicitly start mws tunnel.",
  },
  {
    icon: ShieldCheck,
    title: "Fail-closed permissions",
    desc: "Remote tunnels default to read_only. Unverified third-party foreign MCP tools are blocked unless allowed in read_write.",
  },
  {
    icon: EyeOff,
    title: "Structured secret redaction",
    desc: "Configured secret-named env values and common token patterns are masked before results reach your AI client.",
  },
  {
    icon: Blocks,
    title: "Verifiable release surface",
    desc: `v${SITE_INFO.version} (MIT), Python ${SITE_INFO.pythonVersion}, 11 modular servers, and up to ${SITE_INFO.maxParallelCalls} parallel calls per batch.`,
  },
];

const ONBOARDING_STEPS = [
  {
    step: "01",
    title: "Install MWS",
    cmd: "pip install mcp-win-stdio",
    desc: "Install the CLI and gateway with pip or uv on Windows 10/11 (Python 3.11+).",
    href: "/docs/getting-started",
    cta: "Install guide",
  },
  {
    step: "02",
    title: "Configure once",
    cmd: "mws config",
    desc: "Set up DB profiles, SSH hosts, watched TypeScript projects, and gateway mode in one hub.",
    href: "/docs/cli/config",
    cta: "Config docs",
  },
  {
    step: "03",
    title: "Verify & connect",
    cmd: "mws doctor",
    desc: "Check installed servers and wire one stdio entry into your preferred AI client.",
    href: "/docs/cli/doctor",
    cta: "Doctor docs",
  },
];

const WORKFLOW_EXAMPLES = [
  {
    title: "AI Coding Agent",
    stack: "Git ┬╖ Explorer ┬╖ TSC",
    request: "Find why the build fails, trace the affected files, and verify the fix.",
    detail:
      "Discovers explorer, git, and tsc tools on demand, checks compiler errors in the watched project, and confirms clean diffs before finishing.",
    boundary: "Scoped to workspace paths and local stdio.",
  },
  {
    title: "Database Engineering",
    stack: "DB ┬╖ Excel DB",
    request: "Compare dev and staging schemas and export the differences to Excel.",
    detail:
      "Uses saved connection profiles via manage_context, runs read-only schema queries, and streams table outputs without blowing up prompt context.",
    boundary: "Respects read_only / read_write mode and secret redaction.",
  },
  {
    title: "Engineering Workspace",
    stack: "Explorer ┬╖ Git ┬╖ RAG ┬╖ Arch",
    request: "Explore this repository, search its docs, and draft an architecture overview.",
    detail:
      "Indexes docs and source files incrementally, combines git history with semantic lookup, and outputs structured diagrams and paired reports.",
    boundary: "Artifacts bound to creating session and principal.",
  },
  {
    title: "Remote Infrastructure",
    stack: "SSH ┬╖ Tunnel",
    request: "Check service health on a configured Linux host over an authenticated tunnel.",
    detail:
      "Routes through explicit SSH host profiles in ~/.mcp-win-stdio/ with OAuth 2.0 PKCE + TOTP MFA when remote access is enabled.",
    boundary: "Tunnels default to read_only; unverified foreign MCPs fail closed.",
  },
];

const HEALTH_LINKS = [
  { label: `Release v${SITE_INFO.version}`, href: SITE_INFO.releasesUrl },
  { label: "GitHub Actions CI", href: `${SITE_INFO.githubUrl}/actions` },
  { label: "PyPI Package", href: SITE_INFO.pypiUrl },
  { label: "Changelog", href: `${SITE_INFO.githubUrl}/blob/main/CHANGELOG.md` },
  { label: "GitHub Issues", href: `${SITE_INFO.githubUrl}/issues` },
  { label: "MIT License", href: `${SITE_INFO.githubUrl}/blob/main/LICENSE` },
];

export const metadata: Metadata = {
  alternates: {
    canonical: "/docs",
  },
};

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

      {/* 01 ┬╖ Hero */}
      <section className="relative overflow-hidden border-b border-border">
        <div className="glow-top pointer-events-none absolute inset-0" />
        <div className="bg-grid pointer-events-none absolute inset-0 opacity-35" />

        <div className="relative mx-auto max-w-6xl px-4 pb-16 pt-12 sm:px-6 sm:pb-20 sm:pt-16 lg:px-8">
          <HeroEntrance className="mx-auto max-w-3xl text-center">
            <Badge
              variant="outline"
              className="gap-2 rounded-full border-sky-500/30 bg-sky-500/10 px-3.5 py-1 text-xs font-medium text-sky-700 dark:text-sky-300"
            >
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500" aria-hidden="true" />
              <span className="font-mono tabular-nums">v{SITE_INFO.version}</span>
              <span className="opacity-50">┬╖</span>
              <span>MIT</span>
              <span className="opacity-50">┬╖</span>
              <span>Windows 10/11</span>
              <span className="opacity-50">┬╖</span>
              <span>Python {SITE_INFO.pythonVersion}</span>
            </Badge>

            <h1 className="mt-6 text-4xl font-bold tracking-tight text-foreground sm:text-5xl lg:text-6xl">
              Give your AI agents a complete{" "}
              <span className="text-gradient-brand">developer workspace</span>
            </h1>

            <p className="mx-auto mt-4 max-w-2xl text-base leading-relaxed text-muted-foreground sm:text-lg">
              Connect Claude, Cursor, Gemini, Copilot, and ChatGPT to code, Git, databases, Office
              docs, SSH, and custom MCP servers through one intelligent gatewayΓÇöbuilt for Windows.
            </p>
          </HeroEntrance>

          <HeroEntrance delay={0.1} className="mt-8">
            <InstallTabs />
          </HeroEntrance>

          <HeroEntrance
            delay={0.18}
            className="mt-7 flex flex-wrap items-center justify-center gap-3"
          >
            <Link
              href="/docs/getting-started"
              className={cn(
                buttonVariants({ size: "lg" }),
                "gap-2 bg-sky-600 text-white hover:bg-sky-500"
              )}
            >
              Get Started
              <ArrowRight aria-hidden="true" className="h-4 w-4" />
            </Link>
            <Link
              href="/docs/architecture"
              className={cn(buttonVariants({ variant: "outline", size: "lg" }), "gap-2")}
            >
              Explore Architecture
            </Link>
            <a
              href={SITE_INFO.releasesUrl}
              target="_blank"
              rel="noopener noreferrer"
              className={cn(
                buttonVariants({ variant: "ghost", size: "sm" }),
                "gap-1.5 text-muted-foreground"
              )}
            >
              Releases
              <ExternalLink aria-hidden="true" className="h-3.5 w-3.5" />
            </a>
          </HeroEntrance>

          <HeroEntrance
            delay={0.24}
            className="mx-auto mt-10 flex max-w-4xl flex-wrap items-center justify-center gap-2"
          >
            {SUPPORTED_CLIENTS.map((client) => (
              <Badge key={client} variant="secondary" className="rounded-full font-normal">
                {client}
              </Badge>
            ))}
          </HeroEntrance>
        </div>
      </section>

      {/* 02 ┬╖ Problem & Solution */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="max-w-2xl">
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
            Why MWS exists
          </p>
          <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            Stop juggling fragmented MCP servers
          </h2>
          <p className="mt-2 text-sm leading-relaxed text-muted-foreground">
            Connecting an AI client directly to 10+ separate stdio servers breaks down fast. MWS
            puts the missing infrastructure layer between your client and your tools.
          </p>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-4 md:grid-cols-3">
          {PROBLEM_SOLUTION.map((item) => {
            const Icon = item.icon;
            return (
              <StaggerItem key={item.solution}>
                <Card className="h-full border-border bg-card">
                  <CardHeader>
                    <div className="flex items-center gap-2.5">
                      <Icon aria-hidden="true" className={cn("h-4 w-4 shrink-0", item.accent)} />
                      <span className="text-xs font-medium text-muted-foreground line-through">
                        {item.problem}
                      </span>
                    </div>
                    <CardTitle className="pt-2 text-base font-semibold text-foreground">
                      {item.solution}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-sm leading-relaxed text-muted-foreground">{item.desc}</p>
                  </CardContent>
                </Card>
              </StaggerItem>
            );
          })}
        </StaggerGrid>
      </section>

      <Separator />

      {/* 03 ┬╖ Capabilities */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
          <div>
            <p className="font-mono text-xs font-semibold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">
              Capabilities
            </p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              Built for real engineering workflows
            </h2>
            <p className="mt-1.5 text-sm text-muted-foreground">
              11 modular built-in servers plus gateway orchestrationΓÇöall discoverable on demand.
            </p>
          </div>
          <Link
            href="/docs/servers"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-600 hover:underline dark:text-sky-400"
          >
            Browse all 11 servers
            <ArrowRight aria-hidden="true" className="h-4 w-4" />
          </Link>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-4 md:grid-cols-2">
          {CAPABILITY_GROUPS.map((group) => {
            const Icon = group.icon;
            return (
              <StaggerItem key={group.title}>
                <Card className="flex h-full flex-col justify-between border-border bg-card">
                  <CardHeader>
                    <div className="flex items-center gap-2.5">
                      <div className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-border bg-muted text-foreground">
                        <Icon aria-hidden="true" className="h-4 w-4" />
                      </div>
                      <CardTitle className="text-base font-semibold text-foreground">
                        {group.title}
                      </CardTitle>
                    </div>
                    <CardDescription className="pt-2 text-sm leading-relaxed text-muted-foreground">
                      {group.desc}
                    </CardDescription>
                  </CardHeader>

                  <CardContent>
                    <div className="flex flex-wrap gap-2 border-t border-border pt-3.5">
                      {group.servers.map((slug) => {
                        const meta = SERVER_META[slug];
                        if (!meta) return null;
                        return (
                          <Link
                            key={slug}
                            href={`/docs/servers/${slug}`}
                            className="inline-flex items-center rounded-md border border-border bg-background px-2.5 py-1 text-xs font-medium text-foreground transition hover:border-sky-500/60 hover:text-sky-600 dark:hover:text-sky-400"
                          >
                            {meta.name}
                          </Link>
                        );
                      })}
                      {group.metaTools?.map((tool) => (
                        <code
                          key={tool}
                          className="rounded-md border border-border bg-muted px-2 py-1 font-mono text-[11px] text-foreground"
                        >
                          {tool}
                        </code>
                      ))}
                    </div>
                  </CardContent>
                </Card>
              </StaggerItem>
            );
          })}
        </StaggerGrid>

        <SectionReveal
          delay={0.08}
          className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/5 px-5 py-3.5"
        >
          <div className="flex items-center gap-2.5 text-sm text-foreground">
            <Plug aria-hidden="true" className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
            <span>
              Bring your own stdio MCP servers (
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">npx</code>,{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">uvx</code>,{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">python</code>) with{" "}
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs font-semibold">
                mws mcp add
              </code>
              .
            </span>
          </div>
          <Link
            href="/docs/cli/mcp"
            className="text-xs font-semibold text-emerald-700 hover:underline dark:text-emerald-400"
          >
            Docs ΓåÆ
          </Link>
        </SectionReveal>
      </section>

      <Separator />

      {/* 04 ┬╖ Interactive MWS Walkthrough */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="mb-6 max-w-2xl">
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
            Interactive MWS walkthrough
          </p>
          <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            How a request flows through MWS
          </h2>
          <p className="mt-1.5 text-sm text-muted-foreground">
            Explore how MWS discovers tools, applies authorization, executes requests, and returns
            results.
          </p>
        </SectionReveal>

        <SectionReveal delay={0.05}>
          <Tabs defaultValue="flow" className="w-full">
            <TabsList className="mb-4">
              <TabsTrigger value="flow">Request Lifecycle</TabsTrigger>
              <TabsTrigger value="cli">Example mws Output</TabsTrigger>
            </TabsList>
            <TabsContent value="flow">
              <InteractiveRequestFlow />
            </TabsContent>
            <TabsContent value="cli">
              <MwsTerminalBanner />
            </TabsContent>
          </Tabs>
        </SectionReveal>
      </section>

      <Separator />

      {/* 04b ┬╖ Real-World Engineering Workflows */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="max-w-2xl">
          <p className="font-mono text-xs font-semibold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">
            Illustrative workflow patterns
          </p>
          <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
            What agents can run with MWS
          </h2>
          <p className="mt-1.5 text-sm text-muted-foreground">
            Illustrative examples showing how agents combine multiple MCP servers in one
            conversation under explicit policy boundaries (not live recorded runs).
          </p>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-4 md:grid-cols-2">
          {WORKFLOW_EXAMPLES.map((wf) => (
            <StaggerItem key={wf.title}>
              <Card className="h-full border-border bg-card">
                <CardHeader className="pb-2">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <CardTitle className="text-base font-semibold text-foreground">
                      {wf.title}
                    </CardTitle>
                    <Badge variant="secondary" className="font-mono text-[10px]">
                      {wf.stack}
                    </Badge>
                  </div>
                  <p className="pt-1 text-xs font-medium italic text-foreground">
                    &ldquo;{wf.request}&rdquo;
                  </p>
                </CardHeader>
                <CardContent className="space-y-2">
                  <p className="text-xs leading-relaxed text-muted-foreground">{wf.detail}</p>
                  <p className="border-t border-border pt-2 text-[11px] text-muted-foreground">
                    <strong className="text-foreground">Boundary:</strong> {wf.boundary}
                  </p>
                </CardContent>
              </Card>
            </StaggerItem>
          ))}
        </StaggerGrid>
          <div className="mt-6">
            <Link
              href="/docs/demos"
              className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-600 hover:underline dark:text-sky-400"
            >
              Inspect real captured MWS outputs (Git, Explorer, TSC, DB &amp; guardrails)
              <ArrowRight aria-hidden="true" className="h-4 w-4" />
            </Link>
          </div>
      </section>

      <Separator />

      {/* 05 ┬╖ Trust & Boundaries */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
          <div className="max-w-2xl">
            <p className="font-mono text-xs font-semibold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">
              Trust &amp; boundaries
            </p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              Clear security controlsΓÇöand honest limits
            </h2>
          </div>
          <Link
            href="/docs/security"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-600 hover:underline dark:text-sky-400"
          >
            Security model
            <ArrowRight aria-hidden="true" className="h-4 w-4" />
          </Link>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {TRUST_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <StaggerItem key={item.title}>
                <Card className="h-full border-border bg-card">
                  <CardHeader>
                    <Icon
                      aria-hidden="true"
                      className="h-4 w-4 text-sky-600 dark:text-sky-400"
                    />
                    <CardTitle className="pt-2 text-sm font-semibold text-foreground">
                      {item.title}
                    </CardTitle>
                  </CardHeader>
                  <CardContent>
                    <p className="text-xs leading-relaxed text-muted-foreground">{item.desc}</p>
                  </CardContent>
                </Card>
              </StaggerItem>
            );
          })}
        </StaggerGrid>

        <SectionReveal
          delay={0.08}
          className="mt-4 flex items-start gap-3 rounded-xl border border-amber-500/30 bg-amber-500/5 px-5 py-4 text-sm"
        >
          <AlertTriangle
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400"
          />
          <p className="leading-relaxed text-foreground">
            <strong className="font-semibold">Honest boundary:</strong> Separate child processes
            and session-scoped contexts improve safety and cleanup, but do{" "}
            <strong>not</strong> provide OS-level tenant isolation or kernel sandboxing. Treat
            remote <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs">read_write</code>{" "}
            access accordingly.{" "}
            <Link
              href="/docs/architecture"
              className="font-medium text-sky-600 hover:underline dark:text-sky-400"
            >
              Read architecture details ΓåÆ
            </Link>
          </p>
        </SectionReveal>
        <SectionReveal
          delay={0.1}
          className="mt-4 flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card px-4 py-3 text-xs"
        >
          <span className="mr-1 font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
            Project health
          </span>
          {HEALTH_LINKS.map((link) => (
            <a
              key={link.label}
              href={link.href}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2.5 py-1 font-medium text-foreground transition hover:border-sky-500/50 hover:text-sky-600 dark:hover:text-sky-400"
            >
              {link.label}
              <ExternalLink aria-hidden="true" className="h-3 w-3 opacity-60" />
            </a>
          ))}
        </SectionReveal>
      </section>

      <Separator />

      {/* 06 ┬╖ Developer Onboarding */}
      <section className="mx-auto max-w-6xl px-4 py-16 sm:px-6 lg:px-8">
        <SectionReveal className="flex flex-col justify-between gap-3 sm:flex-row sm:items-end">
          <div>
            <p className="font-mono text-xs font-semibold uppercase tracking-wider text-sky-600 dark:text-sky-400">
              Quick onboarding
            </p>
            <h2 className="mt-2 text-2xl font-bold tracking-tight text-foreground sm:text-3xl">
              From install to first task in three steps
            </h2>
          </div>
          <Link
            href="/docs/cli"
            className="inline-flex items-center gap-1.5 text-sm font-medium text-sky-600 hover:underline dark:text-sky-400"
          >
            Full CLI reference
            <ArrowRight aria-hidden="true" className="h-4 w-4" />
          </Link>
        </SectionReveal>

        <StaggerGrid className="mt-8 grid gap-4 md:grid-cols-3">
          {ONBOARDING_STEPS.map((item) => (
            <StaggerItem key={item.step}>
              <Card className="flex h-full flex-col justify-between border-border bg-card">
                <CardHeader>
                  <span className="font-mono text-xs font-semibold text-muted-foreground">
                    STEP {item.step}
                  </span>
                  <CardTitle className="pt-1 text-base font-semibold text-foreground">
                    {item.title}
                  </CardTitle>
                  <code className="mt-2 inline-flex items-center gap-1.5 rounded-md border border-border bg-muted px-2.5 py-1.5 font-mono text-xs font-medium text-foreground">
                    <Terminal aria-hidden="true" className="h-3.5 w-3.5 opacity-70" />
                    {item.cmd}
                  </code>
                </CardHeader>
                <CardContent className="space-y-3">
                  <p className="text-xs leading-relaxed text-muted-foreground">{item.desc}</p>
                  <Link
                    href={item.href}
                    className="inline-flex items-center gap-1 text-xs font-semibold text-sky-600 hover:underline dark:text-sky-400"
                  >
                    {item.cta}
                    <ArrowRight aria-hidden="true" className="h-3 w-3" />
                  </Link>
                </CardContent>
              </Card>
            </StaggerItem>
          ))}
        </StaggerGrid>
      </section>
    </div>
  );
}
