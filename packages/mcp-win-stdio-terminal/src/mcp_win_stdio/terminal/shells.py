"""
Shell adapter registry and workspace/environment validation for Workspace Terminal MCP.
"""

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

WINDOWS_SHELLS = ("powershell", "pwsh", "cmd", "bash", "wsl")
POSIX_SHELLS = ("bash", "sh", "zsh", "pwsh")

_SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "auth",
    "key",
    "credential",
    "private",
    "cookie",
    "session",
)


@dataclass(frozen=True)
class ShellAdapter:
    """Adapter describing a supported shell runtime and how to invoke scripts safely."""

    name: str
    executable: str

    def build_shell_command(self, command: str, args: Sequence[str] = ()) -> List[str]:
        """Build an argument array for shell-script interpretation without unsafe string joining."""
        if self.name in ("powershell", "pwsh"):
            # Pass script via -Command; if args are provided, append safely as quoted literals.
            script = command
            if args:
                quoted = " ".join(_ps_quote(a) for a in args)
                script = f"{command} {quoted}"
            return [self.executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script]

        if self.name == "cmd":
            cmd_line = command
            if args:
                import subprocess

                cmd_line = f"{command} {subprocess.list2cmdline(list(args))}"
            return [self.executable, "/d", "/s", "/c", cmd_line]

        if self.name in ("bash", "sh", "zsh"):
            if args:
                return [self.executable, "-c", f'{command} "$@"', "--", *args]
            return [self.executable, "-c", command]

        if self.name == "wsl":
            if args:
                return [self.executable, "sh", "-c", f'{command} "$@"', "--", *args]
            return [self.executable, "sh", "-c", command]

        raise ValueError(f"Unsupported shell adapter: {self.name}")

    def build_direct_command(self, resolved_exe: str, args: Sequence[str] = ()) -> List[str]:
        """Build an argument array for direct executable invocation."""
        if self.name == "wsl":
            return [self.executable, "--exec", resolved_exe, *args]
        return [resolved_exe, *args]


def _ps_quote(arg: str) -> str:
    """Single-quote an argument for PowerShell -Command."""
    return "'" + arg.replace("'", "''") + "'"


def default_shell_type() -> str:
    """Return the default shell type for the current platform."""
    if sys.platform == "win32":
        return "powershell"
    if shutil.which("bash"):
        return "bash"
    return "sh"


def supported_shell_types() -> Tuple[str, ...]:
    """Return supported shell names for the current platform."""
    if sys.platform == "win32":
        return WINDOWS_SHELLS
    return POSIX_SHELLS


def _find_git_bash_on_windows() -> Optional[str]:
    """Locate Git Bash on Windows, avoiding WSL's system32/bash.exe when possible."""
    candidates: List[Path] = []
    for env_var in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
        base = os.environ.get(env_var)
        if base:
            candidates.append(Path(base) / "Git" / "bin" / "bash.exe")
            candidates.append(Path(base) / "Programs" / "Git" / "bin" / "bash.exe")

    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)

    which_bash = shutil.which("bash")
    if which_bash:
        # Avoid Windows System32 WSL stub if Git Bash wasn't found
        norm = os.path.normcase(which_bash)
        if "system32" not in norm:
            return which_bash
    return None


def resolve_shell_adapter(shell_type: Optional[str] = None) -> ShellAdapter:
    """
    Validate and resolve a shell type to an available ShellAdapter.
    Never silently falls back to a different shell if an explicit shell_type is unavailable.
    """
    raw = (shell_type or default_shell_type()).strip().lower()
    allowed = supported_shell_types()
    if raw not in allowed:
        raise ValueError(
            f"Unsupported shell type '{raw}' on platform '{sys.platform}'. Supported shells: {', '.join(allowed)}."
        )

    exe: Optional[str] = None
    if raw == "powershell":
        exe = shutil.which("powershell") or shutil.which("powershell.exe")
    elif raw == "pwsh":
        exe = shutil.which("pwsh") or shutil.which("pwsh.exe")
    elif raw == "cmd":
        exe = shutil.which("cmd") or os.environ.get("ComSpec")
        if exe and not Path(exe).is_file():
            exe = None
    elif raw == "bash":
        if sys.platform == "win32":
            exe = _find_git_bash_on_windows()
        else:
            exe = shutil.which("bash")
    elif raw == "wsl":
        if sys.platform == "win32":
            exe = shutil.which("wsl") or shutil.which("wsl.exe")
    elif raw in ("sh", "zsh"):
        exe = shutil.which(raw)

    if not exe:
        raise ValueError(f"Requested shell '{raw}' is not installed or not available on PATH.")

    return ShellAdapter(name=raw, executable=exe)


def resolve_executable(command: str, workspace: Path, shell_name: str) -> str:
    """
    Resolve an executable command for direct process invocation.
    On WSL, commands live inside the Linux guest so we pass the command name to `wsl --exec`.
    """
    cmd = (command or "").strip()
    if not cmd:
        raise ValueError("Command must be a non-empty string.")
    if "\x00" in cmd:
        raise ValueError("Command contains invalid null byte.")

    if shell_name == "wsl":
        return cmd

    # Explicit path (relative to workspace or absolute)
    has_sep = ("/" in cmd) or ("\\" in cmd)
    if has_sep:
        candidate = Path(cmd)
        if not candidate.is_absolute():
            candidate = (workspace / candidate).resolve()
        if candidate.is_file():
            return str(candidate)
        raise FileNotFoundError(f"Executable not found at path '{cmd}' (resolved: '{candidate}').")

    # Search workspace first for local scripts/binaries, then system PATH
    found = shutil.which(cmd, path=str(workspace))
    if found:
        return found
    found = shutil.which(cmd)
    if found:
        return found

    raise FileNotFoundError(f"Executable '{cmd}' was not found in workspace '{workspace}' or system PATH.")


