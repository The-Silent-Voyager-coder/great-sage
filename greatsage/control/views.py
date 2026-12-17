"""Bounded, redacted views for control-plane plan/task payloads.

The dashboard is a presentation surface, not a data export. Plan arguments
and task errors can contain paths or pasted credentials, so these views keep
only the fields the operator needs to make a decision, redact secret-shaped
material, and cap every free-text field.
"""

from __future__ import annotations

import json
from typing import Any

from greatsage.tools.redaction import redact_secrets

MAX_GOAL = 400
MAX_DESCRIPTION = 400
MAX_ARGUMENTS = 600
MAX_ERROR = 1000
MAX_SUMMARY = 1000
MAX_ARTIFACTS = 20
MAX_MEMORY_TEXT = 8000


def memory_summary(item: dict[str, Any]) -> dict[str, Any]:
    """Metadata-only memory row; content is never included here."""
    return {
        "id": str(item.get("id", "")),
        "type": str(item.get("type", "")),
        "source": safe_text(item.get("source", ""), 120),
        "provenance": safe_text(item.get("provenance", ""), 120),
        "confidence": item.get("confidence"),
        "created_at": item.get("created_at"),
        "updated_at": item.get("updated_at"),
        "expires_at": item.get("expires_at"),
        "session_id": _optional_text(item.get("session_id"), 120),
        "score": item.get("score"),
        "match_reason": _optional_text(item.get("match_reason"), 200),
    }


def memory_detail(
    item: dict[str, Any], *, include_content: bool = False
) -> dict[str, Any]:
    """Memory metadata plus content only when the caller explicitly asked."""
    view = memory_summary(item)
    if include_content:
        content = item.get("content")
        if isinstance(content, str):
            view["content"] = content[:MAX_MEMORY_TEXT]
        elif isinstance(content, (dict, list)):
            try:
                view["content"] = json.dumps(
                    content, ensure_ascii=True, sort_keys=True
                )[:MAX_MEMORY_TEXT]
            except (TypeError, ValueError):
                view["content"] = "[unrenderable content]"
    return view


def safe_text(value: Any, limit: int) -> str:
    """Redact and truncate a free-text value for display."""
    text = redact_secrets("" if value is None else str(value)) or ""
    if len(text) > limit:
        return text[:limit] + "... [truncated]"
    return text


def _optional_text(value: Any, limit: int) -> str | None:
    text = safe_text(value, limit)
    return text or None


