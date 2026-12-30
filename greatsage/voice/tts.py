"""Text-to-speech abstraction (Phase 6 + real offline engines).

Backends: `mock` (deterministic sine WAV, always available), `piper`
(offline neural synthesis via a local `.onnx` voice under
``{models_dir}/piper/``), and `kokoro` (Kokoro-82M ONNX under
``{models_dir}/kokoro/``; GPU-accelerated when onnxruntime-gpu and the
CUDA runtime DLLs are present, CPU otherwise).
"""

from __future__ import annotations

import hashlib
import importlib.util
import logging
import math
import os
import struct
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from greatsage.exceptions import VoiceTimeoutError, VoiceValidationError
from greatsage.voice.limits import VoiceLimits, default_limits
from greatsage.voice.models import SpeechResult, VoiceBackend, new_utterance_id

log = logging.getLogger("greatsage.voice.tts")

WAV_SAMPLE_RATE = 16000
WAV_CHANNELS = 1
WAV_BITS = 16
WAV_HEADER_SIZE = 44
_BASE_SECONDS = 0.5
_SECONDS_PER_CHAR = 0.02
_MAX_SYNTH_SECONDS = 8.0
_TONE_HZ = 220.0


def encode_wav(text: str, *, seed: int = 0) -> tuple[bytes, float]:
    """Encode deterministic mono WAV bytes for `text`; returns (bytes, seconds)."""
    seconds = min(_BASE_SECONDS + len(text) * _SECONDS_PER_CHAR, _MAX_SYNTH_SECONDS)
    frames = int(WAV_SAMPLE_RATE * seconds)
    digest = int(hashlib.sha256(f"{seed}:{text}".encode()).hexdigest()[:8], 16)
    phase_offset = (digest % 360) * math.pi / 180.0
    samples = bytearray()
    for i in range(frames):
        phase = 2.0 * math.pi * _TONE_HZ * i / WAV_SAMPLE_RATE + phase_offset
        envelope = 0.5 + 0.5 * math.sin(2.0 * math.pi * i / frames)
        value = int(12000 * envelope * math.sin(phase))
        samples.extend(struct.pack("<h", value))
    data_size = len(samples)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        WAV_CHANNELS,
        WAV_SAMPLE_RATE,
        WAV_SAMPLE_RATE * WAV_CHANNELS * 2,
        WAV_CHANNELS * 2,
        WAV_BITS,
        b"data",
        data_size,
    )
    return (header + bytes(samples), seconds)


class TTSBackend(ABC):
    """Pluggable synthesis source; callers never touch engines directly."""

    name: str = "abstract"
    backend: VoiceBackend = VoiceBackend.MOCK

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def synthesize(self, text: str) -> tuple[bytes, dict[str, Any]]:
        """Synthesize WAV bytes for `text`; returns (wav bytes, meta)."""
        ...


class MockTTSBackend(TTSBackend):
    """Deterministic sine-phrase synth; always available, zero-cost."""

    name = "mock"
    backend = VoiceBackend.MOCK

    def is_available(self) -> bool:
        return True

    def synthesize(self, text: str) -> tuple[bytes, dict[str, Any]]:
        audio, seconds = encode_wav(text)
        return (audio, {"source": "synth", "seconds": round(seconds, 3)})


class OfflineTTSBackend(MockTTSBackend):
    """Offline-engine slot: same deterministic behavior until a local engine lands."""

    name = "offline"
    backend = VoiceBackend.OFFLINE

    def is_available(self) -> bool:
        return False


def encode_pcm_wav(samples: bytes, *, sample_rate: int) -> bytes:
    """Wrap raw 16-bit mono PCM bytes in a WAV header."""
    data_size = len(samples)
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        data_size,
    )
    return header + samples


