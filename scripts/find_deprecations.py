"""General deprecation and warning scanner for mcp-win-stdio.

Combines three checks in one command:
1. AST scan for deprecated Python patterns and typing overloads across src/, packages/, tests/.
2. Ruff warning summary (--select UP,RUF,B) for Python 3.11+ upgrades and modern typing hints.
3. Runtime import warning capture across core + all 11 child servers (warnings.simplefilter('always')).
4. Automatic hook for installed type checkers (pyrefly, basedpyright, pyright, mypy) when on PATH.

Usage:
    uv run python scripts/find_deprecations.py
    uv run python scripts/find_deprecations.py --paths src packages tests
    uv run python scripts/find_deprecations.py --no-ruff --no-runtime
"""

from __future__ import annotations

import argparse
import ast
import shutil
import subprocess
import warnings
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CHILD_MODULES = [
    "arch",
    "db",
    "excel",
    "excel_db",
    "explorer",
    "git",
    "rag",
    "ssh",
    "terminal",
    "tsc",
    "word",
]

DEPRECATED_IMPORTS = {
    "pkg_resources": "Use importlib.metadata instead of pkg_resources",
    "distutils": "Removed in Python 3.12+; use setuptools/packaging/sysconfig",
    "imp": "Removed in Python 3.12+; use importlib",
    "cgi": "Removed in Python 3.13+",
    "cgitb": "Removed in Python 3.13+",
    "telnetlib": "Removed in Python 3.13+",
    "imghdr": "Removed in Python 3.13+",
    "sndhdr": "Removed in Python 3.13+",
    "pipes": "Removed in Python 3.13+; use shlex",
}

DEPRECATED_ATTR_CALLS = {
    ("datetime", "utcnow"): "Use datetime.now(timezone.utc) instead of datetime.utcnow()",
    ("datetime", "utcfromtimestamp"): "Use datetime.fromtimestamp(ts, timezone.utc)",
    ("asyncio", "get_event_loop"): "Use asyncio.get_running_loop() or asyncio.run() when possible",
    ("codecs", "open"): "Use built-in open(..., encoding=...) instead of codecs.open()",
    ("os", "popen"): "Use subprocess.run/Popen instead of os.popen()",
    ("locale", "getdefaultlocale"): "Deprecated in Python 3.11+; use locale.getlocale()",
    ("ssl", "wrap_socket"): "Removed in Python 3.12+; use SSLContext.wrap_socket()",
}

DEPRECATED_TYPING_NAMES = {
    "ByteString": "Deprecated in Python 3.12+; use collections.abc.Buffer or bytes | bytearray | memoryview",
    "Text": "Legacy alias for str; use str",
}

DEPRECATED_ASSERT_METHODS = {
    "assertEquals",
    "assertNotEquals",
    "assertAlmostEquals",
    "assertNotAlmostEquals",
    "assertRegexpMatches",
    "assertNotRegexpMatches",
    "assertRaisesRegexp",
    "failUnless",
    "failUnlessEqual",
    "failIf",
    "failIfEqual",
}


def _decorator_name(dec: ast.expr) -> str | None:
    if isinstance(dec, ast.Name):
        return dec.id
    if isinstance(dec, ast.Attribute):
        return dec.attr
    return None


def _return_root_name(node: ast.expr | None) -> str | None:
    if node is None:
        return None
    if isinstance(node, ast.Subscript):
        return _return_root_name(node.value)
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.split("[", 1)[0].strip().rsplit(".", 1)[-1]
    return None


def scan_ast_file(path: Path) -> list[tuple[int, str, str]]:
    """Return list of (lineno, category, message)."""
    try:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(path))
    except (OSError, SyntaxError) as exc:
        return [(0, "syntax/io", str(exc))]

    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        # 1. Deprecated @contextmanager / @asynccontextmanager return annotations
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            decs = {_decorator_name(d) for d in node.decorator_list}
            ret = _return_root_name(node.returns)
            if "contextmanager" in decs and ret == "Iterator":
                hits.append((node.lineno, "contextmanager-return", f"def {node.name}(): -> Iterator[...] (use Generator[...])"))
            elif "asynccontextmanager" in decs and ret == "AsyncIterator":
                hits.append((node.lineno, "asynccontextmanager-return", f"def {node.name}(): -> AsyncIterator[...] (use AsyncGenerator[...])"))

        # 2. Deprecated module imports
        elif isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                if top in DEPRECATED_IMPORTS:
                    hits.append((node.lineno, "deprecated-import", f"import {alias.name}: {DEPRECATED_IMPORTS[top]}"))
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if top in DEPRECATED_IMPORTS:
                hits.append((node.lineno, "deprecated-import", f"from {node.module} import ...: {DEPRECATED_IMPORTS[top]}"))
            if node.module == "typing":
                for alias in node.names:
                    if alias.name in DEPRECATED_TYPING_NAMES:
                        hits.append((node.lineno, "deprecated-typing", f"typing.{alias.name}: {DEPRECATED_TYPING_NAMES[alias.name]}"))

        # 3. Deprecated attribute calls (datetime.utcnow, etc.)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            attr = node.func.attr
            if attr in DEPRECATED_ASSERT_METHODS:
                hits.append((node.lineno, "deprecated-unittest", f"self.{attr}() is deprecated/removed in Python 3.12+"))
            if isinstance(node.func.value, ast.Name):
                key = (node.func.value.id, attr)
                if key in DEPRECATED_ATTR_CALLS:
                    hits.append((node.lineno, "deprecated-call", f"{key[0]}.{key[1]}(): {DEPRECATED_ATTR_CALLS[key]}"))
            if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "datetime" and attr in ("utcnow", "utcfromtimestamp"):
                hits.append((node.lineno, "deprecated-call", f"datetime.{attr}(): {DEPRECATED_ATTR_CALLS[('datetime', attr)]}"))

        # 4. Explicit DeprecationWarning / FutureWarning / PendingDeprecationWarning references
        elif isinstance(node, ast.Name) and node.id in ("DeprecationWarning", "PendingDeprecationWarning", "FutureWarning"):
            hits.append((node.lineno, "warning-emission", f"References {node.id}"))

    return hits


