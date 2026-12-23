"""
CLI entry point for mcp-win-stdio-excel.
"""

import argparse
import sys

from mcp_win_stdio.excel import __version__
from mcp_win_stdio.excel.guide import print_excel_guide as print_guide
from mcp_win_stdio.excel.server import mcp

from mcp_win_stdio.core.installer import (
    get_claude_cli_config_path,
    get_claude_desktop_config_path,
    remove_standalone_claude_server,
    setup_standalone_claude_server,
)

__all__ = [
    "cmd_remove",
    "cmd_setup",
    "get_claude_cli_config_path",
    "get_claude_desktop_config_path",
    "main",
]


def cmd_setup(args: argparse.Namespace) -> None:
    """Setup excel MCP server in Claude Desktop and Claude Code CLI."""
    setup_standalone_claude_server(
        server_name="excel",
        module_name="mcp_win_stdio.excel.server",
        client=args.client,
        display_label="Excel",
    )


def cmd_remove(args: argparse.Namespace) -> None:
    """Remove excel MCP server from Claude Desktop and CLI."""
    remove_standalone_claude_server("excel")


def cmd_run(args: argparse.Namespace) -> None:
    """Run excel MCP server over stdio."""
    mcp.run()


def cmd_doctor(args: argparse.Namespace) -> None:
    """Check Excel MCP health and dependencies."""
    print(f"\n=== mcp-win-stdio-excel Doctor Diagnostic (v{__version__}) ===\n")
    print(f"[OK] Python: {sys.version.split()[0]} ({sys.executable})")

    for dep in ("mcp", "pandas", "openpyxl", "rapidfuzz", "win32com"):
        try:
            __import__(dep)
            print(f"[OK] Dependency: {dep:<12}")
        except ImportError:
            print(f"[FAIL] Dependency: {dep:<12} (MISSING)")

    print("\n--- Excel COM Automation Check ---")
    try:
        import win32com.client

        app = win32com.client.DispatchEx("Excel.Application")
        ver = app.Version
        app.Quit()
        print(f"[OK] Microsoft Excel COM: Available (Version {ver})")
    except Exception as e:
        print(f"[INFO] Microsoft Excel COM: Not detected ({e})")

    print("\nDiagnostic complete.\n")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="mcp-win-stdio-excel",
        description="Windows-optimized Excel MCP Server CLI",
    )
    parser.add_argument("--version", "-v", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", help="Command to execute")

    sub_setup = subparsers.add_parser("setup", help="Auto-configure into Claude Desktop & CLI")
    sub_setup.add_argument("--client", "-c", choices=["all", "desktop", "cli"], default="all")
    sub_setup.set_defaults(func=cmd_setup)

    sub_remove = subparsers.add_parser("remove", help="Remove from Claude Desktop & CLI")
    sub_remove.set_defaults(func=cmd_remove)

    sub_guide = subparsers.add_parser("guide", help="View usage guide and prompt recipes")
    sub_guide.set_defaults(func=lambda args: print_guide())

    sub_run = subparsers.add_parser("run", help="Run Excel MCP server over stdio")
    sub_run.set_defaults(func=cmd_run)

    sub_doctor = subparsers.add_parser("doctor", help="Check dependencies and COM automation")
    sub_doctor.set_defaults(func=cmd_doctor)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    args.func(args)


if __name__ == "__main__":
    main()
