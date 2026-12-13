"""Kokoro TTS backend tests (hermetic: fake engine, no model inference)."""

from __future__ import annotations

import io
import wave
from pathlib import Path

import numpy as np
import pytest

from greatsage.configuration.loader import load_config
from greatsage.voice.backends import build_tts_manager
from greatsage.voice.limits import default_limits
from greatsage.voice.tts import KokoroTTSBackend


class _FakeKokoro:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def create(self, text: str, **kwargs):
        self.calls.append((text, kwargs))
        return np.zeros(2400, dtype=np.float32), 24000


def _vectors(tmp_path: Path) -> KokoroTTSBackend:
    root = tmp_path / "kokoro"
    root.mkdir()
    (root / "kokoro-v1.0.onnx").write_bytes(b"model")
    (root / "voices-v1.0.bin").write_bytes(b"voices")
    backend = KokoroTTSBackend(tmp_path, "af_heart")
    backend._engine = _FakeKokoro()
    return backend


def test_unavailable_without_model_files(tmp_path: Path) -> None:
    assert KokoroTTSBackend(tmp_path).is_available() is False


def test_synthesizes_pcm_wav_with_metadata(tmp_path: Path) -> None:
    backend = _vectors(tmp_path)
    assert backend.is_available() is True
    audio, meta = backend.synthesize("hello sage")
    assert audio[0:4] == b"RIFF"
    assert audio[8:12] == b"WAVE"
    assert meta["source"] == "kokoro"
    assert meta["voice"] == "af_heart"
    assert meta["sample_rate"] == 24000
    assert meta["device"] == "cpu"
    assert meta["seconds"] == pytest.approx(0.1, rel=0.01)
    with wave.open(io.BytesIO(audio), "rb") as handle:
        assert handle.getframerate() == 24000
        assert handle.getnchannels() == 1
        assert handle.getnframes() == 2400
    fake = backend._engine
    assert isinstance(fake, _FakeKokoro)
    assert fake.calls[0][1]["voice"] == "af_heart"
    assert fake.calls[0][1]["lang"] == "en-us"


def test_british_voice_uses_en_gb(tmp_path: Path) -> None:
    backend = _vectors(tmp_path)
    backend._voice_name = "bf_emma"
    backend.synthesize("hello")
    fake = backend._engine
    assert isinstance(fake, _FakeKokoro)
    assert fake.calls[0][1]["lang"] == "en-gb"


def test_warmup_returns_voice(tmp_path: Path) -> None:
    backend = _vectors(tmp_path)
    assert backend.warmup() == "af_heart"


def test_factory_builds_kokoro(tmp_path: Path) -> None:
    d = str(tmp_path).replace("\\", "/")
    path = tmp_path / "voice.yaml"
    path.write_text(
        f"""
voice:
  tts: {{engine: "kokoro", voice: "af_heart"}}
core:
  data_dir: "{d}/data"
  models_dir: "{d}/models"
""",
        encoding="utf-8",
    )
    config = load_config(path, environ={}).config
    manager = build_tts_manager(config, default_limits())
    assert manager.backend_name == "kokoro"
    assert manager.backend_available is False  # no model files in this temp dir

