import type { Metadata } from "next";
import Link from "next/link";
import {
  AlertTriangle,
  ArrowRight,
  Code2,
  Database,
  Layers,
  ShieldCheck,
} from "lucide-react";
import { CodeBlock } from "@/components/CodeBlock";
import { Badge } from "@/components/ui/badge";
import { buttonVariants } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Separator } from "@/components/ui/separator";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { SITE_INFO } from "@/data/mws";
import { cn } from "@/lib/utils";

export const metadata: Metadata = {
  title: "Real MWS Demonstrations",
  description:
    "Genuine captured mcp-win-stdio gateway outputs across Git, Explorer, TypeScript compiler (TSC), PostgreSQL/MySQL schema & safety guardrails, and session-scoped context.",
  alternates: {
    canonical: "/demos",
  },
};

const ENV_META = [
  { label: "Gateway version", value: `mcp-win-stdio v${SITE_INFO.version}` },
  { label: "Captured on", value: "2026-12-20" },
  { label: "OS / Runtime", value: "Windows 11 · Python 3.14" },
  { label: "Client transport", value: "Local stdio (MCP)" },
];

const DEV_SEARCH_OUTPUT = `// search_tools(query="git status branch", server="git", limit=3)
{"server":"git","name":"git_status","signature":"git_status(repo_path?: string/null = None)"}
{"server":"git","name":"git_branch","signature":"git_branch(action?: string = 'list', ...)"}
{"server":"git","name":"git_log","signature":"git_log(max_count?: integer = 20, ...)"}

// search_tools(query="list files tree", server="explorer", limit=2)
{"server":"explorer","name":"get_directory_tree","signature":"get_directory_tree(path: string, max_depth?: integer = 2, ...)"}
{"server":"explorer","name":"list_dir","signature":"list_dir(path: string, include_hidden?: boolean = False, ...)"}

// search_tools(query="status diagnostic errors", server="tsc", limit=2)
{"server":"tsc","name":"get_tsc_errors","signature":"get_tsc_errors(project_path?: string/null = None, ...)"}
{"server":"tsc","name":"list_projects","signature":"list_projects()"}`;

const DEV_GIT_OUTPUT = `{
  "success": true,
  "branch": "main...origin/main",
  "clean": true,
  "staged": [],
  "unstaged": [],
  "untracked": [],
  "counts": {
    "staged": 0,
    "unstaged": 0,
    "untracked": 0
  }
}`;

const DEV_EXPLORER_OUTPUT = `src/ (Z:\\projects\\mcp-win-stdio\\website\\src)
|-- app/
|   |-- architecture/
|   |-- cli/
|   |-- docs/
|   |-- security/
|   |-- servers/
|   |-- globals.css (19.7 KB)
|   |-- icon.svg (698 B)
|   |-- layout.tsx (3.1 KB)
|   |-- opengraph-image.tsx (2.9 KB)
|   |-- page.tsx (26.9 KB)
|   |-- robots.ts (264 B)
|   \\-- sitemap.ts (883 B)
|-- components/
|   |-- ui/
|   |-- AppShell.tsx (897 B)
|   |-- ArchitectureDiagram.tsx (9.4 KB)
|   |-- CodeBlock.tsx (5.4 KB)
|   |-- Footer.tsx (1.4 KB)
|   |-- GlobalSearch.tsx (17.9 KB)
|   |-- InstallTabs.tsx (5.0 KB)
|   |-- InteractiveCliPreview.tsx (6.9 KB)
|   |-- InteractiveRequestFlow.tsx (6.7 KB)
|   |-- MotionPrimitives.tsx (2.4 KB)
|   |-- MwsConfigPreview.tsx (7.5 KB)
|   |-- MwsLogo.tsx (1.0 KB)
|   |-- MwsTerminalBanner.tsx (8.8 KB)
|   |-- Navbar.tsx (3.2 KB)
|   |-- Sidebar.tsx (16.8 KB)
|   |-- ThemeToggle.tsx (1.4 KB)
|   \\-- ToolSearchList.tsx (15.4 KB)
|-- data/
|   |-- generated/
|   |-- cli.ts (18.4 KB)
|   |-- mws.ts (5.1 KB)
|   \\-- servers.ts (16.0 KB)
\\-- lib/
    \\-- utils.ts (24 B)

Total: 11 directories, 27 files (0 collapsed heavy folders, Max depth: 2)`;

