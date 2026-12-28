import type { Metadata } from "next";
import Link from "next/link";
import { ArrowRight, CheckCircle2, FileText, Search, Server, Wrench } from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
  title: "Live Demo — Reading a File with MWS",
  description:
    "Step-by-step real capture showing how an AI assistant uses the mws MCP gateway and the explorer server to discover and read a file.",
  alternates: {
    canonical: "/docs/demos",
  },
};

const STEPS = [
  {
    number: "1",
    icon: Server,
    title: "Check that the explorer server is available",
    why: "Instead of loading every tool upfront, the assistant checks if the explorer server is installed and how many tools it exposes.",
    callLabel: "Tool call — mws.list_servers",
    callCode: `list_servers(server="explorer")`,
    responseLabel: "Actual response",
    responseLanguage: "json" as const,
    responseCode: `{
  "total_servers": 1,
  "servers": {
    "explorer": {
      "installed": true,
      "tool_count": 16,
      "description": "Workspace Explorer MCP Server"
    }
  }
}`,
  },
  {
    number: "2",
    icon: Search,
    title: "Find the right tool by keyword",
    why: "Next, it searches explorer for file-reading tools and gets back compact signatures—keeping prompt context small.",
    callLabel: "Tool call — mws.search_tools",
    callCode: `search_tools(query="read file", server="explorer", limit=5)`,
    responseLabel: "Actual response",
    responseLanguage: "json" as const,
    responseCode: `[
  {
    "server": "explorer",
    "name": "read_file",
    "signature": "read_file(file_path: string, start_line?: integer/null = None, end_line?: integer/null = None, line_numbers?: boolean = True, max_lines?: integer = 250, encoding?: string/null = None)"
  },
  {
    "server": "explorer",
    "name": "read_head_tail",
    "signature": "read_head_tail(file_path: string, mode?: string = 'head', lines?: integer = 50, line_numbers?: boolean = True)"
  },
  {
    "server": "explorer",
    "name": "find_files",
    "signature": "find_files(search_path: string, pattern?: string/null = None, extensions?: array/null = None, ...)"
  },
  {
    "server": "explorer",
    "name": "get_file_info",
    "signature": "get_file_info(path: string, include_hash?: boolean = False)"
  },
  {
    "server": "explorer",
    "name": "export_tree_to_file",
    "signature": "export_tree_to_file(path: string, output_file_path?: string/null = None, max_depth?: integer = 8, include_files?: boolean = True, format?: string = 'markdown')"
  }
]`,
  },
  {
    number: "3",
    icon: Wrench,
    title: "Inspect the exact parameters before calling",
    why: "Before running read_file, the assistant fetches its full parameter schema and defaults.",
    callLabel: "Tool call — mws.describe_tool",
    callCode: `describe_tool(server="explorer", name="read_file")`,
    responseLabel: "Actual response",
    responseLanguage: "json" as const,
    responseCode: `{
  "name": "read_file",
  "server": "explorer",
  "description": "Read text from a file with precise line range windowing and token protection. Detects and protects against binary file dumps.",
  "parameters": {
    "required": ["file_path"],
    "properties": {
      "file_path":    { "type": "string" },
      "start_line":   { "type": "integer | null", "default": null },
      "end_line":     { "type": "integer | null", "default": null },
      "line_numbers": { "type": "boolean",        "default": true },
      "max_lines":    { "type": "integer",        "default": 250 },
      "encoding":     { "type": "string | null",  "default": null }
    }
  }
}`,
  },
  {
    number: "4",
    icon: FileText,
    title: "Read the file through the gateway",
    why: "Finally, call_tool starts or reuses the explorer child server on demand and returns lines 1–30 with line numbers and a truncation notice.",
    callLabel: "Tool call — mws.call_tool",
    callCode: `call_tool(
  server="explorer",
  name="read_file",
  arguments={
    "file_path": "Z:\\\\projects\\\\mcp-win-stdio\\\\website\\\\package.json",
    "start_line": 1,
    "end_line": 30,
    "line_numbers": true
  }
)`,
    responseLabel: "Actual response (lines 1–30 of 33)",
    responseLanguage: "json" as const,
    responseCode: `{
  "isError": false,
  "result_status": "ok",
  "path": "Z:\\\\projects\\\\mcp-win-stdio\\\\website\\\\package.json",
  "total_lines": 33,
  "start_line": 1,
  "end_line": 30,
  "lines_returned": 30,
  "has_more": true,
  "encoding": "utf-8",
  "notice": "... [TRUNCATED: Showing lines 1-30 of 33. Use start_line=31 to view next window] ..."
}`,
  },
];

