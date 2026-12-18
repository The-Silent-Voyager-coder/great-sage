"""CLI wiring for ``greatsage code``."""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

from greatsage.code.terminal import CodeTerminal
from greatsage.code.theme import enable_virtual_terminal, should_use_color
from greatsage.code.validation import (
    normalize_model_selector,
    normalize_provider_name,
    normalize_session_id,
    resolve_workspace,
)
from greatsage.configuration.loader import load_config
from greatsage.core.runtime import Runtime
from greatsage.exceptions import (
    CodeSessionError,
    CodeValidationError,
    ConfigurationError,
    SageError,
)

_EXIT_OK = 0
_EXIT_FAILURE = 1
_EXIT_INVALID = 2


def _use_fullscreen(args: Any) -> bool:
    """Full-screen TUI only for an interactive, ANSI-capable terminal."""
    if bool(getattr(args, "plain", False)):
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except Exception:
        return False


def _validate_args(args: Any) -> None:
    resolve_workspace(getattr(args, "workspace", None))
    normalize_model_selector(getattr(args, "model", None))
    provider = getattr(args, "provider", None)
    if provider is not None and str(provider).strip():
        normalize_provider_name(provider)
    resume = getattr(args, "resume", None)
    if resume is not None and str(resume).strip():
        normalize_session_id(resume)


def run_code_command(args: Any) -> int:
    """Start the runtime, run the interactive code terminal, and stop cleanly."""
    try:
        _validate_args(args)
    except CodeValidationError as exc:
        print(f"greatsage code: {exc}", file=sys.stderr)
        return _EXIT_INVALID

    try:
        loaded = load_config(getattr(args, "config", None))
        runtime = Runtime(loaded.config)
        asyncio.run(runtime.start())
    except ConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return _EXIT_INVALID
    except SageError as exc:
        print(f"greatsage code: runtime startup failed: {exc}", file=sys.stderr)
        return _EXIT_FAILURE

    color = should_use_color(
        sys.stdout, no_color=bool(getattr(args, "no_color", False))
    )
    if color:
        enable_virtual_terminal(sys.stdout)

    try:
        if _use_fullscreen(args):
            from greatsage.code.tui import ObservatoryScreen

            with ObservatoryScreen(color=color) as screen:
                terminal = CodeTerminal(
                    runtime,
                    workspace=getattr(args, "workspace", None),
                    provider=getattr(args, "provider", None),
                    model=getattr(args, "model", None),
                    resume=getattr(args, "resume", None),
                    color=color,
                    input_func=screen.ask,
                    output_func=screen.write,
                    store=None,
                    compact_header=True,
                    message_sink=screen.add_message,
                )
                screen.set_context_provider(terminal.status_snapshot)
                return terminal.run()
        terminal = CodeTerminal(
            runtime,
            workspace=getattr(args, "workspace", None),
            provider=getattr(args, "provider", None),
            model=getattr(args, "model", None),
            resume=getattr(args, "resume", None),
            color=color,
            store=None,
        )
        return terminal.run()
    except CodeValidationError as exc:
        print(f"greatsage code: {exc}", file=sys.stderr)
        return _EXIT_INVALID
    except CodeSessionError as exc:
        print(f"greatsage code: {exc}", file=sys.stderr)
        return _EXIT_FAILURE
    except KeyboardInterrupt:
        print("\ngreatsage code: interrupted", file=sys.stderr)
        return _EXIT_OK
    finally:
        try:
            asyncio.run(runtime.stop())
        except Exception as exc:  # shutdown must not mask the terminal result
            print(f"greatsage code: runtime shutdown warning: {exc}", file=sys.stderr)


__all__ = ["run_code_command"]
