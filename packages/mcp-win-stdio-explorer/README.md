# mcp-win-stdio-explorer

Lightweight, token-safe **Model Context Protocol (MCP)** server for directory exploration, `.gitignore` resolution, in-file grep, RapidFuzz fuzzy search, and code symbol extraction.

Part of the **`mcp-win-stdio`** Windows-optimized suite.

## Quick Start

```powershell
pip install mcp-win-stdio-explorer
mws guide explorer
```

Add the generated configuration to your MCP client. `mws guide` prints setup snippets without editing client files.

---

## 🚀 Features (25 Tools)

- **Token-Safe Directory Navigation**: Depth-controlled tree (`get_directory_tree`) that automatically collapses heavy build directories (`node_modules`, `.next`, `dist`, `.git`) to protect LLM context windows.
- **Git-Wildmatch Pattern Engine**: Respects workspace `.gitignore` rules with high-performance `pathspec` matching.
- **Fast Content Search (Grep)**: Regex and plain-text search across file contents with surrounding context lines.
- **Typo-Tolerant Search & Dedup**: RapidFuzz fuzzy search to locate files even with incomplete names, plus duplicate file hash detection (`find_duplicate_files`).
- **Code Symbol Outlines & Navigation**: Symbol extractor (`get_code_outline`), workspace symbol locator (`find_symbol`), and codebase metrics (`get_code_stats`) from Python (AST) and JS/TS without loading entire files into memory.
- **Project Graph & Safe Multi-File Refactoring**: Import/dependent resolution (`get_imports`, `get_dependents`), symbol reference search (`find_references`), atomic multi-file edits (`edit_files`), import-updating moves (`move_path`), dependency-checked deletes (`delete_path`), and cross-file renames (`rename_symbol`).

---

## 🛠️ Included Tools (25 Tools)

1. `list_dir`: Detailed listing (PowerShell Get-ChildItem style) with file sizes, counts, and heavy folder indicators.
2. `get_directory_tree`: Depth-controlled tree with automatic heavy folder collapsing.
3. `find_files`: Advanced glob search honoring `.gitignore` and build caches.
4. `fuzzy_find`: RapidFuzz typo-tolerant file search.
5. `grep_search`: Fast text and regex search inside file contents with context lines.
6. `read_file`: Windowed file reader with line numbers, byte pagination, and binary file safeguard.
7. `read_head_tail`: Quick top N (head) or bottom N (tail) line peek for logs and large files.
8. `get_code_outline`: Symbol extractor for Python AST and JavaScript/TypeScript symbols.
9. `get_file_info`: File metadata, line counts, line endings (CRLF vs LF), and hashes.
10. `workspace_summary`: Folder disk usage, extension breakdown, and Git repo status.
11. `export_tree_to_file`: Dumps an un-truncated workspace map directly to disk.
12. `find_symbol`: Search for function, class, or variable declarations across the entire workspace.
13. `get_code_stats`: Codebase-wide line counts (code, blank, comments) by language.
14. `find_duplicate_files`: Identifies duplicate files across directories using MD5/SHA256 hashes.
15. `replace_in_file`: Exact contiguous text replacement in an existing file.
16. `write_file`: Creates, overwrites, or appends a file at the supplied host path.
17. `replace_text`: Find and replace text or multi-line blocks across files with preview diffs by default.
18. `replace_symbol`: AST-aware replacement of Python and JS/TS declarations with syntax validation and preview diffs.
19. `get_imports`: Resolve static and dynamic imports for a file.
20. `get_dependents`: Find files importing a target module or file.
21. `find_references`: Locate symbol references across the workspace.
22. `edit_files`: Atomic multi-file targeted edits with unified diffs and rollback.
23. `move_path`: Move files or directories and update relative JS/TS imports.
24. `delete_path`: Dependency-aware file or directory deletion.
25. `rename_symbol`: Atomic cross-file symbol rename with preview support.

---

## 📦 Installation

```powershell
pip install mcp-win-stdio-explorer
```
*(Installing this package automatically installs `mws` CLI orchestrator)*.

---

## 🚀 Non-Invasive Configuration (`mws guide`)

```powershell
# Print client-ready JSON snippets for Claude, Gemini, Cursor, VS Code, etc.:
mws guide explorer
```

### Manual Configuration Example
In `%APPDATA%\Claude\claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "explorer": {
      "command": "python",
      "args": ["-m", "mcp_win_stdio.explorer"]
    }
  }
}
```

---

## 📖 CLI Commands & Interactive Guide

```powershell
mws guide explorer     # Print client configuration snippets
mws explorer guide     # Complete tool reference & prompt recipes
mws-explorer doctor    # Verify pathspec and rapidfuzz dependencies
mws explorer run       # Launch server over stdio
```

---

## 📜 License
MIT License. Copyright (c) 2026 Mohan Kumar Indala.