class PiperTTSBackend(TTSBackend):
    """Real offline synthesis via a local Piper `.onnx` voice + `.onnx.json`."""

    name = "piper"
    backend = VoiceBackend.OFFLINE

    def __init__(self, model_path: str | Path, config_path: str | Path | None = None) -> None:
        self._model_path = Path(model_path)
        self._config_path = Path(config_path) if config_path else None
        self._voice: Any = None

    def is_available(self) -> bool:
        try:
            import piper  # noqa: F401
        except ImportError:
            return False
        return self._model_path.is_file()

    def _load(self) -> Any:
        if self._voice is None:
            try:
                from piper.voice import PiperVoice
            except ImportError as exc:
                raise VoiceValidationError(
                    "piper engine needs the 'piper-tts' package (pip install piper-tts)"
                ) from exc
            if not self._model_path.is_file():
                raise VoiceValidationError(
                    f"piper voice not found: {self._model_path} "
                    "(download an .onnx voice into {models_dir}/piper/)"
                )
            try:
                if self._config_path is not None:
                    self._voice = PiperVoice.load(
                        str(self._model_path), config_path=str(self._config_path)
                    )
                else:
                    self._voice = PiperVoice.load(str(self._model_path))
            except Exception as exc:
                raise VoiceValidationError(f"piper voice failed to load: {exc}") from exc
        return self._voice

    def synthesize(self, text: str) -> tuple[bytes, dict[str, Any]]:
        voice = self._load()
        pcm = bytearray()
        sample_rate = 22050
        try:
            for chunk in voice.synthesize(text):
                sample_rate = int(chunk.sample_rate)
                pcm.extend(chunk.audio_int16_bytes)
        except Exception as exc:
            raise VoiceValidationError(f"piper synthesis failed: {exc}") from exc
        if not pcm:
            raise VoiceValidationError("piper synthesized no audio")
        audio = encode_pcm_wav(bytes(pcm), sample_rate=sample_rate)
        seconds = round(len(pcm) / 2 / sample_rate, 3)
        return (
            audio,
            {
                "source": "piper",
                "voice": self._model_path.stem,
                "sample_rate": sample_rate,
                "seconds": seconds,
            },
        )


class KokoroTTSBackend(TTSBackend):
    """Kokoro-82M ONNX synthesis (GPU-accelerated when available).

    Models are runtime assets under ``{models_dir}/kokoro/``:
    ``kokoro-v1.0.onnx`` and ``voices-v1.0.bin``. The voice name is a
    Kokoro voice id (default ``af_heart``). Synthesis is fully local; the
    engine never downloads anything at runtime.
    """

    name = "kokoro"
    backend = VoiceBackend.OFFLINE
    _MODEL_FILE = "kokoro-v1.0.onnx"
    _VOICES_FILE = "voices-v1.0.bin"

    def __init__(
        self,
        models_dir: str | Path,
        voice: str = "af_heart",
        *,
        speed: float = 1.0,
        language: str | None = None,
    ) -> None:
        root = Path(models_dir) / "kokoro"
        self._model_path = root / self._MODEL_FILE
        self._voices_path = root / self._VOICES_FILE
        self._voice_name = (voice or "af_heart").strip() or "af_heart"
        self._speed = min(2.0, max(0.5, float(speed)))
        self._language = language.strip() if language else None
        self._engine: Any = None
        self._device = "cpu"
        self._dll_handles: list[Any] = []

    def is_available(self) -> bool:
        try:
            import kokoro_onnx  # noqa: F401
        except Exception:
            return False
        return self._model_path.is_file() and self._voices_path.is_file()

    def _language_for_voice(self) -> str:
        if self._language:
            return self._language
        return "en-gb" if self._voice_name.startswith(("bf_", "bm_")) else "en-us"

    def _prepare_cuda_dlls(self) -> None:
        """Expose pip-installed CUDA/cuDNN DLLs to onnxruntime-gpu on Windows."""
        if os.name != "nt":
            return
        spec = importlib.util.find_spec("nvidia")
        if spec is None or not spec.submodule_search_locations:
            return
        for base in spec.submodule_search_locations:
            try:
                children = list(Path(base).iterdir())
            except OSError:
                continue
            for child in children:
                bin_dir = child / "bin"
                if not bin_dir.is_dir():
                    continue
                try:
                    handle = os.add_dll_directory(str(bin_dir))
                except (AttributeError, OSError):
                    continue
                self._dll_handles.append(handle)
                os.environ["PATH"] = (
                    str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
                )

    def _load(self) -> Any:
        if self._engine is not None:
            return self._engine
        if not self._model_path.is_file() or not self._voices_path.is_file():
            raise VoiceValidationError(
                "kokoro voice files are missing: expected "
                f"{self._model_path} and {self._voices_path} "
                "(download kokoro-v1.0.onnx and voices-v1.0.bin into "
                "{models_dir}/kokoro/)"
            )
        try:
            self._prepare_cuda_dlls()
            import onnxruntime as ort
            from kokoro_onnx import Kokoro
        except ImportError as exc:
            raise VoiceValidationError(
                "kokoro engine needs the 'kokoro-onnx' package "
                "(pip install kokoro-onnx)"
            ) from exc
        try:
            ort.set_default_logger_severity(3)
            options = ort.SessionOptions()
            options.log_severity_level = 3
            available = ort.get_available_providers()
            providers = (
                ["CUDAExecutionProvider", "CPUExecutionProvider"]
                if "CUDAExecutionProvider" in available
                else ["CPUExecutionProvider"]
            )
            session = ort.InferenceSession(
                str(self._model_path), sess_options=options, providers=providers
            )
            self._device = session.get_providers()[0]
            # Kokoro.from_session reads this private attribute for its config.
            setattr(session, "_model_path", str(self._model_path))
            self._engine = Kokoro.from_session(session, str(self._voices_path))
        except Exception as exc:
            raise VoiceValidationError(f"kokoro voice failed to load: {exc}") from exc
        return self._engine

    def warmup(self) -> str:
        self._load()
        return self._voice_name

    def synthesize(self, text: str) -> tuple[bytes, dict[str, Any]]:
        import numpy as np

        engine = self._load()
        try:
            samples, sample_rate = engine.create(
                text,
                voice=self._voice_name,
                speed=self._speed,
                lang=self._language_for_voice(),
            )
        except Exception as exc:
            raise VoiceValidationError(f"kokoro synthesis failed: {exc}") from exc
        audio = np.asarray(samples, dtype=np.float32)
        if audio.size == 0:
            raise VoiceValidationError("kokoro synthesized no audio")
        audio = np.clip(audio, -1.0, 1.0)
        pcm = (audio * 32767.0).astype(np.int16).tobytes()
        sample_rate = int(sample_rate)
        seconds = round(len(pcm) / 2 / sample_rate, 3)
        return (
            encode_pcm_wav(pcm, sample_rate=sample_rate),
            {
                "source": "kokoro",
                "voice": self._voice_name,
                "sample_rate": sample_rate,
                "seconds": seconds,
                "device": self._device,
            },
        )


