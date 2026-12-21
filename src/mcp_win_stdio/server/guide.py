"""
Interactive user and agent guide for mws server.
"""


def print_server_guide() -> None:
    """Print comprehensive guide and prompt recipes for mws server."""
    guide_text = """
================================================================================
   mws server (Universal On-Demand Gateway & Dynamic Tool Router)
================================================================================
mws is not just a CLI - it is itself the unified MCP Server!
Exposes lightweight gateway tools instead of loading
150-200+ tools upfront into the LLM context. Child MCP processes (db, excel,
git, ssh, tsc, etc.) are lazily spawned on-demand and kept warm. In addition
to tools, MWS can proxy child-server resources, resource templates, and prompts.

Core Gateway Tools:
--------------------------------------------------------------------------------
1. plan_engineering_task
   - Converts an engineering objective into a staged plan using installed MCP capabilities.
   - Returns intent, candidate servers, matching tools, dependencies, and safety boundaries.
   - Planning only: does not execute child tools or modify project state.

2. create_engineering_report
   - Validates agent-collected evidence, project-relative source references, findings, test results, and unresolved questions.
   - Writes paired Markdown and JSON reports under <project>/.mws/reports/engineering/.
   - Does not execute tools or independently verify submitted evidence.

3. parallel_execute
   - Executes 1-32 independent or dependency-linked calls in one DAG invocation.
   - Cross-server calls may overlap; same-server calls overlap only when their exact tool policies are audited parallel-safe (unknown tools remain serialized).
   - Independent calls continue on failure; dependent calls whose dependency failed are skipped.
   - Every child call passes through normal permission, scope, and session-context checks.
   - Args: calls (list of {id, server, tool, arguments?, depends_on?})

4. list_servers
   - Dynamically lists all installed and available MCP servers without hardcoding.
   - Shows running status ('active' / 'idle'), dynamic live tool counts, and summaries.
   - Args: server (optional str), include_tools (bool, default: False), include_signatures (bool, default: False), refresh (bool, default: False)

5. search_tools
   - Search for tools across all servers using natural language keywords.
   - Returns compact signatures by default; request detail=True for full schemas.
   - Args: query (str, default: ""), server (optional str), limit (int, default: 25), detail (bool, default: False)

6. describe_tool
   - Fetches the complete parameter schema, types, and docstring for a specific tool.
   - Args: name (str; legacy aliases: tool_name, tool), server (optional str; required if ambiguous or under tool allowlist)

7. call_tool
   - Executes a single child tool directly; MWS starts or reuses its server automatically.
   - Args: name (str; legacy aliases: tool_name, tool), arguments (optional dict/JSON), server (optional str)

8. manage_context
   - Manages session-scoped context stacks ('db_connection', 'ssh_host', 'workspace', 'workbook', 'terminal').
   - Read-only actions: 'get', 'session_info', 'list_sessions'. Mutating actions (require read_write): 'set', 'push', 'pop', 'clear'.
   - Args: action (str, default: 'get'), type (optional str), value (optional str/dict)

9. read_artifact
   - Pages through or searches oversized tool outputs spilled to durable artifact files.
   - Args: handle (str, 'art_YYYYMMDD_<token>'), offset (int, default: 0), limit (int, default: 50, max: 100), query (optional str), char_offset (int, default: 0)

10. list_workflows / save_workflow / run_workflow / delete_workflow
    - list_workflows(scope='all'|'project'|'global'): read-only discovery of saved workflows.
    - save_workflow(name, definition, scope='project'|'global'): requires read_write; silently overwrites existing name in scope.
    - run_workflow(name, parameters?, dry_run=False): executes saved multi-step workflow and returns trace/timing.
    - delete_workflow(name, scope?): IRREVERSIBLE permanent delete (requires read_write; scoped callers must pass explicit 'project' or 'global'; unrestricted omitting scope deletes matching files in BOTH scopes).

MCP Resources and Prompts:
--------------------------------------------------------------------------------
- list_server_resources(server, cursor)
- list_server_resource_templates(server, cursor)
- read_server_resource(server, uri)
- list_server_prompts(server, cursor)
- get_server_prompt(server, name, arguments)

List operations return the child server's page and nextCursor when available.
Large results are stored as artifacts to protect the agent context window.

--------------------------------------------------------------------------------
Quick Agent Configuration (Claude Desktop, Cursor, Antigravity, Cline):
--------------------------------------------------------------------------------
Just configure 'mws' directly:
{
  "mcpServers": {
    "mws": {
      "command": "mws",
      "args": ["server"]
    }
  }
}
================================================================================
"""
    print(guide_text)