def run_ast_scan(paths: list[str]) -> int:
    print("=== 1. AST Deprecation Scan ===")
    total = 0
    counts: Counter[str] = Counter()
    for raw in paths:
        target = (ROOT / raw).resolve() if not Path(raw).is_absolute() else Path(raw)
        py_files = [target] if target.is_file() else sorted(target.rglob("*.py"))
        for py_file in py_files:
            if "__pycache__" in py_file.parts:
                continue
            hits = scan_ast_file(py_file)
            if not hits:
                continue
            rel = py_file.relative_to(ROOT) if py_file.is_relative_to(ROOT) else py_file
            for lineno, cat, msg in sorted(hits):
                print(f"  {rel}:{lineno}: [{cat}] {msg}")
                counts[cat] += 1
                total += 1
    if total == 0:
        print("  [OK] No AST deprecation findings.")
    else:
        summary = ", ".join(f"{k}={v}" for k, v in counts.most_common())
        print(f"  Summary: {total} finding(s) ({summary})")
    return total


def run_ruff_scan(paths: list[str]) -> int:
    print("\n=== 2. Ruff Warning Scan (select: UP,RUF,B) ===")
    ruff = shutil.which("ruff")
    if not ruff:
        print("  [SKIP] ruff not found on PATH.")
        return 0
    cmd = [ruff, "check", "--select", "UP,RUF,B", "--output-format", "concise", "--statistics", *paths]
    res = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, check=False)
    output = (res.stdout or res.stderr).strip()
    if not output or "All checks passed!" in output:
        print("  [OK] No Ruff UP/RUF/B findings.")
        return 0
    for line in output.splitlines():
        print(f"  {line}")
    return 1 if res.returncode != 0 else 0


def run_runtime_warnings() -> int:
    print("\n=== 3. Runtime Import Warnings (warnings=always) ===")
    captured: list[warnings.WarningMessage] = []
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        modules = ["mcp_win_stdio.cli", "mcp_win_stdio.server.server"] + [
            f"mcp_win_stdio.{m}.server" for m in CHILD_MODULES
        ]
        for mod in modules:
            try:
                __import__(mod, fromlist=["*"])
            except Exception as exc:
                print(f"  [ERROR] Failed to import {mod}: {exc}")
        captured.extend(caught)

    dep_warnings = [
        w for w in captured if issubclass(w.category, (DeprecationWarning, PendingDeprecationWarning, FutureWarning))
    ]
    if not dep_warnings:
        print(f"  [OK] 0 runtime deprecation/future warnings (total warnings seen: {len(captured)}).")
        return 0

    seen: set[tuple[str, str, int, str]] = set()
    for w in dep_warnings:
        key = (w.category.__name__, w.filename, w.lineno, str(w.message))
        if key in seen:
            continue
        seen.add(key)
        src = w.filename
        try:
            src = str(Path(w.filename).relative_to(ROOT))
        except ValueError:
            pass
        print(f"  {src}:{w.lineno}: [{w.category.__name__}] {w.message}")
    print(f"  Summary: {len(seen)} unique runtime warning(s) ({len(dep_warnings)} total emitted).")
    return len(seen)


def run_type_checker(paths: list[str]) -> int:
    print("\n=== 4. Type Checker Deprecation Hook ===")
    for tool in ("pyrefly", "basedpyright", "pyright", "mypy"):
        exe = shutil.which(tool)
        if not exe:
            continue
        print(f"  Running {tool}...")
        res = subprocess.run([exe, *paths], cwd=ROOT, capture_output=True, text=True, check=False)
        lines = [
            ln for ln in (res.stdout + "\n" + res.stderr).splitlines()
            if "deprecated" in ln.lower() or "warning" in ln.lower()
        ]
        if not lines:
            print(f"  [OK] {tool} reported no deprecation/warning lines.")
            return 0
        for ln in lines[:100]:
            print(f"  {ln}")
        if len(lines) > 100:
            print(f"  ... ({len(lines) - 100} more lines truncated)")
        return len(lines)
    print("  [SKIP] No type checker installed on PATH (pyrefly/basedpyright/pyright/mypy).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paths", nargs="+", default=["src", "packages", "tests"])
    parser.add_argument("--no-ruff", action="store_true")
    parser.add_argument("--no-runtime", action="store_true")
    parser.add_argument("--no-typecheck", action="store_true")
    args = parser.parse_args()

    ast_count = run_ast_scan(args.paths)
    ruff_flag = 0 if args.no_ruff else run_ruff_scan(args.paths)
    rt_count = 0 if args.no_runtime else run_runtime_warnings()
    tc_count = 0 if args.no_typecheck else run_type_checker(args.paths)

    print("\n=== Overall ===")
    print(f"AST={ast_count}, Ruff={('findings' if ruff_flag else 'clean/skipped')}, Runtime={rt_count}, TypeChecker={tc_count}")
    return 1 if (ast_count or ruff_flag or rt_count or tc_count) else 0


if __name__ == "__main__":
    raise SystemExit(main())
