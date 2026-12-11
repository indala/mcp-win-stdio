# mcp-win-stdio-arch

Universal Architecture Knowledge Graph & Blueprint Model Context Protocol (MCP) server.

Traces full-stack applications from Frontend UI (`Next.js`), Client Transport (`TanStack Query`, `Axios`), Ingress Routes (`NestJS`), Domain Services, and Data Storage (`Drizzle ORM`, `PostgreSQL`/`MySQL`).

## Quick Start

```powershell
pip install mcp-win-stdio-arch
mws guide arch
```

Add the generated configuration to your MCP client. `mws guide` prints setup snippets without editing client files.

## Tools Provided (5 Tools)

1. `blueprint_feature(domain=None, workspace_root=None, frontend_path=None, backend_path=None, schema_path=None)`: Generates full-stack vertical blueprint with Mermaid flowchart.
2. `blueprint_trace(target, workspace_root=None)`: Ordered vertical execution path with source evidence and line numbers.
3. `blueprint_erd(domain=None, workspace_root=None, schema_path=None)`: Entity-Relationship Diagram (ERD) with tables, columns, and foreign keys.
4. `blueprint_impact(node_id, direction="both", workspace_root=None)`: Upstream & downstream blast-radius analysis.
5. `blueprint_audit(workspace_root=None)`: Architectural linting (missing FK indexes, broken routes, layer leaks, orphan entities).

## Installation

```powershell
pip install mcp-win-stdio-arch
```

## CLI & Client Usage

```powershell
mws guide arch     # Print client configuration snippets
mws run arch       # Launch server over stdio via mws
mws-arch           # Standalone stdio server
mws-arch doctor    # Verify NetworkX and architecture scanner readiness
```
