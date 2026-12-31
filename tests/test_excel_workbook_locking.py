"""Concurrency contracts for Excel workbook locks."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path

from mcp_win_stdio.excel.workbook_locking import file_locks


def test_workbook_lock_is_reentrant_for_nested_helpers(tmp_path: Path) -> None:
    workbook = str(tmp_path / "nested.xlsx")
    with file_locks([workbook]):
        with file_locks([workbook]):
            assert True


def test_workbook_lock_serializes_threads(tmp_path: Path) -> None:
    workbook = str(tmp_path / "threaded.xlsx")
    entered = threading.Event()
    release = threading.Event()
    second_entered = threading.Event()

    def first() -> None:
        with file_locks([workbook]):
            entered.set()
            assert release.wait(3)

    def second() -> None:
        assert entered.wait(3)
        with file_locks([workbook]):
            second_entered.set()

    one = threading.Thread(target=first)
    two = threading.Thread(target=second)
    one.start()
    two.start()
    assert entered.wait(3)
    assert not second_entered.wait(0.15)
    release.set()
    one.join(3)
    two.join(3)
    assert second_entered.is_set()
    assert not one.is_alive() and not two.is_alive()


def test_workbook_lock_coordinates_separate_processes(tmp_path: Path) -> None:
    workbook = str(tmp_path / "process.xlsx")
    source_root = Path(__file__).resolve().parents[1] / "packages" / "mcp-win-stdio-excel" / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(source_root) + os.pathsep + env.get("PYTHONPATH", "")
    child_body = "try:\n with file_locks([p], timeout_seconds=0.2): pass\nexcept TimeoutError: raise SystemExit(0)\nraise SystemExit(3)"
    child = (
        "from mcp_win_stdio.excel.workbook_locking import file_locks; "
        f"p={workbook!r}; exec({child_body!r})"
    )
    with file_locks([workbook]):
        result = subprocess.run([sys.executable, "-c", child], env=env, capture_output=True, text=True, timeout=5)
        assert result.returncode == 0, result.stderr


def test_openpyxl_save_rejects_external_revision_change(tmp_path: Path) -> None:
    import openpyxl
    import pytest
    from mcp_win_stdio.excel.server import _WORKBOOK_TRANSACTION_LOCAL, _file_fingerprint, _safe_save_workbook

    workbook_path = tmp_path / "revision.xlsx"
    workbook = openpyxl.Workbook()
    workbook.save(workbook_path)
    key = os.path.abspath(str(workbook_path))
    _WORKBOOK_TRANSACTION_LOCAL.fingerprints = {key: _file_fingerprint(str(workbook_path))}
    try:
        workbook_path.write_bytes(b"external writer changed this file")
        with pytest.raises(RuntimeError, match="changed outside this MWS transaction"):
            _safe_save_workbook(workbook, str(workbook_path))
        assert workbook_path.read_bytes() == b"external writer changed this file"
    finally:
        _WORKBOOK_TRANSACTION_LOCAL.fingerprints = None


def test_excel_session_attaches_to_matching_open_workbook(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    workbook_path = str(tmp_path / "desktop.xlsx")
    class Workbook:
        FullName = workbook_path
        ReadOnly = False
        Saved = True
    workbook = Workbook()
    class Excel:
        Workbooks = [workbook]
        ProtectedViewWindows = []
    excel = Excel()
    client = SimpleNamespace(GetActiveObject=lambda _name: excel, DispatchEx=lambda *_a: pytest.fail("must attach"))
    import pytest
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with excel_server._excel_workbook_session(workbook_path) as (actual_excel, actual_workbook, owned):
        assert actual_excel is excel
        assert actual_workbook is workbook
        assert owned is False


def test_excel_session_refuses_protected_view_and_unsaved_workbooks(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "restricted.xlsx")
    class Workbook:
        FullName = workbook_path
        ReadOnly = False
        Saved = True
    workbook = Workbook()
    class Excel:
        Workbooks = []
        ProtectedViewWindows = [SimpleNamespace(Workbook=workbook)]
    excel = Excel()
    client = SimpleNamespace(GetActiveObject=lambda _name: excel, DispatchEx=lambda *_a: pytest.fail("must not bypass Protected View"))
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)
    with pytest.raises(PermissionError, match="Protected View"):
        with excel_server._excel_workbook_session(workbook_path):
            pass

    excel.ProtectedViewWindows = []
    workbook.Saved = False
    excel.Workbooks = [workbook]
    with pytest.raises(RuntimeError, match="unsaved changes"):
        with excel_server._excel_workbook_session(workbook_path):
            pass


def test_transactional_excel_tools_create_and_append(tmp_path: Path) -> None:
    import openpyxl
    from mcp_win_stdio.excel.server import append_rows, create_workbook

    workbook_path = str(tmp_path / "tool-transaction.xlsx")
    created = create_workbook(file_path=workbook_path, data=[{"id": 1, "name": "first"}], sheet_name="Data")
    assert created["status"] == "success"
    appended = append_rows(file_path=workbook_path, rows=[{"id": 2, "name": "second"}], sheet_name="Data")
    assert appended["status"] == "success"
    workbook = openpyxl.load_workbook(workbook_path, data_only=True)
    try:
        assert list(workbook["Data"].values) == [("id", "name"), (1, "first"), (2, "second")]
    finally:
        workbook.close()


def test_atomic_openpyxl_save_produces_valid_workbook(tmp_path: Path) -> None:
    import openpyxl
    from mcp_win_stdio.excel.server import _safe_save_workbook

    workbook_path = tmp_path / "atomic.xlsx"
    workbook = openpyxl.Workbook()
    workbook.active["A1"] = "atomic"
    _safe_save_workbook(workbook, str(workbook_path))
    loaded = openpyxl.load_workbook(workbook_path, data_only=True)
    try:
        assert loaded.active["A1"].value == "atomic"
    finally:
        loaded.close()


def test_excel_com_retry_is_bounded_and_handles_busy_hresult(monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    class ExcelBusyError(Exception):
        hresult = -2147418111

    attempts = 0
    def operation():
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise ExcelBusyError("Excel rejected call")
        return "done"

    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(PumpWaitingMessages=lambda: None), raising=False)
    monkeypatch.setattr(excel_server.time, "sleep", lambda _delay: None)
    assert excel_server._excel_com_call(operation, attempts=4) == "done"
    assert attempts == 3


def test_file_engine_write_is_blocked_for_open_desktop_workbook(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "open-in-excel.xlsx")
    workbook = SimpleNamespace(FullName=workbook_path, ReadOnly=False, Saved=True)
    excel = SimpleNamespace(Workbooks=[workbook], ProtectedViewWindows=[])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with pytest.raises(RuntimeError, match="open in Excel"):
        excel_server._assert_file_engine_write_safe(workbook_path)


def test_file_engine_read_rejects_unsaved_desktop_revision(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "unsaved-in-excel.xlsx")
    workbook = SimpleNamespace(FullName=workbook_path, Saved=False)
    excel = SimpleNamespace(Workbooks=[workbook])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with pytest.raises(RuntimeError, match="stale disk data"):
        excel_server._assert_file_engine_read_fresh(workbook_path)


def test_live_com_update_cells_uses_attached_workbook(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    workbook_path = str(tmp_path / "live-com.xlsx")
    cell = SimpleNamespace(Value=None)
    sheet = SimpleNamespace(Name="Sheet1", Range=lambda _address: cell)
    class Worksheets:
        Count = 1
        def __call__(self, _selector):
            return sheet
    save_calls = []
    workbook = SimpleNamespace(
        FullName=workbook_path, ReadOnly=False, Saved=True, Worksheets=Worksheets(), ActiveSheet=sheet,
        Save=lambda: save_calls.append(True),
    )
    excel = SimpleNamespace(Workbooks=[workbook], ProtectedViewWindows=[])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    result = excel_server.update_cells(
        file_path=workbook_path,
        updates=[{"cell": "A1", "value": "written through COM"}],
    )
    assert result["cells_updated"] == 1
    assert cell.Value == "written through COM"
    assert save_calls == [True]


def test_live_com_rename_sheet_routes_through_desktop_session(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    workbook_path = str(tmp_path / "rename-live.xlsx")
    sheet = SimpleNamespace(Name="Sheet1")
    class Worksheets:
        Count = 1
        def __call__(self, selector):
            return sheet
    saves = []
    workbook = SimpleNamespace(
        FullName=workbook_path, ReadOnly=False, Saved=True,
        Worksheets=Worksheets(), Save=lambda: saves.append(True),
    )
    excel = SimpleNamespace(Workbooks=[workbook], ProtectedViewWindows=[])
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=SimpleNamespace(GetActiveObject=lambda _name: excel)), raising=False)

    result = excel_server.rename_sheet(file_path=workbook_path, old_name="Sheet1", new_name="Data")
    assert result["renamed_to"] == "Data"
    assert sheet.Name == "Data"
    assert saves == [True]


def test_live_com_format_cells_applies_range_style() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    font = SimpleNamespace(Bold=False, Color=None)
    interior = SimpleNamespace(Color=None)
    target = SimpleNamespace(Font=font, Interior=interior, NumberFormat="General", Cells=SimpleNamespace(Count=4))
    sheet = SimpleNamespace(Name="Sheet1", Range=lambda _address: target)
    workbook = SimpleNamespace(ActiveSheet=sheet)
    result = _dispatch_live_com_edit(
        "format_cells",
        {"file_path": "book.xlsx", "range_address": "A1:B2", "font": {"bold": True}, "fill": "FF0000"},
        SimpleNamespace(),
        workbook,
    )
    assert result["cells_formatted"] == 4
    assert font.Bold is True
    assert interior.Color == 255


def test_live_com_batch_update_writes_values() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    cell = SimpleNamespace(Value=None)
    sheet = SimpleNamespace(Name="Sheet1", Range=lambda _address: cell)
    class Worksheets:
        Count = 1
        def __call__(self, _selector):
            return sheet
    workbook = SimpleNamespace(ActiveSheet=sheet, Worksheets=Worksheets())
    result = _dispatch_live_com_edit(
        "batch_update_sheets",
        {"file_path": "book.xlsx", "sheet_operations": [{"sheet_name": "Sheet1", "updates": [{"cell": "A1", "value": "batch"}]}]},
        SimpleNamespace(),
        workbook,
    )
    assert result["cells_updated"] == 1
    assert cell.Value == "batch"


def test_live_com_search_replace_dry_run_does_not_mutate() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    cell = SimpleNamespace(Value="old value", Address=lambda *_args: "$A$1")
    used = SimpleNamespace(Row=1, Column=1, Rows=SimpleNamespace(Count=1), Columns=SimpleNamespace(Count=1))
    sheet = SimpleNamespace(Name="Sheet1", UsedRange=used, Cells=lambda *_args: cell)
    class Worksheets:
        Count = 1
        def __call__(self, _index):
            return sheet
    workbook = SimpleNamespace(Worksheets=Worksheets(), ActiveSheet=sheet)
    result = _dispatch_live_com_edit(
        "search_and_replace_cells",
        {"file_path": "book.xlsx", "search_val": "old", "replace_val": "new", "dry_run": True},
        SimpleNamespace(),
        workbook,
    )
    assert result["total_matches"] == 1
    assert cell.Value == "old value"


def test_live_com_create_chart_uses_native_chart_object() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    chart = SimpleNamespace(ChartType=None, SetSourceData=lambda **_kwargs: None)
    chart_object = SimpleNamespace(Chart=chart)
    chart_objects = SimpleNamespace(Add=lambda *_args: chart_object)
    target = SimpleNamespace(Left=10, Top=20)
    sheet = SimpleNamespace(Name="Sheet1", Range=lambda _address: target, ChartObjects=lambda: chart_objects)
    workbook = SimpleNamespace(ActiveSheet=sheet)
    result = _dispatch_live_com_edit(
        "create_chart",
        {"file_path": "book.xlsx", "chart_type": "line", "data_range": "A1:B5"},
        SimpleNamespace(),
        workbook,
    )
    assert result["chart_type"] == "line"
    assert chart.ChartType == 4


def test_search_replace_preview_does_not_save_live_workbook(tmp_path: Path, monkeypatch) -> None:
    from contextlib import contextmanager
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    cell = SimpleNamespace(Value="old value", Address=lambda *_args: "$A$1")
    used = SimpleNamespace(Row=1, Column=1, Rows=SimpleNamespace(Count=1), Columns=SimpleNamespace(Count=1))
    sheet = SimpleNamespace(Name="Sheet1", UsedRange=used, Cells=lambda *_args: cell)
    class Worksheets:
        Count = 1
        def __call__(self, _selector):
            return sheet
    saves = []
    workbook = SimpleNamespace(ActiveSheet=sheet, Worksheets=Worksheets(), Save=lambda: saves.append(True))

    @contextmanager
    def attached(_path):
        yield SimpleNamespace(), workbook

    monkeypatch.setattr(excel_server, "_attached_excel_workbook", attached)
    path = str(tmp_path / "live-preview.xlsx")
    preview = excel_server.search_and_replace_cells(file_path=path, search_val="old", replace_val="new", dry_run=True)
    assert preview["total_matches"] == 1
    assert cell.Value == "old value"
    assert saves == []

    applied = excel_server.search_and_replace_cells(file_path=path, search_val="old", replace_val="new", dry_run=False)
    assert applied["total_matches"] == 1
    assert cell.Value == "new value"
    assert saves == [True]



def test_excel_session_rejects_multiple_instances(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "ambiguous.xlsx")
    workbook = SimpleNamespace(FullName=workbook_path, ReadOnly=False, Saved=True)
    excel = SimpleNamespace(Workbooks=[workbook], ProtectedViewWindows=[])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 2)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with pytest.raises(RuntimeError, match="Multiple Excel instances"):
        with excel_server._excel_workbook_session(workbook_path):
            pass


def test_file_engine_read_rejects_multiple_excel_instances(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "ambiguous-read.xlsx")
    workbook = SimpleNamespace(FullName=workbook_path, Saved=True)
    excel = SimpleNamespace(Workbooks=[workbook])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 2)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with pytest.raises(RuntimeError, match="Multiple Excel instances"):
        excel_server._assert_file_engine_read_fresh(workbook_path)


def test_excel_process_count_ignores_embedding_child_processes() -> None:
    import mcp_win_stdio.excel.server as excel_server

    # Main desktop Excel process plus its /Embedding child and a nested child.
    assert excel_server._count_excel_process_roots({27248: 9672, 36432: 27248, 40112: 36432}) == 1


def test_excel_process_count_rejects_independent_instances() -> None:
    import mcp_win_stdio.excel.server as excel_server

    # Two independent Excel roots must remain ambiguous even with helper children.
    assert excel_server._count_excel_process_roots({27248: 9672, 36432: 27248, 51000: 1200, 52000: 51000}) == 2


def test_excel_process_count_handles_no_running_excel_processes() -> None:
    import mcp_win_stdio.excel.server as excel_server

    assert excel_server._count_excel_process_roots({}) == 0



def test_active_excel_window_releases_com_lock_when_attachment_fails(monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    lock = threading.Lock()
    uninitialized = []
    def fail_attach(_name):
        raise RuntimeError("COM registration unavailable")

    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_EXCEL_COM_LOCK", lock)
    monkeypatch.setattr(excel_server, "_excel_process_running", lambda: False)
    monkeypatch.setattr(
        excel_server,
        "pythoncom",
        SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: uninitialized.append(True)),
        raising=False,
    )
    monkeypatch.setattr(
        excel_server,
        "win32com",
        SimpleNamespace(client=SimpleNamespace(GetActiveObject=fail_attach)),
        raising=False,
    )

    result = excel_server.get_active_excel_window()

    assert result["com_accessible"] is False
    assert uninitialized == [True]
    assert lock.acquire(blocking=False)
    lock.release()


def test_protected_view_path_falls_back_to_source_properties() -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    class ProtectedWorkbook:
        @property
        def FullName(self):
            raise RuntimeError("FullName is unavailable in this Protected View window")

    protected = SimpleNamespace(Workbook=ProtectedWorkbook(), SourcePath=r"C:\Users\Test\Downloads", SourceName="protected.xlsx")
    assert excel_server._protected_view_full_path(protected) == r"C:\Users\Test\Downloads\protected.xlsx"


def test_excel_session_uses_private_instance_for_closed_workbook_when_desktop_is_open(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    workbook_path = str(tmp_path / "closed-target.xlsx")
    desktop_excel = SimpleNamespace(Workbooks=[], ProtectedViewWindows=[])
    private_workbook = SimpleNamespace(ReadOnly=False, Close=lambda _save: None)
    private_excel = SimpleNamespace(
        Visible=True,
        DisplayAlerts=True,
        Workbooks=SimpleNamespace(Open=lambda *_args, **_kwargs: private_workbook),
        Quit=lambda: None,
    )
    client = SimpleNamespace(
        GetActiveObject=lambda _name: desktop_excel,
        DispatchEx=lambda _name: private_excel,
    )
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with excel_server._excel_workbook_session(workbook_path) as (actual_excel, actual_workbook, owned):
        assert actual_excel is private_excel
        assert actual_workbook is private_workbook
        assert owned is True


def test_excel_embedding_process_ids_detects_switches_in_command_line(monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server

    payload = '[{"ProcessId": 123, "CommandLine": "EXCEL.EXE /Embedding"}, {"ProcessId": 456, "CommandLine": "EXCEL.EXE /x"}]'
    monkeypatch.setattr(
        excel_server.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=payload),
    )
    assert excel_server._excel_embedding_process_ids() == {123}


def _make_fake_workbook(sheet_names: list[str] | None = None, *, drop_cell_value: bool = False, corrupt_range: tuple[int, int, object] | None = None, ignore_rename: bool = False):
    from types import SimpleNamespace

    from openpyxl.utils import get_column_letter
    from openpyxl.utils.cell import coordinate_to_tuple

    class FakeCell:
        def __init__(self, sheet: "FakeSheet", row: int, col: int) -> None:
            self._sheet = sheet
            self._row = row
            self._col = col

        @property
        def Value(self):
            return self._sheet.grid.get((self._row, self._col))

        @Value.setter
        def Value(self, val):
            if drop_cell_value:
                return
            self._sheet.grid[(self._row, self._col)] = val

        @property
        def Formula(self):
            val = self._sheet.grid.get((self._row, self._col))
            return val.lower() if isinstance(val, str) and val.startswith("=") else val

    class FakeRange:
        def __init__(self, sheet: "FakeSheet", start_row: int, start_col: int, num_rows: int, num_cols: int) -> None:
            self._sheet = sheet
            self._r = start_row
            self._c = start_col
            self._nr = num_rows
            self._nc = num_cols

        def Resize(self, num_rows: int, num_cols: int) -> "FakeRange":
            return FakeRange(self._sheet, self._r, self._c, num_rows, num_cols)

        @property
        def Value(self):
            if self._nr == 1 and self._nc == 1:
                return self._sheet.grid.get((self._r, self._c))
            return tuple(
                tuple(self._sheet.grid.get((self._r + dr, self._c + dc)) for dc in range(self._nc))
                for dr in range(self._nr)
            )

        @Value.setter
        def Value(self, matrix):
            for dr, row in enumerate(matrix):
                for dc, val in enumerate(row):
                    if corrupt_range == (dr, dc, corrupt_range[2] if corrupt_range else None):
                        val = corrupt_range[2]
                    self._sheet.grid[(self._r + dr, self._c + dc)] = val

    class FakeSheet:
        def __init__(self, name: str) -> None:
            self._name = name
            self.grid: dict[tuple[int, int], object] = {}

        @property
        def Name(self) -> str:
            return self._name

        @Name.setter
        def Name(self, new_name: str) -> None:
            if not ignore_rename:
                self._name = new_name

        def Range(self, coord_or_start, end=None):
            if end is not None:
                return FakeRange(
                    self,
                    coord_or_start._r,
                    coord_or_start._c,
                    end._r - coord_or_start._r + 1,
                    end._c - coord_or_start._c + 1,
                )
            row, col = coordinate_to_tuple(coord_or_start)
            return FakeCell(self, row, col)

        def Cells(self, row: int, col: int) -> FakeRange:
            return FakeRange(self, row, col, 1, 1)

        @property
        def UsedRange(self):
            max_row = max((r for r, _ in self.grid), default=1)
            max_col = max((c for _, c in self.grid), default=1)
            return SimpleNamespace(Row=1, Column=1, Rows=SimpleNamespace(Count=max_row), Columns=SimpleNamespace(Count=max_col))

    class FakeWorksheets:
        def __init__(self, names: list[str]) -> None:
            self.items = [FakeSheet(name) for name in names]

        @property
        def Count(self) -> int:
            return len(self.items)

        def __call__(self, selector):
            if isinstance(selector, int):
                return self.items[selector - 1]
            for sheet in self.items:
                if sheet.Name == selector:
                    return sheet
            raise KeyError(selector)

        def Add(self, After=None):
            new_sheet = FakeSheet(f"Sheet{len(self.items) + 1}")
            self.items.append(new_sheet)
            return new_sheet

    worksheets = FakeWorksheets(sheet_names or ["Sheet1"])
    return SimpleNamespace(Worksheets=worksheets, ActiveSheet=worksheets.items[0]), get_column_letter


def test_live_com_batch_update_creates_missing_sheet_and_verifies() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"])
    result = _dispatch_live_com_edit(
        "batch_update_sheets",
        {
            "file_path": "book.xlsx",
            "create_missing_sheets": True,
            "sheet_operations": [
                {
                    "sheet_name": "Summary",
                    "updates": [
                        {"cell": "A1", "value": "Total"},
                        {"cell": "B1", "value": "=SUM(B2:B3)"},
                    ],
                    "range_writes": [
                        {"start_cell": "A2", "data": [["Q1", 10], ["Q2", 20.0]]},
                    ],
                }
            ],
        },
        SimpleNamespace(),
        workbook,
    )
    assert result["status"] == "success"
    assert result["verified"] is True
    assert result["sheets_created"] == ["Summary"]
    assert result["cells_updated"] == 2
    assert result["cells_written"] == 4
    summary = workbook.Worksheets("Summary")
    assert summary.grid[(1, 1)] == "Total"
    assert summary.grid[(1, 2)] == "=SUM(B2:B3)"
    assert summary.grid[(2, 2)] == 10
    assert summary.grid[(3, 2)] == 20.0


def test_live_com_batch_update_detects_cell_value_mismatch() -> None:
    from types import SimpleNamespace

    import pytest
    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"], drop_cell_value=True)
    with pytest.raises(RuntimeError) as exc_info:
        _dispatch_live_com_edit(
            "batch_update_sheets",
            {
                "file_path": "book.xlsx",
                "sheet_operations": [{"sheet_name": "Sheet1", "updates": [{"cell": "C4", "value": "expected-val"}]}],
            },
            SimpleNamespace(),
            workbook,
        )
    message = str(exc_info.value)
    assert "Sheet1" in message
    assert "C4" in message
    assert "'expected-val'" in message
    assert "None" in message
    assert "Partial in-memory changes" in message


def test_live_com_batch_update_detects_range_value_mismatch() -> None:
    from types import SimpleNamespace

    import pytest
    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"], corrupt_range=(1, 1, "CORRUPTED"))
    with pytest.raises(RuntimeError) as exc_info:
        _dispatch_live_com_edit(
            "batch_update_sheets",
            {
                "file_path": "book.xlsx",
                "sheet_operations": [
                    {
                        "sheet_name": "Sheet1",
                        "data": [["a", "b"], ["c", "d"]],
                        "start_cell": "B2",
                    }
                ],
            },
            SimpleNamespace(),
            workbook,
        )
    message = str(exc_info.value)
    assert "Sheet1" in message
    assert "B2:C3" in message
    assert "C3" in message
    assert "'d'" in message
    assert "'CORRUPTED'" in message


def test_live_com_batch_update_detects_sheet_rename_mismatch() -> None:
    from types import SimpleNamespace

    import pytest
    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"], ignore_rename=True)
    with pytest.raises(RuntimeError) as exc_info:
        _dispatch_live_com_edit(
            "batch_update_sheets",
            {
                "file_path": "book.xlsx",
                "create_missing_sheets": True,
                "sheet_operations": [{"sheet_name": "NewTab", "updates": [{"cell": "A1", "value": 1}]}],
            },
            SimpleNamespace(),
            workbook,
        )
    message = str(exc_info.value)
    assert "NewTab" in message
    assert "Sheet2" in message
    assert "Partial in-memory changes" in message


def test_live_com_batch_update_combines_range_writes_and_data() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"])
    result = _dispatch_live_com_edit(
        "batch_update_sheets",
        {
            "file_path": "book.xlsx",
            "sheet_operations": [
                {
                    "sheet_name": "Sheet1",
                    "range_writes": [{"start_cell": "A1", "data": [["header"]]}],
                    "data": [["row1"]],
                    "start_cell": "A2",
                }
            ],
        },
        SimpleNamespace(),
        workbook,
    )
    assert result["verified"] is True
    assert result["cells_written"] == 2
    sheet = workbook.Worksheets("Sheet1")
    assert sheet.grid[(1, 1)] == "header"
    assert sheet.grid[(2, 1)] == "row1"


def test_com_values_match_numeric_and_bool_distinction() -> None:
    from mcp_win_stdio.excel.com_operations import _com_values_match

    assert _com_values_match(10, 10.0) is True
    assert _com_values_match(True, 1) is False
    assert _com_values_match(1, True) is False
    assert _com_values_match("=SUM(A1:A2)", "=sum(a1:a2)", is_formula=True) is True
    assert _com_values_match("=SUM(A1:A2)", 42, is_formula=True) is False


def test_file_engine_write_error_names_tool_for_open_workbook(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace

    import mcp_win_stdio.excel.server as excel_server
    import pytest

    workbook_path = str(tmp_path / "open-cf.xlsx")
    workbook = SimpleNamespace(FullName=workbook_path, ReadOnly=False, Saved=True)
    excel = SimpleNamespace(Workbooks=[workbook], ProtectedViewWindows=[])
    client = SimpleNamespace(GetActiveObject=lambda _name: excel)
    monkeypatch.setattr(excel_server, "HAS_WIN32", True)
    monkeypatch.setattr(excel_server, "_excel_process_count", lambda: 1)
    monkeypatch.setattr(excel_server, "pythoncom", SimpleNamespace(CoInitialize=lambda: None, CoUninitialize=lambda: None), raising=False)
    monkeypatch.setattr(excel_server, "win32com", SimpleNamespace(client=client), raising=False)

    with pytest.raises(RuntimeError) as exc_info:
        excel_server._assert_file_engine_write_safe(workbook_path, tool_name="apply_conditional_formatting")
    message = str(exc_info.value)
    assert "apply_conditional_formatting" in message
    assert "no live-COM adapter" in message
    assert "save and close" in message


def test_com_normalize_range_values_shapes() -> None:
    import pytest
    from mcp_win_stdio.excel.com_operations import _com_normalize_range_values

    # 1x1 scalar and wrapped forms
    assert _com_normalize_range_values("solo", 1, 1) == [["solo"]]
    assert _com_normalize_range_values((("solo",),), 1, 1) == [["solo"]]
    assert _com_normalize_range_values(("solo",), 1, 1) == [["solo"]]

    # Single-row / multi-column (2D COM tuple and 1D sequence)
    assert _com_normalize_range_values((("a", "b", "c"),), 1, 3) == [["a", "b", "c"]]
    assert _com_normalize_range_values(("a", "b", "c"), 1, 3) == [["a", "b", "c"]]

    # Single-column / multi-row (2D COM tuple and 1D sequence)
    assert _com_normalize_range_values((("r1",), ("r2",), ("r3",)), 3, 1) == [["r1"], ["r2"], ["r3"]]
    assert _com_normalize_range_values(("r1", "r2", "r3"), 3, 1) == [["r1"], ["r2"], ["r3"]]

    # Non-sequence when multi-cell range is expected
    with pytest.raises(ValueError, match="2x2"):
        _com_normalize_range_values("bad", 2, 2)


def test_live_com_batch_update_handles_single_row_single_col_empty_and_ragged() -> None:
    from types import SimpleNamespace

    from mcp_win_stdio.excel.server import _dispatch_live_com_edit

    workbook, _ = _make_fake_workbook(["Sheet1"])
    result = _dispatch_live_com_edit(
        "batch_update_sheets",
        {
            "file_path": "book.xlsx",
            "sheet_operations": [
                {
                    "sheet_name": "Sheet1",
                    "range_writes": [
                        {"start_cell": "A1", "data": [["H1", "H2", "H3"]]},  # single-row multi-col
                        {"start_cell": "A2", "data": [["r1"], ["r2"], ["r3"]]},  # single-col multi-row
                        {"start_cell": "B2", "data": []},  # empty range write (no-op)
                        {"start_cell": "D1", "data": [["x", "y"], ["z"]]},  # ragged rows
                    ],
                }
            ],
        },
        SimpleNamespace(),
        workbook,
    )
    assert result["verified"] is True
    assert result["cells_written"] == 3 + 3 + 0 + 3
    sheet = workbook.Worksheets("Sheet1")
    assert sheet.grid[(1, 3)] == "H3"
    assert sheet.grid[(4, 1)] == "r3"
    assert sheet.grid[(2, 4)] == "z"
    assert sheet.grid[(2, 5)] is None
