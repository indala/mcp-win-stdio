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
   - Executes up to 32 independent or dependency-linked calls in one invocation.
   - Cross-server calls can overlap; calls to the same child server remain serialized.
   - Every child call passes through normal permission, scope, and session-context checks.
   - Args: calls (ordered list of {id, server, tool, arguments?, depends_on?})

4. list_servers
   - Dynamically lists all installed and available MCP servers without hardcoding.
   - Shows running status ('active' / 'idle'), dynamic live tool counts, and summaries.
   - Args: include_tools (bool, default: False), refresh (bool, default: False)

5. search_tools
   - Search for tools across all servers using natural language keywords.
   - Returns compact signatures by default; request detail=True for full schemas.
   - Args: query (str), server (optional str), limit (int, default: 10)

6. describe_tool
   - Fetches the complete parameter schema, types, and docstring for a specific tool.
   - Args: server (str), tool_name (str)

6. call_server
   - Preferred explicit server/tool execution route; activates the server and can invoke a tool.
   - Args: server (str), tool (optional str), arguments (optional dict)

7. call_tool
   - Legacy-compatible tool execution route with smart routing and context normalization.
   - Args: server (str), tool_name (str), arguments (optional dict)

8. get_active_sessions
   - Lists active warm child MCP processes, their PIDs, uptime, idle time, and tool call count.

9. stop_server
   - Gracefully shuts down a running child process to release RAM or file locks.
   - Args: server (str)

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
