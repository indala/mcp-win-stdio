# `mcp-win-stdio` Documentation

New to MWS? Start with the [main README](../README.md) for the install and local-client setup flow.

## Find the Right Guide

| Your goal | Guide |
| :--- | :--- |
| See built-in servers and their tools | [Tools reference](./tools-reference.md) |
| Configure MWS for a repository or AI client | [Project and repository setup](./project_auto_config_guide.md) |
| Connect a web client or access MWS remotely | [Remote access and tunneling](./tunnel-and-remote-access.md) |
| Understand permissions and security boundaries | [Security architecture](./security-architecture.md) |
| Move data between Excel and databases | [Excel-DB guide](./excel_db_mcp.md) |

The 11 built-in child servers provide **253 tools**. The gateway exposes **18 meta-tools** for discovery, planning, and calling those tools; foreign MCP servers add a configurable number of tools.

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
