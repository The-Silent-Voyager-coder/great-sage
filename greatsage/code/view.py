"""Structured presentation hooks for the interactive code terminal.

The line-oriented terminal writes pre-rendered strings through
``ObservatoryTheme``. The full-screen Textual app instead implements these
protocols so messages, panels, notices, progress lines, results, and
approval gates arrive as structured events and render as native widgets —
no ANSI parsing and no duplicated terminal logic.

This module carries no authority: every delegation, policy decision, and
approval still happens in ``DelegationService`` / ``ApprovalBroker`` and the
Phase 4 tool pipeline.
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class DelegationHooks(Protocol):
    """Output + approval callbacks used by ``run_delegation``."""

    def working(self) -> None:
        """The delegated task started."""
        ...

    def progress(self, text: str) -> None:
        """One redacted progress line from the delegation event stream."""
        ...

    def approval(self, pending: Any) -> str:
        """Present one pending permission gate and return the raw answer.

        ``pending`` is an ``ApprovalBroker.PendingApproval`` snapshot with
        redacted/bounded arguments. Returning a ``"y"``/``"yes"`` answer
        approves that single request; anything else denies it. Raising
        ``EOFError`` denies it, ``KeyboardInterrupt`` cancels the delegation.
        """
        ...

    def notice(self, text: str, tone: str = "muted") -> None:
        """A short status/notice line (tone: muted/sage/gold/warn/danger)."""
        ...


@runtime_checkable
class CodeView(DelegationHooks, Protocol):
    """Full presentation sink for ``CodeTerminal`` (the Textual app)."""

    def message(self, role: str, content: str) -> None:
        """One transcript message (user/assistant/notice)."""
        ...

    def clear(self) -> None:
        """Clear the rendered transcript (new or resumed session)."""
        ...

    def panel(self, title: str, lines: list[str], tone: str = "gold") -> None:
        """A titled information panel (help, status, sessions, diff, ...)."""
        ...

    def error(self, title: str, text: str) -> None:
        """An error card (delegation blocked/failed, invalid input, ...)."""
        ...

    def result(self, result: Any) -> None:
        """Terminal delegation summary line (state, files, permissions, time)."""
        ...
