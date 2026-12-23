"""
Unit tests for mws composite workflow engine.
"""

import json
import tempfile
from pathlib import Path
from unittest.mock import MagicMock

from mcp_win_stdio.cli import cmd_workflow
from mcp_win_stdio.core.workflows import (
    delete_workflow,
    list_workflows,
    load_workflow,
    resolve_template_value,
    run_workflow,
    save_workflow,
)


def test_resolve_template_value():
    context = {
        "host": "production-api",
        "port": 8080,
        "steps": {
            "get_users": {
                "status": "success",
                "count": 42,
                "users": [{"id": 1, "name": "Alice"}, {"id": 2, "name": "Bob"}],
            }
        },
    }

    # 1. String interpolation
    assert resolve_template_value("Host is {{ host }} on port {{ port }}", context) == "Host is production-api on port 8080"

    # 2. Full object resolution (preserves type)
    users = resolve_template_value("{{ steps.get_users.users }}", context)
    assert isinstance(users, list)
    assert len(users) == 2
    assert users[0]["name"] == "Alice"

    # 3. Numeric resolution
    assert resolve_template_value("{{ steps.get_users.count }}", context) == 42

    # 4. Nested dict & list resolution
    raw_dict = {
        "target": "{{ host }}",
        "items": ["prefix_{{ port }}", "{{ steps.get_users.count }}"],
    }
    resolved_dict = resolve_template_value(raw_dict, context)
    assert resolved_dict["target"] == "production-api"
    assert resolved_dict["items"] == ["prefix_8080", 42]

    # 5. Missing variable kept intact
    assert resolve_template_value("Value {{ missing }}", context) == "Value {{ missing }}"


def test_workflow_lifecycle():
    with tempfile.TemporaryDirectory() as tmpdir:
        proj_root = Path(tmpdir)

        sample_def = {
            "title": "SSH Deployment Pipeline",
            "description": "Builds and deploys application via SSH",
            "parameters": {
                "host": {"type": "string", "default": "staging-01"},
            },
            "steps": [
                {
                    "id": "step_check",
                    "server": "ssh",
                    "tool": "test_host",
                    "arguments": {"host": "{{ host }}"},
                },
                {
                    "id": "step_pull",
                    "server": "ssh",
                    "tool": "ssh_exec",
                    "arguments": {"host": "{{ host }}", "command": "git pull"},
                },
            ],
        }

        # 1. Save workflow in project scope
        res_save = save_workflow("deploy_staging", sample_def, scope="project", project_root=proj_root)
        assert res_save["status"] == "success"
        assert res_save["steps_count"] == 2
        assert Path(res_save["path"]).exists()

        # 2. List workflows
        wfs = list_workflows(project_root=proj_root)
        matched = [w for w in wfs if w["name"] == "deploy_staging"]
        assert len(matched) == 1
        assert matched[0]["steps_count"] == 2
        assert matched[0]["scope"] == "project"

        # 3. Load workflow
        loaded = load_workflow("deploy_staging", project_root=proj_root)
        assert loaded is not None
        assert loaded["title"] == "SSH Deployment Pipeline"
        assert len(loaded["steps"]) == 2

        # 4. Delete workflow
        res_del = delete_workflow("deploy_staging", project_root=proj_root)
        assert res_del["deleted"] is True
        assert not Path(res_save["path"]).exists()


