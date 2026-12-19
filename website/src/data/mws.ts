export const SITE_INFO = {
  name: "mcp-win-stdio",
  shortName: "MWS",
  version: "0.6.0",
  tagline: "One unified, on-demand MCP gateway for all your AI clients.",
  description:
    "Connect Claude, ChatGPT, Gemini, Cursor, Windsurf, Kiro, OpenCode, and GitHub Copilot to 11 built-in MCP servers (243 tools) and third-party stdio MCP servers through a single compact gateway.",
  githubUrl: "https://github.com/indala/mcp-win-stdio",
  pypiUrl: "https://pypi.org/project/mcp-win-stdio/",
  license: "MIT",
  author: "Mohan Kumar Indala",
  pythonVersion: "3.11+",
  totalBuiltinServers: 11,
  totalBuiltinTools: 243,
  totalMetaTools: 18,
  maxParallelCalls: 32,
};

export interface BuiltinServer {
  id: string;
  pkg: string;
  name: string;
  tools: number;
  category: "Core Dev" | "Data & Office" | "Infrastructure" | "Knowledge & Design";
  summary: string;
  capabilities: string[];
  requirements: string;
}

export const BUILTIN_SERVERS: BuiltinServer[] = [
  {
    id: "terminal",
    pkg: "mcp-win-stdio-terminal",
    name: "Terminal",
    tools: 6,
    category: "Core Dev",
    summary:
      "Session-isolated local command execution, supported shells, environment handling, and workspace aliases.",
    capabilities: [
      "Isolated shell & env context",
      "Workspace aliases",
      "Windows & POSIX shell support",
      "Optional allowed-roots guard",
    ],
    requirements: "Windows 10/11 (primary); POSIX shells supported",
  },
  {
    id: "git",
    pkg: "mcp-win-stdio-git",
    name: "Git & GitHub",
    tools: 46,
    category: "Core Dev",
    summary:
      "Local Git lifecycle, repository aliases/bookmarks, history/diff/branch/stash operations, and GitHub CLI workflows.",
    capabilities: [
      "Branch, diff, stash, history",
      "Repository aliases & bookmarks",
      "GitHub PRs, issues, releases",
      "GitHub Actions workflows",
    ],
    requirements: "git CLI; gh CLI authenticated for GitHub ops",
  },
  {
    id: "explorer",
    pkg: "mcp-win-stdio-explorer",
    name: "Explorer",
    tools: 16,
    category: "Core Dev",
    summary:
      "Filesystem and code discovery, token-safe directory trees, AST outlines, search, and targeted edits.",
    capabilities: [
      "Token-safe directory trees",
      "AST symbol outlines",
      "Fast code search",
      "Targeted file edits",
    ],
    requirements: "Python 3.11+ (no extra binaries required)",
  },
  {
    id: "tsc",
    pkg: "mcp-win-stdio-tsc",
    name: "TypeScript (TSC)",
    tools: 12,
    category: "Core Dev",
    summary:
      "TypeScript project diagnostics, multi-project/background watchers, caching, and actionable fixes.",
    capabilities: [
      "Project diagnostics",
      "Background & multi-project watch",
      "Result caching",
      "Actionable error fixes",
    ],
    requirements: "Node.js & TypeScript compiler (tsc)",
  },
  {
    id: "excel",
    pkg: "mcp-win-stdio-excel",
    name: "Excel",
    tools: 45,
    category: "Data & Office",
    summary:
      "Workbook inspection and querying, transformations, formatting, formulas, reconciliation, and optional Excel COM automation.",
    capabilities: [
      "Workbook inspection & queries",
      "Transformations & reconciliation",
      "Formatting & formula helpers",
      "Optional Excel COM automation",
    ],
    requirements: "Desktop Microsoft Excel required only for COM features",
  },
  {
    id: "word",
    pkg: "mcp-win-stdio-word",
    name: "Word",
    tools: 20,
    category: "Data & Office",
    summary:
      "Word document creation and formatting, typography and geometry, tables/templates, and optional Office/PDF automation.",
    capabilities: [
      "Document creation & styling",
      "Typography & layout geometry",
      "Tables & templates",
      "Optional Office/PDF automation",
    ],
    requirements: "Desktop Microsoft Word required only for COM/PDF features",
  },
  {
    id: "db",
    pkg: "mcp-win-stdio-db",
    name: "Database",
    tools: 37,
    category: "Data & Office",
    summary:
      "PostgreSQL and MySQL connections, schema inspection/diffs, guarded query execution, diagnostics, admin, import/export, and backups.",
    capabilities: [
      "PostgreSQL & MySQL profiles",
      "Schema inspection & diffs",
      "Guarded query execution",
      "Diagnostics, import/export, backups",
    ],
    requirements: "Database drivers & valid credentials",
  },
  {
    id: "excel-db",
    pkg: "mcp-win-stdio-excel-db",
    name: "Excel–DB Bridge",
    tools: 11,
    category: "Data & Office",
    summary:
      "Database-to-workbook streaming, chunked writes/upserts, and cross-source joins and reconciliation.",
    capabilities: [
      "DB-to-workbook streaming",
      "Chunked writes & upserts",
      "Cross-source joins",
      "Row-level reconciliation",
    ],
    requirements: "Compatible DB connection & workbook",
  },
  {
    id: "ssh",
    pkg: "mcp-win-stdio-ssh",
    name: "SSH",
    tools: 34,
    category: "Infrastructure",
    summary:
      "Multi-host connection management, remote commands/jobs/PTYs, service and package operations, SFTP, and port-forwarding.",
    capabilities: [
      "Multi-host session profiles",
      "Remote commands, jobs & PTYs",
      "Services & package management",
      "SFTP & port forwarding",
    ],
    requirements: "Reachable SSH hosts & credentials",
  },
  {
    id: "rag",
    pkg: "mcp-win-stdio-rag",
    name: "RAG",
    tools: 11,
    category: "Knowledge & Design",
    summary:
      "Web crawling, local/remote repository indexing, and hybrid lexical/semantic-style retrieval (BM25 + TF-IDF).",
    capabilities: [
      "Web crawling",
      "Local & remote repo indexing",
      "Hybrid BM25 + TF-IDF search",
      "Local retrieval indexes",
    ],
    requirements: "Python 3.11+",
  },
  {
    id: "arch",
    pkg: "mcp-win-stdio-arch",
    name: "Architecture",
    tools: 5,
    category: "Knowledge & Design",
    summary:
      "Architecture and vertical blueprint diagrams, execution tracing, and entity-relationship diagram (ERD) generation.",
    capabilities: [
      "Architecture blueprints",
      "Vertical system diagrams",
      "Execution tracing",
      "ERD generation",
    ],
    requirements: "Python 3.11+",
  },
];

