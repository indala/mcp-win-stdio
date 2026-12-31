import catalogJson from "./generated/tools-catalog.json";
import capabilitiesJson from "./generated/capabilities.json";
import { getServerToolCounts } from "@/lib/tool-counts";

export interface CapabilityParam {
  name: string;
  type: string;
  required: boolean;
  default: string | null;
  description: string;
}

export interface CapabilityDoc {
  name: string;
  summary: string;
  description: string;
  parameters: CapabilityParam[];
}

const CAPABILITIES_MAP = capabilitiesJson as Record<
  string,
  { pkg: string; slug: string; items: CapabilityDoc[] }
>;

export function getCapabilityDocs(slug: string): Record<string, CapabilityDoc> {
  const entry = CAPABILITIES_MAP[slug];
  if (!entry) return {};
  const map: Record<string, CapabilityDoc> = {};
  for (const item of entry.items) {
    map[item.name] = item;
  }
  return map;
}

export function getAllCapabilitiesForSlug(slug: string): CapabilityDoc[] {
  return CAPABILITIES_MAP[slug]?.items ?? [];
}

export interface GeneratedTool {
  name: string;
  note: string;
}

export interface GeneratedCategory {
  name: string;
  summary: string;
  tools: GeneratedTool[];
}

export interface GeneratedServer {
  slug: string;
  pkg: string;
  title: string;
  declaredTools: number;
  parsedTools: number;
  categories: GeneratedCategory[];
  notes: string[];
}

export type ServerDomain =
  | "Core Dev"
  | "Data & Office"
  | "Infrastructure"
  | "Knowledge & Design";

export interface ServerMeta {
  slug: string;
  pkg: string;
  name: string;
  domain: ServerDomain;
  toolsCount: number;
  shortDesc: string;
  purpose: string;
  capabilities: string[];
  requirements: string;
  examples: { task: string; prompt: string }[];
  related: string[];
  platformNote?: string;
}

