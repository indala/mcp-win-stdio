from mcp_win_stdio.core.context import ContextManager, SessionContext


def test_context_stack_push_pop():
    ctx = ContextManager()
    assert ctx.get("db_connection") is None

    # Set initial
    ctx.set("db_connection", "dev_db")
    assert ctx.get("db_connection") == "dev_db"

    # Push override
    ctx.push("db_connection", "prod_db")
    assert ctx.get("db_connection") == "prod_db"

    # Pop restores previous
    popped = ctx.pop("db_connection")
    assert popped == "prod_db"
    assert ctx.get("db_connection") == "dev_db"

    # Pop again restores empty
    popped2 = ctx.pop("db_connection")
    assert popped2 == "dev_db"
    assert ctx.get("db_connection") is None

def test_independent_stacks():
    ctx = ContextManager()
    ctx.set("db_connection", "mysql_local")
    ctx.set("ssh_host", "hetzner_node")
    ctx.set("workspace", "/projects/app")

    assert ctx.get("db_connection") == "mysql_local"
    assert ctx.get("ssh_host") == "hetzner_node"
    assert ctx.get("workspace") == "/projects/app"

    # Overriding ssh_host should not touch db_connection
    ctx.push("ssh_host", "aws_prod")
    assert ctx.get("ssh_host") == "aws_prod"
    assert ctx.get("db_connection") == "mysql_local"

def test_argument_resolution():
    ctx = ContextManager()
    ctx.set("db_connection", "postgres_stage")
    ctx.set("ssh_host", "remote_box")

    # DB tool missing connection
    args, injected = ctx.resolve_arguments(
        server="db",
        tool_name="read_query",
        arguments={"query": "SELECT 1;"},
        expected_params=["query", "connection"],
    )
    assert args["connection"] == "postgres_stage"
    assert injected == {"connection": "postgres_stage"}

    # Explicit argument wins over context
    args2, injected2 = ctx.resolve_arguments(
        server="db",
        tool_name="read_query",
        arguments={"query": "SELECT 1;", "connection": "explicit_db"},
        expected_params=["query", "connection"],
    )
    assert args2["connection"] == "explicit_db"
    assert injected2 == {}

def test_terminal_configuration_replaces_env_while_runs_merge_it():
    ctx = SessionContext()
    ctx.set("terminal", {"env": {"SAVED": "existing"}})

    configure_args, _ = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_configure",
        arguments={"env": {}},
    )
    assert configure_args["env"] == {}

    retained_args, _ = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_configure",
        arguments={"workspace": "project"},
    )
    assert retained_args["env"] == {"SAVED": "existing"}

    update_args, _ = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_configure",
        arguments={"env": {"NEW": "replacement"}},
    )
    assert update_args["env"] == {"NEW": "replacement"}

    run_args, _ = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_run",
        arguments={"env": {"CALL": "override"}},
    )
    assert run_args["env"] == {"SAVED": "existing", "CALL": "override"}

def test_snapshot_exposes_resource_context_without_server_activation():
    ctx = ContextManager()
    ctx.push("db_connection", "db_1")
    ctx.push("db_connection", "db_2")

    snap = ctx.snapshot()
    assert "server" not in snap
    assert snap["db_connection"]["active"] == "db_2"
    assert snap["db_connection"]["depth"] == 2

def test_multi_session_context_isolation():
    """Verify that multiple agent sessions retain isolated contexts without crosstalk."""
    ctx = ContextManager()

    # Session 1 (Antigravity): sets dev database
    ctx.set("db_connection", "app_db_dev", session_id="antigravity_agent")
    ctx.set("workspace", "/dev/app", session_id="antigravity_agent")

    # Session 2 (Claude): sets production analytics database
    ctx.set("db_connection", "analytics_prod", session_id="claude_desktop")
    ctx.set("ssh_host", "remote_cluster", session_id="claude_desktop")

    # Verify Antigravity's context is untouched
    assert ctx.get("db_connection", session_id="antigravity_agent") == "app_db_dev"
    assert ctx.get("workspace", session_id="antigravity_agent") == "/dev/app"
    assert ctx.get("ssh_host", session_id="antigravity_agent") is None

    # Verify Claude's context is untouched
    assert ctx.get("db_connection", session_id="claude_desktop") == "analytics_prod"
    assert ctx.get("ssh_host", session_id="claude_desktop") == "remote_cluster"
    assert ctx.get("workspace", session_id="claude_desktop") is None

    # Verify default session is unaffected
    assert ctx.get("db_connection") is None