export interface MetaTool {
  name: string;
  category:
    | "Discovery"
    | "Execution"
    | "Context & Artifacts"
    | "Engineering"
    | "Workflows"
    | "Resources & Prompts";
  role: string;
}

export const GATEWAY_META_TOOLS: MetaTool[] = [
  {
    name: "list_servers",
    category: "Discovery",
    role: "List discovered built-in and configured foreign servers; optionally include their tools for a selected inventory.",
  },
  {
    name: "search_tools",
    category: "Discovery",
    role: "Find tools by query and optional server constraint without loading every schema into model context.",
  },
  {
    name: "describe_tool",
    category: "Discovery",
    role: "Retrieve the full live JSON schema and description of a selected child tool on demand.",
  },
  {
    name: "call_tool",
    category: "Execution",
    role: "Route one explicit server/tool invocation through gateway authorization, scope, session, and process-pool controls.",
  },
  {
    name: "parallel_execute",
    category: "Execution",
    role: "Execute a bounded batch (up to 32 calls) with dependency ordering and audited parallel-safety concurrency rules.",
  },
  {
    name: "manage_context",
    category: "Context & Artifacts",
    role: "Set, inspect, or clear transport-session context such as active DB connection, SSH host, workspace, or workbook.",
  },
  {
    name: "read_artifact",
    category: "Context & Artifacts",
    role: "Read a generated or registered artifact verified against the owning principal and transport session.",
  },
  {
    name: "plan_engineering_task",
    category: "Engineering",
    role: "Convert an engineering objective into a staged, capability-aware plan. Planning only—never executes child tools.",
  },
  {
    name: "create_engineering_report",
    category: "Engineering",
    role: "Validate supplied evidence, source line ranges, findings, and test outcomes; write paired Markdown & JSON reports.",
  },
  {
    name: "list_workflows",
    category: "Workflows",
    role: "List reusable saved workflow definitions across project or global scopes.",
  },
  {
    name: "save_workflow",
    category: "Workflows",
    role: "Validate and persist a reusable multi-step workflow definition.",
  },
  {
    name: "run_workflow",
    category: "Workflows",
    role: "Execute a saved workflow through normal gateway routing, policy checks, and soft-failure propagation.",
  },
  {
    name: "delete_workflow",
    category: "Workflows",
    role: "Remove a saved workflow definition.",
  },
  {
    name: "list_server_resources",
    category: "Resources & Prompts",
    role: "List addressable resources exposed by a selected MCP server.",
  },
  {
    name: "read_server_resource",
    category: "Resources & Prompts",
    role: "Read a resource exposed by a selected MCP server.",
  },
  {
    name: "list_server_resource_templates",
    category: "Resources & Prompts",
    role: "List parameterized resource templates exposed by a selected MCP server.",
  },
  {
    name: "list_server_prompts",
    category: "Resources & Prompts",
    role: "List prompt templates exposed by a selected MCP server.",
  },
  {
    name: "get_server_prompt",
    category: "Resources & Prompts",
    role: "Retrieve a prompt template or content exposed by a selected MCP server.",
  },
];

