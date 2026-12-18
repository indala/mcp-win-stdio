"""Tests for planning-only engineering intent and capability mapping."""

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for package_src in (ROOT_DIR / "packages").glob("*/src"):
    sys.path.insert(0, str(package_src))
sys.path.insert(0, str(ROOT_DIR / "src"))

from mcp_win_stdio.server.engineering import (
    classify_engineering_intent,
    plan_engineering_task,
)


def test_author_lifecycle_is_not_misclassified_as_security():
    result = classify_engineering_intent("Audit the IJITEST author submission lifecycle end to end")
    assert result["intent"] == "engineering_audit"
    assert "auth" not in result["matched_signals"]


def test_security_and_bug_intents_are_classified():
    security = classify_engineering_intent("Audit authentication and authorization vulnerabilities")
    bug = classify_engineering_intent("Investigate a regression causing submission API failures")
    assert security["intent"] == "security_audit"
    assert bug["intent"] == "bug_investigation"


def test_engineering_plan_uses_installed_capabilities_without_executing_tools():
    calls = []

    def fake_search(query, server, limit, detail):
        calls.append((query, server, limit, detail))
        return [{
            "server": server,
            "tool": f"{server}_inspect",
            "signature": f"{server}_inspect(path: string)",
            "description": f"Inspect through {server}",
        }]

    installed = {
        name: {"name": name}
        for name in ("explorer", "arch", "db", "tsc", "terminal", "git", "rag")
    }
    result = plan_engineering_task(
        "Audit the author submission lifecycle end to end",
        project_path="E:/mohan/lab/IJITEST",
        max_tools_per_stage=3,
        search_fn=fake_search,
        server_discovery_fn=lambda: installed,
    )

    assert result["status"] == "plan_ready"
    assert result["plan_id"].startswith("plan-")
    assert result["execution_mode"] == "planning_only"
    assert result["execution_started"] is False
    assert result["safety"]["child_tools_executed"] is False
    assert result["safety"]["project_files_modified"] is False
    assert result["project_path"] == "E:/mohan/lab/IJITEST"
    assert len(result["stages"]) == 6
    assert result["stages"][0]["id"] == "project_reconnaissance"
    assert result["stages"][1]["depends_on"] == ["project_reconnaissance"]
    assert result["stages"][0]["recommended_tools"][0]["server"] in ("explorer", "arch")
    assert calls
    assert ("get_directory_tree workspace_summary find_files", "explorer", 3, False) in calls
    assert ("blueprint_feature blueprint_audit", "arch", 3, False) in calls
    assert all(call[2] == 3 and call[3] is False for call in calls)


def test_plan_reports_missing_servers_and_empty_matches():
    result = plan_engineering_task(
        "Audit a project end to end",
        search_fn=lambda **kwargs: [],
        server_discovery_fn=lambda: {"explorer": {"name": "explorer"}},
    )
    assert result["status"] == "plan_ready"
    assert result["discovery_summary"]["stages_without_tool_matches"]
    assert result["discovery_summary"]["unavailable_candidate_servers"]


def test_external_mcp_capabilities_are_considered_when_matching():
    def fake_search(query, server, limit, detail):
        if server == "hostinger":
            return [{
                "server": server,
                "tool": "hosting_logs",
                "signature": "hosting_logs(service: string)",
                "description": "Read application logs from hosting",
            }]
        return []

    result = plan_engineering_task(
        "Investigate application failures",
        search_fn=fake_search,
        server_discovery_fn=lambda: {
            "explorer": {"name": "explorer", "type": "builtin"},
            "hostinger": {"name": "hostinger", "type": "foreign", "description": "Hosting operations"},
        },
    )
    assert any(
        "hostinger" in stage["candidate_servers"]
        for stage in result["stages"]
    )
    assert "hostinger" in result["server_capabilities"]
    assert "type" not in result["server_capabilities"]["hostinger"]


def test_unclassified_task_requests_clarification_instead_of_guessing():
    result = plan_engineering_task(
        "Please look at this codebase",
        server_discovery_fn=lambda: {"explorer": {"name": "explorer"}},
    )
    assert result["status"] == "needs_clarification"
    assert result["intent"]["intent"] == "unclassified"
    assert result["execution_started"] is False


def test_invalid_planner_arguments_are_rejected():
    assert plan_engineering_task(" ")["status"] == "error"
    assert plan_engineering_task("audit", max_tools_per_stage=0)["status"] == "error"
    assert plan_engineering_task("audit", max_tools_per_stage=True)["status"] == "error"


def test_server_discovery_failure_is_reported_without_execution():
    result = plan_engineering_task(
        "Audit the project",
        server_discovery_fn=lambda: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    assert result["status"] == "discovery_error"
    assert result["execution_started"] is False


def test_unrelated_remote_hosting_servers_are_excluded_from_local_test_coverage_plan():
    def fake_search(query, server, limit, detail):
        if server == "hostinger":
            return [{
                "server": "hostinger",
                "tool": "hosting_list_websites",
                "signature": "hosting_list_websites()",
                "description": "List hosted websites on Hostinger",
            }]
        return [{
            "server": server,
            "tool": f"{server}_test_tool",
            "signature": f"{server}_test_tool()",
            "description": "Inspect local test coverage",
        }]

    result = plan_engineering_task(
        "Investigate test coverage in the local repository",
        search_fn=fake_search,
        server_discovery_fn=lambda: {
            "explorer": {"name": "explorer", "type": "builtin"},
            "tsc": {"name": "tsc", "type": "builtin"},
            "terminal": {"name": "terminal", "type": "builtin"},
            "git": {"name": "git", "type": "builtin"},
            "hostinger": {"name": "hostinger", "type": "foreign", "description": "Hostinger cloud hosting and DNS"},
        },
    )
    assert result["status"] == "plan_ready"
    assert "hostinger" not in result["server_capabilities"]
    assert all(
        "hostinger" not in stage["candidate_servers"]
        for stage in result["stages"]
    )