def test_concurrent_session_access_and_pruning():
    """Verify thread-safe concurrent session access and LRU lifecycle pruning."""
    import concurrent.futures

    reg = ContextManager(max_sessions=10, max_idle_seconds=0.1)

    def worker(idx):
        sid = f"worker_{idx}"
        reg.set("db_connection", f"db_{idx}", session_id=sid)
        val = reg.get("db_connection", session_id=sid)
        return sid, val

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(worker, range(10)))

    for sid, val in results:
        expected_db = f"db_{sid.split('_')[1]}"
        assert val == expected_db

    # Sleep slightly to trigger max_idle_seconds expiration
    import time
    time.sleep(0.15)

    # Access a new session to trigger prune
    reg.get_session("new_session")
    # Expired sessions should be pruned
    assert len(reg._sessions) <= 10

def test_lease_protected_session_lifecycle():
    """Verify active sessions under lease are never evicted, and capacity limits are enforced safely."""
    import time

    import pytest

    reg = ContextManager(max_sessions=3, max_idle_seconds=3600.0, active_lease_seconds=10.0)

    # Fill capacity with 3 active sessions
    reg.set("workspace", "/path/1", session_id="s1")
    reg.set("workspace", "/path/2", session_id="s2")
    reg.set("workspace", "/path/3", session_id="s3")

    sessions_meta = reg.list_sessions()
    assert len(sessions_meta) == 3
    for sm in sessions_meta:
        assert sm["is_active"] is True
        assert "idle_seconds" in sm
        assert "created_seconds_ago" in sm

    # Attempting to allocate when all 3 are active under lease must raise RuntimeError
    with pytest.raises(RuntimeError, match="Maximum active sessions limit"):
        reg.get_session("s4")

    # Manually age session 's1' beyond the 10.0s active lease
    reg._sessions["s1"].last_accessed_at = time.time() - 15.0

    # Listing sessions now shows s1 as not active
    meta_map = {m["session_id"]: m for m in reg.list_sessions()}
    assert meta_map["s1"]["is_active"] is False
    assert meta_map["s2"]["is_active"] is True

    # Now allocating s4 should safely evict inactive session 's1'
    s4 = reg.get_session("s4")
    assert s4.session_id == "s4"
    assert "s1" not in reg._sessions
    assert "s2" in reg._sessions
    assert "s3" in reg._sessions
    assert "s4" in reg._sessions

def test_full_capacity_regression_existing_sessions_accessible():
    """Verify existing sessions remain fully operational when registry is at capacity."""
    import pytest

    reg = ContextManager(max_sessions=3, max_idle_seconds=3600.0, active_lease_seconds=600.0)
    reg.set("workspace", "/project/alpha", session_id="alpha")
    reg.set("workspace", "/project/beta", session_id="beta")
    reg.set("workspace", "/project/gamma", session_id="gamma")

    # Creating a new session must be rejected
    with pytest.raises(RuntimeError, match="Maximum active sessions limit"):
        reg.get_session("delta")

    # Accessing and modifying existing sessions must succeed without raising RuntimeError
    assert reg.get("workspace", session_id="alpha") == "/project/alpha"
    reg.set("workspace", "/project/alpha_v2", session_id="alpha")
    assert reg.get("workspace", session_id="alpha") == "/project/alpha_v2"

    snap = reg.snapshot(session_id="beta")
    assert snap["workspace"]["active"] == "/project/beta"
    assert len(reg._sessions) == 3

