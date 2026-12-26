"""Validation and durable report generation for agent-collected engineering evidence."""

import json
import os
import tempfile
import uuid
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional

_MAX_EVIDENCE = 100
_MAX_FINDINGS = 100
_MAX_TEST_RESULTS = 100
_ALLOWED_EVIDENCE_STATUSES = {"observed", "partial", "blocked", "error"}
_ALLOWED_SEVERITIES = {"critical", "high", "medium", "low", "info"}
_ALLOWED_FINDING_STATUSES = {"confirmed", "suspected", "resolved", "false_positive"}
_ALLOWED_TEST_STATUSES = {"passed", "failed", "skipped", "not_run"}


def _clean_text(value: object, field: str, limit: int = 2000, required: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string.")
    cleaned = " ".join("".join(ch if ch >= " " else " " for ch in value).split())
    if required and not cleaned:
        raise ValueError(f"{field} must not be empty.")
    if len(cleaned) > limit:
        raise ValueError(f"{field} exceeds the {limit}-character limit.")
    return cleaned


def _clean_list(value: object, field: str, limit: int, item_limit: int = 1000) -> List[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{field} must be a list with at most {limit} items.")
    return [_clean_text(item, f"{field}[{index}]", item_limit, required=True) for index, item in enumerate(value)]


def _project_root(project_path: str) -> Path:
    if not isinstance(project_path, str) or not project_path.strip():
        raise ValueError("project_path must be a non-empty absolute path.")
    candidate = Path(project_path).expanduser()
    if not candidate.is_absolute():
        raise ValueError("project_path must be an absolute path.")
    try:
        root = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"project_path cannot be resolved: {type(exc).__name__}.") from exc
    if not root.is_dir():
        raise ValueError("project_path must point to an existing directory.")
    return root


def _ensure_report_directory(root: Path) -> Path:
    """Create report folders one level at a time and reject symlinks escaping the project."""
    current = root
    for part in (".mws", "reports", "engineering"):
        current = current / part
        if current.exists() or current.is_symlink():
            resolved = current.resolve(strict=True)
        else:
            current.mkdir()
            resolved = current.resolve(strict=True)
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError("Report directory path resolves outside the project root.") from exc
        if not resolved.is_dir():
            raise ValueError(f"Report directory component '{part}' is not a directory.")
        current = resolved
    return current


def _validate_source_refs(raw_refs: object, root: Path, field: str) -> List[Dict[str, Any]]:
    if raw_refs is None:
        return []
    if not isinstance(raw_refs, list) or len(raw_refs) > 20:
        raise ValueError(f"{field} must be a list with at most 20 source references.")
    refs: List[Dict[str, Any]] = []
    for index, raw in enumerate(raw_refs):
        if not isinstance(raw, dict):
            raise ValueError(f"{field}[{index}] must be an object.")
        relative = _clean_text(raw.get("path"), f"{field}[{index}].path", 500, required=True)
        source_path = Path(relative)
        if source_path.is_absolute() or ".." in source_path.parts:
            raise ValueError(f"{field}[{index}].path must be project-relative and cannot traverse parent directories.")
        try:
            resolved = (root / source_path).resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise ValueError(f"{field}[{index}].path must resolve to an existing file inside the project.") from exc
        if not resolved.is_file():
            raise ValueError(f"{field}[{index}].path must point to a file.")
        line_start = raw.get("line_start")
        line_end = raw.get("line_end")
        if line_start is not None and (not isinstance(line_start, int) or isinstance(line_start, bool) or line_start < 1):
            raise ValueError(f"{field}[{index}].line_start must be a positive integer.")
        if line_end is not None and (not isinstance(line_end, int) or isinstance(line_end, bool) or line_end < 1):
            raise ValueError(f"{field}[{index}].line_end must be a positive integer.")
        if line_end is not None and line_start is None:
            raise ValueError(f"{field}[{index}].line_start is required when line_end is supplied.")
        if line_start is not None and line_end is not None and line_end < line_start:
            raise ValueError(f"{field}[{index}].line_end cannot be less than line_start.")
        if line_end is not None or line_start is not None:
            try:
                with resolved.open("r", encoding="utf-8", errors="replace") as source_handle:
                    line_count = sum(1 for _ in source_handle)
            except OSError as exc:
                raise ValueError(f"{field}[{index}].path could not be read for line validation.") from exc
            if (line_start or 1) > line_count or (line_end or line_count) > line_count:
                raise ValueError(f"{field}[{index}] line range exceeds the file's {line_count} lines.")
        refs.append({
            "path": source_path.as_posix(),
            "line_start": line_start,
            "line_end": line_end,
            "note": _clean_text(raw.get("note", ""), f"{field}[{index}].note", 500),
        })
    return refs


def _normalize_evidence(items: object, root: Path, planned_stage_ids: Optional[set] = None) -> List[Dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > _MAX_EVIDENCE:
        raise ValueError(f"evidence must be a list with at most {_MAX_EVIDENCE} records.")
    normalized = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"evidence[{index - 1}] must be an object.")
        status = item.get("status", "observed")
        if not isinstance(status, str) or status not in _ALLOWED_EVIDENCE_STATUSES:
            raise ValueError(f"evidence[{index - 1}].status is not supported.")
        stage_id = _clean_text(item.get("stage_id", "unspecified"), f"evidence[{index - 1}].stage_id", 100, True)
        if planned_stage_ids and stage_id not in planned_stage_ids:
            raise ValueError(f"evidence[{index - 1}].stage_id '{stage_id}' is not present in planned_stage_ids.")
        normalized.append({
            "evidence_id": f"E{index:03d}",
            "stage_id": stage_id,
            "server": _clean_text(item.get("server", ""), f"evidence[{index - 1}].server", 100, True),
            "tool": _clean_text(item.get("tool", ""), f"evidence[{index - 1}].tool", 150, True),
            "status": status,
            "summary": _clean_text(item.get("summary", ""), f"evidence[{index - 1}].summary", 2000, True),
            "source_refs": _validate_source_refs(item.get("source_refs"), root, f"evidence[{index - 1}].source_refs"),
        })
    return normalized


def _normalize_findings(items: object, evidence_ids: set) -> List[Dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > _MAX_FINDINGS:
        raise ValueError(f"findings must be a list with at most {_MAX_FINDINGS} records.")
    normalized = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"findings[{index - 1}] must be an object.")
        severity = item.get("severity", "info")
        status = item.get("status", "suspected")
        if not isinstance(severity, str) or severity not in _ALLOWED_SEVERITIES or not isinstance(status, str) or status not in _ALLOWED_FINDING_STATUSES:
            raise ValueError(f"findings[{index - 1}] has an unsupported severity or status.")
        refs = _clean_list(item.get("evidence_ids", []), f"findings[{index - 1}].evidence_ids", 100, 20)
        if not refs:
            raise ValueError(f"findings[{index - 1}] must link to at least one evidence ID.")
        unknown = sorted(set(refs) - evidence_ids)
        if unknown:
            raise ValueError(f"findings[{index - 1}] references unknown evidence IDs: {', '.join(unknown)}.")
        normalized.append({
            "finding_id": f"F{index:03d}",
            "title": _clean_text(item.get("title", ""), f"findings[{index - 1}].title", 200, True),
            "severity": severity,
            "status": status,
            "description": _clean_text(item.get("description", ""), f"findings[{index - 1}].description", 3000, True),
            "evidence_ids": refs,
        })
    return normalized


def _normalize_tests(items: object) -> List[Dict[str, Any]]:
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > _MAX_TEST_RESULTS:
        raise ValueError(f"test_results must be a list with at most {_MAX_TEST_RESULTS} records.")
    normalized = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"test_results[{index - 1}] must be an object.")
        status = item.get("status", "not_run")
        if not isinstance(status, str) or status not in _ALLOWED_TEST_STATUSES:
            raise ValueError(f"test_results[{index - 1}].status is not supported.")
        normalized.append({
            "suite": _clean_text(item.get("suite", ""), f"test_results[{index - 1}].suite", 200, True),
            "status": status,
            "summary": _clean_text(item.get("summary", ""), f"test_results[{index - 1}].summary", 2000, True),
            "passed": item.get("passed"),
            "failed": item.get("failed"),
            "skipped": item.get("skipped"),
        })
        for count_name in ("passed", "failed", "skipped"):
            count = normalized[-1][count_name]
            if count is not None and (not isinstance(count, int) or isinstance(count, bool) or count < 0):
                raise ValueError(f"test_results[{index - 1}].{count_name} must be a non-negative integer.")
    return normalized