class TTSManager:
    """Bounded synthesis: char caps, byte caps, wall-clock timeout."""

    def __init__(
        self,
        limits: VoiceLimits | None = None,
        backend: TTSBackend | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._backend = backend or MockTTSBackend()

    @property
    def backend_name(self) -> str:
        return self._backend.name

    @property
    def backend_available(self) -> bool:
        try:
            return self._backend.is_available()
        except Exception:
            return False

    def warmup(self) -> str | None:
        """Load the backend's model when it supports explicit warmup."""
        warmup = getattr(self._backend, "warmup", None)
        if not callable(warmup):
            return None
        return warmup()

    def speak(self, text: str) -> tuple[bytes, SpeechResult]:
        """Synthesize bounded WAV bytes for `text`; returns (bytes, metadata)."""
        if not isinstance(text, str) or not text.strip():
            raise VoiceValidationError("speak text must be a non-empty string")
        cleaned = " ".join(text.split())
        if len(cleaned) > self._limits.max_synth_chars:
            raise VoiceValidationError(
                f"speak text is {len(cleaned)} chars, over the "
                f"{self._limits.max_synth_chars}-char limit"
            )
        if not self.backend_available:
            raise VoiceValidationError(f"TTS backend {self._backend.name!r} is not available")
        started = time.perf_counter()
        audio, meta = self._backend.synthesize(cleaned)
        elapsed = time.perf_counter() - started
        if elapsed > self._limits.synth_timeout_seconds:
            raise VoiceTimeoutError(
                f"speak exceeded {self._limits.synth_timeout_seconds}s (took {elapsed:.2f}s)"
            )
        if len(audio) > self._limits.max_audio_bytes:
            raise VoiceValidationError(
                f"synthesized audio is {len(audio)} bytes, over the "
                f"{self._limits.max_audio_bytes}-byte limit"
            )
        record = SpeechResult(
            id=new_utterance_id(),
            backend=self._backend.backend,
            text_chars=len(cleaned),
            sha256=hashlib.sha256(cleaned.encode("utf-8")).hexdigest(),
            size_bytes=len(audio),
            format="wav",
            duration_ms=round(elapsed * 1000, 3),
            metadata={k: v for k, v in meta.items() if k != "text"},
        )
        record.validate()
        log.debug(
            "synthesized speech",
            extra={"component": "voice", "utterance_id": record.id},
        )
        return (audio, record)