def test_concurrent_creation_at_capacity():
    """Verify concurrent creation attempts at capacity maintain capacity invariant without evicting active sessions."""
    import concurrent.futures

    reg = ContextManager(max_sessions=3, max_idle_seconds=3600.0, active_lease_seconds=600.0)
    reg.set("workspace", "/initial/1", session_id="init_1")
    reg.set("workspace", "/initial/2", session_id="init_2")
    reg.set("workspace", "/initial/3", session_id="init_3")

    errors = []

    def try_create(idx):
        try:
            reg.get_session(f"new_{idx}")
            return "created"
        except RuntimeError as e:
            errors.append(str(e))
            return "rejected"

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        results = list(executor.map(try_create, range(10)))

    assert all(r == "rejected" for r in results)
    assert len(errors) == 10
    assert all("Maximum active sessions limit" in err for err in errors)

    # Invariant holds: exactly 3 initial sessions, none evicted
    assert len(reg._sessions) == 3
    assert set(reg._sessions.keys()) == {"init_1", "init_2", "init_3"}

def test_expired_session_pruned_on_retrieval():
    """Verify that retrieving a session past max_idle_seconds prunes it and returns a clean session."""
    import time

    reg = ContextManager(max_sessions=3, max_idle_seconds=60.0, active_lease_seconds=30.0)

    # 1. Populate session with context
    reg.set("workspace", "/old/workspace", session_id="exp_sid")
    assert reg.get("workspace", session_id="exp_sid") == "/old/workspace"

    # 2. Advance time beyond max_idle_seconds
    reg._sessions["exp_sid"].last_accessed_at = time.time() - 120.0

    # 3. Retrieving exp_sid must prune the expired session and allocate a fresh one
    fresh = reg.get_session("exp_sid")
    assert fresh.session_id == "exp_sid"
    # Old context stack must be discarded
    assert fresh.get("workspace") is None
    assert reg.get("workspace", session_id="exp_sid") is None

def test_transport_session_release_recovers_full_capacity():
    """Closed transport sessions release capacity without evicting live sessions."""
    import pytest

    reg = ContextManager(
        max_sessions=100,
        max_idle_seconds=7200.0,
        active_lease_seconds=1800.0,
    )
    for index in range(100):
        reg.set("workspace", f"/workspace/{index}", session_id=f"transport_{index}")

    with pytest.raises(RuntimeError, match="Maximum active sessions limit"):
        reg.get_session("transport_100")

    assert reg.release_session("transport_0") is True
    assert reg.release_session("transport_0") is False
    assert reg.get("workspace", session_id="transport_1") == "/workspace/1"

    import concurrent.futures

    def create_after_close(index):
        try:
            return reg.get_session(f"after_close_{index}").session_id
        except RuntimeError:
            return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        created = [sid for sid in executor.map(create_after_close, range(10)) if sid]

    assert len(created) == 1
    assert len(reg._sessions) == 100

