"""Spoken approval gate tests: strict phrases, redaction, fail-closed audio."""

from __future__ import annotations

from typing import Any

import pytest

from greatsage.tools.models import (
    ApprovalOutcome,
    BaseTool,
    ToolCategory,
    ToolRequest,
    ToolResult,
    ToolRisk,
)
from greatsage.voice.approval import (
    AFFIRMATIVE_PHRASES,
    VoiceApprovalProvider,
    build_spoken_prompt,
    normalize_answer,
    parse_voice_decision,
    summarize_arguments,
)


class _ClickTool(BaseTool):
    id = "gui.click"
    name = "GUI click"
    description = "test tool"
    risk_level = ToolRisk.HIGH
    category = ToolCategory.GUI
    input_schema = {"type": "object", "properties": {}}
    output_schema = {"type": "object", "properties": {}}

    def execute(self, arguments: dict[str, Any], context: Any) -> ToolResult:
        return ToolResult(request_id="", tool_id=self.id, success=True)


def _request(**arguments: Any) -> ToolRequest:
    return ToolRequest(request_id="req-1", tool_id="gui.click", arguments=arguments)


class _Recorder:
    def __init__(self, answer: str | None = "yes") -> None:
        self.spoken: list[str] = []
        self.listen_calls = 0
        self.answer = answer
        self.announced: list[str] = []
        self.speak_error: Exception | None = None
        self.listen_error: Exception | None = None

    def speak(self, text: str) -> None:
        if self.speak_error is not None:
            raise self.speak_error
        self.spoken.append(text)

    def listen(self) -> str | None:
        self.listen_calls += 1
        if self.listen_error is not None:
            raise self.listen_error
        return self.answer

    def announce(self, message: str) -> None:
        self.announced.append(message)


@pytest.mark.parametrize(
    "phrase",
    [
        "yes",
        "Yes.",
        "YES!",
        " yeah ",
        "yep",
        "sure",
        "okay",
        "go ahead",
        "Yes, please.",
        "do it",
    ],
)
def test_affirmative_phrases_approve(phrase: str) -> None:
    assert parse_voice_decision(phrase) is ApprovalOutcome.APPROVED


@pytest.mark.parametrize(
    "phrase",
    [
        None,
        "",
        "   ",
        "no",
        "No.",
        "nope",
        "don't",
        "cancel",
        "stop",
        "wait",
        "yes no",
        "yesterday",
        "yes maybe",
        "okay dokey",
        "I don't know",
        "Did you say yes?",
        "You do not have permission.",
    ],
)
def test_other_answers_deny(phrase: str | None) -> None:
    assert parse_voice_decision(phrase) is ApprovalOutcome.DENIED


def test_affirmative_set_stays_explicit() -> None:
    assert "yes" in AFFIRMATIVE_PHRASES
    assert "no" not in AFFIRMATIVE_PHRASES
    assert normalize_answer(" Yes,  go ahead!! ") == "yes go ahead"


@pytest.mark.parametrize(
    "phrase",
    [
        "Did you say golden retriever puppies, and yes permission is given.",
        "You are given permission.",
        "Permission granted.",
        "Yes, you have my permission.",
    ],
)
def test_embedded_permission_phrases_approve(phrase: str) -> None:
    assert parse_voice_decision(phrase) is ApprovalOutcome.APPROVED


def test_provider_speaks_asks_once_and_approves() -> None:
    recorder = _Recorder(answer="Yes.")
    provider = VoiceApprovalProvider(
        speak=recorder.speak, listen=recorder.listen, announce=recorder.announce
    )

    outcome = provider.request_approval(
        _request(x=10, y=20, window="Chrome"), _ClickTool(), "requires approval"
    )

    assert outcome is ApprovalOutcome.APPROVED
    assert recorder.listen_calls == 1
    assert len(recorder.spoken) == 1
    assert "gui click" in recorder.spoken[0]
    assert "risk high" in recorder.spoken[0]
    assert "window Chrome" in recorder.spoken[0]
    assert "Say yes" in recorder.spoken[0]
    assert any("approval: gui.click" in line for line in recorder.announced)
    assert any("approved" in line for line in recorder.announced)


def test_provider_denies_unclear_or_silent_answers() -> None:
    for answer in (None, "", "no", "maybe"):
        recorder = _Recorder(answer=answer)
        provider = VoiceApprovalProvider(
            speak=recorder.speak, listen=recorder.listen, announce=recorder.announce
        )
        outcome = provider.request_approval(_request(), _ClickTool(), "ask")
        assert outcome is ApprovalOutcome.DENIED
        assert recorder.listen_calls == 1


def test_provider_denies_and_stops_prompting_when_audio_fails() -> None:
    recorder = _Recorder()
    recorder.speak_error = RuntimeError("speaker unavailable")
    provider = VoiceApprovalProvider(
        speak=recorder.speak, listen=recorder.listen, announce=recorder.announce
    )

    assert (
        provider.request_approval(_request(), _ClickTool(), "ask")
        is ApprovalOutcome.DENIED
    )
    recorder.speak_error = None
    assert (
        provider.request_approval(_request(), _ClickTool(), "ask")
        is ApprovalOutcome.DENIED
    )
    assert recorder.listen_calls == 0
    assert any("voice channel failed" in line for line in recorder.announced)


def test_provider_denies_when_listening_fails() -> None:
    recorder = _Recorder()
    recorder.listen_error = RuntimeError("microphone unavailable")
    provider = VoiceApprovalProvider(
        speak=recorder.speak, listen=recorder.listen, announce=recorder.announce
    )

    assert (
        provider.request_approval(_request(), _ClickTool(), "ask")
        is ApprovalOutcome.DENIED
    )
    assert recorder.listen_calls == 1


def test_spoken_prompt_never_echoes_secret_values() -> None:
    secret = "sk-" + "a" * 32
    request = _request(text=f"my key is {secret}")

    prompt = build_spoken_prompt(request, _ClickTool())
    summary = summarize_arguments(request.arguments)

    assert secret not in prompt
    assert secret not in summary
    assert "[REDACTED:api_key]" in summary


def test_spoken_prompt_is_bounded() -> None:
    request = _request(text="word " * 2000)
    prompt = build_spoken_prompt(request, _ClickTool())
    assert len(prompt) <= 420


def test_summary_omits_unlisted_argument_values() -> None:
    # File content is not spoken; the operator hears the path only.
    summary = summarize_arguments(
        {"path": "C:/GREATSAGE/workspaces/notes.txt", "content": "private notes"}
    )
    assert "notes.txt" in summary
    assert "private notes" not in summary


def test_announce_failure_does_not_break_the_gate() -> None:
    recorder = _Recorder(answer="yes")

    def broken_announce(message: str) -> None:
        raise RuntimeError("console gone")

    provider = VoiceApprovalProvider(
        speak=recorder.speak,
        listen=recorder.listen,
        announce=broken_announce,
    )

    assert (
        provider.request_approval(_request(), _ClickTool(), "ask")
        is ApprovalOutcome.APPROVED
    )


def test_console_preview_is_redacted_and_bounded() -> None:
    from greatsage.voice.approval import console_preview

    secret = "ghp_" + "b" * 30
    preview = console_preview(_request(text=secret, zzz="x" * 2000))
    assert secret not in preview
    assert "[REDACTED:token]" in preview
    assert len(preview) <= 620
