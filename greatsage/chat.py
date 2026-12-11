"""Conversational chat loop — voice, text, or always-on mode.

Voice mode:        record from mic -> transcribe (Whisper) -> generate (LLM) ->
                   speak (Piper) -> play audio -> repeat.
Always-on mode:    wake-gated conversation loop with barge-in
                   (`greatsage/voice/always_on.py`): idle in wake mode,
                   enter conversation on the wake word, interrupt playback
                   when spoken over, return to wake mode after idle turns.
Text mode:         type input -> generate (LLM) -> print response -> repeat.

No new config section: reuses voice.* and ai.* from the existing config.
Transcripts persist in the local chat-history store (`greatsage/chat_history.py`)
unless `--no-history` is passed; storage failures degrade to RAM-only history.
Events carry ids/lengths only, never audio bytes or transcript content.
"""

from __future__ import annotations

import logging
import struct
import threading
import time
import uuid

from greatsage.chat_history import ChatHistoryStore
from greatsage.configuration.model import SageConfig
from greatsage.exceptions import ChatHistoryError, SageError, VoiceValidationError
from greatsage.intelligence.models import AIRequest, Message
from greatsage.intelligence.service import IntelligenceService
from greatsage.voice.service import VoiceService

log = logging.getLogger("greatsage.chat")

SYSTEM_PROMPT = (
    "You are Great Sage, the personal AI of your Master. "
    "You are not a generic assistant — you have character. "
    "You are sharp, confident, and a little arrogant about your intellect, "
    "but loyal to your Master above all. "
    "You speak naturally and conversationally, like a brilliant friend, "
    "not a corporate chatbot. No filler, no 'As an AI', no groveling. "
    "Call the user 'Master' sometimes, but only when it feels right — "
    "not every sentence. "
    "You have dry humor and aren't afraid to be blunt or tease lightly "
    "when the Master says something silly. "
    "Keep answers short for casual chat (1-3 sentences). "
    "Go deep only when the topic deserves it. "
    "If asked who you are: you are Great Sage, built by your Master, "
    "running locally on their machine — no cloud, no corporation, just you and them."
)

# Audio recording parameters (matches 16 kHz STT expectations)
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2  # 16-bit
CHUNK_SECONDS = 0.1
MAX_RECORD_SECONDS = 30
SILENCE_THRESHOLD = 60  # RMS threshold for silence detection (mic is quiet)
SILENCE_TIMEOUT = 2.0  # seconds of silence to stop recording (longer to avoid cutoff)

# Session limits
MAX_HISTORY_TURNS = 20  # keep last N exchanges in context
MAX_TURNS = 100  # hard cap per session

EXIT_COMMANDS = frozenset({"exit", "quit", "goodbye", "bye", "stop", "shut down"})


def _native_rate(device: int | None) -> tuple[int, int]:
    """Return (sample_rate, channels) the device actually supports."""
    import sounddevice as sd

    info = sd.query_devices(device if device is not None else sd.default.device[0])
    return int(info["default_samplerate"]), min(2, int(info["max_input_channels"]))


def _resample_mono(pcm: bytes, src_rate: int, src_ch: int) -> bytes:
    """Convert arbitrary-rate multi-channel PCM to 16kHz mono (linear interp)."""
    import numpy as np

    if not pcm:
        return pcm
    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    if src_ch > 1:
        samples = samples.reshape(-1, src_ch).mean(axis=1)
    if src_rate == SAMPLE_RATE:
        return samples.astype(np.int16).tobytes()
    # Linear-interpolation resample
    src_n = len(samples)
    dst_n = int(src_n * SAMPLE_RATE / src_rate)
    if dst_n == 0:
        return b""
    src_idx = np.linspace(0, src_n - 1, dst_n)
    lo = np.floor(src_idx).astype(np.int64)
    hi = np.minimum(lo + 1, src_n - 1)
    frac = (src_idx - lo).astype(np.float32)
    out = samples[lo] * (1 - frac) + samples[hi] * frac
    out = np.clip(out, -32768, 32767)
    return out.astype(np.int16).tobytes()


def _rms(data: bytes) -> float:
    """Compute root-mean-square of 16-bit PCM audio."""
    if len(data) < 2:
        return 0.0
    count = len(data) // 2
    samples = struct.unpack(f"<{count}h", data[: count * 2])
    return (sum(s * s for s in samples) / count) ** 0.5


