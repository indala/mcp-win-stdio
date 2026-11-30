"""
CLI entry point for mcp-win-stdio-terminal.
"""

import argparse
import sys

from mcp_win_stdio.terminal import __version__
from mcp_win_stdio.terminal.server import mcp
from mcp_win_stdio.terminal.shells import resolve_shell_adapter, supported_shell_types


def cmd_run(args: argparse.Namespace) -> None:
    """Run Workspace Terminal MCP server over stdio."""
    mcp.run()


def cmd_doctor(args: argparse.Namespace) -> None:
    """Check Workspace Terminal MCP health and available shells."""
    print(f"\n=== mcp-win-stdio-terminal Doctor Diagnostic (v{__version__}) ===\n")
    print(f"[OK] Python: {sys.version.split()[0]} ({sys.executable})")

    for shell_name in supported_shell_types():
        try:
            adapter = resolve_shell_adapter(shell_name)
            print(f"[OK] Shell '{shell_name:<10}': {adapter.executable}")
        except ValueError as exc:
            print(f"[--] Shell '{shell_name:<10}': unavailable ({exc})")

    print("\nDiagnostic complete.\n")


def cmd_guide(args: argparse.Namespace) -> None:
    """Print Workspace Terminal MCP guide and tool examples."""
    print("""
=== mcp-win-stdio-terminal Guide & Recipes ===

Tools Provided:
  - terminal_configure(type, workspace, env, clear)
  - terminal_run(command, args, steps, continue_on_error, timeout_seconds, max_output_bytes, shell)

Recommended MWS Gateway Flow:
  1. call_tool(server='terminal', name='terminal_configure', arguments={'type': 'powershell', 'workspace': 'Z:/projects/app'})
  2. call_tool(server='terminal', name='terminal_run', arguments={'command': 'pytest', 'args': ['tests/', '-q']})
""")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="mcp-win-stdio-terminal",
        description="Workspace Terminal MCP Server",
    )
    subparsers = parser.add_subparsers(dest="subcommand", help="Available subcommands")

    run_parser = subparsers.add_parser("run", help="Run MCP server over stdio")
    run_parser.set_defaults(func=cmd_run)

    doc_parser = subparsers.add_parser("doctor", help="Check available shells and health")
    doc_parser.set_defaults(func=cmd_doctor)

    guide_parser = subparsers.add_parser("guide", help="Print tool guide")
    guide_parser.set_defaults(func=cmd_guide)

    args = parser.parse_args()
    if hasattr(args, "func"):
        args.func(args)
    else:
        cmd_run(args)


if __name__ == "__main__":
    main()