def test_run_workflow_execution_and_piping():
    wf_def = {
        "name": "data_pipeline",
        "parameters": {
            "source_table": {"type": "string", "default": "orders"},
        },
        "steps": [
            {
                "id": "fetch_data",
                "server": "db",
                "tool": "read_query",
                "arguments": {"query": "SELECT * FROM {{ source_table }}"},
                "halt_on_failure": True,
            },
            {
                "id": "export_excel",
                "server": "excel",
                "tool": "create_workbook",
                "arguments": {
                    "source": "{{ steps.fetch_data.rows }}",
                    "title": "Export of {{ source_table }}",
                },
                "halt_on_failure": True,
            },
        ],
    }

    calls = []

    def mock_caller(server: str, tool: str, args: dict):
        calls.append((server, tool, args))
        if tool == "read_query":
            return {"status": "success", "rows": [{"order_id": 101, "amount": 250}]}
        elif tool == "create_workbook":
            return {"status": "success", "file": "orders.xlsx"}
        return {}

    # Run with default parameter
    res = run_workflow(wf_def, call_tool_fn=mock_caller)
    assert res["status"] == "success"
    assert res["steps_completed"] == 2
    assert len(calls) == 2

    # Verify first call received default param
    assert calls[0] == ("db", "read_query", {"query": "SELECT * FROM orders"})

    # Verify second call received piped output from first call
    assert calls[1] == (
        "excel",
        "create_workbook",
        {
            "source": [{"order_id": 101, "amount": 250}],
            "title": "Export of orders",
        },
    )


def test_run_workflow_halt_on_error():
    wf_def = {
        "name": "failing_pipeline",
        "steps": [
            {
                "id": "step1",
                "server": "ssh",
                "tool": "test_host",
                "arguments": {"host": "bad-host"},
                "halt_on_failure": True,
            },
            {
                "id": "step2",
                "server": "ssh",
                "tool": "ssh_exec",
                "arguments": {"command": "echo should not run"},
            },
        ],
    }

    def failing_caller(server: str, tool: str, args: dict):
        if tool == "test_host":
            return {"isError": True, "error": "Connection timed out"}
        return {"status": "success"}

    res = run_workflow(wf_def, call_tool_fn=failing_caller)
    assert res["status"] == "halted_on_error"
    assert res["failed_step"] == "step1"
    assert res["steps_completed"] == 0
    assert res["steps_successful"] == 0
    assert res["steps_failed"] == 1
    assert res["steps_skipped"] == 1
    assert res["steps_executed"] == 1
    assert len(res["trace"]) == 2
    assert res["trace"][0]["status"] == "error"
    assert res["trace"][1]["status"] == "skipped"
    assert res["trace"][1]["step_id"] == "step2"


def test_cli_workflow_commands(capsys):
    with tempfile.TemporaryDirectory() as tmpdir:
        proj_root = Path(tmpdir)
        save_workflow(
            "cli_test_wf",
            {
                "title": "CLI Test Workflow",
                "steps": [{"server": "tsc", "tool": "get_error_summary"}],
            },
            scope="project",
            project_root=proj_root,
        )

        # Mock args for list
        args_list = MagicMock()
        args_list.wf_action = "list"
        args_list.wf_name = None

        import os
        old_cwd = os.getcwd()
        try:
            os.chdir(tmpdir)
            cmd_workflow(args_list)
            captured = capsys.readouterr().out
            assert "cli_test_wf" in captured
            assert "CLI Test Workflow" in captured

            # Test view
            args_view = MagicMock()
            args_view.wf_action = "view"
            args_view.wf_name = "cli_test_wf"
            cmd_workflow(args_view)
            captured_view = capsys.readouterr().out
            parsed = json.loads(captured_view)
            assert parsed["title"] == "CLI Test Workflow"

            # Test delete
            args_del = MagicMock()
            args_del.wf_action = "delete"
            args_del.wf_name = "cli_test_wf"
            cmd_workflow(args_del)
            captured_del = capsys.readouterr().out
            assert "deleted" in captured_del.lower()
        finally:
            os.chdir(old_cwd)


