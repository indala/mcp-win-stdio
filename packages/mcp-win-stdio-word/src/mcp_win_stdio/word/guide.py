"""
Usage guide and Claude prompt recipes for Word MCP server.
"""


def print_guide() -> None:
    guide_text = """
================================================================================
          Word Document MCP (Advanced Layout & Typography Edition)
================================================================================

Description:
  10 specialized tools to extract complete document contents, advanced page geometry,
  exact margins (in, cm, mm, pt), multi-column layouts (IEEE/Journal), paragraph
  spacing & indentation, typography (fonts, sizes, hex colors), tables, outline,
  floating/inline images, and metadata from .docx and legacy .doc files.

Available Tools (30 Tools):
--------------------------------------------------------------------------------
1.  get_document_layout
    - Extracts paper sizes (Letter, A4), margins across 4 units (inches, cm, mm, pt),
      printable area, multi-column layout (columns, width, gap, separators),
      section break types (CONTINUOUS, NEW_PAGE), header/footer edge distances.
    - Args: file_path (str)

2.  get_paragraph_spacing_and_indentation
    - Extracts line spacing (single, 1.15, 1.5, double, exact pt), space before/after (pt),
      first-line & hanging indents (in, cm), pagination rules (keep_with_next, widow_control).
    - Args: file_path (str), start_paragraph (int, default=0), max_paragraphs (int, default=50)

3.  get_document_typography
    - Extracts font families (Times New Roman, Arial), font sizes (pt), hex colors (#000000,
      #002060), highlights, and paragraph alignments (LEFT, CENTER, RIGHT, JUSTIFY).
    - Args: file_path (str), start_paragraph (int, default=0), max_paragraphs (int, default=50)

4.  get_document_images
    - Extracts images across headers, footers, body paragraphs, and tables along with
      placement type (INLINE vs FLOATING_ANCHOR), alignments, offsets, and dimensions.
    - Args: file_path (str)

5.  get_headers_and_footers
    - Extracts primary, first-page, and even/odd page headers/footers with typography and images.
    - Args: file_path (str)

6.  get_document_tables
    - Extracts all tables in Markdown or structured JSON format.
    - Args: file_path (str), output_format (str: 'markdown' | 'json')

7.  get_document_outline
    - Extracts document heading tree (Title, Heading 1 - 4) with paragraph indices.
    - Args: file_path (str)

8.  get_document_metadata
    - Extracts core document properties: author, title, revisions, dates, word count.
    - Args: file_path (str)

9.  read_word_document
    - Full reader returning body paragraphs with markdown formatting, tables, and headers/footers.
    - Args: file_path (str), output_format (str: 'markdown' | 'json')

10. search_word_document
    - Searches for keywords or regex patterns across body, headers, footers, and table cells.
    - Args: file_path (str), query (str), case_sensitive (bool, default=False)

11. edit_paragraph
    - Modifies existing paragraph text, style, or formatting in place.
    - Args: file_path (str), paragraph_index (int), text (str), style (optional str)

12. insert_table
    - Inserts a new formatted table with headers and data rows.
    - Args: file_path (str), headers (list), rows (list of lists), style (optional str)

13. inspect_revisions_and_comments
    - Extracts comments, tracked insertions, and tracked deletions.
    - Args: file_path (str)

DOCUMENT AUTHORING & EXPORT
14. create_document
    - Creates a new empty .docx file with custom page setup, paper size, orientation, and margins.
    - Args: file_path (str), title (optional str), author (optional str), paper_size (str), orientation (str)

15. add_paragraph
    - Appends a styled paragraph with custom font family, size, bold, italic, hex color, alignment, spacing.
    - Args: file_path (str), text (str), style (str), font_name (str), font_size_pt (float), color_hex (str)

16. add_heading
    - Appends a heading (level 1-9) or Title (level 0).
    - Args: file_path (str), text (str), level (int)

17. fill_template
    - Populates placeholders (e.g. {{name}}, {{date}}) across paragraphs, tables, and headers/footers.
    - Args: template_path (str), output_path (str), replacements (dict)

18. replace_text
    - Global find-and-replace across the entire document.
    - Args: file_path (str), search_text (str), replace_text (str)

19. insert_image
    - Inserts an image with dimensions and optional caption.
    - Args: file_path (str), image_path (str), width_inches (float), height_inches (float), caption (str)

20. export_to_pdf
    - Exports .docx to high-fidelity PDF using native Windows Word COM automation.
    - Args: file_path (str), output_pdf_path (optional str)

PRECISION EDITING & TRANSACTIONS (Word Engine v2)
21. inspect_document
    - Returns structured elements with stable w14:paraId anchors, inline flags, and SHA-256 revision_hash.
    - Args: file_path (str), max_elements (int, default=100), include_tables (bool, default=True)

22. find_text
    - Searches across run boundaries in body, nested tables, headers, and footers with exact [start, end) ranges.
    - Args: file_path (str), search_text (str), match_case (bool, default=False), max_matches (int, default=50)

23. format_paragraph
    - Partial paragraph formatting update (omitted=preserve, null=inherit from style, false=disable boolean).
    - Args: file_path (str), properties (dict), paragraph_id/paragraph_index, overwrite/output_path, expected_hash, dry_run, backup

24. format_text_range
    - Formats a character range [start, end) across run boundaries without modifying text outside the range.
    - Args: file_path (str), start (int), end (int), properties (dict), paragraph_id/paragraph_index, overwrite/output_path

25. replace_text_range
    - Replaces a character range [start, end) while preserving surrounding runs, hyperlinks, drawings, and bookmarks.
    - Args: file_path (str), start (int), end (int), new_text (str), paragraph_id/paragraph_index, overwrite/output_path

26. insert_paragraph_at
    - Inserts a new paragraph before or after a target paragraph anchor.
    - Args: file_path (str), text (str), position ('before'|'after'), style (optional str), paragraph_id/paragraph_index

27. delete_paragraph
    - Safely removes a paragraph by stable paragraph_id or 1-based paragraph_index.
    - Args: file_path (str), paragraph_id/paragraph_index, overwrite/output_path, expected_hash, dry_run, backup

28. move_paragraphs
    - Moves one or more paragraphs before or after a target anchor without reconstructing their XML.
    - Args: file_path (str), source_paragraph_ids/indices, target_paragraph_id/index, position ('before'|'after')

29. edit_hyperlink
    - Updates a hyperlink's display text and/or URL destination relationship in place.
    - Args: file_path (str), hyperlink_index (int, default=1), new_text (optional str), new_url (optional str), paragraph_id/paragraph_index

30. apply_document_edits
    - Executes multiple edits in a single atomic, OOXML-validated transaction with rollback on any failure.
    - Args: file_path (str), operations (list[dict]), output_path, overwrite, expected_hash, dry_run, backup

--------------------------------------------------------------------------------
Example Prompts for Claude:
--------------------------------------------------------------------------------
* "Analyze the page layout and margins of 'paper_template.docx' and tell me if it follows IEEE 2-column format."
* "Check all fonts and font sizes used in 'report.docx' and make sure the body text is 10pt Times New Roman."
* "Extract all tables from 'data_spec.docx' into clean Markdown tables."
* "Find the logo image in the header of 'proposal.docx' and check its dimensions and placement."
================================================================================
"""
    print(guide_text)


def print_word_guide() -> None:
    print_guide()
