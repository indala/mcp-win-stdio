# mcp-win-stdio-word

Windows-optimized **Model Context Protocol (MCP)** server for Microsoft Word documents (`.docx` and `.doc`): 30 high-precision inspection, layout geometry, typography, document authoring, run-preserving editing, atomic transaction, templating, and native COM PDF export tools for Claude.

Part of the **`mcp-win-stdio`** Windows-optimized suite.

## Quick Start

```powershell
pip install mcp-win-stdio-word
mws guide word
```

Add the generated configuration to your MCP client. `mws guide` prints setup snippets without editing client files.

---

## 🚀 Features (30 Tools)

- **Complete Document Authoring**: Create new `.docx` documents (`create_document`) with paper sizes (A4, Letter, Legal, A3), orientations, margins, and core metadata.
- **Rich Paragraphs & Headings**: Append formatted headings (`add_heading`) and paragraphs (`add_paragraph`) with custom font families, sizes, hex colors, alignments, and line spacing.
- **Automated Template Population**: Fill placeholder tokens like `{{client_name}}` and `{{invoice_date}}` (`fill_template`) across paragraphs, tables, and headers/footers while preserving styling.
- **Native Windows Word COM PDF Export**: High-fidelity `.pdf` generation (`export_to_pdf`) powered by Microsoft Word desktop automation.
- **Find, Replace & Images**: Document-wide search & replace (`replace_text`) and image embedding with dimension scaling and captions (`insert_image`).
- **Advanced Page Layout Geometry**: Extracts paper sizes, exact margins across 4 units (inches, cm, mm, pt), printable area, and multi-column layout (IEEE / academic style).
- **Paragraph Spacing & Indentation**: Inspects line spacing, space before/after, first-line & hanging indents, and widow/orphan control.
- **Typography & Formatting**: Extracts font families, sizes in pt, hex colors, highlights, and paragraph alignments.
- **Tables, Outlines & Reader**: Extracts tables in Markdown or structured JSON, outlines, and complete document bodies.

---

## 🛠️ Included Tools (30 Tools)

1. `get_document_layout`: Paper sizes, margins in 4 units (in, cm, mm, pt), multi-column layout, printable area.
2. `get_paragraph_spacing_and_indentation`: Line spacing, space before/after (pt), first-line & hanging indents.
3. `get_document_typography`: Font names, sizes (pt), hex colors, highlights, text alignment.
4. `get_document_images`: Images across body, headers, footers, tables with positioning and dimensions.
5. `get_headers_and_footers`: Primary, first-page, and even/odd headers/footers with typography.
6. `get_document_tables`: Extracts all tables in clean Markdown or structured JSON.
7. `get_document_outline`: Heading hierarchy (Title, Heading 1 - 4) with paragraph indices.
8. `get_document_metadata`: Author, title, revision, word count, timestamps.
9. `read_word_document`: Complete body paragraphs, tables, and headers with formatting.
10. `search_word_document`: Keyword and regex search across body, headers, footers, and tables.
11. `edit_paragraph`: Modifies existing paragraph text, style, or formatting in place.
12. `insert_table`: Inserts a new formatted table with headers and data rows.
13. `inspect_revisions_and_comments`: Extracts comments, tracked insertions, and tracked deletions.
14. `create_document`: Creates a new empty .docx file with custom page setup, paper size, orientation, and margins.
15. `add_paragraph`: Appends a styled paragraph with custom font family, size, bold, italic, hex color, alignment, spacing.
16. `add_heading`: Appends a heading (level 1-9) or Title (level 0).
17. `fill_template`: Populates placeholders across paragraphs, tables, and headers/footers while preserving styles.
18. `replace_text`: Global find-and-replace across the entire document.
19. `insert_image`: Inserts an image with dimensions and optional caption.
20. `export_to_pdf`: Exports .docx to high-fidelity PDF using native Windows Word COM automation.
21. `inspect_document`: Returns part-aware paragraph selectors: persistent `w14:paraId` anchors when unique, and temporary `SYN-<hex>` selectors when no persistent ID exists. Duplicate `w14:paraId` values are reported and exposed only through temporary disambiguated selectors, alongside OOXML structure flags and SHA-256 `revision_hash`.
22. `find_text`: Searches across run boundaries in body, nested tables, headers, and footers with exact `[start, end)` ranges.
23. `format_paragraph`: Partial paragraph formatting update (`omitted`=preserve, `null`=inherit from style, `false`=explicitly disable boolean).
24. `format_text_range`: Formats a character range `[start, end)` across run boundaries without affecting text outside the range.
25. `replace_text_range`: Replaces a character range `[start, end)` while preserving surrounding runs, hyperlinks, drawings, and bookmarks.
26. `insert_paragraph_at`: Inserts a new paragraph before or after a target anchor.
27. `delete_paragraph`: Safely deletes a paragraph by stable `paragraph_id` or 1-based `paragraph_index`.
28. `move_paragraphs`: Moves one or more existing paragraphs before or after a target anchor without reconstructing XML.
29. `edit_hyperlink`: Modifies a hyperlink's display text and/or target URL relationship in place.
30. `apply_document_edits`: Applies multiple edits in one atomic, OOXML-validated transaction with rollback, `dry_run`, `backup`, and `expected_hash` checks.

---

## 📦 Installation

```powershell
pip install mcp-win-stdio-word
```
*(Installing this package automatically installs `mws` CLI orchestrator)*.

---

## 🚀 Non-Invasive Configuration (`mws guide`)

```powershell
# Print client-ready JSON snippets for Claude, Gemini, Cursor, VS Code, etc.:
mws guide word
```

### Manual Configuration Example
In `%APPDATA%\Claude\claude_desktop_config.json`:
```json
{
  "mcpServers": {
    "word": {
      "command": "python",
      "args": ["-m", "mcp_win_stdio.word"]
    }
  }
}
```

---

## 📖 CLI Commands & Interactive Guide

```powershell
mws guide word      # Print client configuration snippets
mws word guide      # Complete tool reference & prompt recipes
mws-word doctor     # Verify python-docx and PyWin32 COM readiness
mws word run        # Launch server over stdio
```

---

## 📜 License
MIT License. Copyright (c) 2026 Mohan Kumar Indala.
