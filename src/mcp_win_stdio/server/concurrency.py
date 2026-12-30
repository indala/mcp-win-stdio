"""Reviewed tool-level concurrency contracts and bounded lock management.

No child tool is parallel-enabled by default. Policies are code-owned; child-server
metadata is never consulted for concurrency authorization.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Callable, Dict, Generator, Mapping, Optional, Tuple

ConcurrencyMode = str
ResourceKeyResolver = Callable[[Mapping[str, Any], Mapping[str, Any]], str]


@dataclass(frozen=True)
class ToolConcurrencyPolicy:
    server: str
    tool: str
    mode: ConcurrencyMode = "serialized"
    resource_key_resolver: Optional[ResourceKeyResolver] = None
    rationale: str = "Default serialized policy; no reviewed concurrency opt-in."

    def __post_init__(self) -> None:
        if not self.server or self.server != self.server.strip().lower():
            raise ValueError("Policy server must be a non-empty canonical lowercase name.")
        if not self.tool or self.tool != self.tool.strip():
            raise ValueError("Policy tool must be a non-empty canonical tool name.")
        if self.mode not in {"serialized", "parallel", "resource_locked"}:
            raise ValueError(f"Unsupported concurrency mode: {self.mode!r}")
        if self.mode == "resource_locked" and self.resource_key_resolver is None:
            raise ValueError("resource_locked policies require a resource-key resolver.")
        if self.mode != "resource_locked" and self.resource_key_resolver is not None:
            raise ValueError("Resource-key resolvers are only valid for resource_locked policies.")


@dataclass(frozen=True)
class ResolvedConcurrencyPolicy:
    policy: ToolConcurrencyPolicy
    resource_key: Optional[str] = None


class ConcurrencyPolicyRegistry:
    """Exact server/tool registry with a strict serialized default."""

    def __init__(self, policies: Tuple[ToolConcurrencyPolicy, ...] = ()) -> None:
        self._policies: Dict[Tuple[str, str], ToolConcurrencyPolicy] = {}
        for policy in policies:
            identity = (policy.server, policy.tool)
            if identity in self._policies:
                raise ValueError(f"Duplicate concurrency policy for {policy.server}.{policy.tool}.")
            self._policies[identity] = policy

    def register(self, policy: ToolConcurrencyPolicy) -> None:
        identity = (policy.server, policy.tool)
        if identity in self._policies:
            raise ValueError(f"Concurrency policy already registered for {policy.server}.{policy.tool}.")
        self._policies[identity] = policy

    def resolve(
        self,
        server: str,
        tool: str,
        arguments: Optional[Mapping[str, Any]] = None,
        context: Optional[Mapping[str, Any]] = None,
    ) -> ResolvedConcurrencyPolicy:
        canonical_server = server.strip().lower()
        canonical_tool = tool.strip()
        policy = self._policies.get((canonical_server, canonical_tool))
        if policy is None:
            policy = ToolConcurrencyPolicy(server=canonical_server, tool=canonical_tool)
        resource_key: Optional[str] = None
        if policy.mode == "resource_locked":
            assert policy.resource_key_resolver is not None
            resource_key = policy.resource_key_resolver(arguments or {}, context or {})
            if not isinstance(resource_key, str) or not resource_key.strip():
                raise ValueError(
                    f"Resource-key resolver for {canonical_server}.{canonical_tool} must return a non-empty string."
                )
            resource_key = resource_key.strip()
        return ResolvedConcurrencyPolicy(policy=policy, resource_key=resource_key)

    def snapshot(self) -> Tuple[ToolConcurrencyPolicy, ...]:
        """Return explicit reviewed policies in deterministic order."""
        return tuple(self._policies[key] for key in sorted(self._policies))


class _ServerGate:
    """Writer-preferring per-server gate separating exclusive and shared work."""

    def __init__(self) -> None:
        self._condition = threading.Condition()
        self._readers = 0
        self._writer = False
        self._waiting_writers = 0

    @contextmanager
    def shared(self) -> Generator[None, None, None]:
        with self._condition:
            while self._writer or self._waiting_writers:
                self._condition.wait()
            self._readers += 1
        try:
            yield
        finally:
            with self._condition:
                self._readers -= 1
                if self._readers == 0:
                    self._condition.notify_all()

    @contextmanager
    def exclusive(self) -> Generator[None, None, None]:
        with self._condition:
            self._waiting_writers += 1
            try:
                while self._writer or self._readers:
                    self._condition.wait()
                self._writer = True
            finally:
                self._waiting_writers -= 1
        try:
            yield
        finally:
            with self._condition:
                self._writer = False
                self._condition.notify_all()


class _LockEntry:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.references = 0


class ConcurrencyLockManager:
    """Per-server mode gates plus reference-counted resource locks."""

    def __init__(self) -> None:
        self._guard = threading.Lock()
        self._locks: Dict[Tuple[str, str], _LockEntry] = {}
        self._server_gates: Dict[str, _ServerGate] = {}

    def _server_gate(self, server: str) -> _ServerGate:
        with self._guard:
            gate = self._server_gates.get(server)
            if gate is None:
                gate = _ServerGate()
                self._server_gates[server] = gate
            return gate

    @contextmanager
    def _resource_lock(self, server: str, resource_key: str) -> Generator[None, None, None]:
        identity = (server, resource_key)
        with self._guard:
            entry = self._locks.get(identity)
            if entry is None:
                entry = _LockEntry()
                self._locks[identity] = entry
            entry.references += 1
        acquired = False
        try:
            entry.lock.acquire()
            acquired = True
            yield
        finally:
            if acquired:
                entry.lock.release()
            with self._guard:
                entry.references -= 1
                if entry.references == 0 and self._locks.get(identity) is entry:
                    del self._locks[identity]

    @contextmanager
    def acquire(
        self,
        server: str,
        mode: ConcurrencyMode,
        resource_key: Optional[str] = None,
    ) -> Generator[None, None, None]:
        canonical_server = server.strip().lower()
        gate = self._server_gate(canonical_server)

        if mode == "serialized":
            with gate.exclusive():
                yield
            return
        if mode == "parallel":
            with gate.shared():
                yield
            return
        if mode == "resource_locked":
            if not isinstance(resource_key, str) or not resource_key.strip():
                raise ValueError("resource_locked acquisition requires a non-empty resource key.")
            with gate.shared():
                with self._resource_lock(canonical_server, resource_key.strip()):
                    yield
            return
        raise ValueError(f"Unsupported concurrency mode: {mode!r}")

    def active_lock_count(self) -> int:
        """Expose resource-lock count for tests and internal health reporting."""
        with self._guard:
            return len(self._locks)


# Git history/search tools use read-only Git object queries. Git mutators and
# index-refreshing status/diff operations intentionally remain serialized.
_GIT_READ_ONLY_TOOLS = ("git_log", "git_blame", "git_grep")

# Excel read-only tools use per-call workbook readers and independent DataFrames.
# Workbook mutation/export/COM (get_active_excel_window) and file-writing tools
# (diff_workbooks with output_report_path) remain serialized through the server gate.
_EXCEL_READ_ONLY_TOOLS = (
    "get_workbook_info",
    "preview_sheet",
    "query_rows",
    "read_range",
    "get_column_values",
    "compare_column_values",
    "summarize_column",
    "search_text",
    "profile_sheet",
    "list_tables",
    "audit_formulas",
    "get_cell_formatting",
    "analyze_reconciliation_keys",
)

# Explorer read-only tools were audited as stateless filesystem readers.
# Explorer mutators/export tools remain serialized through the server gate.
_EXPLORER_READ_ONLY_TOOLS = (
    "list_dir",
    "get_directory_tree",
    "find_files",
    "fuzzy_find",
    "grep_search",
    "get_code_outline",
    "read_file",
    "read_head_tail",
    "get_file_info",
    "workspace_summary",
    "find_symbol",
    "get_code_stats",
    "find_duplicate_files",
    "get_imports",
    "get_dependents",
    "find_references",
)

DEFAULT_CONCURRENCY_POLICIES = ConcurrencyPolicyRegistry(
    tuple(
        ToolConcurrencyPolicy(
            server="git",
            tool=tool_name,
            mode="parallel",
            rationale="Audited read-only Git object/history inspection; no repository or process-global state mutation. Git mutators and status/diff remain serialized.",
        )
        for tool_name in _GIT_READ_ONLY_TOOLS
    )
    + tuple(
        ToolConcurrencyPolicy(
            server="excel",
            tool=tool_name,
            mode="parallel",
            rationale=(
                "Audited read-only pandas/openpyxl workbook inspection; each call owns its "
                "reader/dataframe and does not mutate workbook or process-global state. "
                "Excel writers remain server-exclusive."
            ),
        )
        for tool_name in _EXCEL_READ_ONLY_TOOLS
    )
    + tuple(
        ToolConcurrencyPolicy(
            server="explorer",
            tool=tool_name,
            mode="parallel",
            rationale=(
                "Audited read-only filesystem inspection; no module-level mutable "
                "state. Explorer mutators remain server-exclusive."
            ),
        )
        for tool_name in _EXPLORER_READ_ONLY_TOOLS
    )
)
GLOBAL_CONCURRENCY_LOCKS = ConcurrencyLockManager()
