"""Native Excel COM editing operations.

The server supplies its validated workbook helpers to keep this module independent
of MCP registration and avoid a circular dependency on ``server``.
"""

import datetime
import json
import math
import os
import re
from typing import Any, Dict, List, Optional

from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.cell import coordinate_to_tuple


def _com_rect_range(ws: Any, start_row: int, start_col: int, num_rows: int, num_cols: int) -> Any:
    """Return a rectangular COM Range without relying on Range.Resize in late-bound pywin32.

    In pywin32 late-bound COM, ``ws.Cells(r, c).Resize(rows, cols)`` indexes the
    single bottom-right cell instead of returning the resized range.
    """
    return ws.Range(
        ws.Cells(start_row, start_col),
        ws.Cells(start_row + num_rows - 1, start_col + num_cols - 1),
    )


def _com_values_match(expected: Any, actual: Any, is_formula: bool = False) -> bool:
    """Compare a requested Excel value against the value read back from COM."""
    if is_formula:
        if not isinstance(actual, str):
            return False
        return expected.strip().casefold() == actual.strip().casefold()
    if expected is None:
        return actual is None
    if expected == "":
        return actual is None or actual == ""
    if isinstance(expected, bool):
        return isinstance(actual, bool) and expected is actual
    if isinstance(actual, bool):
        return False
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return math.isclose(float(expected), float(actual), rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(expected, datetime.datetime) and isinstance(actual, datetime.datetime):
        return expected.replace(tzinfo=None) == actual.replace(tzinfo=None)
    if isinstance(expected, datetime.date) and isinstance(actual, datetime.datetime):
        return expected == actual.date() and (actual.hour, actual.minute, actual.second, actual.microsecond) == (0, 0, 0, 0)
    if isinstance(expected, datetime.datetime) and isinstance(actual, datetime.date):
        return expected.date() == actual and (expected.hour, expected.minute, expected.second, expected.microsecond) == (0, 0, 0, 0)
    return expected == actual


def _com_normalize_range_values(raw_value: Any, num_rows: int, num_cols: int) -> List[List[Any]]:
    """Normalize an Excel COM Range.Value return value into a 2D list."""
    if num_rows == 1 and num_cols == 1:
        if isinstance(raw_value, (tuple, list)):
            inner = raw_value[0]
            if isinstance(inner, (tuple, list)):
                return [[inner[0]]]
            return [[inner]]
        return [[raw_value]]
    if not isinstance(raw_value, (tuple, list)):
        raise ValueError(f"Expected a {num_rows}x{num_cols} range result from Excel COM, got {type(raw_value).__name__}: {raw_value!r}")
    if raw_value and isinstance(raw_value[0], (tuple, list)):
        return [list(row) for row in raw_value]
    if num_rows == 1:
        return [list(raw_value)]
    if num_cols == 1:
        return [[item] for item in raw_value]
    return [list(raw_value)]


def _com_read_cell_for_verify(cell: Any, expected: Any, _excel_com_call: Any) -> Any:
    """Read back a cell's Formula (for formula strings) or Value for verification."""
    if isinstance(expected, str) and expected.startswith("="):
        try:
            formula = _excel_com_call(lambda: cell.Formula)
            if formula is not None:
                return formula
        except Exception:
            pass
    return _excel_com_call(lambda: cell.Value)


def dispatch_live_com_edit(name: str, arguments: Dict[str, Any], excel: Any, workbook: Any, helpers: Dict[str, Any]) -> Dict[str, Any]:
    """Apply one supported edit to the exact workbook supplied by the COM session."""
    _clean_val = helpers["_clean_val"]
    _com_apply_cell_style = helpers["_com_apply_cell_style"]
    _com_get_sheet = helpers["_com_get_sheet"]
    _com_last_used_row = helpers["_com_last_used_row"]
    _com_setattr = helpers["_com_setattr"]
    _com_sheet_names = helpers["_com_sheet_names"]
    _excel_com_call = helpers["_excel_com_call"]
    file_path = os.fspath(arguments["file_path"])
    output_path = arguments.get("output_path")
    if output_path and os.path.normcase(os.path.abspath(output_path)) != os.path.normcase(os.path.abspath(file_path)):
        raise ValueError("Live COM editing applies to the workbook open in Excel; alternate output_path is not supported for this operation.")

    if name == "append_rows":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        last_col = int(ws.Cells(1, ws.Columns.Count).End(-4159).Column)
        headers_value = ws.Range(ws.Cells(1, 1), ws.Cells(1, last_col)).Value
        if isinstance(headers_value, (tuple, list)) and len(headers_value) == 1 and isinstance(headers_value[0], (tuple, list)):
            headers = list(headers_value[0])
        else:
            headers = list(headers_value) if isinstance(headers_value, (tuple, list)) else [headers_value]
        if not headers or all(value is None for value in headers):
            raise ValueError("Sheet does not have a valid header row to append data to.")
        rows = arguments.get("rows") or []
        if rows:
            values = tuple(tuple(row.get(header) for header in headers) for row in rows)
            last_row = _com_last_used_row(ws)
            _excel_com_call(lambda: setattr(_com_rect_range(ws, last_row + 1, 1, len(values), len(headers)), "Value", values))
        else:
            last_row = _com_last_used_row(ws)
        return {"status": "success", "file_path": file_path, "rows_appended": len(rows), "new_total_rows": last_row + len(rows), "session": "desktop"}

    if name == "add_sheet":
        sheet_name = arguments["sheet_name"]
        names = _com_sheet_names(workbook)
        if sheet_name in names:
            raise ValueError(f"Sheet '{sheet_name}' already exists in workbook. Existing sheets: {names}")
        ws = _excel_com_call(lambda: workbook.Worksheets.Add(After=workbook.Worksheets(workbook.Worksheets.Count)))
        _com_setattr(ws, "Name", sheet_name)
        data = arguments.get("data") or []
        headers = arguments.get("headers")
        rows_added = 0
        if data:
            columns = headers or list(data[0].keys())
            matrix = [columns] + [[item.get(column) for column in columns] for item in data]
            _excel_com_call(lambda: setattr(_com_rect_range(ws, 1, 1, len(matrix), len(columns)), "Value", tuple(tuple(row) for row in matrix)))
            rows_added = len(data)
            _excel_com_call(ws.Columns.AutoFit)
        elif headers:
            _excel_com_call(lambda: setattr(_com_rect_range(ws, 1, 1, 1, len(headers)), "Value", (tuple(headers),)))
        return {"status": "success", "file_path": file_path, "sheet_added": sheet_name, "rows_added": rows_added, "all_sheets": _com_sheet_names(workbook), "session": "desktop"}

    if name == "rename_sheet":
        old_name, new_name = arguments["old_name"], arguments["new_name"]
        names = _com_sheet_names(workbook)
        if old_name not in names:
            raise ValueError(f"Sheet '{old_name}' not found. Available sheets: {names}")
        if new_name in names:
            raise ValueError(f"A sheet named '{new_name}' already exists.")
        _com_setattr(workbook.Worksheets(old_name), "Name", new_name)
        return {"status": "success", "file_path": file_path, "renamed_from": old_name, "renamed_to": new_name, "all_sheets": _com_sheet_names(workbook), "session": "desktop"}

    if name == "delete_sheet":
        sheet_name = arguments["sheet_name"]
        names = _com_sheet_names(workbook)
        if sheet_name not in names:
            raise ValueError(f"Sheet '{sheet_name}' not found. Available sheets: {names}")
        if len(names) <= 1:
            raise ValueError("Cannot delete the only sheet in a workbook.")
        previous_alerts = _excel_com_call(lambda: excel.DisplayAlerts)
        try:
            _com_setattr(excel, "DisplayAlerts", False)
            _excel_com_call(workbook.Worksheets(sheet_name).Delete)
        finally:
            _excel_com_call(lambda: setattr(excel, "DisplayAlerts", previous_alerts))
        return {"status": "success", "file_path": file_path, "sheet_deleted": sheet_name, "remaining_sheets": _com_sheet_names(workbook), "session": "desktop"}

    if name == "update_cells":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        updates = arguments.get("updates") or []
        updated_count = 0
        for item in updates:
            coordinate = item.get("cell")
            if not coordinate:
                continue
            cell = ws.Range(coordinate)
            if "value" in item:
                _excel_com_call(lambda cell=cell, value=item.get("value"): setattr(cell, "Value", value))
            _com_apply_cell_style(cell, item)
            updated_count += 1
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "cells_updated": updated_count, "session": "desktop"}

    if name == "write_range":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        data = arguments.get("data") or []
        start_cell = arguments.get("start_cell", "A1")
        start_row, start_col = coordinate_to_tuple(start_cell)
        if arguments.get("clear_subsequent_rows"):
            last_row = _com_last_used_row(ws)
            if last_row >= start_row:
                _excel_com_call(lambda: ws.Rows(f"{start_row}:{last_row}").Delete())
        cells_written = 0
        if data:
            width = max(len(row) for row in data)
            matrix = tuple(tuple(list(row) + [None] * (width - len(row))) for row in data)
            _excel_com_call(lambda: setattr(_com_rect_range(ws, start_row, start_col, len(matrix), width), "Value", matrix))
            cells_written = sum(len(row) for row in data)
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "start_cell": start_cell, "rows_written": len(data), "cells_written": cells_written, "session": "desktop"}

    if name == "insert_column":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        target_col = arguments.get("col_index") if arguments.get("col_index") is not None else arguments.get("col_idx")
        if target_col is None or int(target_col) < 1:
            raise ValueError("A positive 1-indexed col_index or col_idx is required.")
        target_col = int(target_col)
        _excel_com_call(lambda: ws.Columns(target_col).Insert())
        header = arguments.get("header_name") if arguments.get("header_name") is not None else arguments.get("header")
        if header is not None:
            _com_setattr(ws.Cells(1, target_col), "Value", header)
        values = arguments.get("values") or []
        for offset, value in enumerate(values, start=2):
            _com_setattr(ws.Cells(offset, target_col), "Value", _clean_val(value))
        formula = arguments.get("formula_template")
        if formula:
            last_row = _com_last_used_row(ws)
            for row_index in range(2, last_row + 1):
                _com_setattr(ws.Cells(row_index, target_col), "Formula", formula.format(row=row_index))
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "column_inserted_index": target_col, "column_letter": get_column_letter(target_col), "header_name": header, "total_columns": int(ws.UsedRange.Columns.Count), "session": "desktop"}

    if name == "delete_column":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        identifier = arguments["col_identifier"]
        if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
            target_col = int(identifier)
        elif isinstance(identifier, str) and len(identifier.strip()) <= 3 and identifier.strip().isalpha():
            target_col = column_index_from_string(identifier.strip().upper())
        else:
            target_col = None
            used_cols = int(ws.UsedRange.Columns.Count)
            first_col = int(ws.UsedRange.Column)
            for col_index in range(first_col, first_col + used_cols):
                value = ws.Cells(1, col_index).Value
                if value is not None and str(value).strip().lower() == str(identifier).strip().lower():
                    target_col = col_index
                    break
        first_used_col = int(ws.UsedRange.Column)
        last_used_col = first_used_col + int(ws.UsedRange.Columns.Count) - 1
        if target_col is None or target_col < 1 or target_col > max(last_used_col, 1):
            raise ValueError(f"Could not resolve column '{identifier}' in sheet '{ws.Name}'.")
        _excel_com_call(lambda: ws.Columns(target_col).Delete())
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "deleted_column_index": target_col, "deleted_column_letter": get_column_letter(target_col), "remaining_columns": int(ws.UsedRange.Columns.Count), "session": "desktop"}

    if name == "insert_rows":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        target_row = arguments.get("row_index") if arguments.get("row_index") is not None else arguments.get("row_idx")
        if target_row is None or int(target_row) < 1:
            raise ValueError("A positive 1-indexed row_index or row_idx is required.")
        target_row = int(target_row)
        row_data = arguments.get("data") or arguments.get("rows_data") or []
        num_rows = len(row_data) if row_data else int(arguments.get("count") or max(1, arguments.get("amount", 1)))
        if num_rows < 1:
            raise ValueError("The number of rows to insert must be positive.")
        _excel_com_call(lambda: ws.Rows(f"{target_row}:{target_row + num_rows - 1}").Insert())
        if row_data:
            width = max(len(row) for row in row_data)
            matrix = tuple(tuple(list(row) + [None] * (width - len(row))) for row in row_data)
            _excel_com_call(lambda: setattr(_com_rect_range(ws, target_row, 1, num_rows, width), "Value", matrix))
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "inserted_at_row": target_row, "rows_inserted_count": num_rows, "total_rows": int(ws.UsedRange.Rows.Count), "session": "desktop"}

    if name == "delete_rows":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        target_row = arguments.get("row_index") if arguments.get("row_index") is not None else arguments.get("row_idx")
        if target_row is None or int(target_row) < 1:
            raise ValueError("A positive 1-indexed row_index or row_idx is required.")
        target_row = int(target_row)
        num_rows = int(arguments.get("count") or max(1, arguments.get("amount", 1)))
        if num_rows < 1:
            raise ValueError("The number of rows to delete must be positive.")
        _excel_com_call(lambda: ws.Rows(f"{target_row}:{target_row + num_rows - 1}").Delete())
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "deleted_at_row": target_row, "rows_deleted_count": num_rows, "total_rows": int(ws.UsedRange.Rows.Count), "session": "desktop"}

    if name == "merge_cells":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        target_range = ws.Range(arguments["range_address"])
        _excel_com_call(target_range.Merge)
        if arguments.get("value") is not None:
            _com_setattr(target_range.Cells(1, 1), "Value", arguments["value"])
        alignment = arguments.get("alignment") or {}
        horizontal = {"left": -4131, "center": -4108, "right": -4152}
        vertical = {"top": -4160, "center": -4108, "bottom": -4107}
        if alignment.get("horizontal") in horizontal:
            _com_setattr(target_range, "HorizontalAlignment", horizontal[alignment["horizontal"]])
        if alignment.get("vertical") in vertical:
            _com_setattr(target_range, "VerticalAlignment", vertical[alignment["vertical"]])
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "merged_range": arguments["range_address"], "session": "desktop"}

    if name == "create_table":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        table_name = re.sub(r"[^A-Za-z0-9_]", "_", arguments["table_name"])
        if not table_name or table_name[0].isdigit():
            table_name = f"Table_{table_name}"
        table = _excel_com_call(lambda: ws.ListObjects.Add(1, ws.Range(arguments["range_address"]), None, 1))
        _com_setattr(table, "Name", table_name[:255])
        style = arguments.get("table_style")
        if style:
            _com_setattr(table, "TableStyle", style)
        _com_setattr(table, "ShowAutoFilter", bool(arguments.get("show_filter", True)))
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "table_name": table.Name, "range": arguments["range_address"].upper(), "table_style": style, "show_filter": bool(arguments.get("show_filter", True)), "session": "desktop"}

    if name == "format_cells":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        operations = list(arguments.get("batch_formats") or [])
        if arguments.get("range_address"):
            operations.append({"range": arguments["range_address"], "font": arguments.get("font"), "fill": arguments.get("fill"), "border": arguments.get("border"), "alignment": arguments.get("alignment"), "number_format": arguments.get("number_format")})
        if not operations:
            return {"status": "warning", "message": "No formatting applied: specify range_address or batch_formats.", "file_path": file_path, "cells_formatted": 0, "session": "desktop"}
        total_cells = 0
        for operation in operations:
            address = operation.get("range") or operation.get("range_address")
            if not address:
                continue
            target = ws.Range(address)
            _com_apply_cell_style(target, operation)
            total_cells += int(target.Cells.Count)
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "ranges_formatted": len(operations), "cells_formatted": total_cells, "session": "desktop"}

    if name == "set_sheet_layout_and_freeze":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        results = {}
        if arguments.get("auto_fit_columns"):
            _excel_com_call(ws.UsedRange.Columns.AutoFit)
            results["auto_fit_columns"] = True
        widths = arguments.get("column_widths") or {}
        for column, width in widths.items():
            if float(width) <= 0:
                raise ValueError(f"Column width must be positive: {column}={width}")
            _com_setattr(ws.Columns(str(column).strip().upper()), "ColumnWidth", float(width))
        if widths:
            results["custom_column_widths"] = widths
        heights = arguments.get("row_heights") or {}
        for row, height in heights.items():
            if int(row) < 1 or float(height) <= 0:
                raise ValueError(f"Row index and height must be positive: {row}={height}")
            _com_setattr(ws.Rows(int(row)), "RowHeight", float(height))
        if heights:
            results["row_heights"] = heights
        freeze = arguments.get("freeze_panes")
        if freeze is not None:
            window = workbook.Windows(1)
            _excel_com_call(ws.Activate)
            if str(freeze).strip().lower() in ("none", "", "false", "null"):
                _com_setattr(window, "FreezePanes", False)
                results["freeze_panes"] = None
            else:
                coordinate_to_tuple(str(freeze).strip().upper())
                _com_setattr(window, "FreezePanes", False)
                _excel_com_call(ws.Range(str(freeze).strip().upper()).Select)
                _com_setattr(window, "FreezePanes", True)
                results["freeze_panes"] = str(freeze).strip().upper()
        if arguments.get("show_grid_lines") is not None:
            _com_setattr(workbook.Windows(1), "DisplayGridlines", bool(arguments["show_grid_lines"]))
            results["show_grid_lines"] = bool(arguments["show_grid_lines"])
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "settings_applied": results, "session": "desktop"}

    if name == "batch_update_sheets":
        raw_ops = arguments.get("sheet_operations") or []
        ops = json.loads(raw_ops) if isinstance(raw_ops, str) else raw_ops
        if not isinstance(ops, list) or not ops:
            raise ValueError("sheet_operations must be a non-empty list.")
        created, updated, written = [], 0, 0
        for op_index, operation in enumerate(ops):
            if not isinstance(operation, dict):
                raise ValueError(f"sheet_operations[{op_index}] must be a dict.")
            sheet_name = operation.get("sheet_name")
            try:
                ws = _com_get_sheet(workbook, sheet_name)
            except (KeyError, IndexError, ValueError):
                if not arguments.get("create_missing_sheets") or not isinstance(sheet_name, str) or not sheet_name.strip():
                    raise
                target_name = sheet_name
                try:
                    ws = _excel_com_call(lambda: workbook.Worksheets.Add(After=workbook.Worksheets(workbook.Worksheets.Count)))
                    _com_setattr(ws, "Name", target_name)
                except Exception as exc:
                    raise RuntimeError(
                        f"batch_update_sheets failed while creating sheet '{target_name}' (operation #{op_index}): {exc}"
                    ) from exc
                actual_name = str(_excel_com_call(lambda ws=ws: ws.Name))
                existing_names = _com_sheet_names(workbook)
                if actual_name != target_name or target_name not in existing_names:
                    raise RuntimeError(
                        f"batch_update_sheets verification failed after creating sheet: "
                        f"expected sheet='{target_name}', actual='{actual_name}', sheets={existing_names}. "
                        "Partial in-memory changes may have occurred in the open workbook."
                    )
                created.append(target_name)
            active_sheet_name = str(_excel_com_call(lambda ws=ws: ws.Name))
            for item in operation.get("updates") or []:
                coordinate = item.get("cell")
                if not coordinate:
                    continue
                try:
                    cell = ws.Range(coordinate)
                    if "value" in item:
                        expected_val = item["value"]
                        _excel_com_call(lambda cell=cell, value=expected_val: setattr(cell, "Value", value))
                        actual_val = _com_read_cell_for_verify(cell, expected_val, _excel_com_call)
                        is_formula = isinstance(expected_val, str) and expected_val.startswith("=")
                        if not _com_values_match(expected_val, actual_val, is_formula=is_formula):
                            raise RuntimeError(
                                f"batch_update_sheets verification failed on sheet='{active_sheet_name}', cell='{coordinate}': "
                                f"expected={expected_val!r}, actual={actual_val!r}. "
                                "Partial in-memory changes may have occurred in the open workbook."
                            )
                    _com_apply_cell_style(cell, item)
                except RuntimeError:
                    raise
                except Exception as exc:
                    raise RuntimeError(
                        f"batch_update_sheets failed updating sheet='{active_sheet_name}', cell='{coordinate}': {exc}"
                    ) from exc
                updated += 1
            range_writes = list(operation.get("range_writes") or [])
            if "data" in operation and operation["data"] is not None:
                range_writes.append(
                    {
                        "data": operation.get("data") or [],
                        "start_cell": operation.get("start_cell", "A1"),
                        "clear_subsequent_rows": operation.get("clear_subsequent_rows", False),
                    }
                )
            for write in range_writes:
                data = write.get("data") or []
                start_cell = write.get("start_cell", "A1")
                start_row, start_col = coordinate_to_tuple(start_cell)
                if write.get("clear_subsequent_rows"):
                    last_row = _com_last_used_row(ws)
                    if last_row >= start_row:
                        _excel_com_call(lambda ws=ws, a=start_row, b=last_row: ws.Rows(f"{a}:{b}").Delete())
                if data:
                    width = max(len(row) for row in data)
                    num_rows = len(data)
                    end_cell = f"{get_column_letter(start_col + width - 1)}{start_row + num_rows - 1}"
                    range_ref = f"{start_cell}:{end_cell}"
                    matrix = tuple(tuple(list(row) + [None] * (width - len(row))) for row in data)
                    try:
                        target_range = _com_rect_range(ws, start_row, start_col, num_rows, width)
                        _excel_com_call(lambda target_range=target_range, m=matrix: setattr(target_range, "Value", m))
                        raw_readback = _excel_com_call(lambda target_range=target_range: target_range.Value)
                        actual_rows = _com_normalize_range_values(raw_readback, num_rows, width)
                    except Exception as exc:
                        raise RuntimeError(
                            f"batch_update_sheets failed writing sheet='{active_sheet_name}', range='{range_ref}': {exc}"
                        ) from exc
                    for r_idx, row in enumerate(matrix):
                        for c_idx, expected_val in enumerate(row):
                            actual_val = (
                                actual_rows[r_idx][c_idx]
                                if r_idx < len(actual_rows) and c_idx < len(actual_rows[r_idx])
                                else None
                            )
                            is_formula = isinstance(expected_val, str) and expected_val.startswith("=")
                            if is_formula:
                                # Range.Value returns evaluated values, not formula text; read cell.Formula directly.
                                verify_cell = ws.Cells(start_row + r_idx, start_col + c_idx)
                                actual_val = _com_read_cell_for_verify(verify_cell, expected_val, _excel_com_call)
                            if not _com_values_match(expected_val, actual_val, is_formula=is_formula):
                                cell_ref = f"{get_column_letter(start_col + c_idx)}{start_row + r_idx}"
                                raise RuntimeError(
                                    f"batch_update_sheets verification failed on sheet='{active_sheet_name}', "
                                    f"range='{range_ref}', cell='{cell_ref}': "
                                    f"expected={expected_val!r}, actual={actual_val!r}. "
                                    "Partial in-memory changes may have occurred in the open workbook."
                                )
                    written += sum(len(row) for row in data)
        return {
            "status": "success",
            "file_path": file_path,
            "sheets_updated": len(ops),
            "cells_updated": updated,
            "cells_written": written,
            "sheets_created": created,
            "verified": True,
            "session": "desktop",
        }

    if name == "create_chart":
        ws = _com_get_sheet(workbook, arguments.get("sheet_name"))
        chart_types = {"col": 51, "column": 51, "bar": 57, "line": 4, "pie": 5, "area": 1}
        chart_key = str(arguments.get("chart_type", "")).strip().lower()
        if chart_key not in chart_types:
            raise ValueError(f"Unsupported chart_type '{chart_key}'. Supported types: col, bar, line, pie, area.")
        target = ws.Range(arguments.get("target_cell", "E2"))
        width = float(arguments.get("width", 16.0))
        height = float(arguments.get("height", 10.0))
        if width <= 0 or height <= 0:
            raise ValueError("Chart width and height must be positive.")
        chart_object = _excel_com_call(lambda: ws.ChartObjects().Add(float(target.Left), float(target.Top), width * 28.3465, height * 28.3465))
        chart = chart_object.Chart
        _com_setattr(chart, "ChartType", chart_types[chart_key])
        _excel_com_call(lambda: chart.SetSourceData(Source=ws.Range(arguments["data_range"])))
        categories = arguments.get("categories_range")
        if categories:
            series = chart.SeriesCollection()
            for index in range(1, int(series.Count) + 1):
                _com_setattr(series(index), "XValues", ws.Range(categories))
        title = arguments.get("title")
        if title:
            _com_setattr(chart, "HasTitle", True)
            _com_setattr(chart.ChartTitle, "Text", title)
        x_title = arguments.get("x_axis_title")
        y_title = arguments.get("y_axis_title")
        if chart_key != "pie":
            if x_title:
                axis = chart.Axes(1)
                _com_setattr(axis, "HasTitle", True)
                _com_setattr(axis.AxisTitle, "Text", x_title)
            if y_title:
                axis = chart.Axes(2)
                _com_setattr(axis, "HasTitle", True)
                _com_setattr(axis.AxisTitle, "Text", y_title)
        return {"status": "success", "file_path": file_path, "saved_path": file_path, "sheet_name": ws.Name, "chart_type": chart_key, "target_cell": arguments.get("target_cell", "E2"), "title": title, "session": "desktop"}

    if name == "search_and_replace_cells":
        search_value = str(arguments.get("search_val", ""))
        replacement = str(arguments.get("replace_val", ""))
        if not search_value:
            raise ValueError("search_val cannot be empty.")
        limit = int(arguments.get("max_replacements", 500))
        if limit < 1:
            raise ValueError("max_replacements must be positive.")
        dry_run = bool(arguments.get("dry_run", True))
        match_case = bool(arguments.get("match_case", False))
        exact_match = bool(arguments.get("exact_match", False))
        requested = arguments.get("sheet_name")
        sheets = [_com_get_sheet(workbook, requested)] if requested else [workbook.Worksheets(i) for i in range(1, int(workbook.Worksheets.Count) + 1)]
        pattern = re.compile(re.escape(search_value), 0 if match_case else re.IGNORECASE)
        matches = []
        for ws in sheets:
            used = ws.UsedRange
            for row in range(int(used.Row), int(used.Row) + int(used.Rows.Count)):
                for col in range(int(used.Column), int(used.Column) + int(used.Columns.Count)):
                    cell = ws.Cells(row, col)
                    value = cell.Value
                    if not isinstance(value, str) or value.startswith("="):
                        continue
                    if exact_match:
                        found = value == search_value if match_case else value.casefold() == search_value.casefold()
                        new_value = replacement if found else value
                    else:
                        found = pattern.search(value) is not None
                        new_value = pattern.sub(lambda _m: replacement, value) if found else value
                    if found and new_value != value:
                        matches.append({"sheet": str(ws.Name), "cell": str(cell.Address).replace("$", ""), "old_value": value[:100], "new_value": new_value[:100]})
                        if not dry_run:
                            _com_setattr(cell, "Value", new_value)
                        if len(matches) >= limit:
                            break
                if len(matches) >= limit:
                    break
            if len(matches) >= limit:
                break
        saved_path = file_path if matches and not dry_run else None
        return {"file_path": file_path, "saved_path": saved_path, "dry_run": dry_run, "search_val": search_value, "replace_val": replacement, "total_matches": len(matches), "limit_reached": len(matches) >= limit, "replacements_preview": matches[:100], "message": f"Dry run complete: {len(matches)} matching cells found. Set dry_run=False to apply changes." if dry_run else f"Successfully replaced {len(matches)} cells and saved to '{file_path}'.", "session": "desktop"}

    raise NotImplementedError(f"No live COM editor is registered for '{name}'.")

