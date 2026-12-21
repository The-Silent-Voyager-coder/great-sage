"""Chat module tests: text mode, voice mode, exit, limits, error handling."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from greatsage.agent.models import AgentResult, AgentState
from greatsage.chat import (
    EXIT_COMMANDS,
    MAX_HISTORY_TURNS,
    SAMPLE_RATE,
    SPOKEN_STYLE_PROMPT,
    SYSTEM_PROMPT,
    ChatSession,
    _resample_mono,
    _rms,
    is_exit_command,
)
from greatsage.chat_history import ChatHistoryStore
from greatsage.configuration.loader import load_config
from greatsage.exceptions import ChatHistoryError, ProviderCapabilityError, SageError
from greatsage.intelligence.models import (
    AIResponse,
    FinishReason,
    Message,
    StreamChunk,
)
from greatsage.intelligence.service import IntelligenceService
from greatsage.tools.gui_tools import GuiClickTool
from greatsage.tools.models import ApprovalOutcome, ToolRequest


def write_config(tmp_path: Path) -> Path:
    d = str(tmp_path).replace("\\", "/")
    (tmp_path / "workspace").mkdir(exist_ok=True)
    path = tmp_path / "chat.yaml"
    path.write_text(
        f"""
core:
  name: "Chat Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{d}/workspaces"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
logging:
  level: "DEBUG"
  retention_days: 7
memory:
  enabled: false
  database_path: "{d}/data/memory.db"
  auto_save_conversations: false
  default_confidence: 0.8
  retention_days: 365
security:
  mode: "normal"
  allow_auto_approve_read: true
tools:
  working_directory: "{d}/workspace"
  execution_timeout_seconds: 10.0
  max_output_bytes: 65536
  allowed_roots: ["{d}"]
  denied_roots: []
  terminal:
    default_risk: "SYSTEM"
  browser:
    default_risk: "FORBIDDEN"
