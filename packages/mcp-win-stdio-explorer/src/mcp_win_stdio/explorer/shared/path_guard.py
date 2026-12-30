"""Allowed-root path containment and symlink/junction checks for Explorer tools (SEC-12)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from mcp_win_stdio.core.hub.security import _is_symlink_or_junction

_ENV_EXPLORER_ROOTS = "MWS_EXPLORER_ALLOWED_ROOTS"
_ENV_TERMINAL_ROOTS = "MWS_TERMINAL_ALLOWED_ROOTS"


def _split_env_roots(raw: str, env_name: str) -> List[str]:
    if "\x00" in raw:
        raise ValueError(f"Environment variable {env_name} contains invalid NUL byte.")
    if not raw.strip():
        raise PermissionError(
            f"Environment variable {env_name} is set but empty; refusing to disable root containment."
        )
    sep = ";" if ";" in raw else os.pathsep
    parts = [part.strip() for part in raw.split(sep)]
    non_empty = [p for p in parts if p]
    if not non_empty:
        raise PermissionError(
            f"Environment variable {env_name} contains no valid root entries; refusing unrestricted access."
        )
    return non_empty


def _validate_configured_root_item(item: Any, source: str) -> Path:
    if not isinstance(item, str) or not item.strip():
        raise ValueError(f"Malformed root entry in {source}: expected a non-empty string path.")
    if "\x00" in item:
        raise ValueError(f"Malformed root entry in {source}: contains invalid NUL byte.")
    cleaned = item.strip()
    if cleaned.startswith(("\\\\?\\", "\\\\.\\")):
        raise PermissionError(f"Device/UNC prefix paths are not allowed in {source}: {cleaned!r}.")
    try:
        resolved = Path(cleaned).expanduser().resolve(strict=True)
    except PermissionError as exc:
        raise PermissionError(f"Configured allowed root '{cleaned}' in {source} is inaccessible: {exc}") from exc
    except FileNotFoundError as exc:
        raise ValueError(f"Configured allowed root '{cleaned}' in {source} does not exist.") from exc
    except OSError as exc:
        raise ValueError(f"Invalid configured allowed root '{cleaned}' in {source}: {exc}") from exc
    if not resolved.is_dir():
        raise ValueError(f"Configured allowed root '{resolved}' in {source} is not a directory.")
    try:
        # Verify directory can actually be enumerated/accessed rather than failing silently later.
        with os.scandir(resolved):
            pass
    except PermissionError as exc:
        raise PermissionError(f"Configured allowed root '{resolved}' in {source} is inaccessible: {exc}") from exc
    except OSError as exc:
        raise ValueError(f"Configured allowed root '{resolved}' in {source} is not accessible: {exc}") from exc
    return resolved


def get_configured_allowed_roots() -> List[Path]:
    """Resolve configured allowed root boundaries for Explorer (fail closed).

    Precedence:
      1. ``MWS_EXPLORER_ALLOWED_ROOTS`` environment variable
      2. ``MWS_TERMINAL_ALLOWED_ROOTS`` environment variable (shared workspace boundary)
      3. ``explorer_allowed_roots`` list in hierarchical MWS configuration (if present)

    Returns an empty list ONLY when no boundary is configured anywhere (neither
    env vars nor ``explorer_allowed_roots`` in config) and configuration files
    are either absent or valid. Any configuration-loading error, corrupt JSON,
    malformed ``explorer_allowed_roots``, or invalid/inaccessible root raises
    ``PermissionError`` or ``ValueError`` (never silently falls back to ``[]``).
    """
    raw_items: List[str] = []
    source_label = ""

    if _ENV_EXPLORER_ROOTS in os.environ:
        source_label = _ENV_EXPLORER_ROOTS
        raw_items = _split_env_roots(os.environ[_ENV_EXPLORER_ROOTS], _ENV_EXPLORER_ROOTS)
    elif _ENV_TERMINAL_ROOTS in os.environ:
        source_label = _ENV_TERMINAL_ROOTS
        raw_items = _split_env_roots(os.environ[_ENV_TERMINAL_ROOTS], _ENV_TERMINAL_ROOTS)
    else:
        try:
            from mcp_win_stdio.core import config as core_config
            from mcp_win_stdio.core.json_store import JsonStoreError, read_json
        except Exception as exc:
            raise PermissionError(
                f"Failed to import Explorer root configuration module (fail-closed): {exc}"
            ) from exc

        # Strictly verify existing config files on disk because core_config.load_hierarchical_config()
        # uses strict=False and would otherwise swallow corrupt JSON.
        config_paths_to_check: List[Path] = []
        try:
            if core_config.CONFIG_FILE.exists():
                config_paths_to_check.append(core_config.CONFIG_FILE)
            ws_cfg_path, ws_exists = core_config.get_workspace_config_path()
            if ws_exists and ws_cfg_path is not None:
                config_paths_to_check.append(ws_cfg_path)
        except Exception as exc:
            raise PermissionError(
                f"Failed to inspect Explorer configuration files (fail-closed): {exc}"
            ) from exc

        for cfg_file in config_paths_to_check:
            try:
                read_json(cfg_file, default={}, expect_dict=True, strict=True)
            except (JsonStoreError, OSError, ValueError) as exc:
                raise PermissionError(
                    f"Failed to read Explorer root configuration file '{cfg_file}' (fail-closed): {exc}"
                ) from exc

        try:
            cfg = core_config.load_hierarchical_config()
        except Exception as exc:
            raise PermissionError(
                f"Failed to load hierarchical Explorer configuration (fail-closed): {exc}"
            ) from exc

        if not isinstance(cfg, dict):
            raise PermissionError("Malformed Explorer configuration: expected a JSON object.")

        if "explorer_allowed_roots" not in cfg:
            # Genuinely absent optional configuration -> preserve unrestricted local multi-root mode.
            return []

        cfg_roots = cfg["explorer_allowed_roots"]
        if not isinstance(cfg_roots, list) or len(cfg_roots) == 0:
            raise ValueError(
                "Malformed 'explorer_allowed_roots' configuration: expected a non-empty list of directory paths."
            )
        source_label = "explorer_allowed_roots"
        raw_items = cfg_roots

    roots: List[Path] = []
    for item in raw_items:
        resolved = _validate_configured_root_item(item, source_label)
        if resolved not in roots:
            roots.append(resolved)
    return roots


def _is_within_any_root(candidate: Path, roots: Sequence[Path]) -> bool:
    for root in roots:
        if candidate == root or candidate.is_relative_to(root):
            return True
    return False


def _resolve_with_existing_ancestor(candidate: Path) -> Tuple[Path, List[Path]]:
    """Resolve ``candidate`` even when it (or trailing parent directories) do not yet exist.

    Returns ``(resolved_path, existing_chain)`` where ``existing_chain`` lists every
    existing path component from the deepest existing ancestor upward toward the root.
    """
    abs_path = Path(os.path.abspath(candidate))
    missing_parts: List[str] = []
    current = abs_path
    while not current.exists() and not current.is_symlink():
        if current == current.parent:
            break
        missing_parts.append(current.name)
        current = current.parent

    # Resolve the deepest existing ancestor (follows symlinks/junctions to reveal true destination)
    resolved_ancestor = current.resolve(strict=False)
    missing_parts.reverse()
    final_path = resolved_ancestor.joinpath(*missing_parts) if missing_parts else resolved_ancestor

    chain: List[Path] = []
    walk = current
    while True:
        chain.append(walk)
        if walk == walk.parent:
            break
        walk = walk.parent
    return final_path, chain


def _is_reparse_point(path_obj: Path) -> bool:
    if _is_symlink_or_junction(path_obj):
        return True
    if sys.platform == "win32":
        try:
            import stat

            st = os.lstat(path_obj)
            file_attrs = getattr(st, "st_file_attributes", 0)
            reparse_attr = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
            return bool(file_attrs & reparse_attr)
        except OSError:
            return False
    return False


def validate_explorer_path(
    raw_path: Union[str, Path],
    *,
    allowed_roots: Optional[Sequence[Path]] = None,
    project_root: Optional[Union[str, Path]] = None,
    allow_nonexistent: bool = True,
    reject_reparse_escape: bool = True,
    reject_reparse_target: bool = False,
    disallow_root_itself: bool = False,
    label: str = "path",
) -> Path:
    """Validate and resolve an Explorer path against allowed-root and project-root boundaries.

    Defenses applied:
      - Rejects empty paths, NUL bytes, and Windows device/UNC prefix paths.
      - Handles nonexistent targets/parents by resolving the deepest existing ancestor.
      - Detects symlinks and Windows junctions/reparse points that escape roots or
        (when ``reject_reparse_target=True``) rejects symlink/junction targets outright.
      - Enforces configured allowed roots (``MWS_EXPLORER_ALLOWED_ROOTS`` /
        ``MWS_TERMINAL_ALLOWED_ROOTS`` / ``explorer_allowed_roots``) when present.
      - Enforces ``project_root`` containment whenever ``project_root`` is explicitly provided.
    """
    if raw_path is None:
        raise ValueError(f"Invalid {label}: path is required.")
    raw_str = str(raw_path)
    if not raw_str.strip():
        raise ValueError(f"Invalid {label}: path must not be empty.")
    if "\x00" in raw_str:
        raise ValueError(f"Invalid {label}: path contains NUL byte.")
    stripped = raw_str.strip()
    if stripped.startswith(("\\\\?\\", "\\\\.\\")):
        raise PermissionError(f"Device/UNC prefix paths are not allowed for {label}: {stripped!r}.")

    candidate = Path(stripped).expanduser()
    abs_candidate = Path(os.path.abspath(candidate))
    resolved, existing_chain = _resolve_with_existing_ancestor(candidate)

    if not allow_nonexistent and not resolved.exists():
        raise FileNotFoundError(f"{label.capitalize()} not found: {resolved}")

    effective_allowed = list(allowed_roots) if allowed_roots is not None else get_configured_allowed_roots()
    if effective_allowed and not _is_within_any_root(resolved, effective_allowed):
        raise PermissionError(
            f"Access denied: {label} '{resolved}' is outside allowed Explorer root boundaries."
        )

    # Also enforce project_root whenever explicitly supplied
    resolved_project_root: Optional[Path] = None
    if project_root is not None:
        resolved_project_root, _ = _resolve_with_existing_ancestor(Path(str(project_root)).expanduser())
        if effective_allowed and not _is_within_any_root(resolved_project_root, effective_allowed):
            raise PermissionError(
                f"Access denied: project_root '{resolved_project_root}' is outside allowed Explorer root boundaries."
            )
        if not (resolved == resolved_project_root or resolved.is_relative_to(resolved_project_root)):
            raise PermissionError(
                f"Access denied: {label} '{resolved}' is outside project_root '{resolved_project_root}'."
            )

    if disallow_root_itself:
        if resolved_project_root is not None and resolved == resolved_project_root:
            raise PermissionError(f"Refusing destructive operation on project_root itself: '{resolved}'.")
        if effective_allowed and any(resolved == r for r in effective_allowed):
            raise PermissionError(f"Refusing destructive operation on allowed root itself: '{resolved}'.")

    # Symlink / Windows junction / reparse-point checks
    if reject_reparse_target and _is_reparse_point(abs_candidate):
        raise PermissionError(
            f"Access denied: {label} '{abs_candidate}' is a symlink or Windows junction/reparse point."
        )

    if reject_reparse_escape and (effective_allowed or resolved_project_root is not None):
        boundary_roots = [resolved_project_root] if resolved_project_root is not None else effective_allowed
        for node in existing_chain:
            # Only inspect components at or beneath a boundary root (system temp dirs may live under OS symlinks)
            if not _is_within_any_root(node, boundary_roots):
                continue
            if _is_reparse_point(node):
                target_resolved = node.resolve(strict=False)
                if not _is_within_any_root(target_resolved, boundary_roots):
                    raise PermissionError(
                        f"Access denied: symlink/junction '{node}' escapes allowed root boundary."
                    )

    return resolved


def check_explorer_path(
    raw_path: Union[str, Path],
    *,
    allowed_roots: Optional[Sequence[Path]] = None,
    project_root: Optional[Union[str, Path]] = None,
    allow_nonexistent: bool = True,
    reject_reparse_escape: bool = True,
    reject_reparse_target: bool = False,
    disallow_root_itself: bool = False,
    label: str = "path",
) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    """Validate path and return ``(resolved_path, None)`` or ``(None, error_dict)``."""
    try:
        return (
            validate_explorer_path(
                raw_path,
                allowed_roots=allowed_roots,
                project_root=project_root,
                allow_nonexistent=allow_nonexistent,
                reject_reparse_escape=reject_reparse_escape,
                reject_reparse_target=reject_reparse_target,
                disallow_root_itself=disallow_root_itself,
                label=label,
            ),
            None,
        )
    except (PermissionError, ValueError, FileNotFoundError) as exc:
        return None, {"error": True, "message": str(exc)}