def test_workflow_dry_run_and_output_piping():
    wf_def = {
        "title": "Build and Deploy",
        "parameters": {"env": {"type": "string", "default": "staging"}},
        "steps": [
            {
                "id": "get_sha",
                "server": "git",
                "tool": "git_log",
                "arguments": {"limit": 1},
            },
            {
                "id": "deploy",
                "server": "ssh",
                "tool": "ssh_exec",
                "arguments": {
                    "command": "deploy.sh --env {{ env }} --commit {{ steps.get_sha.output.sha }}"
                },
            },
        ],
    }

    # 1. Test dry_run execution
    dry_res = run_workflow(wf_def, parameters={"env": "production"}, dry_run=True)
    assert dry_res["status"] == "dry_run_plan"
    assert dry_res["dry_run"] is True
    assert len(dry_res["plan"]) == 2
    assert "deploy.sh --env production" in dry_res["plan"][1]["resolved_arguments"]["command"]
    assert "<unresolved_runtime_output: steps.get_sha.output.sha>" in dry_res["plan"][1]["resolved_arguments"]["command"]

    # 2. Test actual piping with mock caller
    def mock_caller(server, tool, args):
        if tool == "git_log":
            return {"sha": "c0ffee123", "author": "developer"}
        if tool == "ssh_exec":
            return {"stdout": f"Successfully executed {args['command']}"}
        return {}

    run_res = run_workflow(wf_def, parameters={"env": "prod"}, call_tool_fn=mock_caller)
    assert run_res["status"] == "success"
    assert len(run_res["trace"]) == 2
    # Check that {{ steps.get_sha.output.sha }} resolved to c0ffee123
    assert "deploy.sh --env prod --commit c0ffee123" in run_res["trace"][1]["output"]["stdout"]


def test_workflow_error_handling_and_recovery():
    # Test on_failure recovery step and continue_on_error
    wf_def = {
        "title": "Fault Tolerant Workflow",
        "steps": [
            {
                "id": "step_fail",
                "server": "db",
                "tool": "read_query",
                "arguments": {"query": "SELECT * FROM missing_table"},
                "continue_on_error": True,
                "on_failure": {
                    "server": "db",
                    "tool": "read_query",
                    "arguments": {"query": "SELECT 'recovered' as status"},
                },
            },
            {
                "id": "step_followup",
                "server": "explorer",
                "tool": "workspace_summary",
                "arguments": {"path": "."},
            },
        ],
    }

    def mock_caller(server, tool, args):
        if "missing_table" in args.get("query", ""):
            return {"isError": True, "error": "relation missing_table does not exist"}
        if "recovered" in args.get("query", ""):
            return {"status": "success", "recovered": True}
        return {"summary": "workspace ok"}

    res = run_workflow(wf_def, call_tool_fn=mock_caller)
    assert res["status"] == "completed_with_errors"
    assert res["steps_successful"] == 1
    assert res["steps_failed"] == 1
    assert len(res["trace"]) == 2
    assert res["trace"][0]["status"] == "error"
    assert "recovery" in res["trace"][0]
    assert res["trace"][0]["recovery"]["status"] == "success"
    assert res["trace"][1]["status"] == "success"

    # Test when recovery itself fails
    wf_def_fail_rec = {
        "title": "Double Failure Workflow",
        "steps": [
            {
                "id": "step1",
                "server": "db",
                "tool": "read_query",
                "arguments": {"query": "bad query"},
                "continue_on_error": True,
                "on_failure": {
                    "server": "ssh",
                    "tool": "ssh_exec",
                    "arguments": {"command": "reboot"},
                },
            }
        ],
    }

    def failing_caller(server, tool, args):
        if tool == "read_query":
            return {"isError": True, "error": "syntax error"}
        raise ConnectionResetError("SSH host unreachable")

    res_fail = run_workflow(wf_def_fail_rec, call_tool_fn=failing_caller)
    assert res_fail["status"] == "completed_with_errors"
    assert res_fail["steps_failed"] == 1
    # Both original error and recovery error are preserved
    step_rec = res_fail["trace"][0]
    assert step_rec["output"]["error"] == "syntax error"
    assert step_rec["recovery"]["status"] == "recovery_failed"
    assert "SSH host unreachable" in step_rec["recovery"]["error"]


