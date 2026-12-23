# `lxml` (>=5.0.0; API snapshot inspected on `6.2.1`)

> Fast XML/OOXML parser and element manipulation library (`lxml.etree`) powering Word Engine v2 anchors, text mapping, validation, and run-preserving edits.

## Package Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Third-Party Runtime |
| **Version Constraint** | `>=5.0.0` (installed snapshot: `6.2.1`) |
| **Declared / Referenced In** | `packages/mcp-win-stdio-word/pyproject.toml` |
| **Repo Imports (4)** | `from lxml import etree (packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/ooxml.py)`; `from lxml import etree (packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/text_mapping.py)`; `from lxml import etree (packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/validation.py)`; `from lxml import etree (packages/mcp-win-stdio-word/src/mcp_win_stdio/word/operations/editing.py)` |

## Symbols Used Directly in `mcp-win-stdio`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| `lxml.etree.SubElement` | `function` · Params: `(_parent, _tag, attrib=None, nsmap=None, **_extra)`<br>SubElement(_parent, _tag, attrib=None, nsmap=None, **_extra)<br>**Used in:** `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/ooxml.py`, `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/text_mapping.py`, `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/operations/editing.py` |
| `lxml.etree.QName` | `class`<br>QName(text_or_uri_or_element, tag=None)<br>**Used in:** `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/text_mapping.py` |
| `lxml.etree.fromstring` | `function` · Params: `(text, parser=None, *, base_url=None)`<br>fromstring(text, parser=None, base_url=None)<br>**Used in:** `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/validation.py` |
| `lxml.etree.XMLSyntaxError` | `class` · Init: `(message, code, line, column, filename=None)`<br>Syntax error while parsing an XML document.<br>**Used in:** `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/validation.py` |
| `lxml.etree._Element` | `class`<br>Element class.<br>**Used in:** `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/ooxml.py`, `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/engine/text_mapping.py`, `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/operations/editing.py` |

## Key Public Functions, Classes & Variables

### `lxml.etree`

| Function Name / Variable | Attributes & Description |
| :--- | :--- |
| **`class Element`** | `class` · Init: `(_tag, attrib=None, nsmap=None, **_extra)`<br>Element(_tag, attrib=None, nsmap=None, **_extra) |
| `SubElement()` | `function` · Params: `(_parent, _tag, attrib=None, nsmap=None, **_extra)`<br>SubElement(_parent, _tag, attrib=None, nsmap=None, **_extra) |
| **`class QName`** | `class`<br>QName(text_or_uri_or_element, tag=None) |
| `fromstring()` | `function` · Params: `(text, parser=None, *, base_url=None)`<br>fromstring(text, parser=None, base_url=None) |
| `tostring()` | `function` · Params: `(element_or_tree, *, encoding=None, method='xml', xml_declaration=None, pretty_print=False, with_tail=True, standalone=None, doctype=None, exclusive=False, inclusive_ns_prefixes=None, with_comments=True, strip_text=Fa...`<br>tostring(element_or_tree, encoding=None, method="xml", |
| `parse()` | `function` · Params: `(source, parser=None, *, base_url=None)`<br>parse(source, parser=None, base_url=None) |
| **`class XMLSyntaxError`** | `class` · Init: `(message, code, line, column, filename=None)`<br>Syntax error while parsing an XML document. |
| **`class _Element`** | `class`<br>Element class. |