def test_explicit_null_inherits_while_empty_values_are_preserved():
    """Explicit None/null inherits session context, whereas empty string or {} does not."""
    ctx = SessionContext()
    ctx.set("db_connection", "pg_main")
    ctx.set("ssh_host", "prod_box")
    ctx.set("workspace", "/repo/app")
    ctx.set("workbook", "/data/report.xlsx")
    ctx.set("terminal", {"type": "pwsh", "workspace": "/repo/app", "env": {"FOO": "bar"}})

    db_args, _ = ctx.resolve_arguments("db", "read_query", {"connection": None}, ["connection"])
    assert db_args["connection"] == "pg_main"

    ssh_args, _ = ctx.resolve_arguments("ssh", "ssh_exec", {"host": None}, ["host"])
    assert ssh_args["host"] == "prod_box"

    ws_args, _ = ctx.resolve_arguments("explorer", "scan", {"workspace_root": None}, ["workspace_root"])
    assert ws_args["workspace_root"] == "/repo/app"

    wb_args, _ = ctx.resolve_arguments("excel", "get_workbook_info", {"file_path": None}, ["file_path"])
    assert wb_args["file_path"] == "/data/report.xlsx"

    run_args, _ = ctx.resolve_arguments(
        "terminal",
        "terminal_run",
        {"command": "echo", "type": None, "workspace": None, "env": None},
    )
    assert run_args["type"] == "pwsh"
    assert run_args["workspace"] == "/repo/app"
    assert run_args["env"] == {"FOO": "bar"}

    # Empty string must NOT be silently replaced with session defaults
    empty_type_args, _ = ctx.resolve_arguments("terminal", "terminal_run", {"command": "echo", "type": ""})
    assert empty_type_args["type"] == ""

    empty_conn_args, _ = ctx.resolve_arguments("db", "read_query", {"connection": ""}, ["connection"])
    assert empty_conn_args["connection"] == ""

    # Empty dict env on terminal_configure clears rather than inheriting
    clear_env_args, _ = ctx.resolve_arguments("terminal", "terminal_configure", {"env": {}})
    assert clear_env_args["env"] == {}

def test_cross_server_context_injection_scoping():
    """Workbook, ssh_host, and db_connection must not leak into unrelated servers with generic param names."""
    ctx = SessionContext()
    ctx.set("db_connection", "pg_main")
    ctx.set("ssh_host", "prod_box")
    ctx.set("workbook", "/data/report.xlsx")

    # Word and Explorer use 'file_path' - must NOT receive Excel workbook
    word_args, word_inj = ctx.resolve_arguments("word", "get_document_layout", {}, ["file_path"])
    assert "file_path" not in word_args
    assert word_inj == {}

    exp_args, exp_inj = ctx.resolve_arguments("explorer", "read_file", {}, ["file_path"])
    assert "file_path" not in exp_args
    assert exp_inj == {}

    # DB add_connection uses 'host' - must NOT receive ssh_host
    db_add_args, db_add_inj = ctx.resolve_arguments("db", "add_connection", {}, ["name", "host", "port"])
    assert "host" not in db_add_args
    assert db_add_inj == {}

    # Non-DB server with 'connection' param must NOT receive db_connection
    other_args, other_inj = ctx.resolve_arguments("git", "some_tool", {}, ["connection"])
    assert "connection" not in other_args
    assert other_inj == {}

    # Eligible servers DO receive their scoped contexts
    excel_db_args, excel_db_inj = ctx.resolve_arguments(
        "excel-db", "import_sheet", {}, ["file_path", "connection"]
    )
    assert excel_db_args["file_path"] == "/data/report.xlsx"
    assert excel_db_args["connection"] == "pg_main"
    assert excel_db_inj == {"file_path": "/data/report.xlsx", "connection": "pg_main"}

def test_context_injection_server_scoping_prevents_cross_server_leakage():
    """Verify workbook, ssh_host, and db_connection only inject into eligible servers."""
    ctx = SessionContext()
    ctx.set("workbook", "C:/reports/sales.xlsx")
    ctx.set("ssh_host", "prod-ssh")
    ctx.set("db_connection", "prod-pg")

    # workbook must NOT inject into word or explorer even though both use file_path
    word_args, word_inj = ctx.resolve_arguments(
        server="word",
        tool_name="get_document_layout",
        arguments={},
        expected_params=["file_path"],
    )
    assert "file_path" not in word_args
    assert word_inj == {}

    explorer_args, explorer_inj = ctx.resolve_arguments(
        server="explorer",
        tool_name="read_file",
        arguments={},
        expected_params=["file_path"],
    )
    assert "file_path" not in explorer_args
    assert explorer_inj == {}

    # workbook DOES inject into excel and excel-db
    excel_args, excel_inj = ctx.resolve_arguments(
        server="excel",
        tool_name="get_workbook_info",
        arguments={},
        expected_params=["file_path"],
    )
    assert excel_args["file_path"] == "C:/reports/sales.xlsx"
    assert excel_inj == {"file_path": "C:/reports/sales.xlsx"}

    # ssh_host must NOT inject into db tools that accept a 'host' parameter
    db_add_args, db_add_inj = ctx.resolve_arguments(
        server="db",
        tool_name="add_connection",
        arguments={"name": "local"},
        expected_params=["name", "host", "port"],
    )
    assert "host" not in db_add_args
    assert db_add_inj == {}

    # db_connection must NOT inject into unrelated servers with a 'connection' param
    other_args, other_inj = ctx.resolve_arguments(
        server="git",
        tool_name="custom_tool",
        arguments={},
        expected_params=["connection"],
    )
    assert "connection" not in other_args
    assert other_inj == {}

