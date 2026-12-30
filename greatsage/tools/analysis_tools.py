"""Deterministic forecasting tool (analysis.forecast).

Covers the "prediction / simulation" gap with a pure-stdlib three-point PERT
Monte Carlo: low / most-likely / high estimates for one or more items become
per-item expected values, total percentiles, and an optional probability that
the total stays at or below a target. No AI calls, no network, seeded so a
schedule or skill replaying the same call gets the same answer. SAFE risk.
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

from greatsage.tools.models import BaseTool, ToolCategory, ToolContext, ToolResult, ToolRisk

MAX_ESTIMATES = 20
DEFAULT_TRIALS = 5000
MIN_TRIALS = 100
MAX_TRIALS = 20000
_NAME_MAX_CHARS = 80
_OUTPUT_ROUND = 6


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _pert_sample(rng: random.Random, low: float, likely: float, high: float) -> float:
    """Draw one PERT-beta sample; degenerate ranges return the constant."""
    if high <= low:
        return low
    span = high - low
    alpha = 1.0 + 4.0 * (likely - low) / span
    beta = 1.0 + 4.0 * (high - likely) / span
    return low + span * rng.betavariate(alpha, beta)


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """Nearest-rank percentile on a non-empty sorted list."""
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = max(0, min(len(sorted_values) - 1, math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[rank]


class AnalysisForecastTool(BaseTool):
    id = "analysis.forecast"
    name = "Forecast (three-point simulation)"
    description = (
        "Run a deterministic PERT Monte Carlo forecast from low / most-likely "
        "/ high estimates for one or more items. Returns each item's expected "
        "value, total mean and p10/p50/p90, and (with target) the probability "
        "the total stays at or below it. Pure local math; no AI, no network. "
        "SAFE."
    )
    version = "1.0.0"
    risk_level = ToolRisk.SAFE
    category = ToolCategory.SYSTEM
    capabilities = ("calculate", "predict")
    input_schema = {
        "type": "object",
        "properties": {
            "estimates": {
                "type": "array",
                "description": (
                    "1-20 items: {name, low, likely, high}; low <= likely <= high"
                ),
                "items": {"type": "object"},
            },
            "trials": {
                "type": "integer",
                "description": (
                    f"Monte Carlo samples ({MIN_TRIALS}-{MAX_TRIALS}, "
                    f"default {DEFAULT_TRIALS})"
                ),
            },
            "target": {
                "type": "number",
                "description": "optional threshold for P(total <= target)",
            },
            "seed": {
                "type": "integer",
                "description": "optional deterministic seed (default 0)",
            },
        },
        "required": ["estimates"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "method": {"type": "string"},
            "trials": {"type": "integer"},
            "seed": {"type": "integer"},
            "items": {"type": "array"},
            "total": {"type": "object"},
            "probability_at_or_below_target": {"type": "number"},
        },
        "required": ["method", "trials", "seed", "items", "total"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        started = time.monotonic()
        raw_estimates = arguments.get("estimates")
        if not isinstance(raw_estimates, list) or not raw_estimates:
            return self._failure("analysis.forecast requires 1-20 estimates", started)
        if len(raw_estimates) > MAX_ESTIMATES:
            return self._failure(
                f"analysis.forecast accepts at most {MAX_ESTIMATES} estimates",
                started,
            )

        estimates: list[tuple[str, float, float, float]] = []
        for index, item in enumerate(raw_estimates):
            if not isinstance(item, dict):
                return self._failure(
                    f"estimate #{index + 1} must be an object", started
                )
            name = item.get("name")
            if not isinstance(name, str) or not name.strip():
                return self._failure(
                    f"estimate #{index + 1} requires a non-empty name", started
                )
            name = name.strip()[:_NAME_MAX_CHARS]
            values: list[float] = []
            for field in ("low", "likely", "high"):
                number = _number(item.get(field))
                if number is None:
                    return self._failure(
                        f"estimate {name!r}: {field} must be a finite number", started
                    )
                values.append(number)
            low, likely, high = values
            if not (low <= likely <= high):
                return self._failure(
                    f"estimate {name!r}: expected low <= likely <= high", started
                )
            estimates.append((name, low, likely, high))

        trials_arg = arguments.get("trials", DEFAULT_TRIALS)
        if isinstance(trials_arg, bool) or not isinstance(trials_arg, int):
            return self._failure("trials must be an integer", started)
        if not MIN_TRIALS <= trials_arg <= MAX_TRIALS:
            return self._failure(
                f"trials must be between {MIN_TRIALS} and {MAX_TRIALS}", started
            )

        seed_arg = arguments.get("seed", 0)
        if isinstance(seed_arg, bool) or not isinstance(seed_arg, int):
            return self._failure("seed must be an integer", started)
        if abs(seed_arg) > 2**31:
            return self._failure("seed must be within +/- 2^31", started)

        target: float | None = None
        if "target" in arguments:
            target = _number(arguments.get("target"))
            if target is None:
                return self._failure("target must be a finite number", started)

        rng = random.Random(seed_arg)
        totals: list[float] = []
        item_means: dict[str, float] = {name: 0.0 for name, *_ in estimates}
        for _ in range(trials_arg):
            total = 0.0
            for name, low, likely, high in estimates:
                sample = _pert_sample(rng, low, likely, high)
                total += sample
                item_means[name] += sample
            totals.append(total)
        totals.sort()
        mean = sum(totals) / trials_arg
        items_out = [
            {
                "name": name,
                "expected": round((low + 4.0 * likely + high) / 6.0, _OUTPUT_ROUND),
                "simulated_mean": round(item_means[name] / trials_arg, _OUTPUT_ROUND),
            }
            for name, low, likely, high in estimates
        ]
        output: dict[str, Any] = {
            "method": "pert-monte-carlo",
            "trials": trials_arg,
            "seed": seed_arg,
            "items": items_out,
            "total": {
                "mean": round(mean, _OUTPUT_ROUND),
                "p10": round(_percentile(totals, 0.10), _OUTPUT_ROUND),
                "p50": round(_percentile(totals, 0.50), _OUTPUT_ROUND),
                "p90": round(_percentile(totals, 0.90), _OUTPUT_ROUND),
                "min": round(totals[0], _OUTPUT_ROUND),
                "max": round(totals[-1], _OUTPUT_ROUND),
            },
        }
        if target is not None:
            within = sum(1 for value in totals if value <= target)
            output["target"] = round(target, _OUTPUT_ROUND)
            output["probability_at_or_below_target"] = round(
                within / trials_arg, _OUTPUT_ROUND
            )
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output=output,
            duration_ms=(time.monotonic() - started) * 1000.0,
        )

    def _failure(self, error: str, started: float) -> ToolResult:
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=False,
            error=error,
            duration_ms=(time.monotonic() - started) * 1000.0,
        )
