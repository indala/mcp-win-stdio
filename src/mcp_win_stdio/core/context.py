"""
Session Context Manager for mcp-win-stdio (mws).
Provides in-memory, typed, session-isolated context stacking across AI agents.
Allows agents to set or push reusable resource context (database connections, SSH hosts,
workspaces, workbooks, and terminal configuration) without cross-agent pollution.
"""

import copy
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from typing_extensions import TypedDict


class ContextSnapshotEntry(TypedDict):
    """Snapshot entry for a single context type in a session."""

    active: Any
    depth: int
    description: str

class SessionSummary(TypedDict):
    """Summary metadata for an active or idle session in ContextRegistry."""

    session_id: str
    is_active: bool
    idle_seconds: float
    created_seconds_ago: float

SUPPORTED_CONTEXT_TYPES = {
    "db_connection": "Active database connection alias (e.g. 'postgres_prod', 'app_db')",
    "ssh_host": "Active SSH remote host alias (e.g. 'hostinger-prod', 'staging')",
    "workspace": "Active workspace or repository directory path",
    "workbook": "Active Excel workbook file path or name",
    "terminal": "Active terminal execution configuration (shell type, workspace, optional env overrides)",
}

class SessionContext:
    """
    Isolated, typed in-memory stack collection for a single client session.
    Thread-safe and tracks access timestamps for automated lifecycle management.
    """

    def __init__(self, session_id: str = "default") -> None:
        self.session_id = session_id
        self._lock = threading.RLock()
        self.created_at = time.time()
        self.last_accessed_at = time.time()
        self._stacks: Dict[str, List[Any]] = {
            ctype: [] for ctype in SUPPORTED_CONTEXT_TYPES
        }
        self._terminal_aliases: Dict[str, str] = {}

    def _touch(self) -> None:
        self.last_accessed_at = time.time()

    def set(self, context_type: str, value: Any) -> Any:
        ctype = context_type.lower().strip()
        with self._lock:
            self._touch()
            if ctype not in self._stacks:
                self._stacks[ctype] = []
            if not self._stacks[ctype]:
                self._stacks[ctype].append(value)
            else:
                self._stacks[ctype][-1] = value
            return value

    def push(self, context_type: str, value: Any) -> Any:
        ctype = context_type.lower().strip()
        with self._lock:
            self._touch()
            if ctype not in self._stacks:
                self._stacks[ctype] = []
            self._stacks[ctype].append(value)
            return value

    def pop(self, context_type: str) -> Optional[Any]:
        ctype = context_type.lower().strip()
        with self._lock:
            self._touch()
            if ctype in self._stacks and self._stacks[ctype]:
                return self._stacks[ctype].pop()
            return None

    def get(self, context_type: str, default: Optional[Any] = None) -> Optional[Any]:
        ctype = context_type.lower().strip()
        with self._lock:
            self._touch()
            stack = self._stacks.get(ctype)
            if stack and len(stack) > 0:
                return stack[-1]
            return default

    def get_terminal_aliases(self) -> Dict[str, str]:
        """Return a copy of registered terminal workspace aliases for this session."""
        with self._lock:
            self._touch()
            return dict(self._terminal_aliases)

    def set_terminal_alias(self, alias: str, path: str, select: bool = False) -> None:
        """Register or update a terminal workspace alias for this session."""
        with self._lock:
            self._touch()
            self._terminal_aliases[alias] = path
            if select:
                self._activate_terminal_workspace(path, active_alias=alias)

    def _activate_terminal_workspace(self, path: str, active_alias: Optional[str] = None) -> None:
        """Update active terminal workspace (and optional active_alias) while preserving type and env."""
        cur = self.get("terminal")
        updated: Dict[str, Any] = dict(cur) if isinstance(cur, dict) else {"type": None, "workspace": None, "env": {}}
        updated["workspace"] = path
        if active_alias is not None:
            updated["active_alias"] = active_alias
        else:
            updated.pop("active_alias", None)
        self.set("terminal", updated)

    def remove_terminal_alias(self, alias: str) -> Optional[str]:
        """Remove a registered terminal workspace alias from this session without touching disk."""
        with self._lock:
            self._touch()
            removed = self._terminal_aliases.pop(alias, None)
            if removed is not None:
                cur = self.get("terminal")
                if isinstance(cur, dict) and cur.get("active_alias") == alias:
                    updated = dict(cur)
                    updated["workspace"] = None
                    updated.pop("active_alias", None)
                    self.set("terminal", updated)
            return removed

    def select_terminal_alias(self, alias: str, canonical_path: Optional[str] = None) -> Optional[str]:
        """Select a registered alias as the active terminal workspace."""
        with self._lock:
            self._touch()
            path = self._terminal_aliases.get(alias)
            if path is None:
                return None
            final_path = canonical_path or path
            self._terminal_aliases[alias] = final_path
            self._activate_terminal_workspace(final_path, active_alias=alias)
            return final_path

    def clear(self, context_type: Optional[str] = None) -> None:
        with self._lock:
            self._touch()
            if context_type:
                ctype = context_type.lower().strip()
                if ctype in self._stacks:
                    self._stacks[ctype].clear()
            else:
                for s in self._stacks.values():
                    s.clear()
                self._terminal_aliases.clear()

    def snapshot(self) -> Dict[str, ContextSnapshotEntry]:
        with self._lock:
            self._touch()
            result: Dict[str, ContextSnapshotEntry] = {}
            for ctype, desc in SUPPORTED_CONTEXT_TYPES.items():
                stack = self._stacks.get(ctype, [])
                active_val = copy.deepcopy(stack[-1]) if stack else None
                if ctype == "terminal" and isinstance(active_val, dict) and isinstance(active_val.get("env"), dict):
                    active_val["env"] = {k: "******" for k in active_val["env"]}
                result[ctype] = {
                    "active": active_val,
                    "depth": len(stack),
                    "description": desc,
                }
            return result

    @staticmethod
    def _is_missing_arg(args: Dict[str, Any], *keys: str) -> bool:
        """Return True if none of keys are present with a non-None value."""
        return all(k not in args or args[k] is None for k in keys)

    def resolve_arguments(
        self,
        server: Optional[str],
        tool_name: str,
        arguments: Optional[Dict[str, Any]],
        expected_params: Optional[List[str]] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        with self._lock:
            self._touch()
            args = dict(arguments or {})
            injected: Dict[str, Any] = {}

            # 1. Database connection injection (scoped to db and excel-db)
            if self._is_missing_arg(args, "connection", "conn"):
                if server in ("db", "excel-db") and (
                    not expected_params or any(p in ("connection", "conn") for p in expected_params)
                ):
                    active_db = self.get("db_connection")
                    if active_db:
                        target_param = (
                            "conn"
                            if (expected_params and "conn" in expected_params and "connection" not in expected_params)
                            else "connection"
                        )
                        args[target_param] = active_db
                        injected[target_param] = active_db

            # 2. SSH host injection (scoped to ssh)
            if self._is_missing_arg(args, "host", "ssh_host"):
                if server == "ssh" and (
                    not expected_params or any(p in ("host", "ssh_host") for p in expected_params)
                ):
                    active_host = self.get("ssh_host")
                    if active_host:
                        target_param = (
                            "ssh_host"
                            if (expected_params and "ssh_host" in expected_params and "host" not in expected_params)
                            else "host"
                        )
                        args[target_param] = active_host
                        injected[target_param] = active_host

            # 3. Terminal context injection (type, workspace, env, and alias resolution) for terminal server
            if server == "terminal" or tool_name in (
                "terminal_run",
                "terminal_start",
                "terminal_configure",
                "terminal_workspace_add",
                "terminal_workspace_list",
                "terminal_workspace_remove",
                "terminal_workspace_select",
            ):
                if tool_name in ("terminal_run", "terminal_start", "terminal_configure"):
                    raw_ws = args.get("workspace")
                    if isinstance(raw_ws, str) and raw_ws.strip() in self._terminal_aliases:
                        alias_key = raw_ws.strip()
                        resolved_ws = self._terminal_aliases[alias_key]
                        args["workspace"] = resolved_ws
                        injected["workspace_alias"] = alias_key
                        injected["workspace"] = resolved_ws

                term_cfg = self.get("terminal")
                is_clear = bool(args.get("clear")) if tool_name == "terminal_configure" else False
                if not is_clear and tool_name in ("terminal_run", "terminal_start", "terminal_configure"):
                    if isinstance(term_cfg, dict):
                        if self._is_missing_arg(args, "type") and term_cfg.get("type"):
                            args["type"] = term_cfg["type"]
                            injected["type"] = term_cfg["type"]
                        if self._is_missing_arg(args, "workspace") and term_cfg.get("workspace"):
                            args["workspace"] = term_cfg["workspace"]
                            injected["workspace"] = term_cfg["workspace"]
                        term_env = term_cfg.get("env")
                        if isinstance(term_env, dict) and term_env:
                            if self._is_missing_arg(args, "env"):
                                args["env"] = dict(term_env)
                                injected["env_keys"] = sorted(term_env.keys())
                            elif tool_name in ("terminal_run", "terminal_start") and isinstance(args["env"], dict):
                                merged_env = dict(term_env)
                                merged_env.update(args["env"])
                                args["env"] = merged_env
                                injected["env_keys"] = sorted(merged_env.keys())
                    if tool_name in ("terminal_run", "terminal_start") and self._is_missing_arg(args, "workspace"):
                        active_ws = self.get("workspace")
                        if active_ws:
                            args["workspace"] = active_ws
                            injected["workspace"] = active_ws

            # 4. Workspace injection (only for tools that expose a workspace-like parameter)
            if self._is_missing_arg(args, "workspace", "workspace_root", "directory", "project_root"):
                if expected_params and any(
                    p in ("workspace", "workspace_root", "directory", "project_root") for p in expected_params
                ):
                    active_ws = self.get("workspace")
                    if active_ws:
                        target_param = next(
                            (p for p in expected_params if p in ("workspace", "workspace_root", "directory", "project_root")),
                            "workspace",
                        )
                        args[target_param] = active_ws
                        injected[target_param] = active_ws

            # 4b. Tool-scoped Explorer root/search workspace injection (never inject into file_path or destinations)
            if server == "explorer":
                explorer_ws_params = {
                    "list_dir": "path",
                    "get_directory_tree": "path",
                    "find_files": "search_path",
                }
                ws_param = explorer_ws_params.get(tool_name)
                if ws_param and self._is_missing_arg(args, ws_param):
                    active_ws = self.get("workspace")
                    if active_ws:
                        args[ws_param] = active_ws
                        injected[ws_param] = active_ws

            # 5. Excel workbook injection (scoped to excel and excel-db)
            if self._is_missing_arg(args, "workbook", "workbook_path", "file_path"):
                if server in ("excel", "excel-db") and (
                    not expected_params or any(p in ("workbook", "workbook_path", "file_path") for p in expected_params)
                ):
                    active_wb = self.get("workbook")
                    if active_wb:
                        target_param = "file_path"
                        if expected_params:
                            for candidate in ("file_path", "workbook_path", "workbook"):
                                if candidate in expected_params:
                                    target_param = candidate
                                    break
                        args[target_param] = active_wb
                        injected[target_param] = active_wb

            return args, injected

class ContextRegistry:
    """
    Registry managing isolated SessionContexts for different clients / session IDs.
    Guarantees thread-safe access, lease-protected lifecycle management, and strict session isolation.
    Active sessions under lease are never evicted to satisfy capacity limits.
    """

    def __init__(
        self,
        max_sessions: int = 100,
        max_idle_seconds: float = 7200.0,
        active_lease_seconds: float = 1800.0,
    ) -> None:
        self._lock = threading.RLock()
        self._sessions: Dict[str, SessionContext] = {}
        self.max_sessions = max_sessions
        self.max_idle_seconds = max_idle_seconds
        self.active_lease_seconds = min(active_lease_seconds, max_idle_seconds)

    def _prune_expired(self, now: float) -> None:
        """Remove sessions that have exceeded max_idle_seconds."""
        expired = [
            sid
            for sid, s in self._sessions.items()
            if (now - s.last_accessed_at) > self.max_idle_seconds
        ]
        for sid in expired:
            del self._sessions[sid]

    def _evict_idle_for_capacity(self, now: float) -> None:
        """Evict non-active sessions beyond active_lease_seconds to free up capacity."""
        if len(self._sessions) >= self.max_sessions:
            evictable = sorted(
                [
                    (sid, s.last_accessed_at)
                    for sid, s in self._sessions.items()
                    if (now - s.last_accessed_at) > self.active_lease_seconds
                ],
                key=lambda x: x[1],
            )
            to_remove = len(self._sessions) - self.max_sessions + 1
            for sid, _ in evictable[:to_remove]:
                del self._sessions[sid]

    def get_session(self, session_id: Optional[str] = None) -> SessionContext:
        sid = (session_id or "default").strip()
        now = time.time()
        with self._lock:
            # 1. Prune all expired sessions first; expired sessions are never reused
            self._prune_expired(now)

            # 2. Return existing active/non-expired session if already present
            if sid in self._sessions:
                return self._sessions[sid]

            # 3. New session creation: if at capacity, attempt to evict sessions past active lease
            if len(self._sessions) >= self.max_sessions:
                self._evict_idle_for_capacity(now)

            # 4. If still at capacity, reject the new session without altering existing sessions
            if len(self._sessions) >= self.max_sessions:
                raise RuntimeError(
                    f"Maximum active sessions limit ({self.max_sessions}) reached. "
                    "All existing sessions are active under lease. Try again later."
                )

            self._sessions[sid] = SessionContext(session_id=sid)
            return self._sessions[sid]

    def release_session(self, session_id: Optional[str]) -> bool:
        """Remove a context after its owning transport connection has closed."""
        sid = (session_id or "").strip()
        if not sid:
            return False
        with self._lock:
            return self._sessions.pop(sid, None) is not None

    def list_sessions(self) -> List[SessionSummary]:
        with self._lock:
            now = time.time()
            self._prune_expired(now)
            results: List[SessionSummary] = []
            for sid, s in self._sessions.items():
                idle = max(0.0, now - s.last_accessed_at)
                created_ago = max(0.0, now - s.created_at)
                results.append({
                    "session_id": sid,
                    "is_active": idle <= self.active_lease_seconds,
                    "idle_seconds": round(idle, 1),
                    "created_seconds_ago": round(created_ago, 1),
                })
            return results

    def set(self, context_type: str, value: Any, session_id: Optional[str] = None) -> Any:
        return self.get_session(session_id).set(context_type, value)

    def push(self, context_type: str, value: Any, session_id: Optional[str] = None) -> Any:
        return self.get_session(session_id).push(context_type, value)

    def pop(self, context_type: str, session_id: Optional[str] = None) -> Optional[Any]:
        return self.get_session(session_id).pop(context_type)

    def get(self, context_type: str, default: Optional[Any] = None, session_id: Optional[str] = None) -> Optional[Any]:
        return self.get_session(session_id).get(context_type, default)

    def clear(self, context_type: Optional[str] = None, session_id: Optional[str] = None) -> None:
        if session_id:
            sid = session_id.strip()
            with self._lock:
                if sid in self._sessions:
                    self._sessions[sid].clear(context_type)
        else:
            with self._lock:
                for session in list(self._sessions.values()):
                    session.clear(context_type)

    def snapshot(self, session_id: Optional[str] = None) -> Dict[str, ContextSnapshotEntry]:
        return self.get_session(session_id).snapshot()

    def resolve_arguments(
        self,
        server: Optional[str],
        tool_name: str,
        arguments: Optional[Dict[str, Any]],
        expected_params: Optional[List[str]] = None,
        session_id: Optional[str] = None,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        return self.get_session(session_id).resolve_arguments(
            server=server,
            tool_name=tool_name,
            arguments=arguments,
            expected_params=expected_params,
        )

# Global singleton context manager for the gateway
GLOBAL_CONTEXT = ContextRegistry()
ContextManager = ContextRegistry
