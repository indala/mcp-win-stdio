"""
Real Windows Microsoft Word COM integration tests.

Run separately from mocked unit tests:
    uv run --no-sync pytest tests/word/test_word_com_integration.py -v -s
"""

from __future__ import annotations

import os
import sys
import threading
from pathlib import Path

import docx
import pytest
from mcp_win_stdio.word.rendering.word_com import (
    export_docx_to_pdf_com,
    get_word_com_version,
)


def _is_word_com_available() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Word.Application\CLSID"):
            return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(
    not _is_word_com_available(),
    reason="Microsoft Word COM (Word.Application) is not installed on this machine",
)


def _create_sample_docx(path: Path) -> Path:
    doc = docx.Document()
    doc.add_heading("COM Lifecycle Integration Test", level=1)
    doc.add_paragraph("Repeated PDF exports on the same worker thread.")
    doc.save(str(path))
    return path


def test_real_word_com_version():
    ver = get_word_com_version()
    assert ver and "." in ver


def test_real_word_com_repeated_exports_same_worker_thread(tmp_path: Path):
    src = _create_sample_docx(tmp_path / "src.docx")
    outputs = [tmp_path / f"out_{i}.pdf" for i in range(3)]
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            for out in outputs:
                export_docx_to_pdf_com(str(src), str(out))
        except BaseException as exc:  # pragma: no cover - captured for assertion
            errors.append(exc)

    thread = threading.Thread(target=worker, name="word-com-reused-worker")
    thread.start()
    thread.join(timeout=60)
    assert not thread.is_alive(), "Word COM worker thread hung!"
    assert not errors, f"Unexpected Word COM errors: {errors}"
    for out in outputs:
        assert out.exists() and os.path.getsize(out) > 1000


def test_real_word_com_cleanup_after_open_and_export_failures(tmp_path: Path):
    missing = tmp_path / "does_not_exist.docx"
    bad_pdf = tmp_path / "out.pdf"
    with pytest.raises(Exception):
        export_docx_to_pdf_com(str(missing), str(bad_pdf))

    # Create a valid docx but target a non-existent directory to force SaveAs2 failure
    src = _create_sample_docx(tmp_path / "valid.docx")
    impossible_pdf = tmp_path / "nonexistent_dir_xyz" / "deep" / "out.pdf"
    with pytest.raises(Exception):
        export_docx_to_pdf_com(str(src), str(impossible_pdf))

    # Ensure Word COM remains usable immediately after failures
    ok_pdf = tmp_path / "after_failures.pdf"
    export_docx_to_pdf_com(str(src), str(ok_pdf))
    assert ok_pdf.exists() and ok_pdf.stat().st_size > 1000
