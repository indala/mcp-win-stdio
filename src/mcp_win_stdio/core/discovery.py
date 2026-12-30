"""
Discovery service for built-in MCP servers and user plugins in ~/.mcp-win-stdio/plugins.
"""

import importlib
import importlib.util
from pathlib import Path
from typing import Any, Dict, Optional

from mcp_win_stdio.core.config import PLUGINS_DIR, ensure_workspace_dirs

BUILTIN_SERVERS = {
    "excel": {
        "name": "excel",
        "package": "mcp-win-stdio-excel",
        "title": "Excel MCP (Windows Native + Pandas)",
        "module": "mcp_win_stdio.excel.server",
        "description": "45 tools: Pandas queries, RapidFuzz reconciliation, OpenPyXL bulk write, native Excel Tables, row/column structural mutations, cell merging, cell formatting inspection, file-to-file in-memory ETL transformations, styling, charts, data transforms, and native Excel COM automation (PDF exports, recalc, pivots, macros).",
        "tools_count": 45,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-excel"],
        "dependencies": ["pandas", "openpyxl", "rapidfuzz"],
        "optional_dependencies": ["win32com"],
    },
    "word": {
        "name": "word",
        "package": "mcp-win-stdio-word",
        "title": "Word MCP (Advanced Layout & Typography)",
        "module": "mcp_win_stdio.word.server",
        "description": "30 tools: multi-unit margins (in, cm, mm, pt), multi-column layout, paragraph spacing/indentation, typography (fonts, sizes, colors), images, tables, stable w14:paraId anchors, run-preserving range formatting/replacement, hyperlink editing, atomic batch transactions (apply_document_edits), template filling, and native Word COM PDF export.",
        "tools_count": 30,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-word"],
        "dependencies": ["docx"],
        "optional_dependencies": ["win32com"],
    },
    "explorer": {
        "name": "explorer",
        "package": "mcp-win-stdio-explorer",
        "title": "Workspace Explorer MCP (Smart Tree & Grep)",
        "module": "mcp_win_stdio.explorer.server",
        "description": "25 tools: token-safe collapsible directory trees, .gitignore resolution, in-file grep, RapidFuzz fuzzy search, Python/TS AST outline, text/symbol replacement, multi-file atomic edits, import/dependent graph analysis, and move/delete/rename refactoring.",
        "tools_count": 25,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-explorer"],
        "dependencies": ["pathspec", "rapidfuzz"],
        "optional_dependencies": [],
    },
    "tsc": {
        "name": "tsc",
        "package": "mcp-win-stdio-tsc",
        "title": "TypeScript Watcher MCP (0ms Diagnostic Cache)",
        "module": "mcp_win_stdio.tsc.server",
        "description": "12 tools: background tsc compiler watchers, dynamic project config (add_project/use_project), in-memory diagnostic cache, 0ms error checks, fix suggestions.",
        "tools_count": 12,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-tsc"],
        "dependencies": ["mcp"],
        "optional_dependencies": [],
    },
    "db": {
        "name": "db",
        "package": "mcp-win-stdio-db",
        "title": "Unified Database MCP (PostgreSQL & MySQL)",
        "module": "mcp_win_stdio.db.server",
        "description": "38 tools: dynamic connection management (list_connections, test_connection, add_connection, edit_connection, remove_connection), cross-schema resolution, DDL reconstruction, PII masking, health audit (unindexed FKs, unused indexes, bloated tables), schema diff with migration SQL, Mermaid ERD diagrams, row-level data diffing, slow queries, lock blocking trees, CSV/JSON streaming export, transactional batch CSV import, backup capability checks, DBA management (create, drop, clone, dump), and session-reset connection pooling.",
        "tools_count": 38,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-db"],
        "dependencies": ["psycopg2", "pymysql"],
        "optional_dependencies": [],
    },
    "git": {
        "name": "git",
        "package": "mcp-win-stdio-git",
        "title": "Unified Git & GitHub MCP (Local Git + gh CLI)",
        "module": "mcp_win_stdio.git.server",
        "description": "46 tools: Local Git init/remotes/restore/branching, bookmark management, commits, diffs, conflicts, and remote GitHub PR checks, releases, issues, Actions.",
        "tools_count": 46,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-git"],
        "dependencies": ["mcp"],
        "optional_dependencies": [],
    },
    "ssh": {
        "name": "ssh",
        "package": "mcp-win-stdio-ssh",
        "title": "Unified Multi-SSH MCP (Remote Execution & SFTP)",
        "module": "mcp_win_stdio.ssh.server",
        "description": "34 tools: multi-host pooling, SSH config auto-discovery, interactive PTY shells, background jobs, systemd/docker services, package manager listing, SFTP file management, and port forwarding tunnels.",
        "tools_count": 34,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-ssh"],
        "dependencies": ["paramiko", "cryptography"],
        "optional_dependencies": [],
    },
    "rag": {
        "name": "rag",
        "package": "mcp-win-stdio-rag",
        "title": "RAG MCP (Playwright Crawler, Graph Tree & Hybrid Search)",
        "module": "mcp_win_stdio.rag.server",
        "description": "11 tools: web crawling, incremental local and remote repository indexing, hybrid search, related-chunk discovery, full chunk context, knowledge trees, fast status health check, and collection lifecycle management.",
        "tools_count": 11,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-rag"],
        "dependencies": ["playwright", "networkx", "numpy"],
        "optional_dependencies": ["sklearn"],
    },
    "excel-db": {
        "name": "excel-db",
        "package": "mcp-win-stdio-excel-db",
        "title": "Excel & DB Power Engine (Streaming, Cross-Joins & Diff Auditor)",
        "module": "mcp_win_stdio.excel_db.server",
        "description": "11 tools: zero-context DB-to-Excel streaming, bulk Excel-to-DB upserting, in-memory cross-source SQL joins, automated reconciliation diffs, multi-master datasets comparison with tolerance, single- and multi-table migration planning and sync, and custom Python template pipeline.",
        "tools_count": 11,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-excel-db"],
        "dependencies": ["pandas", "sqlalchemy", "openpyxl"],
        "optional_dependencies": [],
    },
    "arch": {
        "name": "arch",
        "package": "mcp-win-stdio-arch",
        "title": "Architecture Knowledge Graph MCP (Full-Stack Blueprint)",
        "module": "mcp_win_stdio.arch.server",
        "description": "5 tools: vertical full-stack blueprint flowcharts, execution path tracing down to storage entities, ERD diagrams with foreign keys, blast-radius impact analysis, and architectural route/layer leak linting.",
        "tools_count": 5,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-arch"],
        "dependencies": ["networkx"],
        "optional_dependencies": [],
    },
    "terminal": {
        "name": "terminal",
        "package": "mcp-win-stdio-terminal",
        "title": "Workspace Terminal MCP (Multi-Shell & Session-Isolated)",
        "module": "mcp_win_stdio.terminal.server",
        "description": "11 tools: session-isolated terminal configuration (terminal_configure), workspace alias management (terminal_workspace_add/list/remove/select), bounded foreground command/step execution (terminal_run), and managed persistent process lifecycle (terminal_start/read/write/status/stop) across PowerShell, pwsh, cmd, Git Bash, and WSL.",
        "tools_count": 11,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio-terminal"],
        "dependencies": ["mcp"],
        "optional_dependencies": [],
    },
    "server": {
        "name": "server",
        "package": "mcp-win-stdio",
        "title": "mws Dynamic On-Demand Gateway Server",
        "module": "mcp_win_stdio.server.server",
        "description": "18 meta-tools: Unified on-demand MCP gateway with child-server discovery and routing, context management, resource and prompt proxying, artifact paging, session control, and workflow management.",
        "tools_count": 18,
        "is_builtin": True,
        "required_pip": ["mcp-win-stdio"],
        "dependencies": ["mcp"],
        "optional_dependencies": [],
    },
}


