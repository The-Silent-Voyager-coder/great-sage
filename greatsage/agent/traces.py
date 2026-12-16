"""Deterministic trace summaries and optimization suggestions.

Reads metadata-only agent-run rows from ``AgentRunStore``. Nothing here calls
a model, edits configuration, or changes routing: suggestions are advisory
and an operator decides whether to act on them. Token counts come only from
provider-reported usage (stored per run); zero-cost providers always report
``estimated_cost_usd: 0.0``.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

_ZERO_COST_NOTE = "zero-cost providers only: tokens are counted, dollar cost is $0.00"
_TOP_TOOLS = 10
_TOP_REASONS = 10
_MAX_SEQUENCE = 12
_MIN_PROVIDER_RUNS = 2


def _rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator else 0.0


def _avg(total: float, count: int) -> float:
    return round(total / count, 2) if count else 0.0


def _tool_list(run: Mapping[str, Any]) -> list[str]:
    raw = run.get("tool_ids")
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str) and item]


def summarize_runs(runs: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Aggregate outcome, latency, token, tool, and provider statistics."""
    total_runs = len(runs)
    states: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    tools: Counter[str] = Counter()
    provider_runs: defaultdict[str, list[Mapping[str, Any]]] = defaultdict(list)
    completed = 0
    tool_calls = 0
    failed_tool_calls = 0
    total_duration = 0.0
    prompt_tokens = 0
    completion_tokens = 0
    total_tokens = 0
    for run in runs:
        state = str(run.get("state") or "unknown")
        states[state] += 1
        if state == "completed":
            completed += 1
        reason = run.get("reason")
        if isinstance(reason, str) and reason:
            reasons[reason] += 1
        for tool_id in _tool_list(run):
            tools[tool_id] += 1
        provider = run.get("provider")
        provider_name = str(provider) if isinstance(provider, str) and provider else "unknown"
        provider_runs[provider_name].append(run)
        tool_calls += int(run.get("tool_calls") or 0)
        failed_tool_calls += int(run.get("failed_tool_calls") or 0)
        total_duration += float(run.get("duration_ms") or 0.0)
        prompt_tokens += int(run.get("prompt_tokens") or 0)
        completion_tokens += int(run.get("completion_tokens") or 0)
        total_tokens += int(run.get("total_tokens") or 0)

    providers: dict[str, dict[str, Any]] = {}
    for name in sorted(provider_runs):
        entries = provider_runs[name]
        runs_count = len(entries)
        provider_completed = sum(
            1 for entry in entries if str(entry.get("state") or "") == "completed"
        )
        provider_duration = sum(float(entry.get("duration_ms") or 0.0) for entry in entries)
        provider_tokens = sum(int(entry.get("total_tokens") or 0) for entry in entries)
        providers[name] = {
            "runs": runs_count,
            "completed": provider_completed,
            "success_rate": _rate(provider_completed, runs_count),
            "avg_duration_ms": _avg(provider_duration, runs_count),
            "total_tokens": provider_tokens,
            "avg_tokens": _avg(provider_tokens, runs_count),
        }

    top_tools = sorted(tools.items(), key=lambda item: (-item[1], item[0]))[:_TOP_TOOLS]
    top_reasons = sorted(
        reasons.items(), key=lambda item: (-item[1], item[0])
    )[:_TOP_REASONS]
    return {
        "runs": total_runs,
        "completed": completed,
        "success_rate": _rate(completed, total_runs),
        "states": dict(sorted(states.items())),
        "tool_calls": tool_calls,
        "failed_tool_calls": failed_tool_calls,
        "duration_ms": {
            "total": round(total_duration, 2),
            "average": _avg(total_duration, total_runs),
        },
        "tokens": {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": total_tokens,
            "average_per_run": _avg(total_tokens, total_runs),
        },
        "estimated_cost_usd": 0.0,
        "pricing_note": _ZERO_COST_NOTE,
        "providers": providers,
        "tools": dict(top_tools),
        "reasons": dict(top_reasons),
    }


