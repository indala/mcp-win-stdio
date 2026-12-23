"""
Reusable Windows Word COM lifecycle management.

Ensures every COM operation on any thread properly initializes and tears down
its STA apartment, closes documents before quitting Word, releases all COM
proxy references *before* calling ``pythoncom.CoUninitialize()``, and avoids
suppressing unexpected initialization errors.
"""

from __future__ import annotations

import gc
from contextlib import contextmanager
from typing import Any, Generator

# HRESULT RPC_E_CHANGED_MODE: thread already initialized with a different apartment model.
_RPC_E_CHANGED_MODE = -2147417850


@contextmanager
def com_initialized() -> Generator[None, None, None]:
    """Initialize a COM STA apartment for the current thread and uninitialize on exit.

    Only tolerates ``RPC_E_CHANGED_MODE`` (when the caller already initialized COM
    with a different concurrency model). All other COM initialization errors propagate.
    """
    import pythoncom
    import pywintypes

    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
    except pywintypes.com_error as exc:
        hresult = getattr(exc, "hresult", exc.args[0] if exc.args else None)
        if hresult != _RPC_E_CHANGED_MODE:
            raise
    try:
        yield
    finally:
        if initialized:
            # Release any unreferenced COM proxies and flush waiting STA messages
            # before tearing down the apartment to avoid 0x800706BE / 0x800706BA
            # during Release() against an exiting WINWORD.EXE RPC server.
            gc.collect()
            try:
                pythoncom.PumpWaitingMessages()
            except Exception:
                pass
            pythoncom.CoUninitialize()


@contextmanager
def word_com_session(
    *,
    isolated: bool = True,
    visible: bool = False,
    display_alerts: bool = False,
) -> Generator[Any, None, None]:
    """Context manager yielding a Microsoft Word COM Application instance.

    Explicitly quits Word and deletes the COM proxy reference *before* exiting
    ``com_initialized()`` so ``CoUninitialize()`` never races with a live proxy.
    """
    import win32com.client

    with com_initialized():
        app = None
        try:
            dispatch = win32com.client.DispatchEx if isolated else win32com.client.Dispatch
            app = dispatch("Word.Application")
            app.Visible = visible
            app.DisplayAlerts = display_alerts
            yield app
        finally:
            if app is not None:
                try:
                    app.Quit()
                except Exception:
                    pass
                app = None
                gc.collect()


@contextmanager
def open_com_document(app: Any, file_path: str, *, read_only: bool = True) -> Generator[Any, None, None]:
    """Open a Word document inside a COM session, close it in ``finally``, and drop its proxy."""
    doc = None
    try:
        doc = app.Documents.Open(file_path, ReadOnly=read_only)
        yield doc
    finally:
        if doc is not None:
            try:
                doc.Close(False)
            except Exception:
                pass
            doc = None
            gc.collect()


def _run_word_document_op(
    source_path: str,
    output_path: str,
    file_format: int,
    *,
    isolated: bool,
) -> None:
    """Execute a Word COM Open -> SaveAs2 -> Close -> Quit sequence with strict
    reference release before ``pythoncom.CoUninitialize()``.

    Child COM proxies (``wdoc``, ``docs``) are explicitly closed, deleted, and
    collected *before* ``app.Quit()`` so no child proxy outlives the server.

    Note on Windows ``faulthandler`` output: calling ``app.Quit()`` on an
    out-of-process ``WINWORD.EXE`` server may emit a first-chance Win32 SEH
    diagnostic ``0x800706be`` (``RPC_S_CALL_FAILED``) inside Microsoft's RPC
    runtime as Word tears down its stub while returning from ``Quit()``. The
    exception is handled internally by COM/RPC, leaves no orphaned
    ``WINWORD.EXE`` processes, and does not terminate Python. Diagnostics are
    intentionally NOT suppressed.
    """
    import win32com.client

    with com_initialized():
        app = None
        docs = None
        wdoc = None
        try:
            dispatch = win32com.client.DispatchEx if isolated else win32com.client.Dispatch
            app = dispatch("Word.Application")
            app.Visible = False
            app.DisplayAlerts = False
            docs = app.Documents
            wdoc = docs.Open(source_path, ReadOnly=True)
            wdoc.SaveAs2(output_path, FileFormat=file_format)
        finally:
            if wdoc is not None:
                try:
                    wdoc.Close(False)
                except Exception:
                    pass
                del wdoc
                wdoc = None
            if docs is not None:
                del docs
                docs = None
            if app is not None:
                gc.collect()
                try:
                    app.Quit()
                except Exception:
                    pass
                del app
                app = None
            gc.collect()


def export_docx_to_pdf_com(source_docx: str, output_pdf: str) -> None:
    """Export a ``.docx`` file to PDF using an isolated Word COM session."""
    _run_word_document_op(source_docx, output_pdf, 17, isolated=True)  # 17 = wdFormatPDF


def convert_doc_to_docx_com(source_doc: str, output_docx: str) -> None:
    """Convert a legacy ``.doc`` file to ``.docx`` using Word COM."""
    _run_word_document_op(source_doc, output_docx, 16, isolated=False)  # 16 = wdFormatXMLDocument


def get_word_com_version() -> str:
    """Probe Microsoft Word COM availability and return its version string."""
    import win32com.client

    with com_initialized():
        app = None
        try:
            app = win32com.client.Dispatch("Word.Application")
            app.Visible = False
            app.DisplayAlerts = False
            return str(app.Version)
        finally:
            if app is not None:
                try:
                    app.Quit()
                except Exception:
                    pass
                del app
                app = None
            gc.collect()