def test_workflow_failure_at_first_middle_and_final_steps():
    """Verify exact trace and counter accounting for failure at first, middle, and final steps."""
    wf_template = {
        "title": "Three Step Workflow",
        "steps": [
            {"id": "step1", "server": "db", "tool": "read_query", "halt_on_failure": True},
            {"id": "step2", "server": "ssh", "tool": "ssh_exec", "halt_on_failure": True},
            {"id": "step3", "server": "excel", "tool": "preview_sheet", "halt_on_failure": True},
        ],
    }

    # Case 1: Failure at First Step
    def caller_fail_step1(server, tool, args):
        if tool == "read_query":
            return {"isError": True, "error": "Query failed"}
        return {"status": "success"}

    res1 = run_workflow(wf_template, call_tool_fn=caller_fail_step1)
    assert res1["status"] == "halted_on_error"
    assert res1["failed_step"] == "step1"
    assert res1["total_steps"] == 3
    assert res1["steps_completed"] == 0
    assert res1["steps_successful"] == 0
    assert res1["steps_failed"] == 1
    assert res1["steps_skipped"] == 2
    assert res1["steps_executed"] == 1
    assert len(res1["trace"]) == 3
    assert res1["trace"][0]["step_id"] == "step1"
    assert res1["trace"][0]["status"] == "error"
    assert res1["trace"][1]["step_id"] == "step2"
    assert res1["trace"][1]["status"] == "skipped"
    assert res1["trace"][2]["step_id"] == "step3"
    assert res1["trace"][2]["status"] == "skipped"

    # Case 2: Failure at Middle Step
    def caller_fail_step2(server, tool, args):
        if tool == "ssh_exec":
            return {"isError": True, "error": "Command failed"}
        return {"status": "success"}

    res2 = run_workflow(wf_template, call_tool_fn=caller_fail_step2)
    assert res2["status"] == "halted_on_error"
    assert res2["failed_step"] == "step2"
    assert res2["total_steps"] == 3
    assert res2["steps_completed"] == 1
    assert res2["steps_successful"] == 1
    assert res2["steps_failed"] == 1
    assert res2["steps_skipped"] == 1
    assert res2["steps_executed"] == 2
    assert len(res2["trace"]) == 3
    assert res2["trace"][0]["step_id"] == "step1"
    assert res2["trace"][0]["status"] == "success"
    assert res2["trace"][1]["step_id"] == "step2"
    assert res2["trace"][1]["status"] == "error"
    assert res2["trace"][2]["step_id"] == "step3"
    assert res2["trace"][2]["status"] == "skipped"

    # Case 3: Failure at Final Step
    def caller_fail_step3(server, tool, args):
        if tool == "preview_sheet":
            return {"isError": True, "error": "Sheet missing"}
        return {"status": "success"}

    res3 = run_workflow(wf_template, call_tool_fn=caller_fail_step3)
    assert res3["status"] == "halted_on_error"
    assert res3["failed_step"] == "step3"
    assert res3["total_steps"] == 3
    assert res3["steps_completed"] == 2
    assert res3["steps_successful"] == 2
    assert res3["steps_failed"] == 1
    assert res3["steps_skipped"] == 0
    assert res3["steps_executed"] == 3
    assert len(res3["trace"]) == 3
    assert res3["trace"][0]["step_id"] == "step1"
    assert res3["trace"][0]["status"] == "success"
    assert res3["trace"][1]["step_id"] == "step2"
    assert res3["trace"][1]["status"] == "success"
    assert res3["trace"][2]["step_id"] == "step3"
    assert res3["trace"][2]["status"] == "error"


