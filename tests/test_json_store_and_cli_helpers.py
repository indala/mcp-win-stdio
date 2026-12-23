"""Unit tests for shared JSON persistence, standalone CLI helpers, and Explorer workspace context."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from mcp_win_stdio.core.context import SessionContext
from mcp_win_stdio.core.installer import (
    remove_standalone_claude_server,
    setup_standalone_claude_server,
)
from mcp_win_stdio.core.json_store import (
    JsonStoreError,
    read_json,
    update_json_atomic,
    write_json_atomic,
)


def test_read_json_missing_returns_copy_of_default(tmp_path: Path) -> None:
    target = tmp_path / "missing.json"
    default = {"a": 1}
    loaded = read_json(target, default=default, expect_dict=True, strict=True)
    assert loaded == {"a": 1}
    loaded["a"] = 99
    assert default == {"a": 1}


def test_read_json_strict_raises_on_malformed_json(tmp_path: Path) -> None:
    target = tmp_path / "bad.json"
    target.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(JsonStoreError, match="Malformed JSON"):
        read_json(target, default={}, expect_dict=True, strict=True)


def test_read_json_nonstrict_falls_back_on_malformed_json(tmp_path: Path) -> None:
    target = tmp_path / "cache.json"
    target.write_text("{bad", encoding="utf-8")
    assert read_json(target, default={"ok": False}, expect_dict=True, strict=False) == {"ok": False}


def test_read_json_strict_raises_on_wrong_root_type(tmp_path: Path) -> None:
    target = tmp_path / "list.json"
    target.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(JsonStoreError, match="must be an object"):
        read_json(target, default={}, expect_dict=True, strict=True)


def test_write_json_atomic_and_backup(tmp_path: Path) -> None:
    target = tmp_path / "config.json"
    write_json_atomic(target, {"v": 1})
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 1}

    write_json_atomic(target, {"v": 2}, backup=True)
    assert json.loads(target.read_text(encoding="utf-8")) == {"v": 2}
    assert json.loads(target.with_suffix(".json.bak").read_text(encoding="utf-8")) == {"v": 1}
    assert not list(tmp_path.glob("*.tmp"))


def test_update_json_atomic_serializes_concurrent_threads(tmp_path: Path) -> None:
    target = tmp_path / "counter.json"
    write_json_atomic(target, {"count": 0})

    errors: list[Exception] = []

    def worker() -> None:
        try:
            for _ in range(15):
                update_json_atomic(
                    target,
                    lambda d: {**d, "count": d["count"] + 1},
                    default={"count": 0},
                )
        except Exception as exc:  # pragma: no cover - test assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    assert read_json(target, default={}) == {"count": 60}


def test_standalone_claude_setup_and_remove(tmp_path: Path) -> None:
    desktop_cfg = tmp_path / "claude_desktop_config.json"
    desktop_cfg.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")

    with (
        patch("mcp_win_stdio.core.installer.get_claude_desktop_config_path", return_value=desktop_cfg),
        patch("mcp_win_stdio.core.installer.get_claude_cli_config_path", return_value=None),
        patch("mcp_win_stdio.core.installer.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")),
    ):
        setup_standalone_claude_server("excel", "mcp_win_stdio.excel.server", client="desktop", display_label="Excel")
        saved = json.loads(desktop_cfg.read_text(encoding="utf-8"))
        assert "other" in saved["mcpServers"]
        assert saved["mcpServers"]["excel"]["args"] == ["-m", "mcp_win_stdio.excel.server"]
        assert desktop_cfg.with_suffix(".json.bak").exists()

        remove_standalone_claude_server("excel")
        after = json.loads(desktop_cfg.read_text(encoding="utf-8"))
        assert "excel" not in after["mcpServers"]
        assert "other" in after["mcpServers"]


def test_explorer_workspace_context_injection_is_tool_scoped() -> None:
    ctx = SessionContext()
    ctx.set("workspace", r"E:\repo")

    args, injected = ctx.resolve_arguments("explorer", "list_dir", {}, ["path"])
    assert args["path"] == r"E:\repo"
    assert injected == {"path": r"E:\repo"}

    args, injected = ctx.resolve_arguments("explorer", "get_directory_tree", {}, ["path"])
    assert args["path"] == r"E:\repo"
    assert injected == {"path": r"E:\repo"}

    args, injected = ctx.resolve_arguments("explorer", "find_files", {}, ["search_path"])
    assert args["search_path"] == r"E:\repo"
    assert injected == {"search_path": r"E:\repo"}

    # Explicit caller value always wins
    args, injected = ctx.resolve_arguments("explorer", "list_dir", {"path": r"C:\other"}, ["path"])
    assert args["path"] == r"C:\other"
    assert injected == {}

    # Never inject into file-level operations
    args, injected = ctx.resolve_arguments("explorer", "read_file", {}, ["file_path", "path"])
    assert "path" not in args
    assert "file_path" not in args
    assert injected == {}