def check_server_installed(server_info: Dict[str, Any]) -> bool:
    """Check if the standalone server package and its dependencies are installed and importable."""
    if not server_info.get("is_builtin"):
        return Path(server_info.get("path", "")).exists()

    mod = server_info.get("module")
    if mod:
        try:
            if not importlib.util.find_spec(mod):
                return False
        except Exception:
            return False

    for dep in server_info.get("dependencies", []):
        try:
            if not importlib.util.find_spec(dep):
                return False
        except Exception:
            return False
    return True


def list_available_servers() -> Dict[str, Dict[str, Any]]:
    """Return dictionary of all available servers with live installation status."""
    ensure_workspace_dirs()
    servers = {}

    for name, srv in BUILTIN_SERVERS.items():
        data = dict(srv)
        data["is_installed"] = check_server_installed(data)
        servers[name] = data

    # Discover custom user plugins in ~/.mcp-win-stdio/plugins
    if PLUGINS_DIR.exists():
        for item in PLUGINS_DIR.glob("*.py"):
            if item.name.startswith("__"):
                continue
            plugin_name = item.stem
            servers[plugin_name] = {
                "name": plugin_name,
                "title": f"User Plugin: {plugin_name}",
                "path": str(item),
                "module": None,
                "description": f"Custom user plugin script loaded from {item}",
                "tools_count": "dynamic",
                "is_builtin": False,
                "is_installed": True,
                "required_pip": [],
                "dependencies": [],
                "optional_dependencies": [],
            }
    return servers


def get_server_info(name: str) -> Optional[Dict[str, Any]]:
    """Get metadata and live installation status for a specific server."""
    servers = list_available_servers()
    return servers.get(name.lower())
