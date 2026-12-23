# `Microsoft Word` (`Word.Application` COM)

> Desktop Microsoft Word application automated on Windows via `pywin32` (`win32com.client.Dispatch("Word.Application")`) for live rendering, PDF export, and layout fidelity checks.

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Desktop Application (COM) |
| **Platform** | Windows only |
| **Install / Prerequisite** | Microsoft Word installed locally (optional — core `.docx` authoring works via `python-docx` + `lxml`) |
| **Used By (`mcp-win-stdio`)** | `packages/mcp-win-stdio-word/src/mcp_win_stdio/word/rendering/word_com.py`, `src/mcp_win_stdio/cli.py` |

## Automation Details

| ProgID / Interface | Attributes & Description |
| :--- | :--- |
| `Word.Application` | Instantiated via `win32com.client.Dispatch("Word.Application")` with `pythoncom.CoInitialize()` / `CoUninitialize()` and `pywintypes.com_error` handling. |
| Capabilities | Native Word rendering, pagination/layout inspection, and PDF export. |
