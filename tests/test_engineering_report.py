"""Tests for evidence validation and durable engineering reports."""

import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
for package_src in (ROOT_DIR / "packages").glob("*/src"):
    sys.path.insert(0, str(package_src))
sys.path.insert(0, str(ROOT_DIR / "src"))

from mcp_win_stdio.server.engineering_report import create_engineering_report


def test_report_writes_markdown_and_machine_readable_json(tmp_path):
    source = tmp_path / "src" / "submission.py"
    source.parent.mkdir()
    source.write_text("def submit():\n    return True\n", encoding="utf-8")

    result = create_engineering_report(
        task="Audit author submission lifecycle",
        project_path=str(tmp_path),
        intent="engineering_audit",
        plan_id="plan-abc123",
        planned_stage_ids=["execution_trace"],
        evidence=[{
            "stage_id": "execution_trace",
            "server": "explorer",
            "tool": "read_file",
            "status": "observed",
            "summary": "<script>alert(1)</script> Submission handler delegates to the submission service.",
            "source_refs": [{"path": "src/submission.py", "line_start": 1, "line_end": 2}],
        }],
        findings=[{
            "title": "Submission service is invoked",
            "severity": "info",
            "status": "confirmed",
            "description": "The route delegates to the service.",
            "evidence_ids": ["E001"],
        }],
        test_results=[{
            "suite": "submission unit tests",
            "status": "passed",
            "summary": "All targeted tests passed.",
            "passed": 8,
            "failed": 0,
            "skipped": 1,
        }],
        unresolved_questions=["Is the external email delivery callback covered by integration tests?"],
    )

    assert result["status"] == "created"
    assert result["evidence_count"] == 1
    assert result["finding_count"] == 1
    json_path = Path(result["json_path"])
    markdown_path = Path(result["markdown_path"])
    assert json_path.is_file()
    assert markdown_path.is_file()
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["plan_id"] == "plan-abc123"
    assert payload["planned_stage_ids"] == ["execution_trace"]
    assert payload["evidence"][0]["source_refs"][0]["path"] == "src/submission.py"
    assert payload["findings"][0]["evidence_ids"] == ["E001"]
    assert payload["provenance"]["independently_verified"] is False
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "## Evidence" in markdown
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in markdown
    assert "<script>" not in markdown
    assert "src/submission.py:1-2" in markdown
    assert "## Test Results" in markdown
    assert "## Unresolved Questions" in markdown


def test_report_rejects_evidence_for_unknown_plan_stage(tmp_path):
    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
        planned_stage_ids=["execution_trace"],
        evidence=[{
            "stage_id": "security_boundaries",
            "server": "explorer",
            "tool": "grep_search",
            "summary": "Stage does not belong to the supplied plan.",
        }],
    )
    assert result["status"] == "error"
    assert "not present in planned_stage_ids" in result["error"]


def test_report_rejects_source_path_traversal(tmp_path):
    outside = tmp_path.parent / "outside.py"
    outside.write_text("secret = True\n", encoding="utf-8")
    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
        evidence=[{
            "stage_id": "trace",
            "server": "explorer",
            "tool": "read_file",
            "summary": "Attempted path traversal",
            "source_refs": [{"path": "../outside.py"}],
        }],
    )
    assert result["status"] == "error"
    assert "project-relative" in result["error"]


def test_report_rejects_source_line_ranges_outside_file(tmp_path):
    source = tmp_path / "module.py"
    source.write_text("one line\n", encoding="utf-8")
    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
        evidence=[{
            "stage_id": "trace",
            "server": "explorer",
            "tool": "read_file",
            "summary": "Source range test",
            "source_refs": [{"path": "module.py", "line_start": 1, "line_end": 2}],
        }],
    )
    assert result["status"] == "error"
    assert "line range exceeds" in result["error"]


def test_report_rejects_findings_linked_to_unknown_evidence(tmp_path):
    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
        findings=[{
            "title": "Unsubstantiated finding",
            "severity": "high",
            "status": "confirmed",
            "description": "This finding has no corresponding evidence record.",
            "evidence_ids": ["E999"],
        }],
    )
    assert result["status"] == "error"
    assert "unknown evidence IDs" in result["error"]


def test_report_rejects_malformed_status_types_without_crashing(tmp_path):
    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
        evidence=[{
            "stage_id": "trace",
            "server": "explorer",
            "tool": "read_file",
            "status": ["observed"],
            "summary": "Malformed status input",
        }],
    )
    assert result["status"] == "error"
    assert "status is not supported" in result["error"]


def test_report_rejects_report_directory_symlink_escape(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-external"
    outside.mkdir()
    mws_link = tmp_path / ".mws"
    try:
        mws_link.symlink_to(outside, target_is_directory=True)
    except OSError:
        import pytest
        pytest.skip("Directory symlinks are unavailable in this environment.")

    result = create_engineering_report(
        task="Audit project",
        project_path=str(tmp_path),
    )
    assert result["status"] == "error"
    assert "outside the project root" in result["error"]
    assert list(outside.iterdir()) == []


def test_report_rejects_absolute_project_path(tmp_path):
    result = create_engineering_report(task="Audit project", project_path="relative/project")
    assert result["status"] == "error"
    assert "absolute path" in result["error"]


def test_report_accepts_empty_evidence_but_does_not_claim_verification(tmp_path):
    result = create_engineering_report(
        task="Initial architecture review",
        project_path=str(tmp_path),
        unresolved_questions=["Which repository contains the production API?"],
    )
    assert result["status"] == "created"
    payload = json.loads(Path(result["json_path"]).read_text(encoding="utf-8"))
    assert payload["evidence"] == []
    assert payload["provenance"]["independently_verified"] is False
