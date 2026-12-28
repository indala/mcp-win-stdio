"""
Extract real, in-depth documentation (purpose, description, parameters, types, defaults)
directly from Python @mcp.tool() docstrings across packages/ using AST (no imports, no side effects).
Merges into website/src/data/generated/capabilities.json and dynamically reads version from pyproject.toml.
"""

import ast
import json
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PACKAGES_DIR = REPO_ROOT / "packages"
PYPROJECT_PATH = REPO_ROOT / "pyproject.toml"
OUT_DIR = Path(__file__).resolve().parents[1] / "src" / "data" / "generated"
OUT_CAPABILITIES = OUT_DIR / "capabilities.json"
OUT_CATALOG = OUT_DIR / "tools-catalog.json"
OUT_RELEASE = OUT_DIR / "release.json"


def read_pyproject_version() -> str:
    if not PYPROJECT_PATH.exists():
        return "0.0.0"
    text = PYPROJECT_PATH.read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', text, flags=re.MULTILINE)
    return m.group(1).strip() if m else "0.0.0"


def parse_docstring(doc: str) -> tuple[str, str, dict[str, str]]:
    """Return (summary, full_description, param_docs)."""
    if not doc:
        return ("", "", {})
    lines = doc.strip().splitlines()
    summary_lines: list[str] = []
    body_lines: list[str] = []
    param_docs: dict[str, str] = {}

    section = "summary"
    current_param: str | None = None

    for raw in lines:
        stripped = raw.strip()
        if re.match(r"^(Args|Arguments|Parameters)\s*:\s*$", stripped, flags=re.I):
            section = "args"
            current_param = None
            continue
        if re.match(r"^(Returns|Raises|Examples|Note|Notes)\s*:\s*$", stripped, flags=re.I):
            section = "other"
            current_param = None
            continue

        if section == "summary":
            if not stripped:
                if summary_lines:
                    section = "body"
            else:
                summary_lines.append(stripped)
        elif section == "body":
            if stripped:
                body_lines.append(stripped)
            elif body_lines and body_lines[-1] != "":
                body_lines.append("")
        elif section == "args":
            m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)(?:\s*\([^)]*\))?\s*:\s*(.*)$", stripped)
            if m:
                current_param = m.group(1)
                param_docs[current_param] = m.group(2).strip()
            elif current_param and stripped:
                param_docs[current_param] = (param_docs[current_param] + " " + stripped).strip()

    summary = " ".join(summary_lines).strip()
    body = " ".join([b for b in body_lines if b]).strip()
    full_desc = f"{summary} {body}".strip() if body else summary
    return summary, full_desc, param_docs


def is_mcp_tool_decorator(dec: ast.AST) -> bool:
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Attribute) and target.attr == "tool":
        return True
    if isinstance(target, ast.Name) and target.id == "tool":
        return True
    return False


def format_annotation(node: ast.AST | None) -> str:
    if node is None:
        return "any"
    try:
        return ast.unparse(node)
    except Exception:
        return "any"


def format_default(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    try:
        return ast.unparse(node)
    except Exception:
        return None


def extract_package_tools(server_py: Path) -> list[dict]:
    tree = ast.parse(server_py.read_text(encoding="utf-8", errors="replace"), filename=str(server_py))
    items: list[dict] = []

    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not any(is_mcp_tool_decorator(d) for d in node.decorator_list):
            continue

        doc = ast.get_docstring(node) or ""
        summary, full_desc, param_docs = parse_docstring(doc)

        args = node.args.args
        defaults = [None] * (len(args) - len(node.args.defaults)) + list(node.args.defaults)

        params: list[dict] = []
        for arg, dflt in zip(args, defaults):
            if arg.arg in ("self", "cls", "ctx"):
                continue
            params.append(
                {
                    "name": arg.arg,
                    "type": format_annotation(arg.annotation),
                    "required": dflt is None,
                    "default": format_default(dflt),
                    "description": param_docs.get(arg.arg, ""),
                }
            )

        items.append(
            {
                "name": node.name,
                "summary": summary,
                "description": full_desc,
                "parameters": params,
            }
        )

    return items


def main() -> None:
    result: dict[str, dict] = {}
    total_extracted = 0

    for pkg_dir in sorted(PACKAGES_DIR.iterdir()):
        if not pkg_dir.is_dir() or not pkg_dir.name.startswith("mcp-win-stdio-"):
            continue
        slug = pkg_dir.name.replace("mcp-win-stdio-", "")
        py_files = list((pkg_dir / "src").rglob("*.py"))

        # Scan all .py files in src/ so modularized servers are captured completely
        found: dict[str, dict] = {}
        for py in py_files:
            try:
                for item in extract_package_tools(py):
                    found[item["name"]] = item
            except SyntaxError:
                continue

        result[slug] = {
            "pkg": pkg_dir.name,
            "slug": slug,
            "items": sorted(found.values(), key=lambda x: x["name"]),
        }
        total_extracted += len(found)
        print(f"  - {slug.ljust(10)} extracted {len(found):2d} documented capabilities")

    if not OUT_CATALOG.exists():
        raise SystemExit(
            f"[ERROR] Missing {OUT_CATALOG}; run generate-tools-data.mjs first."
        )

    catalog = json.loads(OUT_CATALOG.read_text(encoding="utf-8"))
    catalog_servers = {server["slug"]: server for server in catalog.get("servers", [])}
    if set(result) != set(catalog_servers):
        missing_from_source = sorted(set(catalog_servers) - set(result))
        missing_from_reference = sorted(set(result) - set(catalog_servers))
        raise SystemExit(
            "[ERROR] Server inventory mismatch between docs/tools-reference.md "
            f"and package source. Missing source={missing_from_source}; "
            f"missing reference={missing_from_reference}."
        )

    for slug, server in catalog_servers.items():
        documented = {
            tool["name"]
            for category in server.get("categories", [])
            for tool in category.get("tools", [])
        }
        implemented = {item["name"] for item in result[slug]["items"]}
        if documented != implemented:
            raise SystemExit(
                f"[ERROR] Tool inventory mismatch for {slug}: "
                f"missing from docs={sorted(implemented - documented)}; "
                f"not found in source={sorted(documented - implemented)}. "
                "Update docs/tools-reference.md or the package implementation."
            )

    version = read_pyproject_version()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_CAPABILITIES.write_text(json.dumps(result, indent=2), encoding="utf-8")
    keep_existing_release = False
    if OUT_RELEASE.exists():
        try:
            existing = json.loads(OUT_RELEASE.read_text(encoding="utf-8"))
            if existing.get("source") == "pypi" and existing.get("version"):
                keep_existing_release = True
        except (OSError, json.JSONDecodeError):
            pass
    if not keep_existing_release:
        OUT_RELEASE.write_text(
            json.dumps({"version": version, "source": "pyproject.toml"}, indent=2),
            encoding="utf-8",
        )
    print(f"[OK] Extracted {total_extracted} capabilities with full docstrings & parameters -> {OUT_CAPABILITIES}")


if __name__ == "__main__":
    main()
