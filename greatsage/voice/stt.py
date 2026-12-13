"""Speech-to-text abstraction (real local engine: faster-whisper).

Backends: `mock` (deterministic echo, always available) and
`faster-whisper` (real offline transcription via CTranslate2 Whisper models
cached under `{models_dir}/whisper/`). Unavailable backends report an explicit
reason, never a silent fallback.
"""

from __future__ import annotations

import hashlib
import logging
import os
import struct
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from greatsage.exceptions import VoiceTimeoutError, VoiceValidationError
from greatsage.voice.limits import VoiceLimits, default_limits
from greatsage.voice.models import Transcript, VoiceBackend, new_utterance_id, transcript_digest

log = logging.getLogger("greatsage.voice.stt")

STT_MOCK_PREFIX = "[mock-stt]"
WAV_MIN_BYTES = 44


def is_wav_bytes(data: bytes) -> bool:
    """Accept RIFF/WAVE headers only; everything else is rejected."""
    return len(data) >= WAV_MIN_BYTES and data[0:4] == b"RIFF" and data[8:12] == b"WAVE"


class STTBackend(ABC):
    """Pluggable transcription source; callers never touch engines directly."""

    name: str = "abstract"
    backend: VoiceBackend = VoiceBackend.MOCK

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def transcribe_text(self, text: str) -> tuple[str, dict[str, Any]]:
        """Transcribe caller-provided text (dictation stub); returns (text, meta)."""
        ...

    @abstractmethod
    def transcribe_audio(self, audio: bytes) -> tuple[str, dict[str, Any]]:
        """Transcribe WAV bytes; returns (text, meta)."""
        ...