const FILE_OUTPUT = ` 1 | {
 2 |   "name": "mcp-win-stdio-website",
 3 |   "version": "0.1.0",
 4 |   "private": true,
 5 |   "scripts": {
 6 |     "generate:data": "node scripts/generate-tools-data.mjs && python scripts/extract_capabilities.py",
 7 |     "prebuild": "node scripts/generate-tools-data.mjs && python scripts/extract_capabilities.py",
 8 |     "dev": "next dev",
 9 |     "build": "next build",
10 |     "start": "next start",
11 |     "lint": "tsc --noEmit"
12 |   },
13 |   "dependencies": {
14 |     "@base-ui/react": "^1.10.0",
15 |     "class-variance-authority": "^0.7.1",
16 |     "cn": "^0.5.2",
17 |     "lucide-react": "^0.475.0",
18 |     "motion": "^15.0.3",
19 |     "next": "^16.5.3",
20 |     "react": "^19.3.1",
21 |     "react-dom": "^19.3.1",
22 |     "shadcn": "^4.24.1",
23 |     "tw-animate-css": "^1.5.0"
24 |   },
25 |   "devDependencies": {
26 |     "@tailwindcss/postcss": "^4.0.0",
27 |     "@types/node": "^22.0.0",
28 |     "@types/react": "^19.0.0",
29 |     "@types/react-dom": "^19.0.0",
30 |     "tailwindcss": "^4.0.0",`;

export default function DemosPage() {
  return (
    <div className="mx-auto max-w-4xl px-4 py-14 sm:px-6 lg:px-8">
      <div>
        <p className="font-mono text-xs font-semibold uppercase tracking-wider text-accent-text">
          Real Walkthrough
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          Reading a file with MWS
        </h1>
        <p className="mt-4 text-base leading-relaxed text-muted-foreground">
          This page captures a real 4-step session executed through{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm text-foreground">
            mws
          </code>{" "}
          using the built-in{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm text-foreground">
            explorer
          </code>{" "}
          server to read{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm text-foreground">
            website/package.json
          </code>
          . Every call and response below came directly from a live stdio gateway session.
        </p>
        <p className="mt-2 text-xs text-muted-foreground">
          Captured on 2026-12-28 · Target:{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
            Z:\projects\mcp-win-stdio\website\package.json
          </code>{" "}
          (lines 1–30)
        </p>
      </div>

      <ol className="mt-12 space-y-10">
        {STEPS.map((step) => {
          const Icon = step.icon;
          return (
            <li key={step.number} className="space-y-4">
              <div className="flex items-start gap-3">
                <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border bg-muted font-mono text-xs font-bold text-accent-text">
                  {step.number}
                </span>
                <div>
                  <h2 className="flex items-center gap-2 text-xl font-bold tracking-tight text-foreground">
                    <Icon className="h-4 w-4 shrink-0 text-accent-text" aria-hidden="true" />
                    {step.title}
                  </h2>
                  <p className="mt-1 text-sm leading-relaxed text-muted-foreground">{step.why}</p>
                </div>
              </div>

              <div className="space-y-3 pl-0 sm:pl-10">
                <CodeBlock label={step.callLabel} language="python" code={step.callCode} compact />
                <CodeBlock
                  label={step.responseLabel}
                  language={step.responseLanguage}
                  code={step.responseCode}
                  compact
                />
                {step.number === "4" && (
                  <CodeBlock
                    label="Returned file content (website/package.json)"
                    language="text"
                    code={FILE_OUTPUT}
                    compact
                  />
                )}
              </div>
            </li>
          );
        })}
      </ol>

      <Card className="mt-12 border-success/30 bg-success/5">
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-sm font-semibold text-foreground">
            <CheckCircle2 className="h-4 w-4 text-success" aria-hidden="true" />
            Why this flow stays fast and small
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-1.5 text-xs leading-relaxed text-muted-foreground">
          <p>
            • Only 4 lightweight MCP calls were needed—the assistant never loaded all 16{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">explorer</code>{" "}
            tool schemas into context.
          </p>
          <p>
            • The{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">explorer</code>{" "}
            child server started automatically on{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">call_tool</code>{" "}
            and was routed over the single{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">mws</code>{" "}
            connection.
          </p>
          <p>
            • Line-range windowing returned lines 1–30 of 33 with a clear notice telling the
            assistant to pass{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono text-foreground">
              start_line=31
            </code>{" "}
            for the rest.
          </p>
        </CardContent>
      </Card>

      <div className="mt-12 flex flex-wrap items-center gap-3 border-t border-border pt-8">
        <Link
          href="/docs/getting-started"
          className={cn(
            buttonVariants({ size: "default" }),
            "gap-2 bg-primary text-primary-foreground hover:bg-primary"
          )}
        >
          Get Started
          <ArrowRight className="h-4 w-4" />
        </Link>
        <Link
          href="/docs/servers/explorer"
          className={cn(buttonVariants({ variant: "outline" }), "text-foreground")}
        >
          Explorer server docs
        </Link>
        <Link
          href="/docs/servers"
          className={cn(buttonVariants({ variant: "outline" }), "text-foreground")}
        >
          Browse all servers
        </Link>
      </div>
    </div>
  );
}