def test_workflow_accounting_executed_equals_successful_plus_failed():
    """Verify steps_executed strictly equals successful + failed steps, and unknown status does not inflate count."""
    wf_def = {
        "title": "Strict Accounting Workflow",
        "steps": [
            {"id": "step1", "server": "db", "tool": "read_query"},
            {"id": "step2", "server": "ssh", "tool": "ssh_exec", "continue_on_error": True},
            {"id": "step3", "server": "excel", "tool": "preview_sheet"},
        ],
    }

    # Step 1 succeeds, Step 2 fails, Step 3 succeeds
    def mock_caller(server, tool, args):
        if tool == "ssh_exec":
            return {"isError": True, "error": "command failed"}
        return {"status": "success"}

    res = run_workflow(wf_def, call_tool_fn=mock_caller)
    assert res["steps_successful"] == 2
    assert res["steps_failed"] == 1
    assert res["steps_skipped"] == 0
    # Exact invariant: steps_executed == steps_successful + steps_failed
    assert res["steps_executed"] == res["steps_successful"] + res["steps_failed"]
    assert res["steps_executed"] == 3
    assert res["steps_completed"] == 2



def test_call_tool_legacy_positional_recovery():
    """Verify call_tool automatically recovers when invoked with legacy positional args (server, tool, args_dict)."""
    from unittest.mock import MagicMock, patch

    from mcp_win_stdio.server.server import call_tool

    with patch("mcp_win_stdio.server.server.discover_available_servers") as mock_disc, \
         patch("mcp_win_stdio.server.process_pool.GLOBAL_POOL.lease") as mock_lease:
        mock_disc.return_value = {"ssh": MagicMock()}
        mock_proc = MagicMock()
        mock_proc.call_tool.return_value = {"output": "ok"}
        mock_lease.return_value.__enter__.return_value = mock_proc

        # Call with old positional order: server, tool, arguments
        res = call_tool("ssh", "ssh_exec", {"command": "echo test"})  # type: ignore[arg-type]
        assert res == {"output": "ok"}
        mock_proc.call_tool.assert_called_once_with(
            "ssh_exec", {"command": "echo test"}, serialize=False
        )


def test_server_run_workflow_invokes_call_tool_correctly(tmp_path):
    """Verify server.py run_workflow correctly maps (server, tool, args) to call_tool."""
    from unittest.mock import patch

    from mcp_win_stdio.server.server import run_workflow as server_run_workflow

    wf_def = {
        "title": "Redeploy Test",
        "steps": [
            {"id": "step1", "server": "ssh", "tool": "ssh_exec", "arguments": {"command": "uptime", "host": "prod"}},
        ],
    }

    with patch("mcp_win_stdio.core.workflows.load_workflow") as mock_load, \
         patch("mcp_win_stdio.server.server.call_tool") as mock_call_tool:
        mock_load.return_value = wf_def
        mock_call_tool.return_value = {"stdout": "up 10 days"}

        res = server_run_workflow(name="redeploy_test")
        assert res.get("status") == "success"
        mock_call_tool.assert_called_once_with(name="ssh_exec", arguments={"command": "uptime", "host": "prod"}, server="ssh")


def test_dag_diamond_concurrency_execution():
    """Verify diamond graph workflow executes independent steps concurrently across servers."""
    import time

    start_times = {}
    end_times = {}

    def mock_caller(server, tool, args):
        step_id = args.get("step_id")
        start_times[step_id] = time.perf_counter()
        if step_id in ("step2", "step3"):
            time.sleep(0.15)
        end_times[step_id] = time.perf_counter()
        return {"status": "ok", "step": step_id}

    wf = {
        "title": "Diamond Graph Workflow",
        "steps": [
            {"id": "step1", "server": "git", "tool": "git_status", "arguments": {"step_id": "step1"}},
            {"id": "step2", "server": "db", "tool": "read_query", "depends_on": ["step1"], "arguments": {"step_id": "step2"}},
            {"id": "step3", "server": "ssh", "tool": "ssh_exec", "depends_on": ["step1"], "arguments": {"step_id": "step3"}},
            {"id": "step4", "server": "word", "tool": "create_document", "depends_on": ["step2", "step3"], "arguments": {"step_id": "step4"}},
        ],
    }

    t0 = time.perf_counter()
    res = run_workflow(wf, call_tool_fn=mock_caller)
    total_elapsed = time.perf_counter() - t0

    assert res["status"] == "success"
    assert res["steps_successful"] == 4

    # Both step2 and step3 overlap in time (concurrency check)
    assert start_times["step2"] < end_times["step3"]
    assert start_times["step3"] < end_times["step2"]
    # Total runtime should be ~0.15s (concurrent) rather than >= 0.30s (sequential)
    assert total_elapsed < 0.28