_ALIAS_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def validate_alias_name(alias: Optional[str]) -> str:
    """Validate a workspace alias identifier (no path separators or traversal)."""
    if not alias or not isinstance(alias, str) or not alias.strip():
        raise ValueError("Workspace alias must be a non-empty string.")
    clean = alias.strip()
    if "\x00" in clean:
        raise ValueError("Workspace alias contains invalid null byte.")
    if clean in (".", "..") or ".." in clean or any(sep in clean for sep in ("/", "\\", ":")):
        raise ValueError(f"Invalid workspace alias '{clean}': path separators and '..' are not allowed.")
    if not _ALIAS_NAME_PATTERN.match(clean):
        raise ValueError(
            f"Invalid workspace alias '{clean}': use 1-64 alphanumeric, '.', '_', or '-' characters."
        )
    return clean


def _parse_allowed_roots(allowed_roots: Optional[Sequence[str]] = None) -> List[Path]:
    """Parse configured allowed workspace root boundaries."""
    roots: List[Path] = []
    raw_items: List[str] = []
    if allowed_roots:
        raw_items.extend(str(r) for r in allowed_roots if str(r).strip())
    env_roots = os.environ.get("MWS_TERMINAL_ALLOWED_ROOTS", "").strip()
    if env_roots:
        sep = ";" if ";" in env_roots else os.pathsep
        raw_items.extend(part.strip() for part in env_roots.split(sep) if part.strip())

    for item in raw_items:
        try:
            roots.append(Path(item).expanduser().resolve())
        except Exception:
            continue
    return roots


def validate_workspace(
    workspace: Optional[str],
    allowed_roots: Optional[Sequence[str]] = None,
    *,
    require_absolute: bool = False,
) -> Path:
    """
    Validate and resolve a workspace directory path.
    Does NOT silently fall back to cwd if workspace is missing or invalid.
    """
    if not workspace or not isinstance(workspace, str) or not workspace.strip():
        raise ValueError(
            "Workspace is required. Configure it via terminal_configure(workspace=...), "
            "terminal_workspace_select(alias=...), or pass 'workspace' explicitly."
        )
    if "\x00" in workspace:
        raise ValueError("Workspace path contains invalid null byte.")

    raw = workspace.strip()
    if raw.startswith(("\\\\?\\", "\\\\.\\")):
        raise ValueError(f"Device/UNC prefix paths are not allowed for workspace: '{raw}'.")

    candidate = Path(raw).expanduser()
    if require_absolute and not candidate.is_absolute():
        raise ValueError(
            f"Workspace '{raw}' is not a registered alias and must be an absolute directory path."
        )

    try:
        resolved = candidate.resolve(strict=True)
    except OSError as exc:
        if isinstance(exc, FileNotFoundError):
            raise ValueError(f"Workspace directory does not exist: '{candidate}'.") from exc
        raise ValueError(f"Invalid workspace path '{raw}': {exc}") from exc

    if not resolved.exists():
        raise ValueError(f"Workspace directory does not exist: '{resolved}'.")
    if not resolved.is_dir():
        raise ValueError(f"Workspace path is not a directory: '{resolved}'.")

    roots = _parse_allowed_roots(allowed_roots)
    if roots:
        if not any(resolved == r or resolved.is_relative_to(r) for r in roots):
            raise PermissionError(f"Workspace '{resolved}' is outside allowed workspace boundaries.")

    return resolved


def validate_env(env: Optional[Dict[str, str]]) -> Dict[str, str]:
    """Validate optional environment variable overrides."""
    if env is None:
        return {}
    if not isinstance(env, dict):
        raise ValueError("Environment overrides ('env') must be a dictionary of string keys and values.")

    cleaned: Dict[str, str] = {}
    for k, v in env.items():
        if not isinstance(k, str) or not k.strip():
            raise ValueError("Environment variable names must be non-empty strings.")
        if "=" in k or "\x00" in k:
            raise ValueError(f"Invalid environment variable name: '{k}'.")
        if not isinstance(v, (str, int, float, bool)):
            raise ValueError(f"Environment variable '{k}' value must be a string.")
        str_v = str(v)
        if "\x00" in str_v:
            raise ValueError(f"Environment variable '{k}' value contains invalid null byte.")
        cleaned[k] = str_v
    return cleaned


def summarize_env_safely(env: Optional[Dict[str, str]]) -> Dict[str, object]:
    """Return a secret-safe summary of configured environment overrides (keys only, never values)."""
    if not env:
        return {"env_keys": [], "env_count": 0}
    return {
        "env_keys": sorted(env.keys()),
        "env_count": len(env),
    }


def is_sensitive_env_key(key: str) -> bool:
    """Return True if an environment variable name looks like it holds a secret."""
    lower = key.lower()
    return any(marker in lower for marker in _SENSITIVE_KEY_MARKERS)
