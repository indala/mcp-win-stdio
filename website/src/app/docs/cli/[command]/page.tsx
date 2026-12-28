import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import { ArrowLeft, ArrowRight, CheckCircle2, Terminal } from "lucide-react";
import { CLI_COMMANDS } from "@/data/cli";
import { CodeBlock } from "@/components/CodeBlock";
import { CliCommandDocs, type CliFlowSlug } from "@/components/CliCommandDocs";
import { TunnelCommandDocs } from "@/components/TunnelCommandDocs";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";

export function generateStaticParams() {
  return CLI_COMMANDS.map((cmd) => ({ command: cmd.slug }));
}

export async function generateMetadata({
  params,
}: {
  params: Promise<{ command: string }>;
}): Promise<Metadata> {
  const { command } = await params;
  const cmd = CLI_COMMANDS.find((c) => c.slug === command);
  if (!cmd) return { title: "Command Not Found" };
  return {
    title: `mws ${cmd.name} — CLI Reference`,
    description: `${cmd.tagline} Usage: ${cmd.usage}`,
    alternates: {
      canonical: `/docs/cli/${command}`,
    },
  };
}

export default async function CliCommandPage({
  params,
}: {
  params: Promise<{ command: string }>;
}) {
  const { command } = await params;
  const idx = CLI_COMMANDS.findIndex((c) => c.slug === command);
  if (idx === -1) notFound();

  const cmd = CLI_COMMANDS[idx];
  const prev = idx > 0 ? CLI_COMMANDS[idx - 1] : null;
  const next = idx < CLI_COMMANDS.length - 1 ? CLI_COMMANDS[idx + 1] : null;

  return (
    <div className="mx-auto max-w-4xl px-4 py-10 sm:px-6 lg:px-8">
      {/* Header */}
      <div className="pb-6">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="secondary" className="font-mono text-[11px]">
            {cmd.group}
          </Badge>
          {cmd.aliases && (
            <Badge variant="outline" className="font-mono text-[11px]">
              aliases: {cmd.aliases.join(", ")}
            </Badge>
          )}
        </div>

        <h1 className="mt-3 flex items-center gap-3 font-mono text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          <Terminal className="h-7 w-7 shrink-0" style={{ color: "var(--accent-text)" }} />
          mws {cmd.name}
        </h1>
        <p className="mt-2.5 text-base leading-relaxed text-muted-foreground">
          {cmd.tagline}
        </p>
      </div>

      <Separator />

      {/* Dual-view interactive simulator for config, mcp, install, uninstall */}
      {(cmd.slug === "config" ||
        cmd.slug === "mcp" ||
        cmd.slug === "install" ||
        cmd.slug === "uninstall") && (
        <section className="mt-8">
          <CliCommandDocs
            slug={cmd.slug as CliFlowSlug}
            conditionalNotes={cmd.conditionalNotes}
          />
        </section>
      )}

      {/* Dual-view interactive simulator for mws tunnel */}
      {cmd.slug === "tunnel" && (
        <section className="mt-8">
          <TunnelCommandDocs conditionalNotes={cmd.conditionalNotes} />
        </section>
      )}

      {/* Overview & Syntax */}
      <section className="mt-8 space-y-5">
        <p className="text-sm leading-relaxed text-foreground/90">
          {cmd.description}
        </p>

        <CodeBlock label="Syntax" language="powershell" code={cmd.usage} compact />

        <div>
          <h2 className="text-base font-semibold text-foreground">
            Quick Examples
          </h2>
          <div className="mt-3 space-y-3">
            {cmd.examples.map((ex) => (
              <CodeBlock
                key={ex.code}
                label={ex.label}
                language="powershell"
                code={ex.code}
                compact
              />
            ))}
          </div>
        </div>
      </section>

      {/* Subcommands */}
      {cmd.subcommands && cmd.subcommands.length > 0 && (
        <section className="mt-10">
          <h2 className="text-base font-semibold text-foreground">
            Subcommands &amp; Actions
          </h2>
          <div className="mt-3 overflow-hidden rounded-xl border border-border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[220px]">Action</TableHead>
                  <TableHead>Purpose</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cmd.subcommands.map((sub) => (
                  <TableRow key={sub.name}>
                    <TableCell
                      className="whitespace-nowrap font-mono text-xs font-semibold"
                      style={{ color: "var(--accent-text)" }}
                    >
                      {sub.name}
                      {sub.aliases && (
                        <span className="ml-2 text-[10px] font-normal text-muted-foreground">
                          ({sub.aliases.join(", ")})
                        </span>
                      )}
                    </TableCell>
                    <TableCell className="text-xs leading-relaxed text-foreground/90">
                      {sub.description}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}

      {/* Flags */}
      {cmd.flags && cmd.flags.length > 0 && (
        <section className="mt-10">
          <h2 className="text-base font-semibold text-foreground">
            Options &amp; Flags
          </h2>
          <div className="mt-3 overflow-hidden rounded-xl border border-border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[200px]">Flag / Argument</TableHead>
                  <TableHead>Description</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cmd.flags.map((f) => (
                  <TableRow key={f.flag}>
                    <TableCell
                      className="whitespace-nowrap font-mono text-xs font-semibold"
                      style={{ color: "var(--emerald-text)" }}
                    >
                      {f.flag}
                    </TableCell>
                    <TableCell className="text-xs leading-relaxed text-foreground/90">
                      {f.description}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}

      {/* JSON Output Example (Agent View reference) */}
      {cmd.jsonOutputExample && (
        <section className="mt-10">
          <h2 className="text-base font-semibold text-foreground">
            Sample JSON Output
          </h2>
          <div className="mt-3">
            <CodeBlock
              label={`mws ${cmd.name} JSON shape`}
              language="json"
              code={cmd.jsonOutputExample}
              compact
            />
          </div>
        </section>
      )}

      {/* Exit Codes */}
      {cmd.exitCodes && cmd.exitCodes.length > 0 && (
        <section className="mt-10">
          <h2 className="text-base font-semibold text-foreground">
            Exit Codes
          </h2>
          <div className="mt-3 overflow-hidden rounded-xl border border-border bg-card">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[100px]">Code</TableHead>
                  <TableHead>Meaning</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {cmd.exitCodes.map((ec) => (
                  <TableRow key={ec.code}>
                    <TableCell
                      className="font-mono text-xs font-semibold tabular-nums"
                      style={{ color: ec.code === 0 ? "var(--emerald-text)" : "var(--signal)" }}
                    >
                      {ec.code}
                    </TableCell>
                    <TableCell className="text-xs leading-relaxed text-foreground/90">
                      {ec.meaning}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </section>
      )}

      {/* Safety & Notes */}
      {cmd.notes.length > 0 && (
        <Card className="mt-10">
          <CardHeader className="pb-2">
            <CardTitle className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Notes &amp; Safety
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="space-y-2">
              {cmd.notes.map((n) => (
                <li
                  key={n}
                  className="flex items-start gap-2.5 text-xs leading-relaxed text-foreground/90"
                >
                  <CheckCircle2
                    className="mt-0.5 h-4 w-4 shrink-0"
                    style={{ color: "var(--emerald-text)" }}
                  />
                  <span>{n}</span>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      )}

      {/* Prev / Next */}
      <Separator className="mt-10" />
      <div className="mt-6 flex items-center justify-between gap-4">
        {prev ? (
          <Link
            href={`/docs/cli/${prev.slug}`}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-4 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            mws {prev.name}
          </Link>
        ) : (
          <div />
        )}
        {next && (
          <Link
            href={`/docs/cli/${next.slug}`}
            className="inline-flex h-9 items-center gap-2 rounded-lg border border-border bg-card px-4 text-xs font-medium text-foreground transition-colors hover:bg-muted"
          >
            mws {next.name}
            <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        )}
      </div>
    </div>
  );
}
