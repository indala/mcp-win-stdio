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
        className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-400 transition hover:text-sky-300"
      >
        <ArrowLeft className="h-3.5 w-3.5" />
        All Servers
      </Link>

      {/* Header */}
      <div className="mt-6 flex flex-col justify-between gap-4 border-b border-slate-800 pb-8 sm:flex-row sm:items-end">
        <div>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 font-mono text-[11px] text-sky-300">
            <Server className="h-3 w-3" />
            {meta.domain}
          </span>
          <h1 className="mt-3 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
            {meta.name}
          </h1>
          <p className="mt-2 max-w-2xl text-base leading-relaxed text-slate-300">
            {meta.shortDesc}
          </p>
          <p className="mt-2 font-mono text-xs text-slate-500">{generated.pkg}</p>
        </div>

        <Link
          href="/docs/cli/guide"
          className="inline-flex w-fit items-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900/70 px-4 py-2 text-xs font-medium text-slate-200 transition hover:border-sky-400/50"
        >
          Connect via mws guide
          <ArrowRight className="h-3.5 w-3.5" />
        </Link>
      </div>

      {meta.platformNote && (
        <div className="mt-6 rounded-xl border border-amber-500/30 bg-amber-500/5 p-4">
          <div className="flex items-start gap-2.5 text-xs leading-relaxed text-slate-300">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
            <p>{meta.platformNote}</p>
          </div>
        </div>
      )}

      {/* What it does, prompts & Install */}
      <div className="mt-10 grid gap-6 lg:grid-cols-3">
        <div className="space-y-6 lg:col-span-2">
          <section className="card p-6">
            <h2 className="text-lg font-semibold text-slate-100">What it helps you do</h2>
            <p className="mt-2.5 text-sm leading-relaxed text-slate-300">{meta.purpose}</p>
          </section>

          {meta.examples.length > 0 && (
            <section className="card border-sky-500/20 bg-sky-500/[0.03] p-6">
              <div className="flex items-center gap-2">
                <Lightbulb className="h-4 w-4 text-amber-400" />
                <h2 className="text-lg font-semibold text-slate-100">Try asking your AI</h2>
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                {meta.examples.map((ex) => (
                  <div
                    key={ex.task}
                    className="rounded-xl border border-slate-800/90 bg-[#050811]/70 p-4"
                  >
                    <h3 className="text-[11px] font-semibold uppercase tracking-wider text-sky-400">
                      {ex.task}
                    </h3>
                    <p className="mt-2 text-xs leading-relaxed text-slate-200">
                      &ldquo;{ex.prompt}&rdquo;
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}

          <section className="card p-6">
            <div className="flex items-center gap-2 text-slate-100">
              <Wrench className="h-4 w-4 text-sky-400" />
              <h2 className="text-lg font-semibold">Key Highlights</h2>
            </div>
            <ul className="mt-4 space-y-2.5">
              {meta.capabilities.map((cap) => (
                <li
                  key={cap}
                  className="flex items-start gap-2.5 text-xs leading-relaxed text-slate-300"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                  <span>{cap}</span>
                </li>
              ))}
            </ul>
          </section>
        </div>

        <aside className="space-y-4">
          <div className="card p-5">
            <h2 className="text-sm font-semibold text-slate-100">Install this server</h2>
            <div className="mt-3 space-y-2.5">
              <CodeBlock label="mws CLI" language="powershell" code={`mws install ${meta.slug}`} compact />
              <CodeBlock label="pip" language="powershell" code={`pip install ${generated.pkg}`} compact />
              <CodeBlock label="uv" language="powershell" code={`uv pip install ${generated.pkg}`} compact />
            </div>
          </div>

          <div className="card p-5">
            <h2 className="text-sm font-semibold text-slate-100">Requirements</h2>
            <p className="mt-2 text-xs leading-relaxed text-slate-400">{meta.requirements}</p>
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
        <section className="mt-14 border-t border-slate-800 pt-8">
          <h2 className="text-sm font-semibold uppercase tracking-wider text-slate-400">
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
                    <div className="text-sm font-semibold text-slate-100">{rel.name}</div>
                    <div className="font-mono text-[11px] text-slate-500">{rel.domain}</div>
                  </div>
                  <ArrowRight className="h-4 w-4 text-slate-500" />
                </Link>
              );
            })}
          </div>
        </section>
      )}
    </div>
  );
}
