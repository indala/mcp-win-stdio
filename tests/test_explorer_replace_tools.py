"""Regression and safety tests for Explorer's replace_text and replace_symbol tools."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp_win_stdio.explorer.server import replace_in_file, replace_symbol, replace_text
from mcp_win_stdio.explorer.shared.atomic_write import atomic_write_text

# ==========================================
# replace_text TESTS
# ==========================================


def test_replace_text_dry_run_default_and_flexible_whitespace(tmp_path: Path) -> None:
    """Preview is default, matches across line breaks, and preserves surrounding formatting/CRLF."""
    target = tmp_path / "doc.md"
    original = "Header line\r\n  The quick   brown\r\n  fox jumps over.\r\nFooter   spacing\r\n"
    target.write_bytes(original.encode("utf-8"))

    # Default dry_run=True
    preview = replace_text(
        search_path=str(target),
        find="The quick brown fox",
        replace="A fast red fox",
    )
    assert preview["success"] is True
    assert preview["dry_run"] is True
    assert preview["total_matches"] == 1
    assert preview["files_modified"] == 0
    assert preview["files"][0]["status"] == "would_replace"
    assert preview["files"][0]["match_count"] == 1
    assert preview["files"][0]["line_ending"] == "\r\n"
    assert "A fast red fox" in preview["files"][0]["diff"]
    # File must be untouched after dry run
    assert target.read_bytes() == original.encode("utf-8")

    # Apply change
    applied = replace_text(
        search_path=str(target),
        find="The quick brown fox",
        replace="A fast red fox",
        dry_run=False,
        expected_count=1,
    )
    assert applied["success"] is True
    assert applied["files_modified"] == 1
    assert applied["files"][0]["status"] == "replaced"

    updated = target.read_bytes().decode("utf-8")
    assert updated == "Header line\r\n  A fast red fox jumps over.\r\nFooter   spacing\r\n"


def test_replace_text_exact_whitespace_and_literal_backslashes(tmp_path: Path) -> None:
    """flexible_whitespace=False respects exact spaces; backslashes are inserted verbatim."""
    target = tmp_path / "paths.txt"
    target.write_text("old  path\nold path\n", encoding="utf-8")

    res = replace_text(
        search_path=str(target),
        find="old path",
        replace=r"C:\new\dir\1",
        flexible_whitespace=False,
        dry_run=False,
        expected_count=1,
    )
    assert res["success"] is True
    assert res["total_matches"] == 1
    assert target.read_text(encoding="utf-8") == "old  path\nC:\\new\\dir\\1\n"


def test_replace_text_whole_word_words_and_sentences(tmp_path: Path) -> None:
    """whole_word protects individual words without breaking punctuation-ended sentences."""
    f1 = tmp_path / "words.txt"
    f1.write_text("cat category scatter cat\nHello world.\n", encoding="utf-8")

    res_word = replace_text(
        search_path=str(f1),
        find="cat",
        replace="dog",
        whole_word=True,
        dry_run=False,
        expected_count=2,
    )
    assert res_word["success"] is True
    assert "dog category scatter dog" in f1.read_text(encoding="utf-8")

    res_sentence = replace_text(
        search_path=str(f1),
        find="Hello world.",
        replace="Hi there.",
        whole_word=True,
        dry_run=False,
        expected_count=1,
    )
    assert res_sentence["success"] is True
    assert "Hi there." in f1.read_text(encoding="utf-8")


def test_replace_text_directory_excludes_and_expected_count_abort(tmp_path: Path) -> None:
    """expected_count validates across all eligible files and excludes ignored dirs/patterns."""
    (tmp_path / "src").mkdir()
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "dist").mkdir()
    (tmp_path / ".git").mkdir()

    a_py = tmp_path / "src" / "a.py"
    b_py = tmp_path / "src" / "b.py"
    gen_py = tmp_path / "src" / "ignored.gen.py"
    nm_js = tmp_path / "node_modules" / "pkg" / "index.js"
    dist_js = tmp_path / "dist" / "bundle.js"
    git_cfg = tmp_path / ".git" / "config"

    for p in (a_py, b_py, gen_py, nm_js, dist_js, git_cfg):
        p.write_text("TOKEN_OLD\n", encoding="utf-8")

    # Wrong expected_count must abort with zero writes.
    abort = replace_text(
        search_path=str(tmp_path),
        find="TOKEN_OLD",
        replace="TOKEN_NEW",
        file_patterns=["*.py"],
        exclude_patterns=["*.gen.py"],
        expected_count=5,
        dry_run=False,
    )
    assert "error" in abort
    assert abort["actual_count"] == 2
    assert abort["files_modified"] == 0
    assert a_py.read_text(encoding="utf-8") == "TOKEN_OLD\n"
    assert b_py.read_text(encoding="utf-8") == "TOKEN_OLD\n"

    # Correct expected_count updates only src/a.py and src/b.py.
    ok = replace_text(
        search_path=str(tmp_path),
        find="TOKEN_OLD",
        replace="TOKEN_NEW",
        file_patterns=["*.py"],
        exclude_patterns=["*.gen.py"],
        expected_count=2,
        dry_run=False,
    )
    assert ok["success"] is True
    assert ok["files_modified"] == 2
    assert a_py.read_text(encoding="utf-8") == "TOKEN_NEW\n"
    assert b_py.read_text(encoding="utf-8") == "TOKEN_NEW\n"
    assert gen_py.read_text(encoding="utf-8") == "TOKEN_OLD\n"
    assert nm_js.read_text(encoding="utf-8") == "TOKEN_OLD\n"
    assert dist_js.read_text(encoding="utf-8") == "TOKEN_OLD\n"
    assert git_cfg.read_text(encoding="utf-8") == "TOKEN_OLD\n"


def test_replace_text_max_files_limit(tmp_path: Path) -> None:
    for idx in range(5):
        (tmp_path / f"f{idx}.txt").write_text("ping\n", encoding="utf-8")

    res = replace_text(
        search_path=str(tmp_path),
        find="ping",
        replace="pong",
        max_files=2,
        dry_run=True,
    )
    assert res["success"] is True
    assert res["files_scanned"] == 2
    assert res["limit_reached"] is True


def test_replace_text_read_only_blocks_write_allows_dry_run(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    (ws / ".mws").mkdir(parents=True)
    (ws / ".mws" / "config.json").write_text(json.dumps({"mode": "read_only"}), encoding="utf-8")
    f = ws / "note.txt"
    f.write_text("hello\n", encoding="utf-8")

    with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_only"):
        preview = replace_text(search_path=str(f), find="hello", replace="world", dry_run=True)
        assert preview["success"] is True
        blocked = replace_text(search_path=str(f), find="hello", replace="world", dry_run=False)
        assert blocked["error"] is True
        assert f.read_text(encoding="utf-8") == "hello\n"


# ==========================================
# replace_symbol (Python) TESTS
# ==========================================


def test_replace_symbol_python_parent_scoping_and_ambiguity(tmp_path: Path) -> None:
    """User.save and Order.save are disambiguated with parent='User'."""
    py = tmp_path / "models.py"
    py.write_text(
        "# Keep top comment\n"
        "class User:\n"
        "    def save(self):\n"
        '        return "old user"\n'
        "\n"
        "class Order:\n"
        "    def save(self):\n"
        '        return "old order"\n',
        encoding="utf-8",
    )

    # Without parent, expected_count=1 rejects ambiguity
    amb = replace_symbol(
        search_path=str(py),
        symbol_name="save",
        new_code='def save(self):\n    return "new"\n',
        dry_run=False,
    )
    assert "error" in amb
    assert amb["actual_count"] == 2
    assert 'return "old user"' in py.read_text(encoding="utf-8")

    # With parent="User", only User.save is replaced
    ok = replace_symbol(
        search_path=str(py),
        symbol_name="save",
        symbol_type="method",
        parent="User",
        new_code='def save(self):\n    return "new user"',
        dry_run=False,
    )
    assert ok["success"] is True
    assert ok["files_modified"] == 1
    content = py.read_text(encoding="utf-8")
    assert "# Keep top comment" in content
    assert 'return "new user"' in content
    assert 'return "old order"' in content


def test_replace_symbol_python_decorators_and_property(tmp_path: Path) -> None:
    """include_decorators controls whether stacked decorators are replaced."""
    py = tmp_path / "dec.py"
    py.write_text(
        "class Item:\n"
        "    @property\n"
        "    def label(self) -> str:\n"
        '        return "old"\n',
        encoding="utf-8",
    )

    # Keep decorator when include_decorators=False
    keep = replace_symbol(
        search_path=str(py),
        symbol_name="label",
        symbol_type="property",
        parent="Item",
        include_decorators=False,
        new_code='def label(self) -> str:\n    return "kept"',
        dry_run=False,
    )
    assert keep["success"] is True
    content_keep = py.read_text(encoding="utf-8")
    assert "@property" in content_keep
    assert 'return "kept"' in content_keep

    # Replace decorator too when include_decorators=True
    repl = replace_symbol(
        search_path=str(py),
        symbol_name="label",
        symbol_type="property",
        parent="Item",
        include_decorators=True,
        new_code='@property\ndef label(self) -> str:\n    """doc"""\n    return "replaced"',
        dry_run=False,
    )
    assert repl["success"] is True
    content_repl = py.read_text(encoding="utf-8")
    assert content_repl.count("@property") == 1
    assert 'return "replaced"' in content_repl


def test_replace_symbol_python_multiline_string_and_syntax_guard(tmp_path: Path) -> None:
    """Multiline string interior lines are not re-indented; invalid syntax is rejected."""
    py = tmp_path / "multi.py"
    py.write_text(
        "class Greeter:\n"
        "    def msg(self):\n"
        '        return "old"\n',
        encoding="utf-8",
    )

    # Invalid syntax must be rejected
    bad = replace_symbol(
        search_path=str(py),
        symbol_name="msg",
        parent="Greeter",
        new_code="def msg(self):\n    return (\n",
        dry_run=False,
    )
    assert "error" in bad
    assert "invalid syntax" in bad["error"].lower()
    assert 'return "old"' in py.read_text(encoding="utf-8")

    # Multiline triple-quoted string preserves interior column 0 text
    new_fn = 'def msg(self):\n    text = """line1\nRAW_COL0\nline3"""\n    return text'
    ok = replace_symbol(
        search_path=str(py),
        symbol_name="msg",
        parent="Greeter",
        new_code=new_fn,
        dry_run=False,
    )
    assert ok["success"] is True
    updated = py.read_text(encoding="utf-8")
    assert "\nRAW_COL0\n" in updated


def test_replace_symbol_python_variable_crlf_and_bom(tmp_path: Path) -> None:
    """Top-level variable replacement preserves UTF-8 BOM and CRLF line endings."""
    py = tmp_path / "cfg.py"
    raw = "\ufeff# header\r\nDEFAULT_TIMEOUT: int = 30\r\nOTHER = 1\r\n"
    py.write_bytes(raw.encode("utf-8"))

    res = replace_symbol(
        search_path=str(py),
        symbol_name="DEFAULT_TIMEOUT",
        symbol_type="variable",
        new_code="DEFAULT_TIMEOUT: int = 60",
        dry_run=False,
    )
    assert res["success"] is True
    assert res["files"][0]["encoding"] == "utf-8-sig"
    assert res["files"][0]["line_ending"] == "\r\n"

    updated_bytes = py.read_bytes()
    assert updated_bytes.startswith(b"\xef\xbb\xbf")
    assert updated_bytes.decode("utf-8-sig") == "# header\r\nDEFAULT_TIMEOUT: int = 60\r\nOTHER = 1\r\n"


def test_replace_symbol_python_directory_multi_match(tmp_path: Path) -> None:
    """Directory-wide symbol replacement respects file_patterns and expected_count."""
    (tmp_path / "a.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def helper():\n    return 2\n", encoding="utf-8")

    res = replace_symbol(
        search_path=str(tmp_path),
        symbol_name="helper",
        symbol_type="function",
        file_patterns=["*.py"],
        new_code="def helper():\n    return 99",
        expected_count=2,
        dry_run=False,
    )
    assert res["success"] is True
    assert res["files_modified"] == 2
    assert "return 99" in (tmp_path / "a.py").read_text(encoding="utf-8")
    assert "return 99" in (tmp_path / "b.py").read_text(encoding="utf-8")


# ==========================================
# replace_symbol (TypeScript) TESTS
# ==========================================


def test_replace_symbol_typescript_kinds_and_nesting(tmp_path: Path) -> None:
    """TypeScript adapter distinguishes interface, type_alias, class, method, property, variable."""
    ts = tmp_path / "service.ts"
    ts.write_text(
        "// file comment\n"
        "export interface User {\n"
        "  id: string;\n"
        "  name: string;\n"
        "}\n"
        "\n"
        "export type UserId = string | number;\n"
        "\n"
        "export const DEFAULT_ROLE = 'guest';\n"
        "\n"
        "@Injectable()\n"
        "export class UserService {\n"
        "  private readonly version: number = 1;\n"
        "\n"
        "  @Log()\n"
        "  async save(user: User): Promise<string> {\n"
        "    const fake = `class Fake { } ${user.id}`;\n"
        "    // method brace { ignored\n"
        "    return fake;\n"
        "  }\n"
        "}\n"
        "\n"
        "export class OrderService {\n"
        "  save(): string {\n"
        "    return 'order';\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    # 1. interface
    r1 = replace_symbol(
        search_path=str(ts),
        symbol_name="User",
        symbol_type="interface",
        new_code="export interface User {\n  id: string;\n  email: string;\n}",
        dry_run=False,
    )
    assert r1["success"] is True
    assert "email: string;" in ts.read_text(encoding="utf-8")

    # 2. type_alias
    r2 = replace_symbol(
        search_path=str(ts),
        symbol_name="UserId",
        symbol_type="type_alias",
        new_code="export type UserId = string;",
        dry_run=False,
    )
    assert r2["success"] is True
    assert "export type UserId = string;" in ts.read_text(encoding="utf-8")

    # 3. variable
    r3 = replace_symbol(
        search_path=str(ts),
        symbol_name="DEFAULT_ROLE",
        symbol_type="variable",
        new_code="export const DEFAULT_ROLE = 'member';",
        dry_run=False,
    )
    assert r3["success"] is True
    assert "export const DEFAULT_ROLE = 'member';" in ts.read_text(encoding="utf-8")

    # 4. property inside class
    r4 = replace_symbol(
        search_path=str(ts),
        symbol_name="version",
        symbol_type="property",
        parent="UserService",
        new_code="private readonly version: number = 2;",
        dry_run=False,
    )
    assert r4["success"] is True
    assert "private readonly version: number = 2;" in ts.read_text(encoding="utf-8")

    # 5. decorated method scoped to UserService (OrderService.save untouched)
    r5 = replace_symbol(
        search_path=str(ts),
        symbol_name="save",
        symbol_type="method",
        parent="UserService",
        include_decorators=True,
        new_code="@Audit()\nasync save(user: User): Promise<string> {\n  return `updated ${user.id}`;\n}",
        dry_run=False,
    )
    assert r5["success"] is True
    content = ts.read_text(encoding="utf-8")
    assert "@Audit()" in content
    assert "@Log()" not in content
    assert "return `updated ${user.id}`;" in content
    assert "return 'order';" in content
    assert "// file comment" in content


def test_replace_symbol_typescript_syntax_error_rejected(tmp_path: Path) -> None:
    """Unbalanced braces in TypeScript replacement reject the edit cleanly."""
    ts = tmp_path / "bad.ts"
    original = "export function ping(): string {\n  return 'ok';\n}\n"
    ts.write_text(original, encoding="utf-8")

    res = replace_symbol(
        search_path=str(ts),
        symbol_name="ping",
        symbol_type="function",
        new_code="export function ping(): string {\n  return 'broken';\n",
        dry_run=False,
    )
    assert "error" in res
    assert "invalid syntax" in res["error"].lower()
    assert ts.read_text(encoding="utf-8") == original


# ==========================================
# Backward compatibility & atomic_write tests
# ==========================================


def test_existing_replace_in_file_contract_unchanged(tmp_path: Path) -> None:
    """Existing replace_in_file keeps its exact unique-match behavior and return shape."""
    f = tmp_path / "legacy.txt"
    f.write_text("alpha\nbeta\ngamma\n", encoding="utf-8")

    res = replace_in_file(str(f), target="beta", replacement="BETA")
    assert res["success"] is True
    assert res["replacements_made"] == 1
    assert "diff" in res
    assert f.read_text(encoding="utf-8") == "alpha\nBETA\ngamma\n"


def test_atomic_write_cleans_up_temp_file_on_replace_error(tmp_path: Path) -> None:
    """If os.replace fails, original file stays intact and temp file is removed."""
    target = tmp_path / "safe.txt"
    target.write_text("original", encoding="utf-8")

    with patch("os.replace", side_effect=OSError("simulated failure")):
        with pytest.raises(OSError, match="simulated failure"):
            atomic_write_text(target, "new content", encoding="utf-8")

    assert target.read_text(encoding="utf-8") == "original"
    leftover_tmps = list(tmp_path.glob("*.tmp"))
    assert leftover_tmps == []


# ==========================================
# Reviewer regression tests (fail-closed, incomplete scan, real TS validation, discovery)
# ==========================================


def test_check_write_mode_fails_closed() -> None:
    """Write guard rejects edits when config loading fails or returns an unknown mode."""
    from mcp_win_stdio.explorer.shared.atomic_write import check_write_mode

    with patch("mcp_win_stdio.core.config.get_effective_mode", side_effect=RuntimeError("boom")):
        err = check_write_mode()
        assert err is not None
        assert err["error"] is True
        assert "fail-closed" in err["message"].lower()

    with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="unknown_mode"):
        err2 = check_write_mode()
        assert err2 is not None
        assert err2["error"] is True
        assert "unrecognized" in err2["message"].lower()

    with patch("mcp_win_stdio.core.config.get_effective_mode", return_value="read_write"):
        assert check_write_mode() is None


def test_replace_symbol_aborts_on_incomplete_scan(tmp_path: Path) -> None:
    """If src/b.py fails to parse, src/a.py must NOT be modified even with expected_count=1."""
    a_py = tmp_path / "a.py"
    b_py = tmp_path / "b.py"
    a_py.write_text("def target_fn():\n    return 'old'\n", encoding="utf-8")
    b_py.write_text("def broken(:\n", encoding="utf-8")

    res = replace_symbol(
        search_path=str(tmp_path),
        symbol_name="target_fn",
        symbol_type="function",
        new_code="def target_fn():\n    return 'new'",
        expected_count=1,
        dry_run=False,
    )
    assert "error" in res
    assert res["files_modified"] == 0
    assert res["files_inspected"] == 1
    assert res["known_match_count"] == 1
    assert len(res["files_failed"]) == 1
    assert "return 'old'" in a_py.read_text(encoding="utf-8")


def test_replace_text_aborts_on_incomplete_scan_and_truncated_expected_count(tmp_path: Path) -> None:
    """replace_text aborts without writes when a file fails to read or max_files truncates."""
    f1 = tmp_path / "a.txt"
    f2 = tmp_path / "b.txt"
    f3 = tmp_path / "c.txt"
    f1.write_text("HELLO\n", encoding="utf-8")
    f2.write_text("HELLO\n", encoding="utf-8")
    f3.write_text("OTHER\n", encoding="utf-8")

    # Truncated discovery with expected_count=1 must abort cleanly
    trunc = replace_text(
        search_path=str(tmp_path),
        find="HELLO",
        replace="WORLD",
        max_files=1,
        expected_count=1,
        dry_run=False,
    )
    assert "error" in trunc
    assert trunc["files_modified"] == 0
    assert trunc["known_match_count"] == 1
    assert f1.read_text(encoding="utf-8") == "HELLO\n"

    # Simulated read failure on b.txt must abort without touching a.txt
    from mcp_win_stdio.explorer.shared.file_discovery import read_text_preserve_eol as real_read

    def flaky_read(path: Path):
        if path == f2:
            raise OSError("permission denied")
        return real_read(path)

    with patch("mcp_win_stdio.explorer.text_replace.read_text_preserve_eol", side_effect=flaky_read):
        fail = replace_text(
            search_path=str(tmp_path),
            find="HELLO",
            replace="WORLD",
            expected_count=1,
            dry_run=False,
        )
    assert "error" in fail
    assert fail["files_modified"] == 0
    assert len(fail["files_failed"]) == 1
    assert f1.read_text(encoding="utf-8") == "HELLO\n"


def test_discover_files_exact_limit_and_single_file_filters(tmp_path: Path) -> None:
    """limit_reached is False when total == max_files; single-file inputs honor filters."""
    from mcp_win_stdio.explorer.shared.file_discovery import discover_files

    (tmp_path / "a.py").write_text("x=1\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("x=2\n", encoding="utf-8")

    files_eq, err_eq, trunc_eq = discover_files(tmp_path, max_files=2)
    assert err_eq is None
    assert len(files_eq) == 2
    assert trunc_eq is False

    files_lt, err_lt, trunc_lt = discover_files(tmp_path, max_files=1)
    assert err_lt is None
    assert len(files_lt) == 1
    assert trunc_lt is True

    single = tmp_path / "a.py"
    matched_excl, _, _ = discover_files(single, exclude_patterns=["*.py"])
    assert matched_excl == []

    matched_incl, _, _ = discover_files(single, file_patterns=["*.ts"])
    assert matched_incl == []

    matched_ok, _, _ = discover_files(single, file_patterns=["*.py"])
    assert matched_ok == [single.resolve()]


def test_typescript_real_syntax_validation_rejects_const_x_eq_semi(tmp_path: Path) -> None:
    """Real TypeScript compiler API catches invalid syntax like 'const x = ;'."""
    from mcp_win_stdio.explorer.parsers.typescript_parser import TypeScriptSymbolAdapter

    ts_file = tmp_path / "invalid.ts"
    ts_file.write_text("export const x = 1;\n", encoding="utf-8")
    adapter = TypeScriptSymbolAdapter()

    err = adapter.validate_syntax("const x = ;", ts_file)
    assert err is not None
    assert "TS" in err or "syntax" in err.lower()

    # Also verify replace_symbol refuses invalid replacement
    res = replace_symbol(
        search_path=str(ts_file),
        symbol_name="x",
        symbol_type="variable",
        new_code="export const x = ;",
        dry_run=False,
    )
    assert "error" in res
    assert ts_file.read_text(encoding="utf-8") == "export const x = 1;\n"

    # When node is unavailable, validator fails explicitly instead of returning None
    with patch("mcp_win_stdio.explorer.parsers.typescript_parser.shutil.which", return_value=None):
        unavail = adapter.validate_syntax("const x = 1;", ts_file)
        assert unavail is not None
        assert "unavailable" in unavail.lower()


def test_typescript_arrow_and_function_expression_classified_as_function(tmp_path: Path) -> None:
    """Arrow functions and function expressions are classified as symbol_type='function'."""
    ts_file = tmp_path / "fns.ts"
    ts_file.write_text(
        "export const calculateTotal = (items: number[]): number => {\n"
        "  return items.reduce((a, b) => a + b, 0);\n"
        "};\n"
        "\n"
        "export const greet = function (name: string): string {\n"
        "  return `hi ${name}`;\n"
        "};\n"
        "\n"
        "export const LABEL = 'static';\n",
        encoding="utf-8",
    )

    r_arrow = replace_symbol(
        search_path=str(ts_file),
        symbol_name="calculateTotal",
        symbol_type="function",
        new_code="export const calculateTotal = (items: number[]): number => items.length;",
        dry_run=False,
    )
    assert r_arrow["success"] is True
    assert "items.length;" in ts_file.read_text(encoding="utf-8")

    r_expr = replace_symbol(
        search_path=str(ts_file),
        symbol_name="greet",
        symbol_type="function",
        new_code="export const greet = function (name: string): string { return name; };",
        dry_run=False,
    )
    assert r_expr["success"] is True
    assert "return name;" in ts_file.read_text(encoding="utf-8")

    # Plain non-function const remains 'variable'
    r_var = replace_symbol(
        search_path=str(ts_file),
        symbol_name="LABEL",
        symbol_type="variable",
        new_code="export const LABEL = 'dynamic';",
        dry_run=False,
    )
    assert r_var["success"] is True
    assert "LABEL = 'dynamic';" in ts_file.read_text(encoding="utf-8")


def test_typescript_ast_decorators_namespace_and_missing_node(tmp_path: Path) -> None:
    """TS AST find_symbols respects include_decorators=False, namespaces, and fails if node is absent."""
    from mcp_win_stdio.explorer.parsers.typescript_parser import TypeScriptSymbolAdapter

    ts_file = tmp_path / "ns.ts"
    ts_file.write_text(
        "namespace Billing {\n"
        "  export class Invoice {\n"
        "    @Tracked()\n"
        "    total(): number {\n"
        "      return 10;\n"
        "    }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )

    res = replace_symbol(
        search_path=str(ts_file),
        symbol_name="total",
        symbol_type="method",
        parent="Billing.Invoice",
        include_decorators=False,
        new_code="total(): number {\n  return 42;\n}",
        dry_run=False,
    )
    assert res["success"] is True
    updated = ts_file.read_text(encoding="utf-8")
    assert "@Tracked()" in updated
    assert "return 42;" in updated

    adapter = TypeScriptSymbolAdapter()
    with patch("mcp_win_stdio.explorer.parsers.typescript_parser.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="unavailable"):
            adapter.find_symbols(updated, ts_file, "total")


def test_typescript_supplementary_unicode_offsets(tmp_path: Path) -> None:
    """Emoji and supplementary Unicode chars before a target never shift TS replacement boundaries."""
    ts_file = tmp_path / "unicode.ts"
    prefix = "// Launch 🚀🎉 and Deseret 𐐷\nexport const BANNER = '🚀 ready 𐐷';\n\n"
    target = "export function compute(x: number): number {\n  return x + 1;\n}"
    suffix = "\n\nexport const AFTER = '✅ done 🚀';\n"
    original = prefix + target + suffix
    ts_file.write_text(original, encoding="utf-8")

    replacement = "export function compute(x: number): number {\n  return x * 2;\n}"
    res = replace_symbol(
        search_path=str(ts_file),
        symbol_name="compute",
        symbol_type="function",
        new_code=replacement,
        dry_run=False,
        expected_count=1,
    )
    assert res["success"] is True
    assert res["files_modified"] == 1
    assert ts_file.read_text(encoding="utf-8") == prefix + replacement + suffix


def test_typescript_nested_declarations_and_no_duplicates(tmp_path: Path) -> None:
    """TS AST traversal descends into function, method, arrow, function-expr, and object-literal bodies."""
    from mcp_win_stdio.explorer.parsers.typescript_parser import TypeScriptSymbolAdapter

    ts_file = tmp_path / "nested.ts"
    source = (
        "export function outer() {\n"
        "  function innerFn(): number {\n"
        "    return 1;\n"
        "  }\n"
        "  return innerFn();\n"
        "}\n"
        "\n"
        "export class Worker {\n"
        "  run() {\n"
        "    const arrowHelper = (n: number): number => {\n"
        "      const innerVal = n + 1;\n"
        "      return innerVal;\n"
        "    };\n"
        "    const exprHelper = function (n: number): number {\n"
        "      const exprVal = n * 2;\n"
        "      return exprVal;\n"
        "    };\n"
        "    return arrowHelper(1) + exprHelper(2);\n"
        "  }\n"
        "}\n"
        "\n"
        "export const config = {\n"
        "  retries: 3,\n"
        "  format(msg: string): string {\n"
        "    const prefix = 'INFO';\n"
        "    return `${prefix}: ${msg}`;\n"
        "  },\n"
        "  nested: {\n"
        "    timeout: 1000,\n"
        "  },\n"
        "};\n"
    )
    ts_file.write_text(source, encoding="utf-8")

    adapter = TypeScriptSymbolAdapter()

    # Verify exact single match (no duplicates) and expected parent chains
    checks = [
        ("innerFn", "function", "outer"),
        ("arrowHelper", "function", "Worker.run"),
        ("innerVal", "variable", "Worker.run.arrowHelper"),
        ("exprHelper", "function", "Worker.run"),
        ("exprVal", "variable", "Worker.run.exprHelper"),
        ("retries", "property", "config"),
        ("format", "method", "config"),
        ("prefix", "variable", "config.format"),
        ("timeout", "property", "config.nested"),
    ]
    for name, sym_type, expected_parent in checks:
        matches = adapter.find_symbols(source, ts_file, name, symbol_type=sym_type)
        assert len(matches) == 1, f"Expected 1 match for {name}, got {matches}"
        assert matches[0].parent == expected_parent

    # End-to-end scoped replacements
    r1 = replace_symbol(
        search_path=str(ts_file),
        symbol_name="innerFn",
        symbol_type="function",
        parent="outer",
        new_code="function innerFn(): number {\n  return 10;\n}",
        dry_run=False,
        expected_count=1,
    )
    assert r1["success"] is True

    r2 = replace_symbol(
        search_path=str(ts_file),
        symbol_name="innerVal",
        symbol_type="variable",
        parent="Worker.run.arrowHelper",
        new_code="const innerVal = n + 99;",
        dry_run=False,
        expected_count=1,
    )
    assert r2["success"] is True

    r3 = replace_symbol(
        search_path=str(ts_file),
        symbol_name="exprVal",
        symbol_type="variable",
        parent="exprHelper",
        new_code="const exprVal = n * 10;",
        dry_run=False,
        expected_count=1,
    )
    assert r3["success"] is True

    r4 = replace_symbol(
        search_path=str(ts_file),
        symbol_name="timeout",
        symbol_type="property",
        parent="config.nested",
        new_code="timeout: 5000",
        dry_run=False,
        expected_count=1,
    )
    assert r4["success"] is True

    r5 = replace_symbol(
        search_path=str(ts_file),
        symbol_name="format",
        symbol_type="method",
        parent="config",
        new_code="format(msg: string): string {\n  const prefix = 'WARN';\n  return `${prefix}: ${msg}`;\n}",
        dry_run=False,
        expected_count=1,
    )
    assert r5["success"] is True

    updated = ts_file.read_text(encoding="utf-8")
    assert "return 10;" in updated
    assert "const innerVal = n + 99;" in updated
    assert "const exprVal = n * 10;" in updated
    assert "timeout: 5000," in updated
    assert "const prefix = 'WARN';" in updated
    assert "retries: 3," in updated


def test_typescript_loop_initializers_and_no_duplicates(tmp_path: Path) -> None:
    """TS AST traversal discovers variable declarations in for, for...of, and for...in initializers."""
    from mcp_win_stdio.explorer.parsers.typescript_parser import TypeScriptSymbolAdapter

    ts_file = tmp_path / "loops.ts"
    source = (
        "export function process(items: string[], record: Record<string, number>) {\n"
        "  for (let counter = 0; counter < 10; counter++) {\n"
        "    if (counter === 5) {\n"
        "      const hit = counter;\n"
        "      console.log(hit);\n"
        "    }\n"
        "  }\n"
        "  for (const item of items) {\n"
        "    console.log(item);\n"
        "  }\n"
        "  for (const key in record) {\n"
        "    console.log(key);\n"
        "  }\n"
        "}\n"
    )
    ts_file.write_text(source, encoding="utf-8")

    adapter = TypeScriptSymbolAdapter()
    for name in ("counter", "hit", "item", "key"):
        matches = adapter.find_symbols(source, ts_file, name, symbol_type="variable")
        assert len(matches) == 1, f"Expected 1 match for {name}, got {matches}"
        assert matches[0].parent == "process"

    r_for = replace_symbol(
        search_path=str(ts_file),
        symbol_name="counter",
        symbol_type="variable",
        parent="process",
        new_code="let counter = 1",
        dry_run=False,
        expected_count=1,
    )
    assert r_for["success"] is True

    r_of = replace_symbol(
        search_path=str(ts_file),
        symbol_name="item",
        symbol_type="variable",
        parent="process",
        new_code="let item",
        dry_run=False,
        expected_count=1,
    )
    assert r_of["success"] is True

    r_in = replace_symbol(
        search_path=str(ts_file),
        symbol_name="key",
        symbol_type="variable",
        parent="process",
        new_code="let key",
        dry_run=False,
        expected_count=1,
    )
    assert r_in["success"] is True

    updated = ts_file.read_text(encoding="utf-8")
    assert "for (let counter = 1; counter < 10; counter++)" in updated
    assert "for (let item of items)" in updated
    assert "for (let key in record)" in updated