def _count(value: Any) -> int:
    """Non-negative integer count for metadata projections (no fabrication)."""
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _arguments_preview(value: Any) -> str:
    if not isinstance(value, dict) or not value:
        return ""
    try:
        raw = json.dumps(value, ensure_ascii=True, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = str(value)
    return safe_text(raw, MAX_ARGUMENTS)


def _artifacts(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [safe_text(item, MAX_ARGUMENTS) for item in value[:MAX_ARTIFACTS]]


def _step_view(step: dict[str, Any]) -> dict[str, Any]:
    raw_deps = step.get("depends_on")
    depends_on = [str(item) for item in raw_deps] if isinstance(raw_deps, list) else []
    return {
        "id": str(step.get("id", "")),
        "sequence": step.get("sequence"),
        "description": safe_text(step.get("description", ""), MAX_DESCRIPTION),
        "tool_id": str(step.get("tool_id", "")),
        "risk_estimate": str(step.get("risk_estimate", "")),
        "acceptance_criteria": safe_text(
            step.get("acceptance_criteria", ""), MAX_DESCRIPTION
        ),
        "rollback_hint": _optional_text(step.get("rollback_hint"), MAX_DESCRIPTION),
        "depends_on": depends_on,
        "arguments_preview": _arguments_preview(step.get("arguments")),
    }


def _plan_task_id(plan: dict[str, Any]) -> str | None:
    metadata = plan.get("metadata")
    if not isinstance(metadata, dict):
        return None
    task_id = metadata.get("task_id")
    return _optional_text(task_id, 120)


def _bounded_value(value: Any, depth: int = 0) -> Any:
    if isinstance(value, str):
        return safe_text(value, 400)
    if value is None or isinstance(value, (int, float, bool)):
        return value
    if depth >= 2:
        return "..."
    if isinstance(value, dict):
        return {
            str(key)[:80]: _bounded_value(item, depth + 1)
            for key, item in list(value.items())[:20]
        }
    if isinstance(value, (list, tuple)):
        return [_bounded_value(item, depth + 1) for item in list(value)[:20]]
    return safe_text(value, 200)


def bounded_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """One audit/log record with bounded values and redacted text."""
    return {
        str(key)[:80]: _bounded_value(value)
        for key, value in list(entry.items())[:20]
    }


def tool_view(description: dict[str, Any]) -> dict[str, Any]:
    capabilities = description.get("capabilities")
    return {
        "id": str(description.get("id", "")),
        "name": safe_text(description.get("name", ""), 160),
        "description": safe_text(description.get("description", ""), 300),
        "risk_level": str(description.get("risk_level", "")),
        "category": str(description.get("category", "")),
        "capabilities": (
            [safe_text(item, 80) for item in capabilities[:12]]
            if isinstance(capabilities, (list, tuple))
            else []
        ),
    }


def workspace_summary(info: dict[str, Any]) -> dict[str, Any]:
    """Bounded summary of one stored workspace scan."""
    structure = info.get("structure")
    entry_points = info.get("entry_points")
    return {
        "id": str(info.get("id", "")),
        "name": safe_text(info.get("name", ""), MAX_GOAL),
        "root": _optional_text(info.get("root"), MAX_GOAL),
        "project_type": str(info.get("project_type", "unknown")),
        "scanned_at": info.get("scanned_at"),
        "entry_points": len(entry_points) if isinstance(entry_points, list) else 0,
        "total_files": structure.get("total_files") if isinstance(structure, dict) else 0,
        "total_dirs": structure.get("total_dirs") if isinstance(structure, dict) else 0,
    }


def plan_summary(plan: dict[str, Any]) -> dict[str, Any]:
    steps = plan.get("steps")
    return {
        "id": str(plan.get("id", "")),
        "goal": safe_text(plan.get("goal", ""), MAX_GOAL),
        "status": str(plan.get("status", "")),
        "task_id": _plan_task_id(plan),
        "step_count": len(steps) if isinstance(steps, list) else 0,
        "updated_at": plan.get("updated_at"),
        "workspace_root": _optional_text(plan.get("workspace_root"), MAX_GOAL),
    }


def plan_detail(plan: dict[str, Any]) -> dict[str, Any]:
    view = plan_summary(plan)
    steps = plan.get("steps")
    view.update(
        {
            "workspace_id": plan.get("workspace_id"),
            "created_at": plan.get("created_at"),
            "steps": [
                _step_view(step)
                for step in (steps if isinstance(steps, list) else [])
                if isinstance(step, dict)
            ],
        }
    )
    return view


def task_summary(task: dict[str, Any]) -> dict[str, Any]:
    task_id = task.get("id") or task.get("task_id")
    return {
        "id": str(task_id or ""),
        "task_id": str(task_id or ""),
        "plan_id": str(task.get("plan_id", "")),
        "goal": safe_text(task.get("goal", ""), MAX_GOAL),
        "state": str(task.get("state", "")),
        "current_step": task.get("current_step"),
        "total_steps": task.get("total_steps"),
        "completed_steps": task.get("completed_steps"),
        "failed_steps": task.get("failed_steps"),
        "created_at": task.get("created_at"),
        "updated_at": task.get("updated_at"),
        "completed_at": task.get("completed_at"),
        "error": _optional_text(task.get("error"), MAX_ERROR),
    }


def _step_results(data: dict[str, Any]) -> list[dict[str, Any]]:
    results = data.get("step_results")
    if not isinstance(results, list):
        return []
    view: list[dict[str, Any]] = []
    for result in results:
        if not isinstance(result, dict):
            continue
        view.append(
            {
                "step_id": str(result.get("step_id", "")),
                "sequence": result.get("sequence"),
                "tool_id": str(result.get("tool_id", "")),
                "success": bool(result.get("success")),
                "duration_ms": result.get("duration_ms"),
                "error": _optional_text(result.get("error"), MAX_ERROR),
                "artifacts": _artifacts(result.get("artifacts")),
            }
        )
    return view


def _task_timeline(
    task: dict[str, Any],
    plan: dict[str, Any] | None,
    results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Merge plan steps with execution results into one bounded timeline."""
    by_id = {item["step_id"]: item for item in results}
    state = str(task.get("state", ""))
    current = task.get("current_step")
    try:
        current_step = int(current) if current is not None else 0
    except (TypeError, ValueError):
        current_step = 0
    plan_steps = plan.get("steps") if isinstance(plan, dict) else None
    timeline: list[dict[str, Any]] = []
    if isinstance(plan_steps, list):
        for step in plan_steps[:50]:
            if not isinstance(step, dict):
                continue
            step_id = str(step.get("id", ""))
            result = by_id.get(step_id)
            if result is not None:
                status = "completed" if result["success"] else "failed"
            elif state in ("pending", "running", "paused") and (
                step.get("sequence") == current_step + 1
            ):
                status = "running"
            else:
                status = "pending"
            timeline.append(
                {
                    "step_id": step_id,
                    "sequence": step.get("sequence"),
                    "description": safe_text(
                        step.get("description", ""), MAX_DESCRIPTION
                    ),
                    "tool_id": str(step.get("tool_id", "")),
                    "risk_estimate": str(step.get("risk_estimate", "")),
                    "status": status,
                    "duration_ms": result.get("duration_ms") if result else None,
                    "error": result.get("error") if result else None,
                    "artifacts": result.get("artifacts", []) if result else [],
                }
            )
        return timeline
    for result in results[:50]:
        timeline.append(
            {
                "step_id": result["step_id"],
                "sequence": result["sequence"],
                "description": "",
                "tool_id": result["tool_id"],
                "risk_estimate": "",
                "status": "completed" if result["success"] else "failed",
                "duration_ms": result["duration_ms"],
                "error": result["error"],
                "artifacts": result["artifacts"],
            }
        )
    return timeline


def task_detail(
    task: dict[str, Any], plan: dict[str, Any] | None = None
) -> dict[str, Any]:
    view = task_summary(task)
    results = _step_results(task)
    view["step_results"] = results
    if view["completed_steps"] is None:
        view["completed_steps"] = sum(1 for item in results if item["success"])
    if view["failed_steps"] is None:
        view["failed_steps"] = sum(1 for item in results if not item["success"])
    view["timeline"] = _task_timeline(task, plan, results)
    return view


def task_report(report: dict[str, Any]) -> dict[str, Any]:
    view = task_summary(report)
    view.update(
        {
            "duration_ms": report.get("duration_ms"),
            "summary": safe_text(report.get("summary", ""), MAX_SUMMARY),
            "artifacts": _artifacts(report.get("artifacts")),
            "step_results": _step_results(report),
        }
    )
    return view


def agent_run_summary(run: dict[str, Any]) -> dict[str, Any]:
    """Bounded metadata for one persisted agent run (no prompt/model text)."""
    task_id = run.get("task_id")
    return {
        "task_id": str(task_id or ""),
        "session_id": _optional_text(run.get("session_id"), 120),
        "state": str(run.get("state", "")),
        "source": str(run.get("source", "agent")),
        "steps": run.get("steps", 0),
        "tool_calls": run.get("tool_calls", 0),
        "failed_tool_calls": run.get("failed_tool_calls", 0),
        "duration_ms": run.get("duration_ms", 0.0),
        "provider": _optional_text(run.get("provider"), 120),
        "model": _optional_text(run.get("model"), 200),
        "error": _optional_text(run.get("error"), MAX_ERROR),
        "reason": _optional_text(run.get("reason"), MAX_SUMMARY),
        "content_length": run.get("content_length", 0),
        "prompt_tokens": _count(run.get("prompt_tokens")),
        "completion_tokens": _count(run.get("completion_tokens")),
        "total_tokens": _count(run.get("total_tokens")),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
    }


def agent_run_detail(run: dict[str, Any]) -> dict[str, Any]:
    view = agent_run_summary(run)
    raw_tools = run.get("tool_ids")
    tool_ids: list[str] = []
    if isinstance(raw_tools, (list, tuple)):
        for item in raw_tools[:100]:
            if isinstance(item, str) and item.strip():
                tool_ids.append(safe_text(item, 100))
    view.update(
        {
            "tool_output_bytes": run.get("tool_output_bytes", 0),
            "memory_references": run.get("memory_references", 0),
            "prompt_length": run.get("prompt_length", 0),
            "tool_ids": tool_ids,
        }
    )
    return view
