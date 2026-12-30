import threading
import time

import pytest

from mcp_win_stdio.server.concurrency import (
    DEFAULT_CONCURRENCY_POLICIES,
    ConcurrencyLockManager,
    ConcurrencyPolicyRegistry,
    ToolConcurrencyPolicy,
)


def test_unknown_tool_resolves_to_serialized_policy():
    registry = ConcurrencyPolicyRegistry()

    resolved = registry.resolve("DB", "read_query", {"query": "select 1"})

    assert resolved.policy.server == "db"
    assert resolved.policy.tool == "read_query"
    assert resolved.policy.mode == "serialized"
    assert resolved.resource_key is None


def test_registry_requires_exact_server_and_tool_identity():
    registry = ConcurrencyPolicyRegistry(
        (ToolConcurrencyPolicy(server="db", tool="read_query", mode="parallel"),)
    )

    assert registry.resolve("db", "read_query").policy.mode == "parallel"
    assert registry.resolve("db", "write_query").policy.mode == "serialized"
    assert registry.resolve("excel", "read_query").policy.mode == "serialized"


def test_duplicate_policy_is_rejected():
    policy = ToolConcurrencyPolicy(server="db", tool="read_query")

    with pytest.raises(ValueError, match="Duplicate"):
        ConcurrencyPolicyRegistry((policy, policy))


def test_resource_locked_policy_requires_resolver():
    with pytest.raises(ValueError, match="resolver"):
        ToolConcurrencyPolicy(server="excel", tool="edit_workbook", mode="resource_locked")


def test_resource_key_is_resolved_from_arguments_and_context():
    policy = ToolConcurrencyPolicy(
        server="excel",
        tool="edit_workbook",
        mode="resource_locked",
        resource_key_resolver=lambda args, ctx: f"{ctx['workspace']}|{args['path']}",
        rationale="Workbook edits are isolated by canonical workbook path.",
    )
    registry = ConcurrencyPolicyRegistry((policy,))

    resolved = registry.resolve("excel", "edit_workbook", {"path": "a.xlsx"}, {"workspace": "C:/work"})

    assert resolved.resource_key == "C:/work|a.xlsx"


def test_empty_resource_key_fails_closed():
    policy = ToolConcurrencyPolicy(
        server="excel",
        tool="edit_workbook",
        mode="resource_locked",
        resource_key_resolver=lambda args, ctx: "  ",
    )
    registry = ConcurrencyPolicyRegistry((policy,))

    with pytest.raises(ValueError, match="non-empty"):
        registry.resolve("excel", "edit_workbook")


def test_resource_lock_serializes_same_key_but_allows_different_keys():
    manager = ConcurrencyLockManager()
    barrier = threading.Barrier(4)
    active_by_key = {"same": 0, "other": 0}
    max_by_key = {"same": 0, "other": 0}
    active_total = 0
    max_total = 0
    guard = threading.Lock()

    def worker(key):
        barrier.wait()
        nonlocal active_total, max_total
        with manager.acquire("excel", "resource_locked", key):
            with guard:
                active_by_key[key] += 1
                max_by_key[key] = max(max_by_key[key], active_by_key[key])
                active_total += 1
                max_total = max(max_total, active_total)
            time.sleep(0.05)
            with guard:
                active_by_key[key] -= 1
                active_total -= 1

    threads = [
        threading.Thread(target=worker, args=("same",)),
        threading.Thread(target=worker, args=("same",)),
        threading.Thread(target=worker, args=("other",)),
    ]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()

    assert max_by_key["same"] == 1
    assert max_by_key["other"] == 1
    assert max_total >= 2
    assert manager.active_lock_count() == 0


def test_server_lock_serializes_all_resource_keys_for_server():
    manager = ConcurrencyLockManager()
    entered = []
    barrier = threading.Barrier(3)

    def worker(key):
        barrier.wait()
        with manager.acquire("db", "serialized"):
            entered.append(("start", key))
            time.sleep(0.03)
            entered.append(("end", key))

    threads = [threading.Thread(target=worker, args=(str(i),)) for i in range(2)]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join(timeout=2)
        assert not thread.is_alive()

    assert entered[0][0] == "start"
    assert entered[1][0] == "end"
    assert entered[2][0] == "start"
    assert entered[3][0] == "end"
    assert manager.active_lock_count() == 0


def test_parallel_mode_does_not_allocate_lock():
    manager = ConcurrencyLockManager()

    with manager.acquire("db", "parallel"):
        assert manager.active_lock_count() == 0


def test_lock_entry_is_released_after_exception():
    manager = ConcurrencyLockManager()

    with pytest.raises(RuntimeError):
        with manager.acquire("db", "serialized"):
            raise RuntimeError("tool failed")

    assert manager.active_lock_count() == 0


