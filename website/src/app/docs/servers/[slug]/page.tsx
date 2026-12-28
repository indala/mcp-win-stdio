import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Lightbulb,
  Server,
  Wrench,
} from "lucide-react";
import {
  ALL_SERVERS,
  SERVER_META,
  getAllCapabilitiesForSlug,
  getCapabilityDocs,
  getServerBySlug,
} from "@/data/servers";
import { CodeBlock } from "@/components/CodeBlock";
import { ToolSearchList } from "@/components/ToolSearchList";

export function generateStaticParams() {
  return ALL_SERVERS.map((s) => ({ slug: s.slug }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ slug: string }>;
}): Promise<Metadata> {
  const { slug } = await params;
  const data = getServerBySlug(slug);
  if (!data) return { title: "Server Not Found" };
  return {
    title: `${data.meta.name} MCP Server`,
    description: `${data.meta.shortDesc} Package: ${data.generated.pkg}. Full capability & parameter reference.`,
    alternates: {
      canonical: `/docs/servers/${slug}`,
    },
  };
}

export default async function ServerDetailPage({
  params,
}: {
  params: Promise<{ slug: string }>;
}) {
  const { slug } = await params;
  const data = getServerBySlug(slug);
  if (!data) notFound();

  const { meta, generated } = data;
  const capabilityDocs = getCapabilityDocs(slug);
  const allCapabilities = getAllCapabilitiesForSlug(slug);

  return (
    <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6 lg:px-8">
      <Link
        href="/docs/servers"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-muted-foreground transition hover:text-accent-text"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        All Servers
      </Link>

      {/* Header */}
      <div className="mt-6 flex flex-col justify-between gap-4 border-b border-border pb-8 sm:flex-row sm:items-end">
        <div>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-accent-text/30 bg-accent-text/10 px-2.5 py-0.5 font-mono text-[11px] text-accent-text">
            <Server className="h-3 w-3" />
            {meta.domain}
          </span>
          <h1 className="mt-3 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
            {meta.name}
          </h1>
          <p className="mt-2 max-w-2xl text-base leading-relaxed text-foreground">
            {meta.shortDesc}
          </p>
          <p className="mt-2 font-mono text-xs text-muted-foreground">{generated.pkg}</p>
        </div>

        <Link
          href="/docs/cli/guide"
          className="inline-flex w-fit items-center gap-1.5 rounded-xl border border-border bg-muted/70 px-4 py-2 text-xs font-medium text-foreground transition hover:border-accent-text/50"
        >
          Connect via mws guide
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      {meta.platformNote && (
        <div className="mt-6 rounded-xl border border-warning/30 bg-warning/5 p-4">
          <div className="flex items-start gap-2.5 text-xs leading-relaxed text-foreground">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-warning" />
            <p>{meta.platformNote}</p>
          </div>
        </div>
      )}

      {/* What it does, prompts & Install */}
      <div className="mt-10 grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <section className="card p-6">
            <h2 className="text-lg font-semibold text-foreground">What it helps you do</h2>
            <p className="mt-2.5 text-sm leading-relaxed text-foreground">{meta.purpose}</p>
          </section>

          {meta.examples.length > 0 && (
            <section className="card border-accent-text/20 bg-primary/[0.03] p-6">
              <div className="flex items-center gap-2">
                <Lightbulb className="h-4 w-4 text-warning" />
                <h2 className="text-lg font-semibold text-foreground">Try asking your AI</h2>
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {meta.examples.map((ex) => (
                  <div
                    key={ex.task}
                    className="rounded-xl border border-border bg-muted/70 p-4"
                  >
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-accent-text">
                      {ex.task}
                    </h3>
                    <p className="mt-2 text-xs leading-relaxed text-foreground">
                      &ldquo;{ex.prompt}&rdquo;
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="card p-6">
            <div className="flex items-center gap-2 text-foreground">
              <Wrench className="h-4 w-4 text-accent-text" />
              <h2 className="text-lg font-semibold">Key Highlights</h2>
            </div>
            <ul className="mt-4 space-y-2.5">
              {meta.capabilities.map((cap) => (
                <li
                  key={cap}
                  className="flex items-start gap-2.5 text-xs leading-relaxed text-foreground"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  <span>{cap}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>

        <aside className="space-y-4">
          <div className="card p-5">
            <h2 className="text-sm font-semibold text-foreground">Install this server</h2>
            <div className="mt-3 space-y-2.5">
              <CodeBlock label="mws CLI" language="powershell" code={`mws install ${meta.slug}`} compact />
              <CodeBlock label="pip" language="powershell" code={`pip install ${generated.pkg}`} compact />
              <CodeBlock label="uv" language="powershell" code={`uv pip install ${generated.pkg}`} compact />
            </div>
          </div>

          <div className="card p-5">
            <h2 className="text-sm font-semibold text-foreground">Requirements</h2>
            <p className="mt-2 text-xs leading-relaxed text-muted-foreground">{meta.requirements}</p>
          </div>
        </aside>
      </div>

      {/* Expandable, In-Depth Capabilities Reference */}
      <section className="mt-14">
        <ToolSearchList
          serverName={meta.name}
          categories={generated.categories}
          capabilityDocs={capabilityDocs}
          allCapabilities={allCapabilities}
        />
      </section>

      {/* Related servers */}
      {meta.related.length > 0 && (
        <section className="mt-14 border-t border-border pt-8">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-muted-foreground">
            Related Servers
          </h2>
          <div className="mt-4 grid gap-3 sm:grid-cols-3">
            {meta.related.map((relSlug) => {
              const rel = SERVER_META[relSlug];
              if (!rel) return null;
              return (
                <Link
                  key={relSlug}
                  href={`/docs/servers/${relSlug}`}
                  className="card card-hover flex items-center justify-between p-4"
                >
                  <div>
                    <div className="text-sm font-semibold text-foreground">{rel.name}</div>
                    <div className="font-mono text-[11px] text-muted-foreground">{rel.domain}</div>
                  </div>
                  <ArrowRight className="h-4 w-4 text-muted-foreground" />
                </Link>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
