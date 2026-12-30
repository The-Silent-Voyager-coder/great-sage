"""Deterministic trace summaries and advisory suggestions (metadata only)."""

from __future__ import annotations

from typing import Any

from greatsage.agent.traces import suggest_optimizations, summarize_runs


def _run(
    *,
    state: str = "completed",
    provider: str | None = "nim",
    duration_ms: float = 100.0,
    total_tokens: int = 50,
    tool_ids: list[str] | None = None,
    reason: str | None = None,
    failed_tool_calls: int = 0,
) -> dict[str, Any]:
    return {
        "task_id": "t",
        "session_id": None,
        "state": state,
        "source": "cli",
        "steps": 1,
        "tool_calls": len(tool_ids or []),
        "failed_tool_calls": failed_tool_calls,
        "tool_output_bytes": 0,
        "duration_ms": duration_ms,
        "provider": provider,
        "model": "m",
        "error": None,
        "reason": reason,
        "memory_references": 0,
        "content_length": 1,
        "prompt_length": 1,
        "prompt_tokens": max(total_tokens - 10, 0),
        "completion_tokens": min(10, total_tokens),
        "total_tokens": total_tokens,
        "tool_ids": tool_ids or [],
        "started_at": "2026-12-16T00:00:00+00:00",
        "finished_at": "2026-12-16T00:00:01+00:00",
    }


def test_summarize_empty_runs() -> None:
    summary = summarize_runs([])
    assert summary["runs"] == 0
    assert summary["completed"] == 0
    assert summary["success_rate"] == 0.0
    assert summary["tokens"] == {
        "prompt": 0,
        "completion": 0,
        "total": 0,
        "average_per_run": 0.0,
    }
    assert summary["estimated_cost_usd"] == 0.0
    assert summary["providers"] == {}
    assert summary["tools"] == {}
    assert suggest_optimizations([]) == []


def test_summarize_aggregates_outcomes_tokens_latency_tools() -> None:
    runs = [
        _run(
            provider="nim",
            duration_ms=200.0,
            total_tokens=100,
            tool_ids=["filesystem.list", "filesystem.read"],
        ),
        _run(
            provider="nim",
            state="failed",
            duration_ms=400.0,
            total_tokens=60,
            reason="failure",
            failed_tool_calls=1,
        ),
        _run(
            provider="local",
            duration_ms=50.0,
            total_tokens=40,
            tool_ids=["filesystem.list"],
        ),
    ]
    summary = summarize_runs(runs)
    assert summary["runs"] == 3
    assert summary["completed"] == 2
    assert summary["success_rate"] == 0.6667
    assert summary["states"] == {"completed": 2, "failed": 1}
    assert summary["duration_ms"] == {"total": 650.0, "average": 216.67}
    assert summary["tokens"] == {
        "prompt": 170,
        "completion": 30,
        "total": 200,
        "average_per_run": 66.67,
    }
    assert summary["estimated_cost_usd"] == 0.0
    assert summary["tool_calls"] == 3
    assert summary["failed_tool_calls"] == 1
    assert summary["tools"] == {"filesystem.list": 2, "filesystem.read": 1}
    assert summary["reasons"] == {"failure": 1}
    nim = summary["providers"]["nim"]
    assert nim == {
        "runs": 2,
        "completed": 1,
        "success_rate": 0.5,
        "avg_duration_ms": 300.0,
        "total_tokens": 160,
        "avg_tokens": 80.0,
    }
    local = summary["providers"]["local"]
    assert local["runs"] == 1
    assert local["success_rate"] == 1.0
    assert local["avg_tokens"] == 40.0


def test_provider_without_name_is_grouped_as_unknown() -> None:
    runs = [_run(provider=None), _run(provider="")]
    summary = summarize_runs(runs)
    assert list(summary["providers"]) == ["unknown"]
    assert summary["providers"]["unknown"]["runs"] == 2


def test_routing_suggestion_prefers_higher_success_provider() -> None:
    runs = [
        _run(provider="nim", state="failed"),
        _run(provider="nim", state="failed"),
        _run(provider="local", state="completed"),
        _run(provider="local", state="completed"),
    ]
    suggestions = suggest_optimizations(runs)
    routing = [item for item in suggestions if item["kind"] == "routing"]
    assert len(routing) == 1
    assert routing[0]["action"] == "prefer_provider"
    assert routing[0]["provider"] == "local"
    assert routing[0]["over"] == "nim"
    assert "prefer local" in routing[0]["message"]
    reliability = [item for item in suggestions if item["kind"] == "reliability"]
    assert reliability and reliability[0]["provider"] == "nim"


def test_routing_suggestion_prefers_faster_comparable_provider() -> None:
    runs = [
        _run(provider="nim", duration_ms=900.0),
        _run(provider="nim", duration_ms=900.0),
        _run(provider="local", duration_ms=100.0),
        _run(provider="local", duration_ms=100.0),
    ]
    suggestions = suggest_optimizations(runs)
    routing = [item for item in suggestions if item["kind"] == "routing"]
    assert len(routing) == 1
    assert routing[0]["provider"] == "local"
    assert routing[0]["over"] == "nim"
    assert "faster" in routing[0]["message"]


def test_provider_with_single_run_does_not_trigger_routing() -> None:
    runs = [
        _run(provider="nim", state="failed"),
        _run(provider="local"),
    ]
    assert [item for item in suggest_optimizations(runs) if item["kind"] == "routing"] == []


def test_repeated_completed_tool_sequence_suggests_skill() -> None:
    runs = [
        _run(
            tool_ids=["filesystem.list", "filesystem.read"],
            duration_ms=100.0,
        ),
        _run(
            tool_ids=["filesystem.list", "filesystem.read"],
            duration_ms=120.0,
        ),
        _run(
            state="failed",
            tool_ids=["filesystem.list", "filesystem.read"],
            reason="failure",
        ),
        _run(tool_ids=["network.search"], duration_ms=100.0),
        _run(tool_ids=["network.search"], duration_ms=100.0),
    ]
    suggestions = suggest_optimizations(runs)
    skills = [item for item in suggestions if item["kind"] == "skill"]
    assert len(skills) == 1
    assert skills[0]["tool_ids"] == ["filesystem.list", "filesystem.read"]
    assert skills[0]["runs"] == 2
    assert "filesystem.list -> filesystem.read" in skills[0]["message"]


def test_long_or_single_step_sequences_are_not_suggested_as_skills() -> None:
    runs = [
        _run(tool_ids=["only"], duration_ms=100.0),
        _run(tool_ids=["only"], duration_ms=100.0),
        _run(tool_ids=[f"tool{i}" for i in range(15)], duration_ms=100.0),
        _run(tool_ids=[f"tool{i}" for i in range(15)], duration_ms=100.0),
    ]
    assert [item for item in suggest_optimizations(runs) if item["kind"] == "skill"] == []
