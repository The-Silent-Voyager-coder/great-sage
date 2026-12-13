"""Time- and window-scoped approval for a desktop control session.

A control session is an explicit operator grant: for a bounded number of
minutes and actions, it may approve clicks, typing, and metadata-only screen
reads. It never grants a generic auto-approval switch:

- only ``gui.click`` and ``gui.type`` are approved, and only when the request
  carries a ``window`` that exactly matches the session window (case-insensitive);
- only ``gui.screenshot`` / ``vision.capture`` / ``vision.locate`` are approved
  for observation, and only without an output path (no saved pixels);
- every other tool falls back to the caller's provider, or is denied;
- the grant expires on a monotonic clock and stops at the action cap.

The GUI tools independently verify that the foreground window title contains
the requested ``window`` before acting, so a stale approval cannot click into
whatever happens to be in front.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from greatsage.exceptions import ToolValidationError
from greatsage.tools.approval import ApprovalProvider
from greatsage.tools.models import ApprovalOutcome, Tool, ToolRequest

ACTION_TOOLS = frozenset({"gui.click", "gui.type"})
OBSERVE_TOOLS = frozenset({"gui.screenshot", "vision.capture", "vision.locate"})
_OUTPUT_ARGUMENTS = ("out", "output_path")

DEFAULT_MINUTES = 5.0
MAX_MINUTES = 15.0
DEFAULT_MAX_ACTIONS = 20
MAX_ACTIONS = 100


@dataclass
class ControlSession:
    """A bounded desktop-control grant; all state is in-memory only."""

    window: str
    minutes: float = DEFAULT_MINUTES
    max_actions: int = DEFAULT_MAX_ACTIONS
    clock: Callable[[], float] = time.monotonic
    _started: float = field(init=False, repr=False)
    _actions: int = field(default=0, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.window, str):
            raise ToolValidationError("control session window must be a string")
        window = self.window.strip()
        if not window:
            raise ToolValidationError("control session requires a non-empty window")
        if len(window) > 200:
            raise ToolValidationError("control session window is capped at 200 characters")
        if isinstance(self.minutes, bool) or not isinstance(self.minutes, (int, float)):
            raise ToolValidationError("control session minutes must be a number")
        if not 0 < self.minutes <= MAX_MINUTES:
            raise ToolValidationError(
                f"control session minutes must be in (0, {MAX_MINUTES:g}]"
            )
        if isinstance(self.max_actions, bool) or not isinstance(self.max_actions, int):
            raise ToolValidationError("control session max_actions must be an integer")
        if not 1 <= self.max_actions <= MAX_ACTIONS:
            raise ToolValidationError(
                f"control session max_actions must be in 1..{MAX_ACTIONS}"
            )
        self.window = window
        self._started = self.clock()

    @property
    def deadline(self) -> float:
        return self._started + self.minutes * 60.0

    def expired(self) -> bool:
        return self.clock() >= self.deadline

    def remaining_seconds(self) -> float:
        return max(0.0, self.deadline - self.clock())

    def actions_used(self) -> int:
        with self._lock:
            return self._actions

    def actions_remaining(self) -> int:
        with self._lock:
            return max(0, self.max_actions - self._actions)

    def allows(self, request: ToolRequest, tool: Tool) -> tuple[bool, str]:
        """Return (allowed, reason) for one approval request."""
        if self.expired():
            return False, "control session expired"
        if tool.id in ACTION_TOOLS:
            requested = request.arguments.get("window")
            if not isinstance(requested, str) or not requested.strip():
                return False, "control action requires a window"
            if requested.strip().casefold() != self.window.casefold():
                return False, "requested window does not match the control session"
        elif tool.id in OBSERVE_TOOLS:
            for name in _OUTPUT_ARGUMENTS:
                if request.arguments.get(name) not in (None, ""):
                    return False, "screen reads cannot save pixels in a control session"
        else:
            return False, "tool is outside the control session"
        with self._lock:
            if self._actions >= self.max_actions:
                return False, "control session action limit reached"
        return True, "control session approved"

    def consume(self) -> None:
        """Count one approved action; callers should hold no other lock."""
        with self._lock:
            self._actions += 1

    def snapshot(self) -> dict[str, Any]:
        return {
            "window": self.window,
            "remaining_seconds": round(self.remaining_seconds(), 1),
            "actions_used": self.actions_used(),
            "actions_remaining": self.actions_remaining(),
            "max_actions": self.max_actions,
        }


class ScopedControlApprovalProvider(ApprovalProvider):
    """Approve only the session's bounded GUI actions; delegate the rest."""

    def __init__(
        self,
        session: ControlSession,
        *,
        fallback: ApprovalProvider | None = None,
    ) -> None:
        self.session = session
        self._fallback = fallback

    def request_approval(
        self, request: ToolRequest, tool: Tool, reason: str
    ) -> ApprovalOutcome:
        allowed, detail = self.session.allows(request, tool)
        if allowed:
            self.session.consume()
            return ApprovalOutcome.APPROVED
        if self._fallback is not None:
            return self._fallback.request_approval(request, tool, reason)
        return ApprovalOutcome.DENIED
