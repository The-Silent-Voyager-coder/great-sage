"""Real voice backend tests (Piper TTS, fuzzy wake-word, WAV parsing).

Piper tests need the optional package + local voice files
(`C:/GREATSAGE/models/...`); they skip cleanly without them (CI-safe).
The fuzzy matcher and WAV parser are stdlib and always run.
"""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from greatsage.exceptions import VoiceValidationError
from greatsage.voice.backends import piper_voice_paths
from greatsage.voice.stt import parse_wav_pcm
from greatsage.voice.tts import PiperTTSBackend
from greatsage.voice.wakeword import FuzzyWakeDetector

MODELS_DIR = Path("C:/GREATSAGE/models")


def _piper_backend() -> PiperTTSBackend:
    onnx, config = piper_voice_paths(MODELS_DIR, "en_GB-alan-medium")
    return PiperTTSBackend(onnx, config)


def _needs_piper() -> pytest.MarkDecorator:
    return pytest.mark.skipif(
        not _piper_backend().is_available(), reason="piper package/voice missing"
    )


def _silent_wav_16k_mono(seconds: int = 1) -> bytes:
    frames = 16000 * seconds
    pcm = b"\x00\x00" * frames
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE", b"fmt ", 16, 1, 1,
        16000, 32000, 2, 16, b"data", len(pcm),
    )
    return header + pcm


def test_parse_wav_pcm_ok() -> None:
    rate, channels, bits, pcm = parse_wav_pcm(_silent_wav_16k_mono())
    assert (rate, channels, bits) == (16000, 1, 16)
    assert len(pcm) == 32000


def test_parse_wav_pcm_rejects_junk() -> None:
    with pytest.raises(VoiceValidationError):
        parse_wav_pcm(b"not audio at all" + b"\x00" * 64)


def test_fuzzy_exact_and_alias() -> None:
    detector = FuzzyWakeDetector("great sage")
    assert detector.check("hey great sage, lights on").detected is True
    assert detector.check("hey great sage, lights on").confidence == 1.0
    assert detector.check("hey grate sage, lights on").confidence == 1.0  # known alias
    assert detector.check("hey grey sage, lights on").confidence == 1.0  # known alias
    assert detector.check("hey great age, lights on").confidence == 1.0  # dropped "s"
    assert detector.check("what time is it").detected is False
    with pytest.raises(VoiceValidationError):
        detector.check("   ")


@_needs_piper()
def test_piper_synthesis() -> None:
    backend = _piper_backend()
    audio, meta = backend.synthesize("hello sage")
    assert audio[0:4] == b"RIFF" and audio[8:12] == b"WAVE"
    assert len(audio) > 1000
    assert meta["source"] == "piper"
    assert meta["voice"] == "en_GB-alan-medium"


def test_factories_reject_unknown_engines() -> None:
    import copy
    import tempfile
    from dataclasses import replace

    from greatsage.configuration.defaults import DEFAULTS
    from greatsage.configuration.loader import load_config
    from greatsage.configuration.validation import build_config
    from greatsage.exceptions import ConfigurationError
    from greatsage.voice.backends import build_stt_manager, build_tts_manager, build_wake_detector
    from greatsage.voice.limits import default_limits

    d = tempfile.mkdtemp().replace("\\", "/")
    path = Path(d) / "v.yaml"
    path.write_text(
        f"""
voice:
  wake_word: {{enabled: false, model: "bogus"}}
  stt: {{engine: "bogus", model: "small", language: "en"}}
  tts: {{engine: "bogus", voice: "en_GB-alan-medium"}}
core:
  data_dir: "{d}/data"
""",
        encoding="utf-8",
    )
    # Config validation now refuses unknown engine names at load time. Keep
    # the factory guards covered too by mutating a valid typed config.
    with pytest.raises(ConfigurationError, match="voice"):
        load_config(path)
    valid = build_config(copy.deepcopy(DEFAULTS))
    invalid = replace(
        valid,
        voice=replace(
            valid.voice,
            wake_word=replace(valid.voice.wake_word, model="bogus"),
            stt=replace(valid.voice.stt, engine="bogus"),
            tts=replace(valid.voice.tts, engine="bogus"),
        ),
    )
    limits = default_limits()
    with pytest.raises(VoiceValidationError):
        build_stt_manager(invalid, limits)
    with pytest.raises(VoiceValidationError):
        build_tts_manager(invalid, limits)
    with pytest.raises(VoiceValidationError):
        build_wake_detector(invalid, limits)
    assert valid.voice.stt.engine == "mock"


def test_factories_build_known_engines() -> None:
    import tempfile

    from greatsage.configuration.loader import load_config
    from greatsage.voice.backends import build_stt_manager, build_tts_manager, build_wake_detector
    from greatsage.voice.limits import default_limits

    d = tempfile.mkdtemp().replace("\\", "/")
    path = Path(d) / "v.yaml"
    path.write_text(
        f"""
voice:
  wake_word: {{enabled: false, model: "fuzzy"}}
  stt: {{engine: "faster-whisper", model: "base.en", language: "en"}}
  tts: {{engine: "piper", voice: "en_GB-alan-medium"}}
core:
  data_dir: "{d}/data"
""",
        encoding="utf-8",
    )
    config = load_config(path).config
    limits = default_limits()
    assert build_stt_manager(config, limits).backend_name == "faster-whisper"
    assert build_tts_manager(config, limits).backend_name == "piper"
    assert build_wake_detector(config, limits).name == "fuzzy"