def test_dag_branch_failure_skips_only_dependents():
    """Verify failure on one branch skips only dependent steps while allowing independent branches to finish."""
    def mock_caller(server, tool, args):
        step_id = args.get("step_id")
        if step_id == "step2":
            return {"isError": True, "error": "Database connection refused"}
        return {"status": "ok", "step": step_id}

    wf = {
        "title": "Branch Failure Workflow",
        "steps": [
            {"id": "step1", "server": "git", "tool": "git_status", "arguments": {"step_id": "step1"}},
            {"id": "step2", "server": "db", "tool": "read_query", "depends_on": ["step1"], "continue_on_error": True, "arguments": {"step_id": "step2"}},
            {"id": "step3", "server": "ssh", "tool": "ssh_exec", "depends_on": ["step1"], "arguments": {"step_id": "step3"}},
            {"id": "step4", "server": "word", "tool": "create_document", "depends_on": ["step2"], "arguments": {"step_id": "step4"}},
        ],
    }

    res = run_workflow(wf, call_tool_fn=mock_caller)
    assert res["status"] == "completed_with_errors"
    assert res["steps_successful"] == 2  # step1 and step3
    assert res["steps_failed"] == 1      # step2
    assert res["steps_skipped"] == 1     # step4

    # Trace is deterministic in declaration order
    trace = res["trace"]
    assert trace[0]["step_id"] == "step1" and trace[0]["status"] == "success"
    assert trace[1]["step_id"] == "step2" and trace[1]["status"] == "error"
    assert trace[2]["step_id"] == "step3" and trace[2]["status"] == "success"
    assert trace[3]["step_id"] == "step4" and trace[3]["status"] == "skipped"


def test_validate_workflow_self_and_cycle_rejection():
    """Verify preflight rejects self-dependencies and duplicate step IDs."""
    from mcp_win_stdio.core.workflows import validate_workflow_preflight

    # 1. Self dependency
    wf_self = {
        "title": "Self Dep",
        "steps": [
            {"id": "step1", "server": "git", "tool": "git_status", "depends_on": ["step1"]},
        ],
    }
    errs_self = validate_workflow_preflight(wf_self)
    assert any(e["type"] == "self_dependency" for e in errs_self)

    # 2. Duplicate step ID
    wf_dup = {
        "title": "Duplicate ID",
        "steps": [
            {"id": "step1", "server": "git", "tool": "git_status"},
            {"id": "step1", "server": "git", "tool": "git_diff"},
        ],
    }
    errs_dup = validate_workflow_preflight(wf_dup)
    assert any(e["type"] == "duplicate_step_id" for e in errs_dup)


def test_dag_same_server_calls_delegate_concurrency_to_gateway_policy():
    """The DAG scheduler does not add a server lock; the gateway policy owns safety."""
    import threading
    import time

    active = 0
    max_active = 0
    state_lock = threading.Lock()

    def mock_caller(server, tool, args):
        nonlocal active, max_active
        if server == "db":
            with state_lock:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.06)
            with state_lock:
                active -= 1
        return {"status": "ok", "step": args["step_id"]}

    wf = {
        "title": "Same Server Serialization Baseline",
        "execution_mode": "dag",
        "steps": [
            {"id": "db_a", "server": "db", "tool": "read_query", "arguments": {"step_id": "db_a"}},
            {"id": "db_b", "server": "db", "tool": "read_query", "arguments": {"step_id": "db_b"}},
            {"id": "after_a", "server": "git", "tool": "git_status", "arguments": {"step_id": "after_a"}},
        ],
    }

    result = run_workflow(wf, call_tool_fn=mock_caller)

    assert result["status"] == "success"
    assert result["steps_successful"] == 3
    assert max_active == 2


