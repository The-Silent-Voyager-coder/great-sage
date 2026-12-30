"""Spoken approval gate for the hands-free action loop.

A voice transcript is untrusted input. This provider approves exactly one
pending tool request only after:

1. the exact action summary has been spoken aloud, and
2. the operator answers with an explicit affirmative phrase in the following
   listening window.

Every other path — no speech, an unclear answer, a denied phrase, or an audio
failure — denies. The provider never remembers an approval, never retries a
failed channel, and never overrides the tool security pipeline: it is only one
possible approval provider behind the existing ASK gate.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any

from greatsage.tools.approval import ApprovalProvider
from greatsage.tools.models import ApprovalOutcome, Tool, ToolRequest
from greatsage.tools.redaction import redact_secrets

log = logging.getLogger("greatsage.voice.approval")

_MAX_SPOKEN_CHARS = 420
_MAX_PREVIEW_CHARS = 600
_ARGUMENT_TEXT_CHARS = 80

# Exact phrases only (after case/punctuation normalization). Anything else is
# a denial, so background speech or a misheard transcript cannot approve.
AFFIRMATIVE_PHRASES: frozenset[str] = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "yup",
        "sure",
        "ok",
        "okay",
        "approve",
        "approved",
        "allow",
        "allowed",
        "go ahead",
        "do it",
        "yes please",
        "yes go ahead",
        "yes approve",
        "yes i approve",
        "you may",
    }
)

#: Unambiguous permission phrases accepted inside a short reply. Bare "yes"
#: is still accepted only as the whole answer, so a question such as
#: "did you say yes?" cannot approve an action.
EMBEDDED_AFFIRMATIVES: frozenset[str] = frozenset(
    {
        "yes permission is given",
        "yes permission granted",
        "permission granted",
        "permission is granted",
        "you are given permission",
        "you have permission",
        "you have my permission",
        "i give permission",
        "i give you permission",
    }
)


def normalize_answer(text: str | None) -> str:
    """Lowercase a transcript and reduce it to words (punctuation-free)."""
    if not text:
        return ""
    cleaned = re.sub(r"[^a-z ]+", " ", text.casefold())
    return " ".join(cleaned.split())


def parse_voice_decision(text: str | None) -> ApprovalOutcome:
    """APPROVED only for an explicit affirmative phrase; DENIED otherwise."""
    clean = normalize_answer(text)
    if clean in AFFIRMATIVE_PHRASES:
        return ApprovalOutcome.APPROVED
    if any(phrase in clean for phrase in EMBEDDED_AFFIRMATIVES):
        return ApprovalOutcome.APPROVED
    return ApprovalOutcome.DENIED


def _brief(value: object, limit: int) -> str:
    text = " ".join(str(value).split())
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def summarize_arguments(arguments: dict[str, Any]) -> str:
    """A short, speakable, secret-redacted summary of a tool request."""
    parts: list[str] = []
    if "window" in arguments:
        parts.append(f"window {_brief(arguments['window'], 60)}")
    if "url" in arguments:
        parts.append(f"URL {_brief(arguments['url'], 120)}")
    if "query" in arguments:
        parts.append(f"search for {_brief(arguments['query'], 80)}")
    for key in ("path", "output_path", "out", "cwd"):
        if key in arguments:
            parts.append(f"path {_brief(arguments[key], 100)}")
            break
    if "x" in arguments and "y" in arguments:
        parts.append(f"at x {arguments['x']}, y {arguments['y']}")
    if "command" in arguments:
        command = arguments["command"]
        if isinstance(command, (list, tuple)):
            rendered = " ".join(str(item) for item in command)
        else:
            rendered = str(command)
        parts.append(f"command {_brief(rendered, 100)}")
    if "text" in arguments:
        parts.append(f"text {_brief(arguments['text'], _ARGUMENT_TEXT_CHARS)}")
    if not parts:
        try:
            raw = json.dumps(arguments, sort_keys=True, default=str)
        except (TypeError, ValueError):
            raw = repr(arguments)
        parts.append("arguments " + _brief(raw, 140))
    return redact_secrets("; ".join(parts)) or ""


def build_spoken_prompt(
    request: ToolRequest, tool: Tool
) -> str:
    """Speak what is about to happen before asking for a decision."""
    tool_label = request.tool_id.replace(".", " ").replace("_", " ")
    risk = getattr(tool, "risk_level", "unknown")
    risk_label = str(getattr(risk, "value", risk))
    summary = summarize_arguments(dict(request.arguments))
    prompt = (
        f"Approval needed. The assistant wants to use {tool_label}, "
        f"risk {risk_label}."
    )
    if summary:
        prompt += f" {summary}."
    prompt += " Say yes to allow this one action, or no to deny it."
    if len(prompt) > _MAX_SPOKEN_CHARS:
        prompt = prompt[: _MAX_SPOKEN_CHARS - 1] + "…"
    return prompt


def console_preview(request: ToolRequest) -> str:
    """Redacted, bounded argument preview for the on-screen approval line."""
    try:
        raw = json.dumps(request.arguments, sort_keys=True, default=str)
    except (TypeError, ValueError):
        raw = repr(request.arguments)
    raw = redact_secrets(raw) or ""
    if len(raw) > _MAX_PREVIEW_CHARS:
        raw = raw[:_MAX_PREVIEW_CHARS] + "... [truncated]"
    return raw


class VoiceApprovalProvider(ApprovalProvider):
    """Ask aloud, listen once, and approve only an explicit yes.

    ``speak(text)`` blocks while the prompt plays; ``listen()`` returns one
    bounded transcript or ``None``. Both are injected, so the gate is fully
    offline-testable and shares the chat loop's microphone/speaker.
    """

    def __init__(
        self,
        *,
        speak: Callable[[str], object],
        listen: Callable[[], str | None],
        announce: Callable[[str], None] | None = None,
    ) -> None:
        self._speak = speak
        self._listen = listen
        self._announce = announce or (lambda message: print(f"  {message}"))
        self._closed = False

    def _notify(self, message: str) -> None:
        try:
            self._announce(message)
        except Exception:  # presentation must never break the approval gate
            log.debug("voice approval announce failed", exc_info=True)

    def request_approval(
        self, request: ToolRequest, tool: Tool, reason: str
    ) -> ApprovalOutcome:
        if self._closed:
            return ApprovalOutcome.DENIED
        self._notify(f"approval: {request.tool_id} {console_preview(request)}")
        try:
            self._speak(build_spoken_prompt(request, tool))
            answer = self._listen()
        except Exception as exc:
            # Audio/budget failures must never become approvals, and a broken
            # channel must not be prompted again for every later tool call.
            self._closed = True
            log.warning("voice approval channel failed: %s", exc)
            self._notify("approval: voice channel failed; denied")
            return ApprovalOutcome.DENIED
        outcome = parse_voice_decision(answer)
        heard = f" (heard {answer!r})" if answer else " (no answer)"
        self._notify(f"approval: {outcome.value}{heard}")
        return outcome