export const CLI_COMMANDS = [
  {
    command: "mws server",
    purpose: "Start the client-facing dynamic MCP gateway over local stdio.",
  },
  {
    command: "mws list",
    purpose: "Discover installed built-in and configured plugin/foreign servers.",
  },
  {
    command: "mws run <server>",
    purpose: "Start one child MCP server directly, outside gateway routing.",
  },
  {
    command: "mws guide [client]",
    purpose: "Print client-specific connection/config guidance without editing client files.",
  },
  {
    command: "mws doctor",
    purpose: "Verify Python environment, installed packages, and optionally fix Windows PATH (--fix-path).",
  },
  {
    command: "mws status",
    purpose: "Inspect gateway readiness, installed servers, and runtime status.",
  },
  {
    command: "mws config",
    purpose: "Open the interactive configuration hub.",
  },
  {
    command: "mws mcp ...",
    purpose: "View, add, edit, enable, disable, or remove foreign stdio MCP definitions.",
  },
  {
    command: "mws tunnel ...",
    purpose: "Start a Streamable HTTP remote-access bridge with Bearer or OAuth 2.0 PKCE + MFA.",
  },
  {
    command: "mws install <server>",
    purpose: "Install one of the built-in MCP server packages from PyPI.",
  },
  {
    command: "mws update [all|<server>]",
    purpose: "Upgrade core or built-in packages while preserving user and project configs.",
  },
  {
    command: "mws uninstall <target>",
    purpose: "Remove a server package, all servers, or all mcp-win-stdio* packages cleanly.",
  },
];

export const ARCHITECTURAL_INVARIANTS = [
  "One client-facing gateway discovers and routes to independently installed child servers.",
  "Discovery metadata never implies a child process is currently running or healthy.",
  "Every tool call—including workflows and parallel batches—passes through gateway execution controls.",
  "Registered gateway operations require an explicit invocation-time policy; missing context fails closed.",
  "Session identity is derived from trusted transport state, never from caller-supplied identity strings.",
  "Process leases and lifecycle generations protect reuse and shutdown from concurrent races.",
  "Artifact handles contain 128 bits of randomness and enforce principal + session ownership.",
  "User configuration is preserved unless the user explicitly modifies it.",
  "read_only mode fails closed for third-party foreign tools whose side effects cannot be classified.",
  "A subprocess boundary is an orchestration and policy boundary, not a host OS kernel sandbox.",
  "Static tool counts are release snapshots; live MCP server schemas are authoritative.",
];
