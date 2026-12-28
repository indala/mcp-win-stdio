"""Validate docs/packages, docs/applications, and docs/architecture/dependency-manifest.json."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "docs" / "architecture" / "dependency-manifest.json"
LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")


def check_links(md_path: Path) -> list[str]:
    errors: list[str] = []
    text = md_path.read_text(encoding="utf-8")
    for raw in LINK_RE.findall(text):
        if raw.startswith(("http://", "https://", "mailto:", "file://")):
            continue
        target = (md_path.parent / raw).resolve()
        if not target.exists():
            errors.append(f"Broken link in {md_path.relative_to(ROOT)} -> {raw}")
    return errors


def main() -> int:
    errors: list[str] = []
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))

    # 1. Workspace package directories match manifest
    disk_pkgs = sorted(p.name for p in (ROOT / "packages").iterdir() if p.is_dir())
    manifest_pkgs = sorted(p["name"] for p in data["workspace_packages"] if p["role"] == "child")
    if disk_pkgs != manifest_pkgs:
        errors.append(f"Child package mismatch: disk={disk_pkgs} manifest={manifest_pkgs}")

    # 2. All referenced external apps exist in docs/applications/
    apps_dir = ROOT / "docs" / "applications"
    for pkg in data["workspace_packages"]:
        for app in pkg["external_apps"]:
            app_doc = apps_dir / f"{app}.md"
            if not app_doc.exists():
                errors.append(f"Missing application doc for {pkg['name']}: {app_doc.relative_to(ROOT)}")

    # 3. Reverse lookup in docs/applications/INDEX.md mentions every workspace package
    app_index = (apps_dir / "INDEX.md").read_text(encoding="utf-8")
    for pkg in data["workspace_packages"]:
        if f"`{pkg['name']}`" not in app_index:
            errors.append(f"docs/applications/INDEX.md missing package {pkg['name']}")

    # 4. Relative links in key doc entry points resolve cleanly
    for md in (
        ROOT / "docs" / "README.md",
        ROOT / "docs" / "packages" / "INDEX.md",
        ROOT / "docs" / "packages" / "README.md",
        ROOT / "docs" / "applications" / "INDEX.md",
        ROOT / "docs" / "applications" / "README.md",
    ):
        errors.extend(check_links(md))

    # 5. Root README.md is rendered on PyPI and must contain only absolute URLs
    root_readme = ROOT / "README.md"
    if root_readme.exists():
        text = root_readme.read_text(encoding="utf-8")
        for raw in LINK_RE.findall(text):
            if not raw.startswith(("http://", "https://", "mailto:")):
                errors.append(f"Relative link in PyPI README.md (use absolute URL): {raw}")

    if errors:
        for err in errors:
            print(f"[ERROR] {err}")
        return 1

    print(
        f"[OK] Validated {len(manifest_pkgs)} child packages, "
        f"{len(list(apps_dir.glob('*.md'))) - 2} app docs, and all index links."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
