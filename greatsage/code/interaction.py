"""Interactive delegation runner for the code terminal.

Runs one delegated coding task in a worker thread while the calling thread
answers permission requests through the Phase 4 ``ApprovalBroker`` and prints
bounded progress lines from the delegation event stream. Approval authority
stays with the existing security pipeline: the broker only presents pending
requests and records the operator's explicit yes/no; it never approves on its
own, and it is restored/removed after the task finishes.
"""

from __future__ import annotations

import queue
import threading
from collections.abc import Callable
from typing import Any

from greatsage.agent.approval_broker import ApprovalBroker
from greatsage.agent.cancellation import CancellationToken
from greatsage.code.theme import ObservatoryTheme
from greatsage.delegation.models import DelegationRequest, DelegationResult
from greatsage.events.models import DELEGATION_PROGRESS, Event
from greatsage.exceptions import DelegationError


def _approval_wait_seconds(runtime: Any, override: float | None) -> float:
    if override is not None:
        return max(0.1, float(override))
    try:
        wall = float(runtime.config.delegation.max_wall_time_seconds)
    except Exception:
        wall = 300.0
    return max(30.0, min(300.0, wall))


def _drain_progress(
    progress: queue.Queue[str], theme: ObservatoryTheme, write: Callable[[str], None]
) -> None:
    while True:
        try:
            text = progress.get_nowait()
        except queue.Empty:
            return
        rendered = theme.progress_line(text)
        if rendered:
            write(rendered)


def run_delegation(
    runtime: Any,
    request: DelegationRequest,
    *,
    theme: ObservatoryTheme,
    write: Callable[[str], None],
    ask: Callable[[str], str],
    wait_seconds: float | None = None,
) -> DelegationResult | None:
    """Run one delegation, answering approvals inline.

    Returns the terminal ``DelegationResult``, or ``None`` when the operator
    cancelled with Ctrl+C. Exceptions from the delegation service propagate
    to the caller after cleanup.
    """
    cancel_token = CancellationToken()
    broker = ApprovalBroker(
        wait_seconds=_approval_wait_seconds(runtime, wait_seconds),
        cancel_token=cancel_token,
    )
    previous_approval = runtime.tools.approval
    runtime.tools.approval = broker

    results: list[DelegationResult] = []
    failures: list[BaseException] = []

    def worker() -> None:
        try:
            results.append(runtime.delegation.delegate(request))
        except BaseException as exc:  # re-raised on the terminal thread below
            failures.append(exc)

    progress: queue.Queue[str] = queue.Queue()
    task_id = request.task_id or request.request_id

    def on_event(event: Event) -> None:
        if event.type != DELEGATION_PROGRESS or event.task_id != task_id:
            return
        payload = event.payload if isinstance(event.payload, dict) else {}
        text = payload.get("progress")
        if isinstance(text, str) and text.strip():
            progress.put(text)

    subscription: Any = None
    try:
        subscription = runtime.bus.subscribe(on_event, DELEGATION_PROGRESS)
    except Exception:
        subscription = None  # progress is optional; approvals still work

    thread = threading.Thread(
        target=worker, name="greatsage-code-delegation", daemon=True
    )
    thread.start()
    write(theme.working())
    cancelled = False
    try:
        while thread.is_alive():
            _drain_progress(progress, theme, write)
            pending = broker.wait_for_pending(timeout=0.05)
            if pending is None:
                continue
            write(theme.approval_card(pending))
            try:
                answer = ask("  Approve this action? [y/N] ")
            except EOFError:
                broker.reject(pending.request_id)
                write(theme.notice("no input for approval; denied", tone="warn"))
                continue
            except KeyboardInterrupt:
                cancelled = True
                break
            if answer.strip().lower() in ("y", "yes"):
                if not broker.approve(pending.request_id):
                    write(theme.notice("(request already expired)", tone="warn"))
            else:
                if not broker.reject(pending.request_id):
                    write(theme.notice("(request already expired)", tone="warn"))
    except KeyboardInterrupt:
        cancelled = True
    finally:
        if cancelled:
            # Request manager cancellation first so the monitor loop exits
            # before the rejected permission could be followed by a result.
            try:
                runtime.delegation.cancel(task_id)
            except Exception:
                pass  # not registered yet / already finished; token still stops waits
            cancel_token.cancel()
            broker.reject_all()
            thread.join(timeout=5.0)
        else:
            thread.join(timeout=5.0)
        _drain_progress(progress, theme, write)
        if subscription is not None:
            try:
                runtime.bus.unsubscribe(subscription)
            except Exception:
                pass
        runtime.tools.approval = previous_approval

    if cancelled:
        return None
    if failures:
        raise failures[0]
    if not results:
        raise DelegationError("delegated task ended without a result")
    return results[0]
