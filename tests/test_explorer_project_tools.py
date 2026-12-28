"""Tests for new Explorer project-aware tools and read_file byte-offset pagination."""

from pathlib import Path
from unittest.mock import patch

from mcp_win_stdio.explorer.server import (
    delete_path,
    edit_files,
    find_references,
    get_dependents,
    get_imports,
    move_path,
    read_file,
    rename_symbol,
)


def test_read_file_byte_offset_pagination_and_large_cap(tmp_path: Path):
    f = tmp_path / "big.txt"
    f.write_text("\n".join(f"line-{i:04d} " + ("x" * 20) for i in range(600)), encoding="utf-8")

    p1 = read_file(str(f), start_line=1, end_line=600, max_lines=600, max_bytes=1024)
    assert p1["has_more"] is True
    assert p1["next_byte_offset"] == 1024
    assert p1["lines_returned"] == 600

    p2 = read_file(str(f), start_line=1, end_line=600, max_lines=600, byte_offset=p1["next_byte_offset"], max_bytes=1024)
    assert p2["byte_offset"] == 1024
    assert p2["bytes_returned"] == 1024


def test_edit_files_atomic_multi_file(tmp_path: Path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_text("hello world\n", encoding="utf-8")
    b.write_text("foo bar\n", encoding="utf-8")

    edits = [
        {"file_path": str(a), "target": "hello", "replacement": "hi"},
        {"file_path": str(b), "target": "bar", "replacement": "baz"},
    ]
    preview = edit_files(edits=edits, dry_run=True)
    assert preview["success"] is True and preview["dry_run"] is True
    assert a.read_text(encoding="utf-8") == "hello world\n"

    with patch("mcp_win_stdio.explorer.shared.atomic_write.check_write_mode", return_value=None), patch(
        "mcp_win_stdio.explorer.shared.project_graph.check_write_mode", return_value=None
    ):
        applied = edit_files(edits=edits, dry_run=False)
    assert applied["success"] is True and applied["files_changed"] == 2
    assert a.read_text(encoding="utf-8") == "hi world\n"
    assert b.read_text(encoding="utf-8") == "foo baz\n"


def test_get_imports_dependents_and_move_path_ts(tmp_path: Path):
    src = tmp_path / "src"
    utils = src / "utils"
    utils.mkdir(parents=True)
    helper = utils / "helper.ts"
    app = src / "app.ts"
    helper.write_text("export const add = (a: number, b: number) => a + b;\n", encoding="utf-8")
    app.write_text("import { add } from './utils/helper';\nexport const run = () => add(1, 2);\n", encoding="utf-8")

    imps = get_imports(str(app), project_root=str(tmp_path))
    assert imps["count"] == 1
    assert Path(imps["imports"][0]["resolved_path"]) == helper.resolve()

    deps = get_dependents(str(helper), project_root=str(tmp_path))
    assert deps["count"] == 1
    assert Path(deps["dependents"][0]["file"]) == app.resolve()

    new_helper = src / "lib" / "math.ts"
    dry = move_path(str(helper), str(new_helper), project_root=str(tmp_path), dry_run=True)
    assert dry["success"] is True and dry["dry_run"] is True
    assert dry["files_with_import_updates"] == 1
    assert helper.exists()

    with patch("mcp_win_stdio.explorer.shared.project_graph.check_write_mode", return_value=None):
        res = move_path(str(helper), str(new_helper), project_root=str(tmp_path), dry_run=False)
    assert res["success"] is True
    assert not helper.exists() and new_helper.exists()
    assert "./lib/math" in app.read_text(encoding="utf-8")


def test_delete_path_blocks_when_referenced(tmp_path: Path):
    target = tmp_path / "mod.ts"
    consumer = tmp_path / "index.ts"
    target.write_text("export const x = 1;\n", encoding="utf-8")
    consumer.write_text("import { x } from './mod';\nconsole.log(x);\n", encoding="utf-8")

    with patch("mcp_win_stdio.explorer.shared.project_graph.check_write_mode", return_value=None):
        blocked = delete_path(str(target), project_root=str(tmp_path), dry_run=False, force=False)
        assert blocked["blocked"] is True
        assert target.exists()

        forced = delete_path(str(target), project_root=str(tmp_path), dry_run=False, force=True)
        assert forced["success"] is True
        assert not target.exists()


def test_find_references_and_rename_symbol_python(tmp_path: Path):
    a = tmp_path / "a.py"
    b = tmp_path / "b.py"
    a.write_text("def old_fn(x):\n    return x + 1\n", encoding="utf-8")
    b.write_text("from a import old_fn\nval = old_fn(2)\n", encoding="utf-8")

    refs = find_references("old_fn", str(tmp_path))
    assert refs["count"] >= 3

    with patch("mcp_win_stdio.explorer.shared.project_graph.check_write_mode", return_value=None):
        ren = rename_symbol("old_fn", "new_fn", str(tmp_path), dry_run=False)
    assert ren["success"] is True
    assert ren["files_changed"] == 2
    assert "def new_fn" in a.read_text(encoding="utf-8")
    assert "from a import new_fn" in b.read_text(encoding="utf-8")
