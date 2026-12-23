# `Microsoft Excel` (`Excel.Application` COM)

> Desktop Microsoft Excel application automated on Windows via `pywin32` (`win32com.client.DispatchEx("Excel.Application")`) for PDF export, formula recalculation, pivot tables, and macros.

## Application Metadata

| Property | Details |
| :--- | :--- |
| **Category** | Desktop Application (COM) |
| **Platform** | Windows only |
| **Install / Prerequisite** | Microsoft Excel installed locally (optional — non-COM `.xlsx` operations work via `openpyxl`/`pandas`) |
| **Used By (`mcp-win-stdio`)** | `packages/mcp-win-stdio-excel/src/mcp_win_stdio/excel/server.py`, `packages/mcp-win-stdio-excel/src/mcp_win_stdio/excel/cli.py`, `src/mcp_win_stdio/cli.py` |

## Automation Details

| ProgID / Interface | Attributes & Description |
| :--- | :--- |
| `Excel.Application` | Instantiated via `win32com.client.DispatchEx("Excel.Application")` with `pythoncom.CoInitialize()` / `CoUninitialize()`. |
| Capabilities | Formula recalculation, PDF export, pivot table automation, and macro execution. |
