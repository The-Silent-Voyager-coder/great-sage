"""Typed request errors for the local control plane.

Kept in a small module of their own so both the state facade and the
dashboard chat surface raise the exact same classes the HTTP handler maps
onto 400/404/409/503 responses.
"""

from __future__ import annotations


class ControlValidationError(ValueError):
    """A control-plane request failed local validation."""


class ControlNotFoundError(ControlValidationError):
    """A requested plan, task, memory, chat, or run does not exist."""


class ControlUnavailableError(RuntimeError):
    """The subsystem required for a control-plane request is unavailable."""


class ControlBusyError(RuntimeError):
    """An execution or chat generation is already active."""