def test_explicit_null_inherits_while_empty_string_is_preserved():
    """Explicit None triggers context inheritance; empty string is preserved without fallback."""
    ctx = SessionContext()
    ctx.set("db_connection", "pg_main")
    ctx.set("ssh_host", "host_main")
    ctx.set("workbook", "C:/data/book.xlsx")
    ctx.set("workspace", "C:/repo")
    ctx.set("terminal", {"type": "pwsh", "workspace": "C:/repo", "env": {"A": "1"}})

    # Explicit None inherits across all context types
    db_args, _ = ctx.resolve_arguments(
        server="db", tool_name="read_query", arguments={"connection": None}, expected_params=["connection"]
    )
    assert db_args["connection"] == "pg_main"

    ssh_args, _ = ctx.resolve_arguments(
        server="ssh", tool_name="ssh_exec", arguments={"host": None}, expected_params=["host"]
    )
    assert ssh_args["host"] == "host_main"

    wb_args, _ = ctx.resolve_arguments(
        server="excel", tool_name="get_workbook_info", arguments={"file_path": None}, expected_params=["file_path"]
    )
    assert wb_args["file_path"] == "C:/data/book.xlsx"

    ws_args, _ = ctx.resolve_arguments(
        server="explorer", tool_name="get_workspace_info", arguments={"workspace_root": None}, expected_params=["workspace_root"]
    )
    assert ws_args["workspace_root"] == "C:/repo"

    term_null_args, _ = ctx.resolve_arguments(
        server="terminal", tool_name="terminal_run", arguments={"type": None, "workspace": None, "command": "pwd"}
    )
    assert term_null_args["type"] == "pwsh"
    assert term_null_args["workspace"] == "C:/repo"

    # Empty string is NOT overwritten with session default
    term_empty_args, _ = ctx.resolve_arguments(
        server="terminal", tool_name="terminal_run", arguments={"type": "", "command": "pwd"}
    )
    assert term_empty_args["type"] == ""

def test_resolve_arguments_explicit_null_inherits_and_empty_string_does_not():
    ctx = SessionContext()
    ctx.set("db_connection", "pg_prod")
    ctx.set("ssh_host", "prod_box")
    ctx.set("workspace", "/projects/app")
    ctx.set("workbook", "/data/report.xlsx")
    ctx.set("terminal", {"type": "pwsh", "workspace": "/projects/term", "env": {"TOKEN": "abc"}})

    # Explicit None behaves identically to omission across all 5 context types
    db_args, db_inj = ctx.resolve_arguments(
        server="db",
        tool_name="read_query",
        arguments={"connection": None, "query": "SELECT 1"},
        expected_params=["query", "connection"],
    )
    assert db_args["connection"] == "pg_prod"
    assert db_inj == {"connection": "pg_prod"}

    ssh_args, ssh_inj = ctx.resolve_arguments(
        server="ssh",
        tool_name="ssh_exec",
        arguments={"host": None, "command": "uptime"},
        expected_params=["host", "command"],
    )
    assert ssh_args["host"] == "prod_box"
    assert ssh_inj == {"host": "prod_box"}

    term_args, term_inj = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_run",
        arguments={"type": None, "workspace": None, "env": None, "command": "git"},
    )
    assert term_args["type"] == "pwsh"
    assert term_args["workspace"] == "/projects/term"
    assert term_args["env"] == {"TOKEN": "abc"}
    assert term_inj["type"] == "pwsh"

    arch_args, arch_inj = ctx.resolve_arguments(
        server="arch",
        tool_name="analyze_dependencies",
        arguments={"workspace_root": None},
        expected_params=["workspace_root"],
    )
    assert arch_args["workspace_root"] == "/projects/app"
    assert arch_inj == {"workspace_root": "/projects/app"}

    xl_args, xl_inj = ctx.resolve_arguments(
        server="excel",
        tool_name="get_workbook_info",
        arguments={"file_path": None},
        expected_params=["file_path"],
    )
    assert xl_args["file_path"] == "/data/report.xlsx"
    assert xl_inj == {"file_path": "/data/report.xlsx"}

    # Explicit empty string is preserved (not treated as missing/None)
    term_empty, term_empty_inj = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_run",
        arguments={"type": "", "command": "git"},
    )
    assert term_empty["type"] == ""
    assert "type" not in term_empty_inj