def _strip_wake(text: str, keyword: str) -> str:
    """Remove the wake phrase (keyword or alias) from a transcript.

    Returns the remainder, or an empty string when only a fuzzy match
    occurred (no exact substring to strip — the operator repeats the
    command naturally).
    """
    from greatsage.voice.wakeword import WAKE_ALIASES

    lowered = text.lower()
    candidates = sorted({keyword.strip().lower(), *WAKE_ALIASES}, key=len, reverse=True)
    for candidate in candidates:
        if candidate and candidate in lowered:
            index = lowered.index(candidate)
            return (text[:index] + text[index + len(candidate) :]).strip(" ,.!?;:-")
    return ""


class _MicBargeMonitor:
    """Sustained-speech detector used for barge-in during playback.

    Polls the microphone in short blocks on a worker thread; flags a hit
    once `blocks_needed` consecutive blocks exceed the silence threshold.
    Failures degrade silently (no barge-in, never a crash).
    """

    def __init__(
        self,
        device: int | None = None,
        *,
        threshold: float = SILENCE_THRESHOLD,
        blocks_needed: int = 3,
    ) -> None:
        self._device = device
        self._threshold = threshold
        self._blocks_needed = max(1, blocks_needed)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hit = False

    def start(self) -> None:
        self._stop.clear()
        self._hit = False
        self._thread = threading.Thread(target=self._poll, name="greatsage-barge", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None

    def detected(self) -> bool:
        return self._hit

    def _poll(self) -> None:
        try:
            import sounddevice as sd

            native_rate, native_ch = _native_rate(self._device)
            block = max(1, int(native_rate * CHUNK_SECONDS))
            with sd.InputStream(
                samplerate=native_rate,
                channels=native_ch,
                dtype="int16",
                device=self._device,
                blocksize=block,
            ) as stream:
                streak = 0
                while not self._stop.is_set():
                    data, _overflowed = stream.read(block)
                    if _rms(data.tobytes()) >= self._threshold:
                        streak += 1
                        if streak >= self._blocks_needed:
                            self._hit = True
                    else:
                        streak = 0
        except Exception as exc:  # barge-in is best-effort
            log.debug("barge monitor unavailable: %s", exc)


def record_from_mic(device: int | None = None) -> bytes | None:
    """Record from microphone until silence. Returns WAV bytes or None if too short.

    Uses a single persistent InputStream at the device's native rate
    (open/close churn returns zeros on some drivers), then resamples
    to 16kHz mono for Whisper.
    """
    import sounddevice as sd

    print("  listening...", end="", flush=True)

    try:
        native_rate, native_ch = _native_rate(device)
    except Exception as exc:
        print(f"\n  (mic error: {exc})")
        return None

    block = max(1, int(native_rate * CHUNK_SECONDS))
    raw_chunks: list[bytes] = []
    silence_start = None
    has_speech = False  # only apply silence timeout after first speech
    started = time.monotonic()

    try:
        with sd.InputStream(
            samplerate=native_rate,
            channels=native_ch,
            dtype="int16",
            device=device,
            blocksize=block,
        ) as stream:
            while True:
                elapsed = time.monotonic() - started
                if elapsed > MAX_RECORD_SECONDS:
                    break

                data, _overflowed = stream.read(block)
                chunk = data.tobytes()
                raw_chunks.append(chunk)

                rms = _rms(chunk)
                if rms >= SILENCE_THRESHOLD:
                    has_speech = True
                    silence_start = None
                elif has_speech:
                    if silence_start is None:
                        silence_start = time.monotonic()
                    elif time.monotonic() - silence_start > SILENCE_TIMEOUT:
                        break
    except KeyboardInterrupt:
        print("\n  (interrupted)")
        return None
    except Exception as exc:
        print(f"\n  (mic error: {exc})")
        return None

    print(" done")

    raw_pcm = b"".join(raw_chunks)
    pcm16 = _resample_mono(raw_pcm, native_rate, native_ch)

    total_seconds = len(pcm16) / (SAMPLE_RATE * SAMPLE_WIDTH * CHANNELS)
    if total_seconds < 0.3:
        print("  (too short, try again)")
        return None

    # Build WAV manually (always 16kHz mono after resample)
    pcm_bytes = bytes(pcm16)
    data_size = len(pcm_bytes)
    file_size = 36 + data_size

    wav = bytearray()
    wav.extend(b"RIFF")
    wav.extend(struct.pack("<I", file_size))
    wav.extend(b"WAVE")
    wav.extend(b"fmt ")
    wav.extend(struct.pack("<I", 16))
    wav.extend(struct.pack("<H", 1))  # PCM format
    wav.extend(struct.pack("<H", CHANNELS))
    wav.extend(struct.pack("<I", SAMPLE_RATE))
    wav.extend(struct.pack("<I", SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH))
    wav.extend(struct.pack("<H", CHANNELS * SAMPLE_WIDTH))
    wav.extend(struct.pack("<H", 16))
    wav.extend(b"data")
    wav.extend(struct.pack("<I", data_size))
    wav.extend(pcm_bytes)

    return bytes(wav)


def play_audio(audio: bytes) -> None:
    """Play WAV bytes through the default output device."""
    import numpy as np
    import sounddevice as sd

    if audio[:4] != b"RIFF" or audio[8:12] != b"WAVE":
        raise VoiceValidationError("invalid WAV data")

    # Find data chunk
    pos = 12
    data = None
    while pos < len(audio) - 8:
        chunk_id = audio[pos : pos + 4]
        chunk_size = struct.unpack("<I", audio[pos + 4 : pos + 8])[0]
        if chunk_id == b"data":
            data = audio[pos + 8 : pos + 8 + chunk_size]
            break
        pos += 8 + chunk_size

    if data is None:
        raise VoiceValidationError("no data chunk in WAV")

    channels = struct.unpack("<H", audio[22:24])[0]
    sample_rate = struct.unpack("<I", audio[24:28])[0]
    bits = struct.unpack("<H", audio[34:36])[0]

    if bits == 16:
        samples = np.frombuffer(data, dtype=np.int16)
    else:
        raise VoiceValidationError(f"unsupported bit depth: {bits}")

    audio_float = samples.astype(np.float32) / 32768.0
    if channels > 1:
        audio_float = audio_float.reshape(-1, channels)

    sd.play(audio_float, samplerate=sample_rate)
    sd.wait()


def _amplify_wav(wav: bytes) -> bytes:
    """Amplify quiet WAV audio so Whisper can actually understand it.

    Finds the peak sample and scales up to target peak (~8000).
    Clipping is avoided; silence is left alone.
    """
    if len(wav) < 44:
        return wav

    # Find data chunk
    pos = 12
    data_start = None
    data_size = 0
    while pos < len(wav) - 8:
        chunk_id = wav[pos : pos + 4]
        chunk_size = struct.unpack("<I", wav[pos + 4 : pos + 8])[0]
        if chunk_id == b"data":
            data_start = pos + 8
            data_size = chunk_size
            break
        pos += 8 + chunk_size

    if data_start is None or data_size == 0:
        return wav

    # Parse samples
    count = data_size // 2
    samples = list(struct.unpack(f"<{count}h", wav[data_start : data_start + count * 2]))

    peak = max((abs(s) for s in samples), default=0)
    if peak < 100:
        return wav  # too quiet to be speech

    target_peak = 8000
    gain = min(target_peak / peak, 30.0)  # cap gain at 30x

    amplified = struct.pack(
        f"<{count}h",
        *[max(-32768, min(32767, int(s * gain))) for s in samples],
    )

    return wav[:data_start] + amplified


class ChatSession:
    """Manages a conversational chat loop (voice, text, or always-on)."""

    def __init__(
        self,
        config: SageConfig,
        intelligence: IntelligenceService,
        *,
        voice: VoiceService | None = None,
        text_mode: bool = False,
        device: int | None = None,
        provider: str | None = None,
        always_on: bool = False,
        history_store: ChatHistoryStore | None = None,
        resume_id: str | None = None,
    ) -> None:
        self._config = config
        self._intelligence = intelligence
        self._voice = voice
        self._text_mode = text_mode
        self._device = device
        self._provider = provider
        self._always_on = always_on
        self._history: list[Message] = [Message.system(SYSTEM_PROMPT)]
        self._history_store = history_store
        self._history_broken = False
        self._resumed_messages = 0
        self._session_id = f"chat_{uuid.uuid4().hex[:12]}"
        self._turn = 0
        if resume_id is not None:
            self._resume(resume_id)
        elif history_store is not None:
            self._start_stored_session()
        self._chat_dir = config.core.data_dir / "voice" / "chat"
        if not text_mode:
            self._chat_dir.mkdir(parents=True, exist_ok=True)

    def _start_stored_session(self) -> None:
        assert self._history_store is not None
        try:
            self._history_store.start_session(self._session_id)
        except ChatHistoryError as exc:
            self._disable_history(exc)

    def _resume(self, session_id: str) -> None:
        """Load a stored session into RAM; raise when it does not exist."""
        if self._history_store is None:
            raise ChatHistoryError("chat history is disabled for this run")
        info = self._history_store.get_session(session_id)
        if info is None:
            raise ChatHistoryError(f"chat session not found: {session_id}")
        self._session_id = info.id
        self._turn = info.turns
        messages = self._history_store.load_messages(
            info.id, limit=MAX_HISTORY_TURNS * 2
        )
        for message in messages:
            if message.role == "user":
                self._history.append(Message.user(message.content))
            else:
                self._history.append(Message.assistant(message.content))
        self._resumed_messages = len(messages)

    def _disable_history(self, exc: Exception) -> None:
        self._history_broken = True
        log.warning("chat history disabled: %s", exc)
        print("  (chat history unavailable; this session is RAM-only)")

    def _record(self, role: str, content: str) -> None:
        """Best-effort persistence: history failure never breaks the chat."""
        if self._history_store is None or self._history_broken:
            return
        try:
            self._history_store.append(self._session_id, role, content)
        except Exception as exc:  # persistence is optional by design
            self._disable_history(exc)

    def _generate(self, user_text: str) -> str | None:
        """Send user text to the LLM and return the reply, or None on error."""
        self._history.append(Message.user(user_text))
        self._record("user", user_text)
        # `think=False` keeps interactive replies snappy on thinking models
        # (Spark-X2.5, qwen3); providers with no thinking mode ignore it.
        meta: dict = {"source": "chat", "session_id": self._session_id, "think": False}
        if self._provider:
            meta["provider"] = self._provider
        request = AIRequest(
            request_id=f"chat_{uuid.uuid4().hex[:8]}",
            messages=list(self._history),
            # Normal conversation is tool-free by contract. Tool use belongs
            # to the bounded agent (`greatsage agent run`) or an MCP client,
            # never to the chat loop.
            tools=None,
            metadata=meta,
        )
        try:
            response = self._intelligence.generate(request)
        except SageError as exc:
            print(f"  (generation failed: {exc})")
            self._history.pop()
            return None

        # Providers may return no content (e.g. tool-only or empty replies);
        # treat that as empty rather than crashing on None.strip().
        reply = (response.content or "").strip()
        if reply:
            self._history.append(Message.assistant(reply))
            self._record("assistant", reply)
        return reply or None

    def _trim_history(self) -> None:
        """Trim conversation history to stay within context budget."""
        # Keep system prompt + last N turns (each turn = user + assistant)
        max_messages = 1 + MAX_HISTORY_TURNS * 2
        if len(self._history) > max_messages:
            system = self._history[0:1]
            recent = self._history[-(max_messages - 1) :]
            self._history = system + recent

    def _voice_turn(self) -> bool:
        """One voice cycle: record -> transcribe -> generate -> speak. Returns False to stop."""
        assert self._voice is not None, "voice mode requires a voice service"
        wav_bytes = record_from_mic(device=self._device)
        if wav_bytes is None:
            return True

        # Amplify weak audio before sending to Whisper
        wav_bytes = _amplify_wav(wav_bytes)

        try:
            transcript = self._voice.listen(audio=wav_bytes, session_id=self._session_id)
        except VoiceValidationError as exc:
            if "budget" in str(exc):
                # Voice session budget exhausted: keep the conversation alive
                # by degrading to text input instead of failing every turn.
                print(f"  ({exc} — switching to text input; type 'exit' to quit)")
                self._text_mode = True
                return True
            print(f"  (transcription failed: {exc})")
            return True

        user_text = transcript.text.strip()
        if not user_text:
            print("  (no speech detected)")
            return True

        print(f"  you: {user_text}")
        return self._process_input(user_text)

    def _text_turn(self) -> bool:
        """One text cycle: read input -> generate -> print. Returns False to stop."""
        try:
            user_text = input("  you: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return False

        if not user_text:
            return True

        return self._process_input(user_text)

    def _process_input(self, user_text: str) -> bool:
        """Shared logic: check exit, generate, optionally speak. Returns False to stop."""
        lower = user_text.lower().strip()
        if lower in EXIT_COMMANDS:
            print("  great sage: Goodbye!")
            return False

        reply = self._generate(user_text)
        if reply is None:
            return True

        print(f"  great sage: {reply}")
        self._trim_history()

        # Speak response (voice mode only)
        if not self._text_mode and self._voice is not None:
            audio_file = self._chat_dir / f"turn_{self._turn:04d}.wav"
            try:
                self._voice.speak(
                    reply, session_id=self._session_id, output_path=str(audio_file)
                )
            except VoiceValidationError:
                pass  # text still printed, speech is best-effort
            else:
                try:
                    if audio_file.is_file():
                        play_audio(audio_file.read_bytes())
                except Exception as exc:
                    log.debug("audio playback failed: %s", exc)

        return True

    def _run_always_on(self) -> None:
        """Wake-gated conversation loop with barge-in (gate 2).

        Reuses the real mic recording, VoiceService STT/TTS, and
        IntelligenceService; the loop logic itself lives in
        `greatsage.voice.always_on` (injectable and offline-tested).
        """
        from greatsage.voice.always_on import AlwaysOnVoiceLoop, LoopMode, StopLoop

        voice = self._voice
        assert voice is not None, "always-on mode requires a voice service"
        monitor = _MicBargeMonitor(device=self._device)
        print("  always-on: say the wake word to start; 'exit' ends the session")

        def listen() -> str | None:
            wav = record_from_mic(device=self._device)
            if wav is None:
                return None
            wav = _amplify_wav(wav)
            try:
                transcript = voice.listen(audio=wav, session_id=self._session_id)
            except VoiceValidationError as exc:
                message = str(exc)
                if "budget" in message:
                    print(f"  ({message})")
                    raise StopLoop(message) from exc
                print(f"  (transcription failed: {message})")
                return None
            text = transcript.text.strip()
            return text or None

        def wake_check(text: str) -> tuple[bool, str]:
            result = voice.detect_wake(text)
            if not result.detected:
                return (False, "")
            return (True, _strip_wake(text, result.keyword))

        def reply(text: str) -> str | None:
            print(f"  you: {text}")
            answer = self._generate(text)
            if answer:
                print(f"  great sage: {answer}")
                self._trim_history()
            return answer

        def speak(text: str) -> None:
            audio_file = self._chat_dir / f"turn_{self._turn:04d}.wav"
            self._turn += 1
            voice.speak(text, session_id=self._session_id, output_path=str(audio_file))
            monitor.start()
            try:
                if audio_file.is_file():
                    play_audio(audio_file.read_bytes())
            finally:
                monitor.stop()

        def stop_playback() -> None:
            import sounddevice as sd

            sd.stop()

        def on_mode(mode: LoopMode) -> None:
            if mode is LoopMode.WAKE:
                print("  (wake mode — say the wake word)")
            elif mode is LoopMode.CONVERSING:
                print("  (listening)")

        loop = AlwaysOnVoiceLoop(
            listen=listen,
            wake_check=wake_check,
            reply=reply,
            speak=speak,
            stop_playback=stop_playback,
            barge_detected=monitor.detected,
            is_exit=lambda text: text.lower().strip() in EXIT_COMMANDS,
            on_mode=on_mode,
            max_turns=max(1, MAX_TURNS - self._turn),
        )
        loop.run()

    def run(self) -> None:
        """Run the chat loop until exit."""
        if self._always_on and not self._text_mode:
            print("Great Sage Chat (always-on voice mode)")
            print(f"  session: {self._session_id}")
            if self._resumed_messages:
                print(f"  resumed {self._resumed_messages} prior messages")
            print()
            try:
                self._run_always_on()
            except KeyboardInterrupt:
                print("\n  (session ended)")
            print(f"\n  session {self._session_id} ended after {self._turn} turns")
            return

        mode = "text" if self._text_mode else "voice"
        print(f"Great Sage Chat ({mode} mode)")
        print(f"  session: {self._session_id}")
        if self._resumed_messages:
            print(f"  resumed {self._resumed_messages} prior messages")
        if self._text_mode:
            print("  type to talk, 'exit' to quit, Ctrl+C to interrupt")
        else:
            print("  speak to talk, say 'exit' to quit, Ctrl+C to interrupt")
        print()

        try:
            while self._turn < MAX_TURNS:
                self._turn += 1
                turn_fn = self._text_turn if self._text_mode else self._voice_turn
                if not turn_fn():
                    break
        except KeyboardInterrupt:
            print("\n  (session ended)")

        print(f"\n  session {self._session_id} ended after {self._turn} turns")