export const SERVER_META: Record<string, ServerMeta> = {
  git: {
    slug: "git",
    pkg: "mcp-win-stdio-git",
    name: "Git & GitHub",
    domain: "Core Dev",
    toolsCount: 46,
    shortDesc: "Local Git lifecycle, repo bookmarks, diffs, and GitHub CLI workflows.",
    purpose:
      "Gives AI assistants reliable local Git operations alongside authenticated GitHub CLI (`gh`) workflows for pull requests, issues, releases, and Actions runs—plus composite workflows that combine multiple round-trips into one.",
    capabilities: [
      "Local repo init, remotes, branches, stashes, tags, worktrees, and conflict resolution",
      "Repo aliases and bookmarks for fast multi-repository switching",
      "GitHub PRs, checks, review comments, issues, releases, gists, and Actions status",
      "Composite workflows (`repo_overview`, `pr_quickstart`, `issue_start_work`)",
    ],
    requirements: "git CLI installed; GitHub CLI (`gh`) authenticated for GitHub operations.",
    examples: [
      {
        task: "Triage repository health",
        prompt: "Give me a consolidated overview of the repo including open PRs and failing CI checks.",
      },
      {
        task: "Start issue work cleanly",
        prompt: "Start work on issue #42 and create a clean feature branch from main.",
      },
    ],
    related: ["explorer", "tsc", "terminal"],
  },
  excel: {
    slug: "excel",
    pkg: "mcp-win-stdio-excel",
    name: "Excel",
    domain: "Data & Office",
    toolsCount: 45,
    shortDesc: "Pandas querying, RapidFuzz reconciliation, OpenPyXL editing, and COM automation.",
    purpose:
      "Designed for serious spreadsheet engineering on Windows: inspect and query large workbooks with Pandas, perform fuzzy reconciliation with audit tabs, format and edit with OpenPyXL, and trigger native Excel COM recalculation, macros, and PDF exports.",
    capabilities: [
      "Pandas sheet profiling, SQL-style querying, column comparisons, and summaries",
      "RapidFuzz fuzzy reconciliation producing 3-tab audit workbooks",
      "OpenPyXL cell edits, conditional formatting, charts, tables, and formula audits",
      "Optional native Windows Excel COM recalculation, pivot refreshes, VBA macros, and PDF export",
    ],
    requirements:
      "Python 3.11+. Desktop Microsoft Excel is required only for Windows COM automation capabilities.",
    examples: [
      {
        task: "Fuzzy match two vendor sheets",
        prompt: "Reconcile invoice_march.xlsx against bank_feed.xlsx by vendor name and amount.",
      },
      {
        task: "Audit workbook formulas",
        prompt: "Check for broken references or inconsistent formulas across the Budget tab.",
      },
    ],
    related: ["excel-db", "db", "word"],
  },
  db: {
    slug: "db",
    pkg: "mcp-win-stdio-db",
    name: "Database",
    domain: "Data & Office",
    toolsCount: 37,
    shortDesc: "PostgreSQL & MySQL pooling, schema diffs, guarded queries, and DBA tools.",
    purpose:
      "Connects AI assistants to PostgreSQL and MySQL safely using named connection profiles managed via `mws config db`. Enforces lexical/token SQL checks on read-only queries, supports transactional DDL/DML with before-image undo, and automates schema diffs and health audits.",
    capabilities: [
      "Schema exploration with cross-schema resolution, DDLs, samples, and ERD generation",
      "Hardened `read_query` and transactional `execute_query` with destructive-DDL confirmation",
      "Schema diffs with migration SQL, index audits, bloat/dead-tuple health checks, and lock inspection",
      "Streaming `pg_dump`/`mysqldump`, restore, CSV import, and table exports",
    ],
    requirements: "Reachable PostgreSQL or MySQL instance, appropriate drivers, and connection credentials.",
    examples: [
      {
        task: "Audit database performance",
        prompt: "Check for unindexed foreign keys, dead tuples, and top slow queries in staging.",
      },
      {
        task: "Compare environments",
        prompt: "Diff the schema between dev and staging and generate migration SQL.",
      },
    ],
    related: ["excel-db", "excel", "arch"],
  },
  ssh: {
    slug: "ssh",
    pkg: "mcp-win-stdio-ssh",
    name: "SSH",
    domain: "Infrastructure",
    toolsCount: 34,
    shortDesc: "Multi-host pooling, remote exec, PTY sessions, jobs, SFTP, and tunnels.",
    purpose:
      "Provides pooled multi-host SSH operations from Windows without scattering host secrets inside AI client configs. Supports foreground commands, sudo, scripts, background jobs, interactive PTYs, systemd service control, SFTP transfers, and port forwarding.",
    capabilities: [
      "Multi-host connection pool with active connection management and host health tests",
      "Command execution, sudo, scripts, background job tracking, and interactive PTY sessions",
      "Systemd service actions, package listing, process inspection, and log tailing",
      "Full SFTP file operations and local/remote SSH port forwarding",
    ],
    requirements: "Reachable SSH hosts and valid key or password credentials configured in MWS.",
    examples: [
      {
        task: "Inspect a failing remote service",
        prompt: "Check systemd status and tail the last 100 log lines for api-server on prod-eu.",
      },
      {
        task: "Upload config via SFTP",
        prompt: "Upload nginx.conf to /etc/nginx/sites-available/ and verify file metadata.",
      },
    ],
    related: ["terminal", "db", "git"],
  },
  word: {
    slug: "word",
    pkg: "mcp-win-stdio-word",
    name: "Word",
    domain: "Data & Office",
    toolsCount: 30,
    shortDesc: "Multi-unit geometry, typography, tables, templates, and Word COM PDF export.",
    purpose:
      "Reads, inspects, and authors Microsoft Word (`.docx`) documents with layout precision—exposing margins in inches/cm/mm/pt, font typography, floating vs inline image placement, revisions/comments, placeholder template filling, and optional Word COM PDF export.",
    capabilities: [
      "Layout geometry (margins, orientation, section breaks, spacing, indentation)",
      "Typography inspection (fonts, point sizes, hex colors) and document outlines",
      "Tables, images, headers/footers, revisions, and comments",
      "Template placeholder substitution, authoring, and optional COM PDF conversion",
    ],
    requirements:
      "Python 3.11+. Desktop Microsoft Word is required only for COM PDF export.",
    examples: [
      {
        task: "Fill a contract template",
        prompt: "Populate client_msa_template.docx with the Q4 customer details and export to PDF.",
      },
      {
        task: "Audit document styling",
        prompt: "Check margins, heading fonts, and comment threads in the architecture spec.",
      },
    ],
    related: ["excel", "explorer", "rag"],
  },
  explorer: {
    slug: "explorer",
    pkg: "mcp-win-stdio-explorer",
    name: "Explorer",
    domain: "Core Dev",
    toolsCount: 25,
    shortDesc: "Token-safe collapsible trees, AST outlines, grep, fuzzy search, and multi-file refactoring.",
    purpose:
      "Built to keep AI context windows lean on large codebases. Automatically collapses heavy folders (`node_modules`, `.next`, `dist`, `.git`), extracts AST outlines for Python and JS/TS, runs fast regex grep and typo-tolerant fuzzy search, and performs targeted text edits.",
    capabilities: [
      "Token-safe directory trees and workspace summaries",
      "Glob, RapidFuzz fuzzy filename search, and regex grep with context windows",
      "AST code outlines, symbol search, code stats, and duplicate file detection",
      "Windowed `read_file` slicing, exact `replace_in_file`, and `write_file`",
    ],
    requirements: "Python 3.11+ (no extra binaries required).",
    platformNote:
      "Explorer file capabilities accept explicit host paths; the active workspace context is not an allowed-root boundary. Do not treat it as a filesystem sandbox.",
    examples: [
      {
        task: "Map a monorepo safely",
        prompt: "Show a collapsible directory tree excluding build artifacts and list Python classes.",
      },
      {
        task: "Find and update a symbol",
        prompt: "Locate every call site of resolve_scope and inspect surrounding context lines.",
      },
    ],
    related: ["git", "tsc", "arch"],
  },
  tsc: {
    slug: "tsc",
    pkg: "mcp-win-stdio-tsc",
    name: "TypeScript (TSC)",
    domain: "Core Dev",
    toolsCount: 12,
    shortDesc: "In-memory diagnostic cache, multi-project watchers, and diagnostic fix hints.",
    purpose:
      "Eliminates slow repeated `tsc --noEmit` loops for AI assistants. Maintains background TypeScript compiler watchers across multiple projects and serves cached diagnostics from memory with category breakdowns and actionable fix suggestions.",
    capabilities: [
      "Dynamic multi-project TypeScript registry",
      "In-memory cached diagnostic queries per project or file",
      "Error summary, category breakdown, and suggested fixes",
      "Background watcher lifecycle management and restarts",
    ],
    requirements: "Node.js and TypeScript compiler (`tsc`).",
    examples: [
      {
        task: "Fix type errors quickly",
        prompt: "List current TypeScript error categories in website/ and suggest fixes.",
      },
    ],
    related: ["explorer", "git", "terminal"],
  },
  rag: {
    slug: "rag",
    pkg: "mcp-win-stdio-rag",
    name: "RAG",
    domain: "Knowledge & Design",
    toolsCount: 11,
    shortDesc: "Web crawling, local & remote repo indexing, and hybrid BM25 + TF-IDF search.",
    purpose:
      "Gives agents a local, lightweight knowledge base without requiring heavy external vector databases. Crawls documentation URLs, indexes local or remote codebases, and serves hybrid BM25 + TF-IDF retrieval with chunk context expansion.",
    capabilities: [
      "Documentation URL crawling and extraction",
      "Local codebase and remote repository indexing",
      "Hybrid BM25 + TF-IDF search with related-chunk expansion",
      "Collection inspection, pruning, and cache maintenance",
    ],
    requirements: "Python 3.11+.",
    examples: [
      {
        task: "Index internal framework docs",
        prompt: "Crawl the API docs URL and search for authentication retry behavior.",
      },
    ],
    related: ["explorer", "arch", "word"],
  },
  "excel-db": {
    slug: "excel-db",
    pkg: "mcp-win-stdio-excel-db",
    name: "Excel & DB Bridge",
    domain: "Data & Office",
    toolsCount: 11,
    shortDesc: "Out-of-band DB-to-Excel streaming, chunked upserts, and cross-source joins.",
    purpose:
      "Solves the hardest problem of pairing spreadsheets with SQL databases: moving large result sets *without* loading rows into the LLM context window. Streams query results straight to Excel, upserts sheets in chunks, and performs federated cross-source SQL joins.",
    capabilities: [
      "Out-of-band streaming from PostgreSQL/MySQL straight to Excel",
      "Chunked batch upserting from Excel back into SQL tables with validation",
      "In-memory SQLite joins across live DB tables and Excel worksheets",
      "Master dataset reconciliation and multi-table migration planning/sync",
    ],
    requirements: "Compatible database connection profile and Excel workbook.",
    examples: [
      {
        task: "Export large table cleanly",
        prompt: "Stream the 2026 orders table directly into orders_2026.xlsx without sampling.",
      },
      {
        task: "Cross-join spreadsheet & DB",
        prompt: "Join regional_targets.xlsx against live sales_summary in Postgres.",
      },
    ],
    related: ["excel", "db"],
  },
  terminal: {
    slug: "terminal",
    pkg: "mcp-win-stdio-terminal",
    name: "Terminal",
    domain: "Core Dev",
    toolsCount: 11,
    shortDesc: "Session-isolated command execution, workspace aliases, and managed persistent process sessions.",
    purpose:
      "Provides bounded, foreground command and multi-step execution with session-scoped shell/environment settings and workspace aliases so different AI sessions do not stomp on each other's working directories.",
    capabilities: [
      "Session-scoped shell and environment configuration",
      "Named workspace aliases for fast directory switching",
      "Bounded foreground single and multi-step command execution",
      "Supports Windows and POSIX shells",
    ],
    requirements:
      "Windows 10/11 (primary); POSIX shells supported. Configure `MWS_TERMINAL_ALLOWED_ROOTS` explicitly if path allowlisting is required.",
    platformNote:
      "When write-capable capabilities are enabled, terminal commands execute with the host user's operating-system privileges. It is not an OS kernel sandbox.",
    examples: [
      {
        task: "Run targeted tests",
        prompt: "Select the api workspace alias and run pytest on the auth test module.",
      },
    ],
    related: ["git", "explorer", "ssh"],
  },
  arch: {
    slug: "arch",
    pkg: "mcp-win-stdio-arch",
    name: "Architecture",
    domain: "Knowledge & Design",
    toolsCount: 5,
    shortDesc: "Vertical full-stack blueprints, execution tracing, impact analysis, and ERDs.",
    purpose:
      "Helps agents and engineers understand cross-layer systems visually and structurally—generating vertical feature blueprints (UI → API → DB), tracing call paths, analyzing refactor blast-radius, building ERDs, and auditing cross-layer drift.",
    capabilities: [
      "Vertical full-stack feature blueprint diagrams",
      "Execution path tracing from entrypoints down to DB entities",
      "Refactor dependency and blast-radius impact analysis",
      "ERD generation and workspace architecture auditing",
    ],
    requirements: "Python 3.11+.",
    examples: [
      {
        task: "Assess refactor blast radius",
        prompt: "Trace the checkout feature end-to-end and show impact of changing order_status.",
      },
    ],
    related: ["explorer", "db", "rag"],
  },
};

// Synchronize SERVER_META toolsCount with the canonical generated tool catalog.
const CANONICAL_COUNTS = getServerToolCounts();
for (const slug of Object.keys(SERVER_META)) {
  const canonical = CANONICAL_COUNTS.bySlug[slug];
  if (typeof canonical === "number") {
    SERVER_META[slug].toolsCount = canonical;
  }
}

export const GENERATED_CATALOG = catalogJson as {
  generatedFrom: string;
  totalServers: number;
  totalDeclaredTools: number;
  totalParsedTools: number;
  servers: GeneratedServer[];
};

export const ALL_SERVERS: GeneratedServer[] = GENERATED_CATALOG.servers;

export function getServerBySlug(slug: string): {
  meta: ServerMeta;
  generated: GeneratedServer;
} | null {
  const meta = SERVER_META[slug];
  const generated = ALL_SERVERS.find((s) => s.slug === slug);
  if (!meta || !generated) return null;
  return { meta, generated };
}

export const SERVER_DOMAINS: ServerDomain[] = [
  "Core Dev",
  "Data & Office",
  "Infrastructure",
  "Knowledge & Design",
];
