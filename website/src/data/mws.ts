import releaseJson from "./generated/release.json";

export const SITE_INFO = {
  name: "mcp-win-stdio",
  shortName: "MWS",
  version: releaseJson.version,
  versionSource: releaseJson.source,
  tagline: "The unified, on-demand MCP gateway for AI assistants.",
  description:
    "Universal Windows-optimized Model Context Protocol (MCP) suite & dynamic on-demand tool gateway for AI IDEs, CLI agents, and web clients.",
  url: "https://mcp-win-stdio.vercel.app",
  githubUrl: "https://github.com/indala/mcp-win-stdio",
  pypiUrl: "https://pypi.org/project/mcp-win-stdio/",
  releasesUrl: "https://github.com/indala/mcp-win-stdio/releases",
  license: "MIT",
  author: "Mohan Kumar Indala",
  pythonVersion: "3.11+",
  maxParallelCalls: 32,
};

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
    role: "Route one explicit server/tool invocation through invocation-time authorization, scope, session context, and process-pool controls.",
  },
  {
    name: "parallel_execute",
    category: "Execution",
    role: "Execute a bounded batch (up to 32 calls) with dependency ordering and audited parallel-safety concurrency rules.",
  },
  {
    name: "manage_context",
    category: "Context & Artifacts",
    role: "Set, inspect, or clear session-scoped context such as active DB connection, SSH host, workspace, or workbook.",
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
    role: "Execute a saved workflow through normal gateway routing, permission ceilings, and soft-failure propagation.",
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

export const ARCHITECTURAL_INVARIANTS = [
  "One client-facing gateway discovers and routes to separate child-server processes.",
  "Discovery metadata never implies a child process is currently running or healthy.",
  "Every tool call—including workflows and parallel batches—passes through invocation-time authorization and tool policies.",
  "Registered gateway operations require an explicit invocation-time policy; missing context fails closed.",
  "Session identity is derived from trusted transport state, never from caller-supplied identity strings.",
  "Process leases and lifecycle generations protect reuse and shutdown from concurrent races.",
  "Artifact handles contain 128 bits of randomness and enforce principal + session ownership.",
  "User configuration is preserved unless the user explicitly modifies it.",
  "read_only permission ceilings fail closed for third-party foreign tools whose side effects cannot be classified.",
  "Separate child-server processes and session-scoped context do NOT provide OS-level tenant isolation or a kernel sandbox.",
  "Static tool counts are release snapshots; live MCP server schemas are authoritative.",
];
