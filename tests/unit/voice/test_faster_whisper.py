"""faster-whisper STT backend tests (hermetic: fake package, no model download)."""

from __future__ import annotations

import io
import sys
import types
import wave
from pathlib import Path

import pytest

from greatsage.configuration.loader import load_config
from greatsage.exceptions import VoiceValidationError
from greatsage.voice.backends import build_stt_manager
from greatsage.voice.limits import default_limits
from greatsage.voice.stt import FasterWhisperSTTBackend


def _wav(
    sample_rate: int = 16000,
    frames: bytes | None = None,
    channels: int = 1,
) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(frames if frames is not None else b"\x00\x00" * 1600)
    return buffer.getvalue()


class _Segment:
    def __init__(self, text: str) -> None:
        self.text = text


class _FakeModel:
    instances: list[_FakeModel] = []

    def __init__(self, model_name: str, **kwargs) -> None:
        self.model_name = model_name
        self.kwargs = kwargs
        self.calls: list[tuple] = []
        self.segments: list[_Segment] = [
            _Segment(" Hello, I am "),
            _Segment(" Naman. "),
        ]
        _FakeModel.instances.append(self)

    def transcribe(self, samples, **kwargs):
        self.calls.append((samples, kwargs))
        return self.segments, types.SimpleNamespace(duration=1.2)


def _install_fake(monkeypatch: pytest.MonkeyPatch) -> None:
    _FakeModel.instances.clear()
    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=_FakeModel),
    )


def test_available_with_package(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    assert backend.is_available() is True
    assert backend.name == "faster-whisper"


def test_unavailable_without_package(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    assert backend.is_available() is False
    with pytest.raises(VoiceValidationError, match="needs the 'faster-whisper'"):
        backend.transcribe_audio(_wav())


def test_load_uses_cpu_int8_and_local_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/GREATSAGE/models"), "base.en", "en")
    model = backend._load()
    assert model is backend._load()  # lazy: loaded once
    assert model.model_name == "base.en"
    assert model.kwargs["device"] == "cpu"
    assert model.kwargs["compute_type"] == "int8"
    assert model.kwargs["download_root"] == str(
        Path("C:/GREATSAGE/models") / "whisper"
    )
    assert model.kwargs["local_files_only"] is True


def test_warmup_allows_explicit_download(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"), allow_download=True)
    assert backend.warmup() == "base.en"
    assert backend.warmup() == "base.en"  # loaded once
    assert len(_FakeModel.instances) == 1
    assert _FakeModel.instances[0].kwargs["local_files_only"] is False


def test_transcribe_joins_segments_and_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    audio = _wav()
    text, metadata = backend.transcribe_audio(audio)
    assert text == "Hello, I am Naman."
    assert metadata["source"] == "faster-whisper"
    assert metadata["model"] == "base.en"
    assert metadata["sample_rate"] == 16000
    assert metadata["audio_bytes"] == len(audio)

    samples, kwargs = _FakeModel.instances[0].calls[0]
    assert samples.dtype.name == "float32"
    assert samples.min() >= -1.0 and samples.max() <= 1.0
    assert kwargs["language"] == "en"
    assert kwargs["beam_size"] == 5
    assert kwargs["vad_filter"] is False
    assert kwargs["condition_on_previous_text"] is False


def test_resamples_non_16k_audio(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    text, metadata = backend.transcribe_audio(_wav(sample_rate=22050))
    assert text == "Hello, I am Naman."
    assert metadata["sample_rate"] == 16000
    assert metadata["source_sample_rate"] == 22050
    assert metadata["source_channels"] == 1
    samples, _kwargs = _FakeModel.instances[0].calls[0]
    assert 1000 < len(samples) < 1200


def test_resamples_stereo_to_mono(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    frames = b"\x00\x01\x00\x01" * 2400
    text, metadata = backend.transcribe_audio(
        _wav(sample_rate=24000, frames=frames, channels=2)
    )
    assert text == "Hello, I am Naman."
    assert metadata["sample_rate"] == 16000
    assert metadata["source_sample_rate"] == 24000
    assert metadata["source_channels"] == 2


def test_empty_transcript_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)

    class SilentModel(_FakeModel):
        def __init__(self, model_name: str, **kwargs) -> None:
            super().__init__(model_name, **kwargs)
            self.segments = [_Segment("   ")]

    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=SilentModel),
    )
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    with pytest.raises(VoiceValidationError, match="no speech"):
        backend.transcribe_audio(_wav())


def test_model_load_failure_is_explicit(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenModel:
        def __init__(self, model_name: str, **kwargs) -> None:
            raise RuntimeError("model files corrupt")

    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=BrokenModel),
    )
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    with pytest.raises(VoiceValidationError, match="model 'base.en' failed to load"):
        backend._load()
    with pytest.raises(VoiceValidationError, match="voice warmup"):
        backend._load()

    allowed = FasterWhisperSTTBackend(Path("C:/models"), allow_download=True)
    with pytest.raises(VoiceValidationError, match="model 'base.en' failed to load"):
        allowed._load()


def test_text_input_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake(monkeypatch)
    backend = FasterWhisperSTTBackend(Path("C:/models"))
    with pytest.raises(VoiceValidationError, match="transcribes audio, not text"):
        backend.transcribe_text("hello")


def test_factory_builds_faster_whisper(tmp_path: Path) -> None:
    config_path = tmp_path / "voice.yaml"
    d = str(tmp_path).replace("\\", "/")
    config_path.write_text(
        f"""
voice:
  stt: {{engine: "faster-whisper", model: "base.en", language: "en"}}
core:
  data_dir: "{d}/data"
""",
        encoding="utf-8",
    )
    config = load_config(config_path, environ={}).config
    manager = build_stt_manager(config, default_limits())
    assert manager.backend_name == "faster-whisper"