def _markdown_text(value: object) -> str:
    """Escape untrusted submitted text before rendering it into Markdown."""
    return escape(str(value), quote=False).replace("`", "&#96;")


def _render_markdown(report: Dict[str, Any]) -> str:
    lines = [
        f"# Engineering Report: {_markdown_text(report['task'])}",
        "",
        f"- **Report ID:** {_markdown_text(report['report_id'])}",
        f"- **Created (UTC):** {_markdown_text(report['created_at'])}",
        f"- **Project:** {_markdown_text(report['project_path'])}",
        f"- **Intent:** {_markdown_text(report['intent'] or 'unspecified')}",
        f"- **Plan ID:** {_markdown_text(report['plan_id'] or 'not supplied')}",
        "",
        "## Planned Stages",
        "",
    ]
    if report["planned_stage_ids"]:
        lines.extend([f"- {_markdown_text(stage_id)}" for stage_id in report["planned_stage_ids"]])
    else:
        lines.append("No plan stage IDs were supplied.")
    lines.extend(["", "## Findings", ""])
    if report["findings"]:
        for finding in report["findings"]:
            evidence_ids = ", ".join(finding["evidence_ids"]) or "No linked evidence"
            lines.extend([
                f"### [{finding['severity'].upper()}] {_markdown_text(finding['title'])}",
                "",
                f"**Status:** {finding['status']}",
                "",
                _markdown_text(finding["description"]),
                "",
                f"**Evidence:** {_markdown_text(evidence_ids)}",
                "",
            ])
    else:
        lines.extend(["No findings were submitted.", ""])
    lines.extend(["## Evidence", ""])
    if report["evidence"]:
        for evidence in report["evidence"]:
            lines.extend([
                f"### {evidence['evidence_id']} — {_markdown_text(evidence['stage_id'])}",
                "",
                f"- **Source:** `{_markdown_text(evidence['server'])}.{_markdown_text(evidence['tool'])}`",
                f"- **Status:** {evidence['status']}",
                f"- **Summary:** {_markdown_text(evidence['summary'])}",
            ])
            for source in evidence["source_refs"]:
                location = f":{source['line_start']}" if source["line_start"] else ""
                if source["line_end"] and source["line_end"] != source["line_start"]:
                    location += f"-{source['line_end']}"
                suffix = f" — {_markdown_text(source['note'])}" if source["note"] else ""
                lines.append(f"- **Source reference:** `{_markdown_text(source['path'])}{location}`{suffix}")
            lines.append("")
    else:
        lines.extend(["No evidence records were submitted.", ""])
    lines.extend(["## Test Results", ""])
    if report["test_results"]:
        for test in report["test_results"]:
            counts = ", ".join(f"{key}={test[key]}" for key in ("passed", "failed", "skipped") if test[key] is not None)
            suffix = f" ({counts})" if counts else ""
            lines.extend([f"- **{_markdown_text(test['suite'])} — {test['status']}**{suffix}: {_markdown_text(test['summary'])}"])
    else:
        lines.append("No test results were submitted.")
    lines.extend(["", "## Unresolved Questions", ""])
    lines.extend([f"- {_markdown_text(question)}" for question in report["unresolved_questions"]] or ["None submitted."])
    lines.extend([
        "",
        "## Evidence Quality Notes",
        "",
        "- Tool invocation success alone is not proof that application behavior is correct.",
        "- Findings are agent-submitted interpretations; review linked evidence before acting.",
        "- Source references are validated as existing project-relative files and line ranges.",
        "- This report records submitted evidence; it does not independently reproduce tool calls or tests.",
        "",
    ])
    return "\n".join(lines)


