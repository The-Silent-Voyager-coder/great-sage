"""analysis.forecast tool tests (deterministic three-point Monte Carlo)."""

from __future__ import annotations

from pathlib import Path

import pytest

from greatsage.tools.analysis_tools import (
    DEFAULT_TRIALS,
    MAX_ESTIMATES,
    MAX_TRIALS,
    AnalysisForecastTool,
)
from greatsage.tools.models import ToolCategory, ToolContext, ToolRisk


def _context() -> ToolContext:
    return ToolContext(
        working_directory=Path("."),
        environment={},
        timeout_seconds=5.0,
        max_output_bytes=65536,
    )


def _estimates() -> list[dict[str, object]]:
    return [
        {"name": "design", "low": 2, "likely": 3, "high": 6},
        {"name": "build", "low": 4, "likely": 6, "high": 12},
    ]


def test_declaration_is_safe_and_typed() -> None:
    tool = AnalysisForecastTool()
    assert tool.id == "analysis.forecast"
    assert tool.risk_level is ToolRisk.SAFE
    assert tool.category is ToolCategory.SYSTEM
    assert tool.input_schema["required"] == ["estimates"]


def test_degenerate_estimates_are_exact() -> None:
    tool = AnalysisForecastTool()
    result = tool.execute(
        {
            "estimates": [
                {"name": "fixed-a", "low": 5, "likely": 5, "high": 5},
                {"name": "fixed-b", "low": 2.5, "likely": 2.5, "high": 2.5},
            ],
            "trials": 100,
            "target": 7.5,
        },
        _context(),
    )
    assert result.success is True and result.output is not None
    assert result.output["total"]["mean"] == 7.5
    assert result.output["total"]["min"] == 7.5
    assert result.output["total"]["max"] == 7.5
    assert result.output["total"]["p10"] == 7.5
    assert result.output["probability_at_or_below_target"] == 1.0
    assert result.output["items"][0]["expected"] == 5.0


def test_expected_values_and_probability() -> None:
    tool = AnalysisForecastTool()
    result = tool.execute(
        {"estimates": _estimates(), "trials": 5000, "seed": 7, "target": 10},
        _context(),
    )
    assert result.success is True and result.output is not None
    items = result.output["items"]
    # PERT mean = (low + 4*likely + high) / 6
    assert items[0]["expected"] == pytest.approx(3.333333, abs=1e-5)
    assert items[1]["expected"] == pytest.approx(6.666667, abs=1e-5)
    total = result.output["total"]
    assert total["p10"] <= total["p50"] <= total["p90"]
    assert 0.0 <= result.output["probability_at_or_below_target"] <= 1.0
    # Total is bounded by the sum of the low/high bounds.
    assert total["min"] >= 6.0 and total["max"] <= 18.0
    assert result.output["trials"] == 5000
    assert result.output["seed"] == 7


def test_same_seed_is_reproducible_and_different_seed_varies() -> None:
    tool = AnalysisForecastTool()
    args = {"estimates": _estimates(), "trials": 500, "seed": 11}
    first = tool.execute(args, _context()).output
    second = tool.execute(args, _context()).output
    assert first == second
    other = tool.execute({**args, "seed": 12}, _context()).output
    assert other is not None and first is not None
    assert other["total"] != first["total"]


def test_target_above_everything_is_certain_below_nothing_impossible() -> None:
    tool = AnalysisForecastTool()
    below = tool.execute(
        {"estimates": _estimates(), "trials": 100, "target": 100}, _context()
    )
    above = tool.execute(
        {"estimates": _estimates(), "trials": 100, "target": 0}, _context()
    )
    assert below.output is not None and above.output is not None
    assert below.output["probability_at_or_below_target"] == 1.0
    assert above.output["probability_at_or_below_target"] == 0.0


def test_default_trials_and_no_target() -> None:
    result = AnalysisForecastTool().execute({"estimates": _estimates()}, _context())
    assert result.success is True and result.output is not None
    assert result.output["trials"] == DEFAULT_TRIALS
    assert "probability_at_or_below_target" not in result.output
    assert "target" not in result.output


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"estimates": "nope"},
        {"estimates": []},
        {"estimates": [{"low": 1, "likely": 2, "high": 3}]},
        {"estimates": [{"name": "x", "low": 3, "likely": 2, "high": 1}]},
        {"estimates": [{"name": "x", "low": 1, "likely": "2", "high": 3}]},
        {"estimates": [{"name": "x", "low": True, "likely": 2, "high": 3}]},
        {"estimates": [{"name": "x", "low": float("nan"), "likely": 2, "high": 3}]},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}], "trials": 0},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}], "trials": True},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}], "trials": MAX_TRIALS + 1},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}], "seed": "a"},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}], "target": "a"},
        {"estimates": [{"name": "x", "low": 1, "likely": 2, "high": 3}] * (MAX_ESTIMATES + 1)},
    ],
)
def test_invalid_arguments_fail_closed(arguments: dict[str, object]) -> None:
    result = AnalysisForecastTool().execute(arguments, _context())
    assert result.success is False
    assert result.error
    assert result.output is None