const DEV_TSC_OUTPUT = `{
  "activeProject": "<active-project>",
  "totalProjects": 6,
  "status": "active",
  "projects": [
    {
      "alias": "<app-a>",
      "path": "Z:\\\\projects\\\\<app-a>",
      "isActive": false,
      "autoWatch": true,
      "status": "compiling",
      "tsconfigCount": 2,
      "errorCount": 0,
      "compiler": "global_tsc"
    },
    {
      "alias": "<active-project>",
      "path": "Z:/projects/<active-project>",
      "isActive": true,
      "autoWatch": true,
      "status": "compiling",
      "tsconfigCount": 1,
      "errorCount": 0,
      "compiler": "project_local_js"
    }
  ]
}`;

const DB_CONNECTIONS_OUTPUT = `{
  "activeConnection": "<local-postgres>",
  "totalConnections": 3,
  "connections": [
    { "name": "<remote-mysql>",    "engine": "mysql",    "host": "<redacted>", "port": 3306, "mode": "read_write", "status": "connected" },
    { "name": "<local-postgres>",  "engine": "postgres", "host": "localhost",  "port": 5432, "mode": "read_write", "status": "connected" },
    { "name": "<remote-postgres>", "engine": "postgres", "host": "<redacted>", "port": 5432, "mode": "read_write", "status": "connected" }
  ]
}`;

const DB_SCHEMA_OUTPUT = `{
  "connection": "<local-postgres>",
  "totalTableCount": 18,
  "returnedTableCount": 18,
  "limitReached": false,
  "tables": [
    { "schema": "public", "table_name": "areas",             "estimated_rows": 48,    "total_size": "56 kB" },
    { "schema": "public", "table_name": "booking_master",    "estimated_rows": 84,    "total_size": "184 kB" },
    { "schema": "public", "table_name": "booking_schedule",  "estimated_rows": 407,   "total_size": "256 kB" },
    { "schema": "public", "table_name": "locations",         "estimated_rows": 335,   "total_size": "144 kB" },
    { "schema": "public", "table_name": "shooting_rooms",    "estimated_rows": 67,    "total_size": "72 kB" }
  ]
  // 13 additional tables omitted here for display brevity
}`;

const DB_READ_QUERY_OUTPUT = `{
  "connection": "<local-postgres>",
  "returned_rows": 5,
  "has_more": true,
  "columns": ["table_name", "column_name", "data_type"],
  "rows": [
    { "table_name": "locations", "column_name": "id",            "data_type": "uuid" },
    { "table_name": "locations", "column_name": "location_code", "data_type": "integer" },
    { "table_name": "locations", "column_name": "location_name", "data_type": "character varying" },
    { "table_name": "locations", "column_name": "price_per_day", "data_type": "numeric" },
    { "table_name": "locations", "column_name": "is_active",     "data_type": "boolean" }
  ],
  "notice": "... [TRUNCATED: Showing first 5 rows. Additional rows omitted to protect context window. Use SQL LIMIT / OFFSET or WHERE clauses to query specific subsets] ..."
}`;

const DB_GUARDRAIL_OUTPUT = `{
  "isError": true,
  "result_status": "error",
  "message": "Safety Guardrail: DELETE statement has no WHERE clause on table 'locations'. Naked table-wide operations are blocked to prevent accidental data loss. Pass a specific WHERE clause, or explicitly set allow_unfiltered=True to bypass.",
  "connection": "<local-postgres>",
  "statement": "DELETE FROM locations"
}`;

const ARCH_LIST_SERVERS_OUTPUT = `{
  "total_servers": 14,
  "servers": {
    "arch":            { "installed": true, "tool_count": 5  },
    "db":              { "installed": true, "tool_count": 37 },
    "excel":           { "installed": true, "tool_count": 45 },
    "excel-db":        { "installed": true, "tool_count": 11 },
    "explorer":        { "installed": true, "tool_count": 16 },
    "git":             { "installed": true, "tool_count": 46 },
    "rag":             { "installed": true, "tool_count": 11 },
    "ssh":             { "installed": true, "tool_count": 34 },
    "terminal":        { "installed": true, "tool_count": 6  },
    "tsc":             { "installed": true, "tool_count": 12 },
    "word":            { "installed": true, "tool_count": 20 },
    "chrome-devtools": { "installed": true, "tool_count": 38 },
    "playwright":      { "installed": true, "tool_count": 25 },
    "hostinger":       { "installed": true, "tool_count": 3  }
  }
}`;