def create_engineering_report(
    task: str,
    project_path: str,
    intent: str = "",
    plan_id: str = "",
    planned_stage_ids: Optional[List[str]] = None,
    evidence: Optional[List[Dict[str, Any]]] = None,
    findings: Optional[List[Dict[str, Any]]] = None,
    test_results: Optional[List[Dict[str, Any]]] = None,
    unresolved_questions: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Validate agent-collected evidence and persist a JSON + Markdown report in the project."""
    try:
        clean_task = _clean_text(task, "task", 500, True)
        clean_intent = _clean_text(intent, "intent", 100)
        clean_plan_id = _clean_text(plan_id, "plan_id", 100)
        clean_stage_ids = _clean_list(planned_stage_ids, "planned_stage_ids", 30, 100)
        if len(clean_stage_ids) != len(set(clean_stage_ids)):
            raise ValueError("planned_stage_ids must not contain duplicates.")
        root = _project_root(project_path)
        clean_evidence = _normalize_evidence(evidence, root, set(clean_stage_ids))
        evidence_ids = {item["evidence_id"] for item in clean_evidence}
        clean_findings = _normalize_findings(findings, evidence_ids)
        clean_tests = _normalize_tests(test_results)
        clean_questions = _clean_list(unresolved_questions, "unresolved_questions", 100, 1000)

        resolved_report_dir = _ensure_report_directory(root)

        generated_at = datetime.now(UTC)
        created_at = generated_at.isoformat(timespec="seconds").replace("+00:00", "Z")
        stamp = generated_at.strftime("%Y%m%dT%H%M%SZ")
        report_id = f"eng-{stamp}-{uuid.uuid4().hex[:10]}"
        report = {
            "schema_version": 1,
            "report_id": report_id,
            "created_at": created_at,
            "project_path": str(root),
            "task": clean_task,
            "intent": clean_intent,
            "plan_id": clean_plan_id,
            "planned_stage_ids": clean_stage_ids,
            "evidence": clean_evidence,
            "findings": clean_findings,
            "test_results": clean_tests,
            "unresolved_questions": clean_questions,
            "provenance": {
                "evidence_submitted_by": "calling_agent",
                "independently_verified": False,
                "tool_execution_performed_by_report_writer": False,
            },
        }
        json_path = resolved_report_dir / f"{report_id}.json"
        markdown_path = resolved_report_dir / f"{report_id}.md"
        payloads = ((json_path, json.dumps(report, ensure_ascii=False, indent=2) + "\n"), (markdown_path, _render_markdown(report)))
        temporary_paths: List[Path] = []
        committed_paths: List[Path] = []
        try:
            for destination, content in payloads:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", newline="\n",
                    dir=resolved_report_dir, prefix=".mws-report-", suffix=".tmp", delete=False,
                ) as handle:
                    temporary = Path(handle.name)
                    temporary_paths.append(temporary)
                    handle.write(content)
                    handle.flush()
                    os.fsync(handle.fileno())
            for (destination, _), temporary in zip(payloads, temporary_paths):
                os.replace(temporary, destination)
                committed_paths.append(destination)
        except OSError:
            for temporary in temporary_paths:
                temporary.unlink(missing_ok=True)
            for destination in committed_paths:
                destination.unlink(missing_ok=True)
            raise

        return {
            "status": "created",
            "report_id": report_id,
            "project_path": str(root),
            "json_path": str(json_path),
            "markdown_path": str(markdown_path),
            "evidence_count": len(clean_evidence),
            "finding_count": len(clean_findings),
            "test_result_count": len(clean_tests),
            "unresolved_question_count": len(clean_questions),
            "independently_verified": False,
        }
    except (ValueError, OSError, RuntimeError) as exc:
        return {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