def test_resource_lock_requires_key():
    manager = ConcurrencyLockManager()

    with pytest.raises(ValueError, match="resource key"):
        with manager.acquire("db", "resource_locked"):
            pass



def test_serialized_mode_excludes_resource_locked_and_parallel_operations():
    manager = ConcurrencyLockManager()
    resource_entered = threading.Event()
    release_resource = threading.Event()
    serialized_entered = threading.Event()
    parallel_entered = threading.Event()

    def hold_resource():
        with manager.acquire("excel", "resource_locked", "book-a"):
            resource_entered.set()
            release_resource.wait(timeout=2)

    def run_serialized():
        with manager.acquire("excel", "serialized"):
            serialized_entered.set()
            time.sleep(0.08)

    def run_parallel():
        with manager.acquire("excel", "parallel"):
            parallel_entered.set()

    resource_thread = threading.Thread(target=hold_resource)
    resource_thread.start()
    assert resource_entered.wait(timeout=1)

    serialized_thread = threading.Thread(target=run_serialized)
    serialized_thread.start()
    assert not serialized_entered.wait(timeout=0.05)

    release_resource.set()
    assert serialized_entered.wait(timeout=1)
    parallel_thread = threading.Thread(target=run_parallel)
    parallel_thread.start()
    assert not parallel_entered.wait(timeout=0.03)

    resource_thread.join(timeout=1)
    serialized_thread.join(timeout=1)
    parallel_thread.join(timeout=1)
    assert not resource_thread.is_alive()
    assert not serialized_thread.is_alive()
    assert not parallel_thread.is_alive()
    assert parallel_entered.is_set()


def test_audited_explorer_read_tools_are_parallel_and_mutators_remain_serialized():
    read_tools = {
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
    }
    explicit = {
        policy.tool: policy
        for policy in DEFAULT_CONCURRENCY_POLICIES.snapshot()
        if policy.server == "explorer"
    }

    assert set(explicit) == read_tools
    assert all(policy.mode == "parallel" for policy in explicit.values())
    for mutating_tool in ("export_tree_to_file", "replace_in_file", "write_file"):
        assert DEFAULT_CONCURRENCY_POLICIES.resolve("explorer", mutating_tool).policy.mode == "serialized"


def test_audited_git_history_and_search_tools_are_parallel_and_mutators_remain_serialized():
    read_tools = {"git_log", "git_blame", "git_grep"}
    explicit = {
        policy.tool: policy
        for policy in DEFAULT_CONCURRENCY_POLICIES.snapshot()
        if policy.server == "git"
    }

    assert set(explicit) == read_tools
    assert all(policy.mode == "parallel" for policy in explicit.values())
    for tool in ("git_status", "git_diff", "git_commit", "git_branch", "git_sync", "use_repo", "gh_api"):
        assert DEFAULT_CONCURRENCY_POLICIES.resolve("git", tool).policy.mode == "serialized"


def test_audited_excel_inspection_tools_are_parallel_and_writers_remain_serialized():
    read_tools = {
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
    }
    explicit = {
        policy.tool: policy
        for policy in DEFAULT_CONCURRENCY_POLICIES.snapshot()
        if policy.server == "excel"
    }

    assert set(explicit) == read_tools
    assert all(policy.mode == "parallel" for policy in explicit.values())
    for tool in ("update_cells", "write_range", "format_cells", "append_rows", "create_workbook", "diff_workbooks", "get_active_excel_window"):
        assert DEFAULT_CONCURRENCY_POLICIES.resolve("excel", tool).policy.mode == "serialized"



def test_unreviewed_stateful_servers_and_foreign_browsers_remain_serialized():
    unreviewed = {
        "rag": ("query_knowledge_base", "index_local_codebase", "delete_rag_collection"),
        "word": ("read_word_document", "edit_paragraph", "export_to_pdf"),
        "tsc": ("get_tsc_errors", "watch_project", "restart_tsc_watcher"),
        "excel-db": ("query_unified_sources", "sync_master_to_db", "db_to_excel_stream"),
        "ssh": ("ssh_exec", "sftp_read_file", "ssh_pty_read"),
        "arch": ("blueprint_trace", "blueprint_audit"),
        "terminal": ("terminal_run",),
        "playwright": ("browser_snapshot", "browser_click", "browser_navigate"),
        "chrome-devtools": ("take_snapshot", "click", "navigate_page"),
    }

    for server, tools in unreviewed.items():
        for tool in tools:
            assert DEFAULT_CONCURRENCY_POLICIES.resolve(server, tool).policy.mode == "serialized"
