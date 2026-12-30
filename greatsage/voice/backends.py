"""Backend factories: config engine names -> managers (real or mock).

Real engines: `faster-whisper` (STT), `piper`/`kokoro` (TTS),
`fuzzy`/`keyword` wake matchers. Placeholder engines: `mock` (deterministic),
and the legacy `offline` names — for STT/TTS they map to unavailable
placeholders; both report unavailable with an explicit reason (never a
silent mock substitute).

Unknown engine names raise VoiceValidationError (explicit, never a silent
fallback). Missing packages or model files do NOT raise here — the backend
reports unavailable and the health detail names exactly what is missing.
"""

from __future__ import annotations

from pathlib import Path

from greatsage.configuration.model import SageConfig
from greatsage.exceptions import VoiceValidationError
from greatsage.voice.limits import VoiceLimits
from greatsage.voice.stt import (
    FasterWhisperSTTBackend,
    MockSTTBackend,
    OfflineSTTBackend,
    STTManager,
)
from greatsage.voice.tts import (
    KokoroTTSBackend,
    MockTTSBackend,
    PiperTTSBackend,
    TTSManager,
)
from greatsage.voice.wakeword import FuzzyWakeDetector, KeywordWakeDetector, WakeWordDetector


def piper_voice_paths(models_dir: Path, voice: str) -> tuple[Path, Path | None]:
    """Resolve a TTS voice name to (.onnx, .onnx.json|None) under {models_dir}/piper/."""
    stem = voice.strip()
    onnx = models_dir / "piper" / f"{stem}.onnx"
    config = models_dir / "piper" / f"{stem}.onnx.json"
    return onnx, config if config.is_file() else None


def build_stt_manager(
    config: SageConfig, limits: VoiceLimits, *, allow_download: bool = False
) -> STTManager:
    engine = config.voice.stt.engine.strip().lower()
    if engine == "mock":
        return STTManager(limits, MockSTTBackend())
    if engine == "faster-whisper":
        return STTManager(
            limits,
            FasterWhisperSTTBackend(
                config.core.models_dir,
                config.voice.stt.model,
                config.voice.stt.language,
                allow_download=allow_download,
            ),
        )
    if engine == "offline":
        return STTManager(limits, OfflineSTTBackend())
    raise VoiceValidationError(f"unknown STT engine: {config.voice.stt.engine!r}")


def build_tts_manager(config: SageConfig, limits: VoiceLimits) -> TTSManager:
    engine = config.voice.tts.engine.strip().lower()
    if engine == "mock":
        return TTSManager(limits, MockTTSBackend())
    if engine == "piper":
        onnx, voice_config = piper_voice_paths(config.core.models_dir, config.voice.tts.voice)
        return TTSManager(limits, PiperTTSBackend(onnx, voice_config))
    if engine in ("kokoro", "kokoro-onnx"):
        return TTSManager(
            limits,
            KokoroTTSBackend(config.core.models_dir, config.voice.tts.voice),
        )
    if engine == "offline":
        from greatsage.voice.tts import OfflineTTSBackend

        return TTSManager(limits, OfflineTTSBackend())
    raise VoiceValidationError(f"unknown TTS engine: {config.voice.tts.engine!r}")


def build_wake_detector(config: SageConfig, limits: VoiceLimits) -> WakeWordDetector:
    model = config.voice.wake_word.model.strip().lower()
    keyword = limits.wake_keyword
    if model in ("keyword", "mock"):
        return KeywordWakeDetector(keyword, limits=limits)
    if model in ("fuzzy", "openwakeword"):
        return FuzzyWakeDetector(keyword, limits=limits)
    raise VoiceValidationError(f"unknown wake-word model: {config.voice.wake_word.model!r}")
