"""Shared project-aware code intelligence and refactoring services for Explorer."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from .atomic_write import check_write_mode
from .diff import make_unified_diff
from .path_guard import check_explorer_path, validate_explorer_path
from .transaction import apply_file_writes_transactionally, rollback_moves

PYTHON_EXTS = {".py", ".pyi"}
TS_JS_EXTS = {".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"}
SOURCE_EXTS = PYTHON_EXTS | TS_JS_EXTS
DEFAULT_IGNORE_DIRS = {
    ".git",
    "node_modules",
    ".next",
    "__pycache__",
    ".pytest_cache",
    ".venv",
    "venv",
    "dist",
    "build",
    ".mypy_cache",
    ".ruff_cache",
    "coverage",
}

_TS_STATIC_IMPORT_RE = re.compile(
    r"""(?P<prefix>\b(?:import|export)\s+(?:type\s+)?(?:[\s\S]*?\s+from\s+)?|\brequire\s*\(\s*)(?P<quote>['"])(?P<spec>[^'"]+)(?P=quote)""",
    re.MULTILINE,
)
_TS_DYNAMIC_IMPORT_RE = re.compile(r"""\bimport\s*\(\s*(?P<expr>[^)]+?)\s*\)""")
_TS_SIMPLE_SPEC_RE = re.compile(r"""^['"]([^'"]+)['"]$""")


def detect_language(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in PYTHON_EXTS:
        return "python"
    if ext in {".ts", ".tsx", ".mts", ".cts"}:
        return "typescript"
    if ext in {".js", ".jsx", ".mjs", ".cjs"}:
        return "javascript"
    return "other"


def _iter_project_files(
    root: Path,
    extensions: Optional[Set[str]] = None,
    max_files: int = 1000,
) -> List[Path]:
    exts = extensions if extensions is not None else SOURCE_EXTS
    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in sorted(dirnames) if d not in DEFAULT_IGNORE_DIRS]
        for fname in sorted(filenames):
            p = Path(dirpath) / fname
            if not exts or p.suffix.lower() in exts:
                files.append(p)
                if len(files) >= max_files:
                    return files
    return files


def _read_text(path: Path) -> Tuple[str, str]:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace"), "latin-1"


def _load_tsconfig_paths(project_root: Path, tsconfig_path: Optional[str] = None) -> Tuple[Path, Dict[str, List[str]]]:
    cfg_file = Path(tsconfig_path).resolve() if tsconfig_path else (project_root / "tsconfig.json")
    if not cfg_file.exists() or not cfg_file.is_file():
        return project_root, {}
    try:
        raw = cfg_file.read_text(encoding="utf-8")
        # Strip simple line comments for JSONC tsconfig files
        cleaned = re.sub(r"//.*", "", raw)
        data = json.loads(cleaned)
    except Exception:
        return project_root, {}
    compiler_opts = data.get("compilerOptions") or {}
    base_url_str = compiler_opts.get("baseUrl") or "."
    base_dir = (cfg_file.parent / base_url_str).resolve()
    raw_paths = compiler_opts.get("paths") or {}
    return base_dir, raw_paths if isinstance(raw_paths, dict) else {}


def _resolve_ts_candidate(base: Path) -> Optional[Path]:
    if base.is_file():
        return base.resolve()
    for ext in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"):
        cand = base.with_name(base.name + ext) if base.suffix else base.with_suffix(ext)
        if cand.is_file():
            return cand.resolve()
    if base.is_dir():
        for ext in (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"):
            idx = base / f"index{ext}"
            if idx.is_file():
                return idx.resolve()
    return None


def _resolve_ts_import(
    source_file: Path,
    specifier: str,
    project_root: Path,
    ts_base_dir: Path,
    ts_paths: Dict[str, List[str]],
) -> Optional[Path]:
    if specifier.startswith("."):
        return _resolve_ts_candidate((source_file.parent / specifier).resolve())
    for pattern, targets in ts_paths.items():
        if pattern.endswith("/*") and specifier.startswith(pattern[:-1]):
            wildcard = specifier[len(pattern) - 1 :]
            for tgt in targets:
                if tgt.endswith("/*"):
                    resolved = _resolve_ts_candidate((ts_base_dir / (tgt[:-1] + wildcard)).resolve())
                    if resolved:
                        return resolved
        elif specifier == pattern:
            for tgt in targets:
                resolved = _resolve_ts_candidate((ts_base_dir / tgt).resolve())
                if resolved:
                    return resolved
    return None


def _resolve_python_import(
    source_file: Path,
    module: Optional[str],
    level: int,
    project_root: Path,
) -> Optional[Path]:
    if level > 0:
        base = source_file.parent
        for _ in range(level - 1):
            base = base.parent
        parts = module.split(".") if module else []
        target = base.joinpath(*parts)
    else:
        if not module:
            return None
        parts = module.split(".")
        target = project_root.joinpath(*parts)
        if not target.with_suffix(".py").is_file() and not (target / "__init__.py").is_file():
            src_alt = (project_root / "src").joinpath(*parts)
            if src_alt.with_suffix(".py").is_file() or (src_alt / "__init__.py").is_file():
                target = src_alt
    py_file = target.with_suffix(".py")
    if py_file.is_file():
        return py_file.resolve()
    init_file = target / "__init__.py"
    if init_file.is_file():
        return init_file.resolve()
    return None


@dataclass
class ImportRecord:
    specifier: str
    resolved_path: Optional[Path]
    line: int
    kind: str  # "static" | "dynamic"
    dynamic: bool = False
    span: Optional[Tuple[int, int]] = None  # byte/char span for specifier string in TS/JS


def extract_file_imports(
    file_path: Path,
    project_root: Path,
    ts_base_dir: Optional[Path] = None,
    ts_paths: Optional[Dict[str, List[str]]] = None,
) -> List[ImportRecord]:
    lang = detect_language(file_path)
    text, _ = _read_text(file_path)
    records: List[ImportRecord] = []

    if lang == "python":
        try:
            tree = ast.parse(text, filename=str(file_path))
        except SyntaxError:
            return records
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    resolved = _resolve_python_import(file_path, alias.name, 0, project_root)
                    records.append(ImportRecord(alias.name, resolved, node.lineno, "static"))
            elif isinstance(node, ast.ImportFrom):
                spec = ("." * node.level) + (node.module or "")
                resolved = _resolve_python_import(file_path, node.module, node.level, project_root)
                records.append(ImportRecord(spec, resolved, node.lineno, "static"))
            elif isinstance(node, ast.Call):
                if (isinstance(node.func, ast.Name) and node.func.id == "__import__") or (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "import_module"
                ):
                    records.append(ImportRecord("<dynamic>", None, node.lineno, "dynamic", dynamic=True))
    elif lang in ("typescript", "javascript"):
        if ts_base_dir is None or ts_paths is None:
            ts_base_dir, ts_paths = _load_tsconfig_paths(project_root)
        for m in _TS_STATIC_IMPORT_RE.finditer(text):
            spec = m.group("spec")
            line = text.count("\n", 0, m.start()) + 1
            resolved = _resolve_ts_import(file_path, spec, project_root, ts_base_dir, ts_paths)
            records.append(ImportRecord(spec, resolved, line, "static", span=m.span("spec")))
        for m in _TS_DYNAMIC_IMPORT_RE.finditer(text):
            expr = m.group("expr").strip()
            line = text.count("\n", 0, m.start()) + 1
            sm = _TS_SIMPLE_SPEC_RE.match(expr)
            if sm:
                spec = sm.group(1)
                resolved = _resolve_ts_import(file_path, spec, project_root, ts_base_dir, ts_paths)
                records.append(ImportRecord(spec, resolved, line, "dynamic", dynamic=False))
            else:
                records.append(ImportRecord(expr, None, line, "dynamic", dynamic=True))
    return records


def execute_get_imports(
    file_path: str,
    project_root: Optional[str] = None,
    tsconfig_path: Optional[str] = None,
) -> Dict[str, Any]:
    root_resolved: Optional[Path] = None
    if project_root:
        root_resolved, root_err = check_explorer_path(project_root, label="project_root")
        if root_err or root_resolved is None:
            return root_err or {"error": "Invalid project_root."}
    fp, fp_err = check_explorer_path(
        file_path,
        project_root=root_resolved,
        label="file_path",
    )
    if fp_err or fp is None:
        return fp_err or {"error": "Invalid file_path."}
    if not fp.is_file():
        return {"error": f"File not found: {fp}"}
    root = root_resolved if root_resolved is not None else fp.parent
    if tsconfig_path:
        _, ts_err = check_explorer_path(tsconfig_path, project_root=root, label="tsconfig_path")
        if ts_err:
            return ts_err
    ts_base, ts_paths = _load_tsconfig_paths(root, tsconfig_path)
    records = extract_file_imports(fp, root, ts_base, ts_paths)
    return {
        "file": str(fp),
        "language": detect_language(fp),
        "count": len(records),
        "imports": [
            {
                "specifier": r.specifier,
                "resolved_path": str(r.resolved_path) if r.resolved_path else None,
                "line": r.line,
                "kind": r.kind,
                "dynamic": r.dynamic,
            }
            for r in records
        ],
    }


def execute_get_dependents(
    target_path: str,
    project_root: str,
    tsconfig_path: Optional[str] = None,
    max_files: int = 1000,
) -> Dict[str, Any]:
    root, root_err = check_explorer_path(project_root, label="project_root")
    if root_err or root is None:
        return root_err or {"error": "Invalid project_root."}
    target, tgt_err = check_explorer_path(target_path, project_root=root, label="target_path")
    if tgt_err or target is None:
        return tgt_err or {"error": "Invalid target_path."}
    if not target.exists():
        return {"error": f"Target path not found: {target}"}
    if not root.is_dir():
        return {"error": f"Project root is not a directory: {root}"}
    if tsconfig_path:
        _, ts_err = check_explorer_path(tsconfig_path, project_root=root, label="tsconfig_path")
        if ts_err:
            return ts_err
    ts_base, ts_paths = _load_tsconfig_paths(root, tsconfig_path)
    dependents: List[Dict[str, Any]] = []
    target_is_dir = target.is_dir()

    for f in _iter_project_files(root, max_files=max_files):
        if f.resolve() == target:
            continue
        for rec in extract_file_imports(f, root, ts_base, ts_paths):
            if rec.resolved_path is None:
                continue
            rp = rec.resolved_path.resolve()
            if rp == target or (target_is_dir and target in rp.parents):
                dependents.append({
                    "file": str(f),
                    "line": rec.line,
                    "specifier": rec.specifier,
                    "resolved_path": str(rp),
                    "kind": rec.kind,
                })
    return {
        "target": str(target),
        "project_root": str(root),
        "count": len(dependents),
        "dependents": dependents,
    }


def execute_find_references(
    symbol_name: str,
    search_path: str,
    max_files: int = 500,
    max_results: int = 200,
) -> Dict[str, Any]:
    if not symbol_name or not re.match(r"^[A-Za-z_]\w*$", symbol_name):
        return {"error": f"Invalid symbol identifier: {symbol_name!r}"}
    root, root_err = check_explorer_path(search_path, label="search_path")
    if root_err or root is None:
        return root_err or {"error": "Invalid search_path."}
    if not root.exists():
        return {"error": f"Path not found: {root}"}
    files = [root] if root.is_file() else _iter_project_files(root, max_files=max_files)
    word_re = re.compile(rf"\b{re.escape(symbol_name)}\b")
    matches: List[Dict[str, Any]] = []

    for f in files:
        lang = detect_language(f)
        text, _ = _read_text(f)
        if lang == "python":
            try:
                tree = ast.parse(text, filename=str(f))
            except SyntaxError:
                tree = None
            if tree is not None:
                lines = text.splitlines()
                for node in ast.walk(tree):
                    hit_line: Optional[int] = None
                    kind: Optional[str] = None
                    if isinstance(node, ast.Name) and node.id == symbol_name:
                        hit_line, kind = node.lineno, "name"
                    elif isinstance(node, ast.Attribute) and node.attr == symbol_name:
                        hit_line, kind = node.lineno, "attribute"
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == symbol_name:
                        hit_line, kind = node.lineno, "definition"
                    elif isinstance(node, ast.alias) and (node.name == symbol_name or node.asname == symbol_name):
                        hit_line, kind = node.lineno, "import"
                    if hit_line is not None and 1 <= hit_line <= len(lines):
                        matches.append({
                            "file": str(f),
                            "line": hit_line,
                            "kind": kind,
                            "language": "python",
                            "snippet": lines[hit_line - 1].strip(),
                        })
                        if len(matches) >= max_results:
                            return {"symbol": symbol_name, "count": len(matches), "truncated": True, "references": matches}
                continue
        for idx, line in enumerate(text.splitlines(), start=1):
            if word_re.search(line):
                matches.append({
                    "file": str(f),
                    "line": idx,
                    "kind": "identifier",
                    "language": lang,
                    "snippet": line.strip(),
                })
                if len(matches) >= max_results:
                    return {"symbol": symbol_name, "count": len(matches), "truncated": True, "references": matches}

    return {"symbol": symbol_name, "count": len(matches), "truncated": False, "references": matches}


def execute_edit_files(
    edits: Sequence[Dict[str, Any]],
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Apply multiple targeted text edits atomically across one or more files.

    Each item in ``edits`` must contain:
      - ``file_path`` (or ``path``)
      - ``target`` (exact existing text to match)
      - ``replacement`` (new text)
      - optional ``expected_count`` (defaults to 1)
    """
    if not edits:
        return {"error": True, "message": "'edits' must be a non-empty list."}
    if not dry_run:
        denied = check_write_mode()
        if denied:
            return denied

    by_file: Dict[Path, List[Dict[str, Any]]] = {}
    for idx, item in enumerate(edits):
        raw_path = item.get("file_path") or item.get("path")
        if not raw_path or "target" not in item or "replacement" not in item:
            return {"error": True, "message": f"Edit {idx} requires 'file_path', 'target', and 'replacement'."}
        p, p_err = check_explorer_path(str(raw_path), label=f"edit[{idx}].file_path")
        if p_err or p is None:
            return p_err or {"error": True, "message": f"Invalid path for edit {idx}."}
        if not p.is_file():
            return {"error": True, "message": f"File not found for edit {idx}: {p}"}
        by_file.setdefault(p, []).append(item)

    planned_writes: Dict[Path, Tuple[str, str]] = {}
    diffs: List[Dict[str, Any]] = []
    for p, file_edits in by_file.items():
        original, enc = _read_text(p)
        updated = original
        for item in file_edits:
            target = str(item["target"])
            replacement = str(item["replacement"])
            expected = item.get("expected_count", 1)
            found = updated.count(target)
            if expected is not None and found != expected:
                return {
                    "error": True,
                    "message": f"Edit target in '{p}' matched {found} time(s), expected {expected}.",
                }
            if found == 0:
                return {"error": True, "message": f"Edit target not found in '{p}'."}
            updated = updated.replace(target, replacement)
        planned_writes[p] = (updated, enc)
        diffs.append({
            "file": str(p),
            "edits_applied": len(file_edits),
            "diff": make_unified_diff(original, updated, p),
        })

    if not dry_run:
        err = apply_file_writes_transactionally(planned_writes)
        if err:
            return {"error": True, "message": err}

    return {
        "success": True,
        "dry_run": dry_run,
        "files_changed": len(planned_writes),
        "total_edits": len(edits),
        "changes": diffs,
    }


def _relative_ts_spec(from_file: Path, to_file: Path, preserve_ext: str) -> str:
    rel = Path(os.path.relpath(to_file, start=from_file.parent)).as_posix()
    if not preserve_ext:
        for ext in (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"):
            if rel.endswith(ext):
                rel = rel[: -len(ext)]
                break
        if rel.endswith("/index"):
            rel = rel[: -len("/index")]
    if not rel.startswith("."):
        rel = "./" + rel
    return rel


def execute_move_path(
    source: str,
    destination: str,
    project_root: Optional[str] = None,
    update_imports: bool = True,
    dry_run: bool = True,
    tsconfig_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Move/rename a file or directory and update relative/package imports safely."""
    root_resolved: Optional[Path] = None
    if project_root:
        root_resolved, root_err = check_explorer_path(project_root, label="project_root")
        if root_err or root_resolved is None:
            return root_err or {"error": True, "message": "Invalid project_root."}
    src, src_err = check_explorer_path(
        source,
        project_root=root_resolved,
        reject_reparse_target=True,
        disallow_root_itself=True,
        label="source",
    )
    if src_err or src is None:
        return src_err or {"error": True, "message": "Invalid source path."}
    dst, dst_err = check_explorer_path(
        destination,
        project_root=root_resolved,
        allow_nonexistent=True,
        reject_reparse_target=True,
        disallow_root_itself=True,
        label="destination",
    )
    if dst_err or dst is None:
        return dst_err or {"error": True, "message": "Invalid destination path."}
    if not src.exists():
        return {"error": True, "message": f"Source path not found: {src}"}
    if dst.exists():
        return {"error": True, "message": f"Destination already exists (collision): {dst}"}
    if not dry_run:
        denied = check_write_mode()
        if denied:
            return denied

    root = root_resolved if root_resolved is not None else src.parent
    if tsconfig_path:
        _, ts_err = check_explorer_path(tsconfig_path, project_root=root, label="tsconfig_path")
        if ts_err:
            return ts_err
    ts_base, ts_paths = _load_tsconfig_paths(root, tsconfig_path)
    src_is_dir = src.is_dir()

    def _mapped_path(p: Path) -> Path:
        rp = p.resolve()
        if rp == src:
            return dst
        if src_is_dir and src in rp.parents:
            return dst / rp.relative_to(src)
        return rp

    updated_files: Dict[Path, Tuple[str, str]] = {}
    diff_reports: List[Dict[str, Any]] = []
    unresolved_dynamic: List[Dict[str, Any]] = []
    updated_refs: List[Dict[str, Any]] = []

    if update_imports:
        for f in _iter_project_files(root):
            f_res = f.resolve()
            lang = detect_language(f_res)
            if lang not in ("typescript", "javascript"):
                continue
            orig_text, enc = _read_text(f_res)
            new_from = _mapped_path(f_res)
            records = extract_file_imports(f_res, root, ts_base, ts_paths)
            replacements: List[Tuple[int, int, str, str, int]] = []
            for rec in records:
                if rec.dynamic:
                    unresolved_dynamic.append({"file": str(f_res), "line": rec.line, "expression": rec.specifier})
                    continue
                if rec.resolved_path is None or rec.span is None:
                    continue
                old_target = rec.resolved_path.resolve()
                new_target = _mapped_path(old_target)
                if new_target == old_target and new_from == f_res:
                    continue
                if not rec.specifier.startswith("."):
                    continue
                keep_ext = Path(rec.specifier).suffix if Path(rec.specifier).suffix in TS_JS_EXTS else ""
                new_spec = _relative_ts_spec(new_from, new_target, keep_ext)
                if new_spec != rec.specifier:
                    replacements.append((rec.span[0], rec.span[1], new_spec, rec.specifier, rec.line))
            if replacements:
                updated = orig_text
                for start, end, new_spec, old_spec, line in sorted(replacements, key=lambda x: x[0], reverse=True):
                    updated = updated[:start] + new_spec + updated[end:]
                    updated_refs.append({
                        "file": str(new_from),
                        "line": line,
                        "old_specifier": old_spec,
                        "new_specifier": new_spec,
                    })
                target_write_path = new_from
                updated_files[target_write_path] = (updated, enc)
                diff_reports.append({
                    "file": str(f_res),
                    "target_file": str(target_write_path),
                    "diff": make_unified_diff(orig_text, updated, f_res),
                })

    if not dry_run:
        moved: List[Tuple[Path, Path]] = []
        try:
            # Re-verify source and destination immediately before mutating filesystem
            validate_explorer_path(
                source,
                project_root=root_resolved,
                reject_reparse_target=True,
                disallow_root_itself=True,
                label="source",
            )
            validate_explorer_path(
                destination,
                project_root=root_resolved,
                allow_nonexistent=True,
                reject_reparse_target=True,
                disallow_root_itself=True,
                label="destination",
            )
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved.append((src, dst))
        except Exception as exc:
            return {"error": True, "message": f"Move failed: {exc}"}
        if updated_files:
            err = apply_file_writes_transactionally(updated_files)
            if err:
                rollback_moves(moved)
                return {"error": True, "message": err}

    return {
        "success": True,
        "dry_run": dry_run,
        "source": str(src),
        "destination": str(dst),
        "updated_references": updated_refs,
        "unresolved_dynamic_imports": unresolved_dynamic,
        "files_with_import_updates": len(diff_reports),
        "diffs": diff_reports,
    }


def execute_delete_path(
    target_path: str,
    project_root: Optional[str] = None,
    force: bool = False,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Delete a file or directory with optional dependency/reference safety checks."""
    root_resolved: Optional[Path] = None
    if project_root:
        root_resolved, root_err = check_explorer_path(project_root, label="project_root")
        if root_err or root_resolved is None:
            return root_err or {"error": True, "message": "Invalid project_root."}
    target, tgt_err = check_explorer_path(
        target_path,
        project_root=root_resolved,
        reject_reparse_target=True,
        disallow_root_itself=True,
        label="target_path",
    )
    if tgt_err or target is None:
        return tgt_err or {"error": True, "message": "Invalid target_path."}
    if not target.exists():
        return {"error": True, "message": f"Path not found: {target}"}
    if not dry_run:
        denied = check_write_mode()
        if denied:
            return denied

    dependents: List[Dict[str, Any]] = []
    if root_resolved is not None:
        dep_res = execute_get_dependents(str(target), str(root_resolved))
        dependents = dep_res.get("dependents", [])

    if dependents and not force:
        return {
            "error": True,
            "blocked": True,
            "message": f"Deletion blocked: {len(dependents)} reference(s) still point to '{target}'. Pass force=True to delete anyway.",
            "dependents": dependents,
        }

    if not dry_run:
        # Re-verify target containment immediately before deletion
        validate_explorer_path(
            target_path,
            project_root=root_resolved,
            reject_reparse_target=True,
            disallow_root_itself=True,
            label="target_path",
        )
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()

    return {
        "success": True,
        "dry_run": dry_run,
        "deleted": str(target),
        "dependents_found": len(dependents),
        "dependents": dependents,
    }


def execute_rename_symbol(
    symbol_name: str,
    new_name: str,
    search_path: str,
    dry_run: bool = True,
    max_files: int = 500,
) -> Dict[str, Any]:
    """Rename a symbol identifier across files atomically with unified diffs."""
    if not re.match(r"^[A-Za-z_]\w*$", symbol_name) or not re.match(r"^[A-Za-z_]\w*$", new_name):
        return {"error": True, "message": "Both 'symbol_name' and 'new_name' must be valid identifiers."}
    if not dry_run:
        denied = check_write_mode()
        if denied:
            return denied

    root, root_err = check_explorer_path(search_path, label="search_path")
    if root_err or root is None:
        return root_err or {"error": "Invalid search_path."}
    if not root.exists():
        return {"error": True, "message": f"Path not found: {root}"}
    files = [root] if root.is_file() else _iter_project_files(root, max_files=max_files)
    word_re = re.compile(rf"\b{re.escape(symbol_name)}\b")
    writes: Dict[Path, Tuple[str, str]] = {}
    changes: List[Dict[str, Any]] = []
    total_replacements = 0

    for f in files:
        original, enc = _read_text(f)
        updated, count = word_re.subn(new_name, original)
        if count > 0:
            writes[f] = (updated, enc)
            total_replacements += count
            changes.append({
                "file": str(f),
                "replacements": count,
                "diff": make_unified_diff(original, updated, f),
            })

    if not dry_run and writes:
        err = apply_file_writes_transactionally(writes)
        if err:
            return {"error": True, "message": err}

    return {
        "success": True,
        "dry_run": dry_run,
        "old_name": symbol_name,
        "new_name": new_name,
        "files_changed": len(writes),
        "total_replacements": total_replacements,
        "changes": changes,
    }
