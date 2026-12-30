"""Loop detection for the agent orchestrator (spec §11).

Two deterministic, structural guards:

- Identical tool calls (same tool_id and arguments) in a row indicate a loop.
  After `threshold` consecutive identical calls the detector reports a loop
  and the orchestrator stops the run ``limit_reached``/``loop_detection``.
- Consecutive calls to the same tool with *any* arguments (a "same-tool
  streak") are capped at ``SAME_TOOL_STREAK_LIMIT``. A weak model can rewrite
  its arguments forever (for example reworded search queries) without ever
  repeating an exact call; the streak guard stops that pattern with
  ``limit_reached``/``repeated_tool`` when the limit-th consecutive call to
  one tool is requested, whatever its arguments.

Detection is purely structural — no semantic analysis — and deterministic.
"""

from __future__ import annotations

import json

from greatsage.agent.models import ToolCall
from greatsage.exceptions import AgentValidationError

#: Hard guard: consecutive calls to one tool (any arguments) allowed before
#: the run stops with reason ``repeated_tool``. Reusing one tool for a handful
#: of distinct steps is normal; endless rewording of the same tool is a loop.
SAME_TOOL_STREAK_LIMIT = 4


def _signature(call: ToolCall) -> str:
    normalized = json.dumps(call.arguments, sort_keys=True, default=str)
    return f"{call.tool_id}:{normalized}"


class LoopDetector:
    """Counts consecutive identical calls and same-tool streaks."""

    def __init__(
        self,
        threshold: int,
        *,
        same_tool_limit: int = SAME_TOOL_STREAK_LIMIT,
    ) -> None:
        if threshold < 2:
            raise AgentValidationError(
                f"loop detection threshold must be >= 2, got {threshold}"
            )
        if same_tool_limit < 2:
            raise AgentValidationError(
                f"same-tool streak limit must be >= 2, got {same_tool_limit}"
            )
        self._threshold = threshold
        self._streak = 0
        self._last: str | None = None
        self._same_tool_limit = same_tool_limit
        self._tool_streak = 0
        self._last_tool: str | None = None

    @property
    def threshold(self) -> int:
        return self._threshold

    @property
    def streak(self) -> int:
        return self._streak

    @property
    def same_tool_limit(self) -> int:
        return self._same_tool_limit

    @property
    def tool_streak(self) -> int:
        return self._tool_streak

    def record(self, call: ToolCall) -> bool:
        """Record one call; returns True when the identical-call threshold is reached."""
        signature = _signature(call)
        if signature == self._last:
            self._streak += 1
        else:
            self._streak = 1
            self._last = signature
        return self._streak >= self._threshold

    def record_same_tool(self, call: ToolCall) -> bool:
        """Track consecutive calls to the same tool_id (arguments ignored).

        Returns True when the same-tool streak reaches its limit. Any call to
        a different tool resets the streak to 1.
        """
        if call.tool_id == self._last_tool:
            self._tool_streak += 1
        else:
            self._tool_streak = 1
            self._last_tool = call.tool_id
        return self._tool_streak >= self._same_tool_limit

    def reset(self) -> None:
        self._streak = 0
        self._last = None
        self._tool_streak = 0
        self._last_tool = None