const ARCH_SESSION_OUTPUT = `// manage_context(action="session_info")
{
  "status": "success",
  "scope": "caller_only",
  "sessions": [
    {
      "session_id": "mcp_conn_480109e84290",
      "is_active": true,
      "idle_seconds": 0.0,
      "created_seconds_ago": 0.0
    }
  ]
}`;

export default function DemosPage() {
  return (
    <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6 lg:px-8">
      <div className="max-w-3xl">
        <Badge
          variant="outline"
          className="border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
        >
          Captured Execution Evidence
        </Badge>
        <h1 className="mt-3 text-3xl font-bold tracking-tight text-foreground sm:text-4xl">
          Real MWS Demonstrations
        </h1>
        <p className="mt-4 text-base leading-relaxed text-muted-foreground">
          Three end-to-end captures recorded directly from a live{" "}
          <code className="rounded bg-muted px-1 py-0.5 font-mono text-sm text-foreground">
            mws server
          </code>{" "}
          stdio gateway session—showing tool discovery, multi-server execution, safety guardrails,
          and session-scoped context without manual server management.
        </p>
      </div>

      {/* Environment metadata strip */}
      <div className="mt-8 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {ENV_META.map((item) => (
          <Card key={item.label} className="border-border bg-card">
            <CardContent className="px-4 py-3">
              <p className="font-mono text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">
                {item.label}
              </p>
              <p className="mt-1 text-xs font-semibold text-foreground">{item.value}</p>
            </CardContent>
          </Card>
        ))}
      </div>

      <Card className="mt-4 border-amber-500/30 bg-amber-500/5">
        <CardContent className="flex items-start gap-3 px-4 py-3.5 text-xs leading-relaxed text-foreground">
          <AlertTriangle
            aria-hidden="true"
            className="mt-0.5 h-4 w-4 shrink-0 text-amber-600 dark:text-amber-400"
          />
          <p>
            <strong>Transparency &amp; redaction:</strong> These are static snapshots of real tool
            calls executed on 2026-12-20, not a live browser sandbox. Hostnames, IP addresses,
            database profile names, and unrelated local project aliases are sanitized (shown as{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono">&lt;redacted&gt;</code> or{" "}
            <code className="rounded bg-muted px-1 py-0.5 font-mono">&lt;local-postgres&gt;</code>
            ). Tool outputs were trimmed only where noted for readability.
          </p>
        </CardContent>
      </Card>

      <Separator className="my-10" />

      {/* Three evidence tabs */}
      <Tabs defaultValue="developer" className="w-full">
        <TabsList className="mb-6 flex h-auto flex-wrap justify-start gap-1">
          <TabsTrigger value="developer" className="gap-2">
            <Code2 className="h-3.5 w-3.5" />
            1. Git, Explorer &amp; TSC
          </TabsTrigger>
          <TabsTrigger value="database" className="gap-2">
            <Database className="h-3.5 w-3.5" />
            2. Database &amp; Guardrails
          </TabsTrigger>
          <TabsTrigger value="architecture" className="gap-2">
            <Layers className="h-3.5 w-3.5" />
            3. Gateway &amp; Context
          </TabsTrigger>
        </TabsList>

        {/* Asset 1: Real Developer Demonstration */}
        <TabsContent value="developer" className="space-y-6">
          <Card className="border-border bg-card">
            <CardHeader>
              <CardTitle className="text-lg">
                Inspecting a project across Git, Explorer, and TSC
              </CardTitle>
              <CardDescription>
                One AI session discovers compact signatures via{" "}
                <code className="font-mono text-xs">search_tools</code>, then routes read-only
                calls to three separate built-in servers through{" "}
                <code className="font-mono text-xs">call_tool</code>.
              </CardDescription>
            </CardHeader>
          </Card>

          <CodeBlock
            label="Step 1 · On-demand tool discovery (search_tools)"
            language="json"
            code={DEV_SEARCH_OUTPUT}
          />
          <div className="grid gap-4 lg:grid-cols-2">
            <CodeBlock
              label='Step 2 · call_tool(server="git", name="git_status")'
              language="json"
              code={DEV_GIT_OUTPUT}
            />
            <CodeBlock
              label='Step 3 · call_tool(server="tsc", name="list_projects") [sanitized]'
              language="json"
              code={DEV_TSC_OUTPUT}
            />
          </div>
          <CodeBlock
            label='Step 4 · call_tool(server="explorer", name="get_directory_tree", path="website/src", max_depth=2)'
            language="text"
            code={DEV_EXPLORER_OUTPUT}
          />
        </TabsContent>

        {/* Asset 2: Real Database Demonstration */}
        <TabsContent value="database" className="space-y-6">
          <Card className="border-border bg-card">
            <CardHeader>
              <CardTitle className="text-lg">
                Connection discovery, schema inspection, truncation, and mutation guardrails
              </CardTitle>
              <CardDescription>
                Shows how <code className="font-mono text-xs">mws.db</code> resolves configured
                profiles, summarizes tables, protects the prompt context window, and blocks an
                unfiltered <code className="font-mono text-xs">DELETE</code> statement.
              </CardDescription>
            </CardHeader>
          </Card>

          <CodeBlock
            label='Step 1 · call_tool(server="db", name="list_connections") [hosts redacted]'
            language="json"
            code={DB_CONNECTIONS_OUTPUT}
          />
          <CodeBlock
            label='Step 2 · call_tool(server="db", name="schema_overview", schema="public")'
            language="json"
            code={DB_SCHEMA_OUTPUT}
          />
          <CodeBlock
            label='Step 3 · call_tool(server="db", name="read_query", limit=5)'
            language="json"
            code={DB_READ_QUERY_OUTPUT}
          />
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-emerald-700 dark:text-emerald-400">
              <ShieldCheck className="h-4 w-4" />
              Guarded execution — unfiltered DELETE blocked before touching data
            </div>
            <CodeBlock
              label='Step 4 · call_tool(server="db", name="execute_query", sql="DELETE FROM locations")'
              language="json"
              code={DB_GUARDRAIL_OUTPUT}
            />
          </div>
        </TabsContent>

        {/* Asset 3: Technical Architecture Demonstration */}
        <TabsContent value="architecture" className="space-y-6">
          <Card className="border-border bg-card">
            <CardHeader>
              <CardTitle className="text-lg">
                Gateway inventory and transport-derived session isolation
              </CardTitle>
              <CardDescription>
                In this capture, the single <code className="font-mono text-xs">mws server</code>{" "}
                gateway exposed 11 built-in servers alongside 3 registered third-party foreign MCP
                servers (<code className="font-mono text-xs">chrome-devtools</code>,{" "}
                <code className="font-mono text-xs">playwright</code>,{" "}
                <code className="font-mono text-xs">hostinger</code>)—14 servers total under one
                client connection.
              </CardDescription>
            </CardHeader>
          </Card>

          <div className="grid gap-4 lg:grid-cols-2">
            <CodeBlock
              label="list_servers() — live gateway inventory"
              language="json"
              code={ARCH_LIST_SERVERS_OUTPUT}
            />
            <div className="space-y-4">
              <CodeBlock
                label='manage_context(action="session_info")'
                language="json"
                code={ARCH_SESSION_OUTPUT}
              />
              <Card className="border-border bg-card">
                <CardHeader className="pb-2">
                  <CardTitle className="text-sm">Observed limitations</CardTitle>
                </CardHeader>
                <CardContent className="space-y-1.5 text-xs leading-relaxed text-muted-foreground">
                  <p>
                    • Caller-only session scoping prevents cross-client session enumeration, but
                    does <strong>not</strong> provide OS-level tenant isolation or kernel
                    sandboxing.
                  </p>
                  <p>
                    • Third-party foreign MCP servers are proxied only when allowed by the active
                    permission mode (<code className="font-mono">read_only</code> fails closed).
                  </p>
                  <p>
                    • Results larger than the configured limit are truncated with an explicit notice
                    so prompts remain bounded.
                  </p>
                </CardContent>
              </Card>
            </div>
          </div>
        </TabsContent>
      </Tabs>

      <div className="mt-12 flex flex-wrap items-center gap-3 border-t border-border pt-8">
        <Link
          href="/docs"
          className={cn(
            buttonVariants({ size: "default" }),
            "gap-2 bg-sky-600 text-white hover:bg-sky-500"
          )}
        >
          Try MWS yourself
          <ArrowRight className="h-4 w-4" />
        </Link>
        <Link href="/architecture" className={buttonVariants({ variant: "outline" })}>
          Architecture docs
        </Link>
        <Link href="/security" className={buttonVariants({ variant: "outline" })}>
          Security model
        </Link>
      </div>
    </div>
  );
}
