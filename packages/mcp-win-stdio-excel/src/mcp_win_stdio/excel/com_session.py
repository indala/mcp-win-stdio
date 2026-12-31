"""Desktop Excel COM session lifecycle and workbook attachment policy."""

import gc
import os
from contextlib import contextmanager
from typing import Any


@contextmanager
def excel_workbook_session(file_path: str, helpers: dict[str, Any], *, allow_unsaved: bool = False):
    """Attach to the exact open desktop workbook, or own a hidden Excel session."""
    HAS_WIN32 = helpers["HAS_WIN32"]
    _EXCEL_COM_LOCK = helpers["_EXCEL_COM_LOCK"]
    _excel_process_count = helpers["_excel_process_count"]
    _excel_process_running = helpers["_excel_process_running"]
    _get_abs_path = helpers["_get_abs_path"]
    _protected_view_full_path = helpers["_protected_view_full_path"]
    pythoncom = helpers["pythoncom"]
    win32com = helpers["win32com"]
    if not HAS_WIN32:
        raise RuntimeError("PyWin32 is not installed or Windows COM is unavailable.")
    target = os.path.normcase(os.path.realpath(_get_abs_path(file_path)))
    process_count = _excel_process_count()
    if process_count is None:
        raise RuntimeError("Cannot determine whether Excel is running; refusing ambiguous COM workbook access.")
    if process_count > 1:
        raise RuntimeError("Multiple Excel instances are running; MWS cannot safely select the target workbook instance.")
    _EXCEL_COM_LOCK.acquire()
    try:
        pythoncom.CoInitialize()
    except Exception:
        _EXCEL_COM_LOCK.release()
        raise
    excel = None
    workbook = None
    owns_excel = False
    owns_workbook = False
    attached_excel = None
    try:
        try:
            excel = win32com.client.GetActiveObject("Excel.Application")
        except Exception as exc:
            if _excel_process_running():
                raise RuntimeError(
                    "Microsoft Excel is running but MWS cannot attach to its COM session. "
                    "Refusing to open a second instance or modify the workbook outside the desktop session."
                ) from exc
            excel = None

        if excel is not None:
            # Fail closed if Protected View cannot be inspected.
            try:
                for protected in excel.ProtectedViewWindows:
                    protected_path = os.path.normcase(os.path.realpath(_protected_view_full_path(protected)))
                    if protected_path == target:
                        raise PermissionError(
                            f"'{file_path}' is open in Excel Protected View. Enable Editing in Excel first; "
                            "MWS will not bypass Protected View."
                        )
            except PermissionError:
                raise
            except Exception as exc:
                raise RuntimeError("Unable to verify Excel Protected View state; refusing workbook access.") from exc
            try:
                for candidate in excel.Workbooks:
                    candidate_path = os.path.normcase(os.path.realpath(candidate.FullName))
                    if candidate_path == target:
                        workbook = candidate
                        break
            except Exception as exc:
                raise RuntimeError("Unable to enumerate open Excel workbooks safely.") from exc

        if workbook is not None:
            if bool(workbook.ReadOnly):
                raise PermissionError(f"'{file_path}' is open read-only in Excel; MWS will not modify it.")
            if not allow_unsaved and not bool(workbook.Saved):
                raise RuntimeError(
                    f"'{file_path}' has unsaved changes in Excel. Save the workbook in Excel before asking MWS to edit it."
                )
            yield excel, workbook, False
            return

        if excel is not None:
            # The sole desktop instance was inspected and the target is not open there.
            attached_excel, excel = excel, None

        # No desktop Excel process, or one inspected desktop instance with a closed target.
        excel = win32com.client.DispatchEx("Excel.Application")
        owns_excel = True
        excel.Visible = False
        excel.DisplayAlerts = False
        workbook = excel.Workbooks.Open(target, UpdateLinks=0, ReadOnly=False, AddToMru=False)
        owns_workbook = True
        if bool(workbook.ReadOnly):
            raise PermissionError(f"'{file_path}' was opened read-only by Excel; MWS will not modify it.")
        yield excel, workbook, True
    finally:
        if owns_workbook and workbook is not None:
            try:
                workbook.Close(False)
            except Exception:
                pass
        if owns_excel and excel is not None:
            try:
                excel.Quit()
            except Exception:
                pass
        workbook = None
        excel = None
        attached_excel = None
        gc.collect()
        try:
            pythoncom.CoUninitialize()
        finally:
            _EXCEL_COM_LOCK.release()

@contextmanager
def attached_excel_workbook(file_path: str, helpers: dict[str, Any]):
    """Yield an exact live workbook only when it is open in the single accessible Excel instance."""
    HAS_WIN32 = helpers["HAS_WIN32"]
    _EXCEL_COM_LOCK = helpers["_EXCEL_COM_LOCK"]
    _excel_process_count = helpers["_excel_process_count"]
    _get_abs_path = helpers["_get_abs_path"]
    _protected_view_full_path = helpers["_protected_view_full_path"]
    pythoncom = helpers["pythoncom"]
    win32com = helpers["win32com"]
    if not HAS_WIN32:
        process_count = _excel_process_count()
        if process_count is None or process_count > 0:
            raise RuntimeError("PyWin32 is unavailable while Excel may be running; cannot resolve a live workbook safely.")
        yield None
        return
    process_count = _excel_process_count()
    if process_count == 0:
        yield None
        return
    if process_count is None or process_count > 1:
        raise RuntimeError("Excel process state is ambiguous; MWS cannot safely select a live workbook instance.")
    _EXCEL_COM_LOCK.acquire()
    try:
        pythoncom.CoInitialize()
    except Exception:
        _EXCEL_COM_LOCK.release()
        raise
    try:
        try:
            excel = win32com.client.GetActiveObject("Excel.Application")
        except Exception as exc:
            raise RuntimeError("Excel is running but MWS cannot attach to its COM session.") from exc
        target = os.path.normcase(os.path.realpath(_get_abs_path(file_path)))
        try:
            for protected in excel.ProtectedViewWindows:
                if os.path.normcase(os.path.realpath(_protected_view_full_path(protected))) == target:
                    raise PermissionError(f"'{file_path}' is open in Excel Protected View. Enable Editing before modifying it.")
            workbook = None
            for candidate in excel.Workbooks:
                if os.path.normcase(os.path.realpath(candidate.FullName)) == target:
                    workbook = candidate
                    break
        except PermissionError:
            raise
        except Exception as exc:
            raise RuntimeError("Unable to resolve the exact Excel workbook safely.") from exc
        if workbook is None:
            yield None
            return
        if bool(workbook.ReadOnly):
            raise PermissionError(f"'{file_path}' is open read-only in Excel.")
        if not bool(workbook.Saved):
            raise RuntimeError(f"'{file_path}' has unsaved Excel changes. Save it before asking MWS to edit it.")
        yield excel, workbook
    finally:
        workbook = None
        candidate = None
        protected = None
        excel = None
        gc.collect()
        try:
            pythoncom.CoUninitialize()
        finally:
            _EXCEL_COM_LOCK.release()