class MockSTTBackend(STTBackend):
    """Deterministic stub; always available, zero-cost, honest about it."""

    name = "mock"
    backend = VoiceBackend.MOCK

    def is_available(self) -> bool:
        return True

    def transcribe_text(self, text: str) -> tuple[str, dict[str, Any]]:
        cleaned = " ".join(text.split())
        return (f"{STT_MOCK_PREFIX} {cleaned}", {"source": "text"})

    def transcribe_audio(self, audio: bytes) -> tuple[str, dict[str, Any]]:
        if not is_wav_bytes(audio):
            raise VoiceValidationError("STT audio must be WAV (RIFF/WAVE) bytes")
        digest = hashlib.sha256(audio).hexdigest()[:12]
        seconds = max(1, len(audio) // 32000)
        text = f"{STT_MOCK_PREFIX} audio frame {len(audio)} bytes ~{seconds}s id={digest}"
        return (text, {"source": "wav", "audio_bytes": len(audio)})


class OfflineSTTBackend(MockSTTBackend):
    """Offline-engine slot: same deterministic behavior until a local engine lands."""

    name = "offline"
    backend = VoiceBackend.OFFLINE

    def is_available(self) -> bool:
        return False


class FasterWhisperSTTBackend(STTBackend):
    """Real offline transcription via faster-whisper (CTranslate2 on CPU).

    Whisper handles names and accented English far better than a fixed
    vocabulary model. Models live under ``{models_dir}/whisper/`` and load
    cache-only by default; ``allow_download=True`` (exposed as
    ``greatsage voice warmup``) is the one explicit path that may fetch a
    missing model. When the package is missing the backend reports
    unavailable with an explicit reason.
    """

    name = "faster-whisper"
    backend = VoiceBackend.OFFLINE

    def __init__(
        self,
        models_dir: str | Path,
        model: str = "base.en",
        language: str = "en",
        *,
        allow_download: bool = False,
    ) -> None:
        self._models_dir = Path(models_dir)
        self._model_name = model.strip() or "base.en"
        self._language = language.strip() or "en"
        self._allow_download = allow_download
        self._model: Any = None

    def is_available(self) -> bool:
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            return False
        return True

    def warmup(self) -> str:
        """Load (and, only when allowed, download) the model; returns its name."""
        self._load()
        return self._model_name

    def _load(self) -> Any:
        if self._model is None:
            try:
                # Keep routine CLI output clean; real failures still raise.
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                os.environ.setdefault("HF_HUB_VERBOSITY", "error")
                from faster_whisper import WhisperModel
            except Exception as exc:
                raise VoiceValidationError(
                    "faster-whisper engine needs the 'faster-whisper' package "
                    "(pip install faster-whisper)"
                ) from exc
            try:
                self._model = WhisperModel(
                    self._model_name,
                    device="cpu",
                    compute_type="int8",
                    download_root=str(self._models_dir / "whisper"),
                    local_files_only=not self._allow_download,
                )
            except Exception as exc:
                hint = (
                    ""
                    if self._allow_download
                    else " (if the model is not cached, run "
                    "'greatsage voice warmup' once)"
                )
                raise VoiceValidationError(
                    f"faster-whisper model {self._model_name!r} failed to load: "
                    f"{exc}{hint}"
                ) from exc
        return self._model

    def transcribe_text(self, text: str) -> tuple[str, dict[str, Any]]:
        raise VoiceValidationError(
            "faster-whisper transcribes audio, not text (use --audio-path)"
        )

    def transcribe_audio(self, audio: bytes) -> tuple[str, dict[str, Any]]:
        import numpy as np

        sample_rate, channels, bits, pcm = parse_wav_pcm(audio)
        if bits != 16:
            raise VoiceValidationError(
                "faster-whisper needs 16-bit PCM WAV "
                f"(got {sample_rate} Hz, {channels} ch, {bits}-bit)"
            )
        source_rate, source_channels = sample_rate, channels
        if sample_rate != 16000 or channels != 1:
            pcm = resample_pcm16(pcm, sample_rate, channels)
            sample_rate, channels = 16000, 1
        model = self._load()
        samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        try:
            segments, _info = model.transcribe(
                samples,
                language=self._language,
                beam_size=5,
                vad_filter=False,
                condition_on_previous_text=False,
            )
            text = " ".join(segment.text.strip() for segment in segments).strip()
        except Exception as exc:
            raise VoiceValidationError(
                f"faster-whisper transcription failed: {exc}"
            ) from exc
        if not text:
            raise VoiceValidationError(
                "faster-whisper recognized no speech in this audio"
            )
        return (
            text,
            {
                "source": "faster-whisper",
                "model": self._model_name,
                "sample_rate": sample_rate,
                "source_sample_rate": source_rate,
                "source_channels": source_channels,
                "audio_bytes": len(audio),
            },
        )


def resample_pcm16(
    pcm: bytes,
    src_rate: int,
    src_channels: int,
    dst_rate: int = 16000,
) -> bytes:
    """Convert 16-bit PCM to mono at ``dst_rate`` (linear interpolation)."""
    import numpy as np

    if not pcm:
        return b""
    usable = len(pcm) // 2
    samples = np.frombuffer(pcm[: usable * 2], dtype=np.int16).astype(np.float32)
    if src_channels > 1:
        usable = len(samples) - (len(samples) % src_channels)
        if usable <= 0:
            return b""
        samples = samples[:usable].reshape(-1, src_channels).mean(axis=1)
    if samples.size == 0:
        return b""
    if src_rate == dst_rate:
        return np.clip(samples, -32768, 32767).astype(np.int16).tobytes()
    src_n = len(samples)
    dst_n = max(1, int(src_n * dst_rate / src_rate))
    positions = np.linspace(0, src_n - 1, dst_n)
    lower = np.floor(positions).astype(np.int64)
    upper = np.minimum(lower + 1, src_n - 1)
    fraction = (positions - lower).astype(np.float32)
    out = samples[lower] * (1.0 - fraction) + samples[upper] * fraction
    return np.clip(out, -32768, 32767).astype(np.int16).tobytes()


def parse_wav_pcm(audio: bytes) -> tuple[int, int, int, bytes]:
    """Parse WAV bytes; returns (sample_rate, channels, bits, pcm).

    Raises VoiceValidationError for non-WAV input or non-PCM layouts.
    """
    if not is_wav_bytes(audio):
        raise VoiceValidationError("STT audio must be WAV (RIFF/WAVE) bytes")
    if len(audio) < 44:
        raise VoiceValidationError("STT audio is shorter than a WAV header")
    try:
        (fmt_tag, channels, sample_rate, _, _, bits) = struct.unpack("<HHIIHH", audio[20:36])
    except struct.error as exc:
        raise VoiceValidationError(f"STT audio has an unreadable fmt chunk: {exc}") from exc
    if fmt_tag != 1:
        raise VoiceValidationError(f"STT audio must be PCM, got format tag {fmt_tag}")
    marker = audio.find(b"data")
    if marker < 0 or marker + 8 > len(audio):
        raise VoiceValidationError("STT audio has no data chunk")
    return sample_rate, channels, bits, audio[marker + 8 :]


class STTManager:
    """Bounded transcription: text/audio caps plus a wall-clock timeout."""

    def __init__(
        self,
        limits: VoiceLimits | None = None,
        backend: STTBackend | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._backend = backend or MockSTTBackend()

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

    def _finish(self, text: str, meta: dict[str, Any], started: float) -> Transcript:
        elapsed = time.perf_counter() - started
        if elapsed > self._limits.listen_timeout_seconds:
            raise VoiceTimeoutError(
                f"listen exceeded {self._limits.listen_timeout_seconds}s (took {elapsed:.2f}s)"
            )
        if len(text) > self._limits.max_text_chars:
            raise VoiceValidationError(
                f"transcript is {len(text)} chars, over the "
                f"{self._limits.max_text_chars}-char limit"
            )
        record = Transcript(
            id=new_utterance_id(),
            backend=self._backend.backend,
            text=text,
            text_chars=len(text),
            sha256=transcript_digest(text),
            duration_ms=round(elapsed * 1000, 3),
            metadata={k: v for k, v in meta.items() if k != "text"},
        )
        record.validate()
        log.debug(
            "transcribed utterance",
            extra={"component": "voice", "utterance_id": record.id},
        )
        return record

    def listen_text(self, text: str) -> Transcript:
        """Transcribe caller-provided text through the bounded mock pipeline."""
        if not isinstance(text, str) or not text.strip():
            raise VoiceValidationError("listen text must be a non-empty string")
        if len(text) > self._limits.max_text_chars:
            raise VoiceValidationError(
                f"listen text is {len(text)} chars, over the "
                f"{self._limits.max_text_chars}-char limit"
            )
        if not self.backend_available:
            raise VoiceValidationError(f"STT backend {self._backend.name!r} is not available")
        started = time.perf_counter()
        out, meta = self._backend.transcribe_text(text.strip())
        return self._finish(out, meta, started)

    def listen_audio(self, audio: bytes) -> Transcript:
        """Transcribe WAV bytes through the bounded mock pipeline."""
        if not isinstance(audio, bytes) or not audio:
            raise VoiceValidationError("listen audio must be non-empty bytes")
        if len(audio) > self._limits.max_audio_bytes:
            raise VoiceValidationError(
                f"listen audio is {len(audio)} bytes, over the "
                f"{self._limits.max_audio_bytes}-byte limit"
            )
        if not self.backend_available:
            raise VoiceValidationError(f"STT backend {self._backend.name!r} is not available")
        started = time.perf_counter()
        out, meta = self._backend.transcribe_audio(audio)
        return self._finish(out, meta, started)