""",
        encoding="utf-8",
    )
    return path


def make_mock_intelligence(reply: str = "Hello!") -> MagicMock:
    """Create a mock intelligence service that returns a fixed reply."""
    mock = MagicMock(spec=IntelligenceService)
    mock.generate.return_value = AIResponse(
        request_id="test",
        provider="mock",
        model="mock-model",
        content=reply,
        finish_reason=FinishReason.STOP,
        usage=None,
        tool_calls=None,
        metadata={},
    )
    return mock


def make_mock_voice() -> MagicMock:
    """Create a mock voice service."""
    mock = MagicMock()
    mock.availability = "healthy"
    return mock


class TestChatSessionInit:
    def test_text_mode_no_voice(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        session = ChatSession(cfg, intel, text_mode=True)
        assert session._text_mode is True
        assert session._voice is None
        assert session._turn == 0

    def test_voice_mode(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        voice = make_mock_voice()
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)
        assert session._text_mode is False
        assert session._voice is voice

    def test_session_id_format(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        session = ChatSession(cfg, make_mock_intelligence(), text_mode=True)
        assert session._session_id.startswith("chat_")

    def test_barge_in_is_opt_in(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        quiet = ChatSession(cfg, make_mock_intelligence(), text_mode=True)
        headphones = ChatSession(
            cfg, make_mock_intelligence(), text_mode=True, barge_in=True
        )
        assert quiet._barge_in is False
        assert headphones._barge_in is True

    def test_history_starts_with_system_prompt(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        session = ChatSession(cfg, make_mock_intelligence(), text_mode=True)
        assert len(session._history) == 1
        assert session._history[0].role.value == "system"
        assert session._history[0].content == SYSTEM_PROMPT
        # Regression: the old prompt offered "I'd need to check" as a fine
        # answer, and a live model echoed it then claimed to check live
        # weather with no tools. Chat must refuse live checks plainly.
        assert "You have no tools in this conversation" in SYSTEM_PROMPT
        assert "never invent live facts" in SYSTEM_PROMPT
        assert "I'd need to check" not in SYSTEM_PROMPT
        # The spoken note is only an extra system note for voice requests.
        assert SPOKEN_STYLE_PROMPT not in SYSTEM_PROMPT


class TestRMS:
    def test_empty(self) -> None:
        assert _rms(b"") == 0.0

    def test_silence(self) -> None:
        data = b"\x00\x00" * 100
        assert _rms(data) == 0.0

    def test_sine_like(self) -> None:
        import struct

        samples = [1000, -1000, 1000, -1000]
        data = struct.pack(f"<{len(samples)}h", *samples)
        rms = _rms(data)
        assert rms > 0


class TestResample:
    def test_empty(self) -> None:
        assert _resample_mono(b"", 44100, 1) == b""

    def test_passthrough_16k_mono(self) -> None:
        import struct

        samples = [1000, -1000, 2000, -2000]
        data = struct.pack(f"<{len(samples)}h", *samples)
        assert _resample_mono(data, SAMPLE_RATE, 1) == data

    def test_stereo_to_mono(self) -> None:
        import struct

        # L=1000, R=3000 -> mono avg = 2000
        data = struct.pack("<4h", 1000, 3000, 1000, 3000)
        out = _resample_mono(data, SAMPLE_RATE, 2)
        samples = struct.unpack(f"<{len(out) // 2}h", out)
        assert len(samples) == 2
        assert all(s == 2000 for s in samples)

    def test_44100_to_16k(self) -> None:
        import struct

        samples = [1000] * 4410  # 0.1s at 44.1kHz
        data = struct.pack(f"<{len(samples)}h", *samples)
        out = _resample_mono(data, 44100, 1)
        # 0.1s at 16kHz = 1600 samples
        assert len(out) // 2 == 1600


class TestExitCommands:
    def test_all_exit_commands(self) -> None:
        assert "exit" in EXIT_COMMANDS
        assert "quit" in EXIT_COMMANDS
        assert "goodbye" in EXIT_COMMANDS
        assert "bye" in EXIT_COMMANDS
        assert "stop" in EXIT_COMMANDS
        assert "shut down" in EXIT_COMMANDS

    def test_case_insensitive(self) -> None:
        for cmd in EXIT_COMMANDS:
            assert cmd.upper().lower() == cmd.lower()

    @pytest.mark.parametrize(
        "text",
        [
            "Exit, . Exit. Ah! Yeah, yeah, yeah",
            "Exit, great sage, exit.",
            "bye bye",
            "Goodbye, goodbye.",
        ],
    )
    def test_repeated_exit_words_stop(self, text: str) -> None:
        assert is_exit_command(text) is True

    @pytest.mark.parametrize(
        "text",
        [
            "did you exit?",
            "exit the app",
            "Stop the music.",
            "I don't want to quit my job.",
        ],
    )
    def test_exit_words_inside_requests_do_not_stop(self, text: str) -> None:
        assert is_exit_command(text) is False


class TestTextMode:
    def test_single_turn(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("I am Great Sage.")
        session = ChatSession(cfg, intel, text_mode=True)

        with patch("builtins.input", side_effect=["hello"]):
            result = session._text_turn()

        assert result is True  # should continue
        assert len(session._history) == 3  # system + user + assistant

    def test_exit_command(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        session = ChatSession(cfg, intel, text_mode=True)

        with patch("builtins.input", side_effect=["exit"]):
            result = session._text_turn()

        assert result is False  # should stop

    def test_empty_input_continues(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        session = ChatSession(cfg, intel, text_mode=True)

        with patch("builtins.input", side_effect=["", "  ", "exit"]):
            assert session._text_turn() is True  # empty
            assert session._text_turn() is True  # whitespace
            assert session._text_turn() is False  # exit

    def test_eof_error_stops(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        session = ChatSession(cfg, intel, text_mode=True)

        with patch("builtins.input", side_effect=EOFError):
            result = session._text_turn()

        assert result is False

    def test_generation_failure_continues(self, tmp_path: Path) -> None:
        from greatsage.exceptions import SageError

        cfg = load_config(write_config(tmp_path)).config
        intel = MagicMock(spec=IntelligenceService)
        intel.generate.side_effect = SageError("provider down")
        session = ChatSession(cfg, intel, text_mode=True)

        with patch("builtins.input", side_effect=["hello"]):
            result = session._text_turn()

        assert result is True  # continues despite failure
        # history should NOT have the failed user message
        assert len(session._history) == 1  # only system prompt


class TestVoiceMode:
    def test_voice_turn_processes_transcript(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("Hello operator!")
        voice = make_mock_voice()
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)

        # Mock record_from_mic to return fake WAV
        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        transcript = MagicMock()
        transcript.text = "Hello Great Sage"

        with patch("greatsage.chat.record_from_mic", return_value=fake_wav):
            voice.listen.return_value = transcript
            record = MagicMock(id="vtt_turn")
            voice.speak.return_value = record
            voice.get_speech.return_value = (record, b"RIFF" + b"\x00" * 40 + b"WAVE")
            with patch("greatsage.chat.play_audio") as play:
                result = session._voice_turn()

        assert result is True
        intel.generate.assert_called_once()
        play.assert_called_once()
        assert "output_path" not in voice.speak.call_args.kwargs

    def test_voice_speech_failure_is_visible(self, tmp_path: Path, capsys) -> None:
        from greatsage.exceptions import VoiceValidationError

        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("Hello operator!")
        voice = make_mock_voice()
        voice.speak.side_effect = VoiceValidationError("synthesis unavailable")
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        transcript = MagicMock()
        transcript.text = "Hello Great Sage"

        with patch("greatsage.chat.record_from_mic", return_value=fake_wav):
            voice.listen.return_value = transcript
            with patch("greatsage.chat.play_audio") as play:
                result = session._voice_turn()

        assert result is True
        play.assert_not_called()
        assert "speech failed: synthesis unavailable" in capsys.readouterr().out

    def test_voice_no_speech_continues(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        voice = make_mock_voice()
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)

        transcript = MagicMock()
        transcript.text = ""

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        with patch("greatsage.chat.record_from_mic", return_value=fake_wav):
            voice.listen.return_value = transcript
            result = session._voice_turn()

        assert result is True
        intel.generate.assert_not_called()

    def test_voice_timeout_continues(self, tmp_path: Path) -> None:
        from greatsage.exceptions import VoiceTimeoutError

        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        voice = make_mock_voice()
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)
        voice.listen.side_effect = VoiceTimeoutError("listen exceeded 60s")

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        with patch("greatsage.chat.record_from_mic", return_value=fake_wav):
            result = session._voice_turn()

        assert result is True

    def test_always_on_listen_survives_a_timeout(
        self, tmp_path: Path, capsys
    ) -> None:
        from greatsage.exceptions import VoiceTimeoutError

        cfg = load_config(write_config(tmp_path)).config
        voice = make_mock_voice()
        voice.listen.side_effect = VoiceTimeoutError("listen exceeded 60s")
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=voice, always_on=True
        )
        captured: dict = {}

        class _Loop:
            def __init__(self, **kwargs) -> None:
                captured.update(kwargs)

            def run(self) -> None:
                captured["listen"]()

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        with (
            patch("greatsage.voice.always_on.AlwaysOnVoiceLoop", _Loop),
            patch("greatsage.chat.record_from_mic", return_value=fake_wav),
        ):
            session._run_always_on()

        assert "transcription failed" in capsys.readouterr().out

    def test_wake_mode_listens_do_not_spend_voice_budget(
        self, tmp_path: Path
    ) -> None:
        from greatsage.voice.always_on import LoopMode

        cfg = load_config(write_config(tmp_path)).config
        voice = make_mock_voice()
        transcript = MagicMock()
        transcript.text = "background chatter"
        voice.listen.return_value = transcript
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=voice, always_on=True
        )
        captured: dict = {}

        class _Loop:
            def __init__(self, **kwargs) -> None:
                captured.update(kwargs)

            def run(self) -> None:
                captured["listen"]()  # wake window
                captured["on_mode"](LoopMode.CONVERSING)
                captured["listen"]()  # real conversation turn
                captured["on_mode"](LoopMode.WAKE)
                captured["listen"]()  # back to wake windows

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        with (
            patch("greatsage.voice.always_on.AlwaysOnVoiceLoop", _Loop),
            patch("greatsage.chat.record_from_mic", return_value=fake_wav),
        ):
            session._run_always_on()

        session_ids = [
            call.kwargs.get("session_id")
            for call in voice.listen.call_args_list
        ]
        assert session_ids == [None, session._session_id, None]

    def test_voice_budget_exhausted_degrades_to_text(self, tmp_path: Path) -> None:
        from greatsage.exceptions import VoiceValidationError

        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        voice = make_mock_voice()
        session = ChatSession(cfg, intel, voice=voice, text_mode=False)
        voice.listen.side_effect = VoiceValidationError(
            "session voice budget exhausted (25)"
        )

        fake_wav = b"RIFF" + b"\x00" * 40 + b"WAVE" + b"\x00" * 100
        with patch("greatsage.chat.record_from_mic", return_value=fake_wav):
            result = session._voice_turn()

        assert result is True  # conversation continues
        assert session._text_mode is True  # degraded to text input


class TestHistoryTrimming:
    def test_trims_to_max(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        session = ChatSession(cfg, make_mock_intelligence(), text_mode=True)

        # Add more history than MAX_HISTORY_TURNS
        for i in range(MAX_HISTORY_TURNS + 5):
            session._history.append(Message.user(f"q{i}"))
            session._history.append(Message.assistant(f"a{i}"))

        session._trim_history()

        # Should have system + MAX_HISTORY_TURNS * 2 messages
        expected = 1 + MAX_HISTORY_TURNS * 2
        assert len(session._history) == expected
        # System prompt should still be first
        assert session._history[0].role.value == "system"


class TestGenerate:
    def test_generate_appends_to_history(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("test reply")
        session = ChatSession(cfg, intel, text_mode=True)

        reply = session._generate("hello")

        assert reply == "test reply"
        assert len(session._history) == 3  # system + user + assistant
        assert session._history[1].role.value == "user"
        assert session._history[2].role.value == "assistant"

    def test_generate_empty_response(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("")
        session = ChatSession(cfg, intel, text_mode=True)

        reply = session._generate("hello")

        assert reply is None
        # Empty response should not be appended to history
        assert len(session._history) == 2  # system + user only

    def test_normal_chat_never_sends_tool_definitions(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("plain reply")
        session = ChatSession(cfg, intel, text_mode=True)

        session._generate("hello")

        request = intel.generate.call_args.args[0]
        assert request.tools is None
        assert request.metadata["source"] == "chat"

    def test_spoken_generation_requests_plain_prose(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("plain reply")
        session = ChatSession(
            cfg, intel, voice=make_mock_voice(), always_on=True
        )

        assert session._generate("hello", spoken=True) == "plain reply"
        request = intel.generate.call_args.args[0]
        assert request.system_prompt == SPOKEN_STYLE_PROMPT
        assert request.tools is None

    def test_text_generation_has_no_spoken_style(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("plain reply")
        session = ChatSession(cfg, intel, text_mode=True)

        session._generate("hello")
        assert intel.generate.call_args.args[0].system_prompt is None


class TestStreamingReply:
    def test_speaks_sentences_while_streaming(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        intel.stream.side_effect = lambda request: _stream_of(
            [
                StreamChunk.text_delta("Hello there."),
                StreamChunk.text_delta(" How are you?"),
                StreamChunk.completion(FinishReason.STOP),
            ]
        )
        session = ChatSession(cfg, intel, voice=make_mock_voice(), always_on=True)
        spoken: list[str] = []

        reply = session._stream_reply(
            "hi", lambda text: spoken.append(text) or True
        )

        assert reply == "Hello there. How are you?"
        assert spoken == ["Hello there.", "How are you?"]
        assert session._history[-1] == Message.assistant(reply)

    def test_falls_back_when_provider_cannot_stream(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("Fallback answer.")
        intel.stream.side_effect = ProviderCapabilityError("no streaming")
        session = ChatSession(cfg, intel, voice=make_mock_voice(), always_on=True)
        spoken: list[str] = []

        reply = session._stream_reply(
            "hi", lambda text: spoken.append(text) or True
        )

        assert reply == "Fallback answer."
        assert spoken == ["Fallback answer."]
        assert session._history[-1] == Message.assistant("Fallback answer.")

    def test_barge_in_stops_remaining_sentences(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        intel.stream.side_effect = lambda request: _stream_of(
            [
                StreamChunk.text_delta("First sentence."),
                StreamChunk.text_delta(" Second sentence."),
                StreamChunk.completion(FinishReason.STOP),
            ]
        )
        session = ChatSession(cfg, intel, voice=make_mock_voice(), always_on=True)
        spoken: list[str] = []

        reply = session._stream_reply(
            "hi", lambda text: spoken.append(text) and False
        )

        assert reply == "First sentence. Second sentence."
        assert spoken == ["First sentence."]


def _stream_of(chunks: list[StreamChunk]):
    async def gen():
        for chunk in chunks:
            yield chunk

    return gen()


class TestProcessInput:
    def test_process_input_returns_false_on_exit(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        session = ChatSession(cfg, make_mock_intelligence(), text_mode=True)

        result = session._process_input("goodbye")
        assert result is False

    @pytest.mark.parametrize(
        "text", ["Goodbye.", "STOP!", "  quit.  ", "Shut down!", "bye!"]
    )
    def test_punctuated_exit_commands_end_chat(
        self, tmp_path: Path, text: str
    ) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence()
        session = ChatSession(cfg, intel, text_mode=True)

        assert session._process_input(text) is False
        intel.generate.assert_not_called()

    def test_exit_word_inside_a_sentence_is_a_prompt(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        intel = make_mock_intelligence("ok")
        session = ChatSession(cfg, intel, text_mode=True)

        assert session._process_input("Stop the music.") is True
        intel.generate.assert_called_once()

    def test_process_input_returns_true_on_normal(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        session = ChatSession(cfg, make_mock_intelligence("ok"), text_mode=True)

        result = session._process_input("hello")
        assert result is True


class TestChatPersistence:
    def test_persists_user_and_assistant_turns(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        store = ChatHistoryStore(tmp_path / "chat.db")
        store.open()
        try:
            session = ChatSession(
                cfg, make_mock_intelligence("test reply"), text_mode=True,
                history_store=store,
            )
            assert session._generate("hello") == "test reply"
            messages = store.messages(session._session_id)
            assert [(m.role, m.content) for m in messages] == [
                ("user", "hello"),
                ("assistant", "test reply"),
            ]
            info = store.get_session(session._session_id)
            assert info is not None
            assert info.turns == 1
            assert info.title == "hello"
        finally:
            store.close()

    def test_failed_generation_keeps_the_user_turn(self, tmp_path: Path) -> None:
        from greatsage.exceptions import SageError

        cfg = load_config(write_config(tmp_path)).config
        intel = MagicMock(spec=IntelligenceService)
        intel.generate.side_effect = SageError("provider down")
        store = ChatHistoryStore(tmp_path / "chat.db")
        store.open()
        try:
            session = ChatSession(
                cfg, intel, text_mode=True, history_store=store
            )
            assert session._generate("hello") is None
            messages = store.messages(session._session_id)
            assert [m.content for m in messages] == ["hello"]
            assert len(session._history) == 1  # RAM context stays clean
        finally:
            store.close()

    def test_resume_loads_prior_messages_and_turn_count(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        store = ChatHistoryStore(tmp_path / "chat.db")
        store.open()
        try:
            session_id = "chat_resume000001"
            store.start_session(session_id)
            store.append(session_id, "user", "earlier question")
            store.append(session_id, "assistant", "earlier answer")
            intel = make_mock_intelligence("new answer")
            session = ChatSession(
                cfg, intel, text_mode=True, history_store=store,
                resume_id=session_id,
            )
            assert session._session_id == session_id
            assert session._turn == 1
            assert session._resumed_messages == 2
            assert [m.content for m in session._history] == [
                SYSTEM_PROMPT, "earlier question", "earlier answer",
            ]

            session._generate("next question")
            request = intel.generate.call_args.args[0]
            assert [m.content for m in request.messages][-3:] == [
                "earlier question", "earlier answer", "next question",
            ]
            messages = store.messages(session_id)
            assert [m.content for m in messages][-2:] == [
                "next question", "new answer",
            ]
        finally:
            store.close()

    def test_resume_unknown_session_raises(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        store = ChatHistoryStore(tmp_path / "chat.db")
        store.open()
        try:
            with pytest.raises(ChatHistoryError):
                ChatSession(
                    cfg, make_mock_intelligence(), text_mode=True,
                    history_store=store, resume_id="chat_missing00001",
                )
        finally:
            store.close()

    def test_resume_without_a_store_raises(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        with pytest.raises(ChatHistoryError):
            ChatSession(
                cfg, make_mock_intelligence(), text_mode=True,
                resume_id="chat_missing00001",
            )

    def test_store_failure_degrades_without_breaking_chat(
        self, tmp_path: Path
    ) -> None:
        cfg = load_config(write_config(tmp_path)).config
        store = MagicMock(spec=ChatHistoryStore)
        store.append.side_effect = ChatHistoryError("disk full")
        session = ChatSession(
            cfg, make_mock_intelligence("still works"), text_mode=True,
            history_store=store,
        )
        assert session._generate("hello") == "still works"
        assert session._history_broken is True
        # Further turns are RAM-only; the broken store is not called again.
        assert session._generate("again") == "still works"
        assert store.append.call_count == 1


class TestRunOutput:
    def test_run_reports_resumed_messages(self, tmp_path: Path, capsys) -> None:
        cfg = load_config(write_config(tmp_path)).config
        store = ChatHistoryStore(tmp_path / "chat.db")
        store.open()
        try:
            session_id = "chat_resume000002"
            store.start_session(session_id)
            store.append(session_id, "user", "hi")
            session = ChatSession(
                cfg, make_mock_intelligence(), text_mode=True,
                history_store=store, resume_id=session_id,
            )
            with patch("builtins.input", side_effect=EOFError):
                session.run()
            output = capsys.readouterr().out
            assert f"session: {session_id}" in output
            assert "resumed 1 prior messages" in output
        finally:
            store.close()


def make_agent_result(**overrides) -> AgentResult:
    values = {
        "task_id": "task-1",
        "session_id": None,
        "state": AgentState.COMPLETED,
        "final_text": "Done.",
    }
    values.update(overrides)
    return AgentResult(**values)


class _FakeAgent:
    def __init__(
        self, result: AgentResult | None = None, error: Exception | None = None
    ) -> None:
        self.result = result or make_agent_result()
        self.error = error
        self.calls: list[dict] = []

    def run(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.result


class _ApprovingAgent(_FakeAgent):
    def __init__(
        self, result: AgentResult | None = None, error: Exception | None = None
    ) -> None:
        super().__init__(result, error)
        self.outcome: ApprovalOutcome | None = None

    def run(self, **kwargs):
        self.calls.append(kwargs)
        request = ToolRequest(
            request_id="req-1",
            tool_id="gui.click",
            arguments={"x": 1, "y": 2, "window": "Chrome"},
        )
        self.outcome = kwargs["approval"].request_approval(
            request, GuiClickTool(), "requires approval"
        )
        return self.result


class TestVoiceActionMode:
    def test_action_mode_requires_an_agent(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        with pytest.raises(ValueError, match="agent"):
            ChatSession(
                cfg, make_mock_intelligence(), voice=make_mock_voice(),
                always_on=True, action_mode=True,
            )

    def test_action_mode_requires_the_always_on_voice_loop(
        self, tmp_path: Path
    ) -> None:
        cfg = load_config(write_config(tmp_path)).config
        with pytest.raises(ValueError, match="always-on"):
            ChatSession(
                cfg, make_mock_intelligence(), text_mode=True,
                agent=_FakeAgent(), action_mode=True,
            )

    def test_agent_turn_passes_the_voice_contract_and_approval(
        self, tmp_path: Path
    ) -> None:
        cfg = load_config(write_config(tmp_path)).config
        agent = _ApprovingAgent()
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )
        spoken: list[str] = []

        answer = session._agent_turn(
            "click the button", speak=spoken.append, listen=lambda: "yes"
        )

        call = agent.calls[0]
        assert call["prompt"] == "click the button"
        assert call["source"] == "voice"
        assert call["session_id"] == session._session_id
        assert "voice transcript" in call["system_note"]
        assert agent.outcome is ApprovalOutcome.APPROVED
        assert spoken and "Approval needed" in spoken[0]
        assert answer == "Done."

    def test_agent_turn_denies_a_spoken_no(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        agent = _ApprovingAgent()
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )

        session._agent_turn(
            "click the button", speak=lambda text: None, listen=lambda: "no"
        )

        assert agent.outcome is ApprovalOutcome.DENIED

    def test_agent_turn_carries_prior_session_turns(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        agent = _FakeAgent()
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )
        session._history.append(Message.user("open Chrome"))
        session._history.append(Message.assistant("Chrome is open."))

        answer = session._agent_turn(
            "search for puppies", speak=lambda text: None, listen=lambda: None
        )

        conversation = agent.calls[0]["conversation"]
        assert [message.content for message in conversation] == [
            "open Chrome",
            "Chrome is open.",
        ]
        assert session._history[-2] == Message.user("search for puppies")
        assert session._history[-1] == Message.assistant(answer)

    def test_agent_turn_reports_a_failed_state(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        agent = _FakeAgent(
            make_agent_result(state=AgentState.FAILED, final_text=None)
        )
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )

        answer = session._agent_turn(
            "do it", speak=lambda text: None, listen=lambda: None
        )

        assert answer == "The request failed."

    def test_agent_turn_survives_an_agent_error(self, tmp_path: Path) -> None:
        cfg = load_config(write_config(tmp_path)).config
        agent = _FakeAgent(error=SageError("provider down"))
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )

        answer = session._agent_turn(
            "do it", speak=lambda text: None, listen=lambda: None
        )

        assert answer == "I couldn't run that request. Please try again."

    def test_agent_turn_lets_a_stop_request_end_the_loop(
        self, tmp_path: Path
    ) -> None:
        from greatsage.voice.always_on import StopLoop

        cfg = load_config(write_config(tmp_path)).config
        agent = _FakeAgent(error=StopLoop("budget exhausted"))
        session = ChatSession(
            cfg, make_mock_intelligence(), voice=make_mock_voice(),
            always_on=True, agent=agent, action_mode=True,
        )

        with pytest.raises(StopLoop):
            session._agent_turn(
                "do it", speak=lambda text: None, listen=lambda: None
            )