def test_explicit_dag_mode_runs_independent_steps_concurrently():
    """Explicit DAG mode enables parallel independent calls without synthetic dependencies."""
    import threading
    import time

    active = 0
    max_active = 0
    lock = threading.Lock()

    def mock_caller(server, tool, args):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.08)
        with lock:
            active -= 1
        return {"status": "success", "server": server}

    wf = {
        "name": "independent_batch",
        "execution_mode": "dag",
        "steps": [
            {"id": "first", "server": "db", "tool": "read_query", "arguments": {}},
            {"id": "second", "server": "git", "tool": "git_status", "arguments": {}},
        ],
    }

    result = run_workflow(wf, call_tool_fn=mock_caller)

    assert result["status"] == "success"
    assert result["steps_successful"] == 2
    assert max_active == 2
    assert [step["step_id"] for step in result["trace"]] == ["first", "second"]


def test_explicit_dag_mode_resolves_dependencies_and_continues_independent_branches():
    """Dependent calls receive completed outputs; failures skip dependents, not independent work."""
    calls = []

    def mock_caller(server, tool, args):
        calls.append((server, tool, args))
        if tool == "read_query":
            return {"status": "success", "rows": [{"id": 7}]}
        if tool == "create_workbook":
            assert args["rows"] == [{"id": 7}]
            return {"status": "success", "file": "result.xlsx"}
        if tool == "git_status":
            return {"status": "success", "branch": "main"}
        if tool == "broken":
            return {"isError": True, "error": "simulated failure"}
        raise AssertionError(f"Unexpected tool: {tool}")

    wf = {
        "name": "dependency_and_partial_batch",
        "execution_mode": "dag",
        "steps": [
            {"id": "fetch", "server": "db", "tool": "read_query", "arguments": {}, "halt_on_failure": False, "continue_on_error": True},
            {"id": "export", "server": "excel", "tool": "create_workbook", "arguments": {"rows": "{{ steps.fetch.rows }}"}, "depends_on": ["fetch"], "halt_on_failure": False, "continue_on_error": True},
            {"id": "independent", "server": "git", "tool": "git_status", "arguments": {}, "halt_on_failure": False, "continue_on_error": True},
            {"id": "failure", "server": "db", "tool": "broken", "arguments": {}, "halt_on_failure": False, "continue_on_error": True},
            {"id": "blocked", "server": "word", "tool": "create_document", "arguments": {}, "depends_on": ["failure"], "halt_on_failure": False, "continue_on_error": True},
        ],
    }

    result = run_workflow(wf, call_tool_fn=mock_caller)
    trace = {item["step_id"]: item for item in result["trace"]}

    assert trace["fetch"]["status"] == "success"
    assert trace["export"]["status"] == "success"
    assert trace["independent"]["status"] == "success"
    assert trace["failure"]["status"] == "error"
    assert trace["blocked"]["status"] == "skipped"
    assert ("excel", "create_workbook", {"rows": [{"id": 7}]}) in calls
    assert not any(tool == "create_document" for _, tool, _ in calls)



def test_validate_workflow_preflight_can_defer_contextual_required_arguments():
    from mcp_win_stdio.core.workflows import validate_workflow_preflight

    workflow = {
        "steps": [{
            "id": "inspect",
            "server": "test",
            "tool": "requires_workspace",
            "arguments": {},
        }]
    }
    tool_meta = {
        "parameters": {
            "type": "object",
            "properties": {"workspace": {"type": "string"}},
            "required": ["workspace"],
        }
    }
    def describe(_server, _tool):
        return tool_meta

    strict_errors = validate_workflow_preflight(workflow, catalog_describe_fn=describe)
    deferred_errors = validate_workflow_preflight(
        workflow,
        catalog_describe_fn=describe,
        validate_required_arguments=False,
    )

    assert any(error["type"] == "missing_required_argument" for error in strict_errors)
    assert not deferred_errors