def test_resolve_arguments_prevents_cross_server_context_leakage():
    ctx = SessionContext()
    ctx.set("db_connection", "pg_prod")
    ctx.set("ssh_host", "prod_box")
    ctx.set("workbook", "/data/sales.xlsx")

    # workbook must NOT leak into word or explorer file_path
    word_args, word_inj = ctx.resolve_arguments(
        server="word",
        tool_name="get_document_layout",
        arguments={},
        expected_params=["file_path"],
    )
    assert "file_path" not in word_args
    assert word_inj == {}

    explorer_args, explorer_inj = ctx.resolve_arguments(
        server="explorer",
        tool_name="read_file_lines",
        arguments={"file_path": None},
        expected_params=["file_path"],
    )
    assert explorer_args["file_path"] is None
    assert explorer_inj == {}

    # ssh_host must NOT leak into db tools that accept a 'host' parameter
    db_add_args, db_add_inj = ctx.resolve_arguments(
        server="db",
        tool_name="add_connection",
        arguments={"name": "local"},
        expected_params=["name", "host", "port"],
    )
    assert "host" not in db_add_args
    assert db_add_inj == {}

    # db_connection must NOT leak into non-db servers
    ssh_conn_args, ssh_conn_inj = ctx.resolve_arguments(
        server="ssh",
        tool_name="some_tool",
        arguments={},
        expected_params=["connection"],
    )
    assert "connection" not in ssh_conn_args
    assert ssh_conn_inj == {}

    # excel-db remains eligible for both workbook and db_connection
    xldb_args, xldb_inj = ctx.resolve_arguments(
        server="excel-db",
        tool_name="import_excel_to_db",
        arguments={},
        expected_params=["file_path", "connection"],
    )
    assert xldb_args["file_path"] == "/data/sales.xlsx"
    assert xldb_args["connection"] == "pg_prod"
    assert xldb_inj == {"file_path": "/data/sales.xlsx", "connection": "pg_prod"}

def test_terminal_start_inherits_workspace_alias_and_configured_env(tmp_path):
    ctx = SessionContext()
    ctx.set_terminal_alias("project", str(tmp_path))
    ctx.set("terminal", {"type": "powershell", "workspace": str(tmp_path), "env": {"SAVED": "existing"}})

    alias_args, injected = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_start",
        arguments={"workspace": "project", "env": {"CALL": "override"}},
    )
    assert alias_args["workspace"] == str(tmp_path)
    assert alias_args["type"] == "powershell"
    assert alias_args["env"] == {"SAVED": "existing", "CALL": "override"}
    assert injected["workspace_alias"] == "project"

    inherited_args, _ = ctx.resolve_arguments(
        server="terminal",
        tool_name="terminal_start",
        arguments={},
    )
    assert inherited_args["workspace"] == str(tmp_path)
    assert inherited_args["type"] == "powershell"
    assert inherited_args["env"] == {"SAVED": "existing"}