def suggest_optimizations(runs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deterministic, advisory suggestions from recorded run metadata."""
    summary = summarize_runs(runs)
    provider_stats: dict[str, dict[str, Any]] = summary["providers"]
    reliable = [
        (name, stats)
        for name, stats in provider_stats.items()
        if name != "unknown" and stats["runs"] >= _MIN_PROVIDER_RUNS
    ]
    reliable.sort(key=lambda item: item[0])
    suggestions: list[dict[str, Any]] = []

    if len(reliable) >= 2:
        by_success = sorted(
            reliable,
            key=lambda item: (
                -item[1]["success_rate"],
                item[1]["avg_duration_ms"],
                item[0],
            ),
        )
        best_name, best_stats = by_success[0]
        worst_name, worst_stats = by_success[-1]
        if best_stats["success_rate"] - worst_stats["success_rate"] >= 0.2:
            suggestions.append(
                {
                    "kind": "routing",
                    "action": "prefer_provider",
                    "provider": best_name,
                    "over": worst_name,
                    "message": (
                        f"{best_name} completed {best_stats['completed']}/"
                        f"{best_stats['runs']} runs "
                        f"({best_stats['success_rate'] * 100:.0f}%) vs "
                        f"{worst_name} {worst_stats['completed']}/"
                        f"{worst_stats['runs']} "
                        f"({worst_stats['success_rate'] * 100:.0f}%); prefer "
                        f"{best_name} when both are available."
                    ),
                }
            )
        else:
            comparable = [
                item
                for item in reliable
                if best_stats["success_rate"] - item[1]["success_rate"] <= 0.1
            ]
            fastest = min(
                comparable,
                key=lambda item: (item[1]["avg_duration_ms"], item[0]),
            )
            slowest = max(
                comparable,
                key=lambda item: (item[1]["avg_duration_ms"], item[0]),
            )
            fastest_ms = fastest[1]["avg_duration_ms"]
            slowest_ms = slowest[1]["avg_duration_ms"]
            if (
                fastest[0] != slowest[0]
                and slowest_ms > 0
                and fastest_ms <= slowest_ms * 0.7
            ):
                suggestions.append(
                    {
                        "kind": "routing",
                        "action": "prefer_provider",
                        "provider": fastest[0],
                        "over": slowest[0],
                        "message": (
                            f"{fastest[0]} averaged {fastest_ms:.0f} ms vs "
                            f"{slowest[0]} {slowest_ms:.0f} ms with comparable "
                            f"success; prefer {fastest[0]} for faster replies."
                        ),
                    }
                )

    for name, stats in sorted(reliable, key=lambda item: (item[1]["success_rate"], item[0])):
        if stats["success_rate"] < 0.5:
            suggestions.append(
                {
                    "kind": "reliability",
                    "action": "review_provider",
                    "provider": name,
                    "message": (
                        f"{name} completed only {stats['completed']}/{stats['runs']} "
                        f"runs ({stats['success_rate'] * 100:.0f}%); review its "
                        "failure reasons before relying on it."
                    ),
                }
            )

    sequences: Counter[tuple[str, ...]] = Counter()
    for run in runs:
        if str(run.get("state") or "") != "completed":
            continue
        sequence = tuple(_tool_list(run))
        if 2 <= len(sequence) <= _MAX_SEQUENCE:
            sequences[sequence] += 1
    repeated = sorted(
        ((sequence, count) for sequence, count in sequences.items() if count >= 2),
        key=lambda item: (-item[1], item[0]),
    )
    for sequence, count in repeated[:5]:
        joined = " -> ".join(sequence)
        suggestions.append(
            {
                "kind": "skill",
                "action": "save_skill",
                "tool_ids": list(sequence),
                "runs": count,
                "message": (
                    f"{count} completed runs used the same tool sequence "
                    f"({joined}); consider saving it as a skill."
                ),
            }
        )
    return suggestions[:10]
