# `mcp-win-stdio` Documentation

New to MWS? Start with the [main README](../README.md) for the quick install, or open the interactive dual-view [Documentation Website](https://mcp-win-stdio.vercel.app/docs) (**User View** terminal simulators + **Agent View** CLI flags, JSON schemas, and exit codes).

## Interactive Documentation (Primary Guides)

- [Getting Started & Client Setup](https://mcp-win-stdio.vercel.app/docs/getting-started)
- [CLI Reference & Interactive Simulators](https://mcp-win-stdio.vercel.app/docs/cli) (`mws tunnel`, `config`, `mcp`, `install`, `uninstall`)
- [Built-in Servers & Tools Catalog](https://mcp-win-stdio.vercel.app/docs/servers)
- [Architecture Overview](https://mcp-win-stdio.vercel.app/docs/architecture) & [Security Guide](https://mcp-win-stdio.vercel.app/docs/security)

## Deep Repository Guides

| Your goal | Guide |
| :--- | :--- |
| See built-in servers and their tools (offline reference) | [Tools reference](./tools-reference.md) |
| Configure MWS for a repository or AI client | [Project and repository setup](./project_auto_config_guide.md) |
| Connect a web client or access MWS remotely | [Remote access and tunneling](./tunnel-and-remote-access.md) |
| Understand permissions and security boundaries | [Security architecture](./security-architecture.md) |
| Read the deep gateway architecture specification | [Architecture spec](./architecture.md) |
| Move data between Excel and databases | [Excel-DB guide](./excel_db_mcp.md) |

The built-in server catalog and its tool inventory are maintained in the [complete tools reference](./tools-reference.md). The gateway provides a separate discovery and execution interface, while configured foreign MCP servers can add further tools.

## Package and Application References

- [Package index](./packages/INDEX.md) — lookup by Python dependency or MWS package.
- [Package directory](./packages/README.md) — dependencies grouped by runtime, development/build, and external tools.
- [Applications index](./applications/INDEX.md) — lookup by external application/CLI or MWS package.
- [Applications directory](./applications/README.md) — external CLIs, desktop COM apps, and runtimes grouped by category.
- [Dependency manifest](./architecture/dependency-manifest.json) — machine-readable inventory used to validate package and application coverage.

## Documentation Templates

Copy these Markdown templates when adding user-facing docs:

- [Product README template](./templates/product-readme-template.md) — a visual, task-oriented overview for a product or package.
- [User guide template](./templates/user-guide-template.md) — a consistent structure for setup and feature guides.

## Maintainer References

- [Advanced tool workflows and ideas](./mws-advanced-tool-ideas.md)
- [Deep audit notes](./deep-audit.md)
- [Pre-publish verification checklist](./pre-publish-audit.md)
