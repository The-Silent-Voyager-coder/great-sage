# Dependency Policy

## 1. The Rule

**No dependency enters `project.dependencies` without written justification.**

Phase 0 shipped with **zero runtime dependencies**; Phase 1 added exactly one
(`PyYAML`, see §5). Phase 2 added **none** — the intelligence layer's HTTP
transport (provider adapters, fake-server test harness, hardware benchmark)
is pure standard library (`urllib`, `ctypes`, `shutil`, `ThreadingHTTPServer`).
Later phases must continue to prefer Python's standard library. Dependencies
are added only when:

1. The capability is genuinely required for the current phase (no speculative
   additions for future phases), **and**
2. A stdlib-only implementation would be unreasonable (substantial code size,
   security risk, or maintenance burden), **and**
3. The package is actively maintained, OSI-licensed, and works on Windows
   Python 3.11+ without paid tiers.

Every addition is recorded in this document (table below) with its
justification, alternatives rejected, and review date.

## 2. Zero-Cost Constraint

Free tier limits are acceptable; hard dependency on any paid API, subscription,
or rate-limited SaaS is forbidden. A dependency must remain fully functional
offline/local. Candidate evaluation checklist:

- [ ] works offline
- [ ] no mandatory cloud account
- [ ] permissive/OSI license compatible with local use
- [ ] Windows support
- [ ] no telemetry that requires consent-blind collection; nothing sends data
  without explicit user opt-in through Great Sage config

## 3. Locking & Vendoring

- `requirements-*.txt` or uv/pip lockfiles committed for reproduccible installs.
- Secrets never appear in lockfiles (no env-var interpolation).
- If a dependency is at risk of disappearing (small project, archive state),
  vendor it under `vendor/` with license attribution.

## 4. STT/TTS/Model Runtime Boundaries

Voice model binaries (faster-whisper, Kokoro, Piper, ONNX wake-word models) and the
vision grounding model (`moondream` via Ollama) are
**runtime assets**, not Python dependencies. They live under `C:\GREATSAGE\models\`
(config-overridable; Ollama-managed models live in Ollama's own store) and
are downloaded on demand by an explicit user action —
never silently, and never from non-official sources. Each engine remains
swappable behind the voice/vision pipeline interfaces
(`docs/ARCHITECTURE.md` §4).

## 5. Approved Dependencies

| Package | Version | Phase | Justification | Alternatives rejected | Added |
|---|---|---|---|---|---|
| `PyYAML` | `>=6.0` | 1 | The configuration format is YAML (`config/sage.yaml`); parsing it safely requires a maintained, tested YAML library — stdlib has none | Hand-rolled parser (security risk, maintenance burden); JSON/TOML format change (violates the Phase 0 YAML contract); `ruamel.yaml` (unnecessary round-trip API) | Phase 1 (2026) |
| `faster-whisper` | `>=1.2.1` | Voice follow-up | Higher-accuracy offline STT for accented English and proper nouns (Whisper base.en recognized "Naman" and spoken math where fixed-vocabulary models failed). Python 3.13 Windows wheels verified for `ctranslate2` 4.9.2, `av` 19 (cp312-abi3), `tokenizers` 0.23 (cp310-abi3), and `onnxruntime`; MIT; CPU int8 inference; models are runtime assets cached under `{models_dir}/whisper/`, no account and no telemetry | Fixed-vocabulary Kaldi models (miss names and code-switching); cloud STT (violates local-first + zero-cost); `openai-whisper` (torch-class weight, GPU-hungry) | 2026-12 |
| `piper-tts` | `>=1.8.0` | Roadmap A | Offline neural TTS (ONNX voices, ~60 MB each) for real voice output. No account, no network at synthesis time; Windows wheels for 3.13; voices are runtime assets under `C:/GREATSAGE/models/piper` (§4) | `chatterbox-tts` (torch-class weight, GPU-hungry, overkill for utterances); cloud TTS (violates local-first + zero-cost); espeak-ng (robotic, worse intelligibility) | 2026-09 |
| `kokoro-onnx` | `>=0.6.1` | Voice follow-up | Default offline TTS engine (Kokoro-82M ONNX, 24 kHz). Operator auditions rejected Piper — `en_US-lessac-medium` sounded robotic — and selected Kokoro `af_heart`; synthesis starts in <1 s on the GPU path versus ~9 s CPU Piper. No account, no network at synthesis time; model files (`kokoro-v1.0.onnx`, `voices-v1.0.bin`) are runtime assets under `{models_dir}/kokoro/` (§4). Apache-2.0 model; pulls `phonemizer`/`espeakng-loader` for text normalization | Piper (rejected by operator audition); `chatterbox-tts` (torch-class weight, GPU-hungry); cloud TTS (violates local-first + zero-cost) | 2026-12 |
| `onnxruntime` | `>=1.22` | Voice follow-up | Direct ONNX inference runtime imported by the Kokoro backend (and transitively by Piper). CPU execution is the fallback; the local full suite never loads a model | `torch` (GPU-hungry, CUDA-version churn); `tensorflow` (unneeded) | 2026-12 |
| `onnxruntime-gpu` (extra `voice-gpu`) | `==1.22.0` | Voice follow-up | Optional CUDA acceleration for Kokoro; the tested CUDA 12 / cuDNN 9 build. Selected automatically when the provider is present and CPU remains the fallback. Newer 1.32 rejects the installed CUDA 12 stack (expects CUDA 13) | CPU-only (9–12 s/sentence, unusable for conversation); system-wide CUDA toolkit install (unnecessary — pip wheels suffice) | 2026-12 |
| `nvidia-*-cu12` runtime wheels (extra `voice-gpu`) | CUDA 12 / cuDNN 9 | Voice follow-up | cuBLAS, cuDNN, cuFFT, NVRTC, runtime, and nvjitlink DLLs pulled by `onnxruntime-gpu[cuda,cudnn]`; the backend adds each `nvidia/*/bin` directory via `os.add_dll_directory` before creating the ORT session. No system CUDA install, no account, no telemetry | Manual CUDA toolkit (machine-wide, version conflicts); cloud inference (violates local-first + zero-cost) | 2026-12 |
| `sounddevice` | `>=0.4.6` | Chat | Mic capture + speaker playback for `greatsage chat` voice loop (PortAudio bindings; Windows wheels for 3.13; stdlib has no audio I/O) | `pyaudio` (stale wheels, harder install); `playsound` (playback only, no capture) | 2026-09 |
| `numpy` | `>=1.26` | Chat | PCM resampling (native rate → 16 kHz STT) + amplification + WAV playback float conversion in `chat.py`; already a transitive dep via Piper/sounddevice, pinned direct since we import it | Pure-Python resample (10–50× slower on 15s clips); `scipy` (heavy for one interp) | 2026-09 |
| `textual` | `>=8.0` | Code terminal | Full-screen app shell for `greatsage code`: scrollable transcript, selectable/copyable text, native Markdown rendering, modal approval screens, keyboard bindings, and mouse support. Runs fully offline/local; MIT; no account, no telemetry, no network. Presentation only - it renders already-redacted text and collects one-shot approval answers, never calls a tool or provider. | Hand-drawn ANSI screens (rejected by operator as unsatisfactory; losing scrolling, selection, copy, and accessibility); `prompt_toolkit`/`urwid`/`blessed` (lower-level layout; Markdown/modals/widgets rebuilt by hand); embedding OpenCode's Bun/SolidJS TUI (non-Python runtime, not ours to vendor) | 2026-12 |
| `tzdata` | `>=2024.1` | Nightly/stability | IANA timezone database consumed by stdlib `zoneinfo` on Windows, which ships no system tz database. Required so `core.timezone` (Asia/Kolkata) genuinely groups nightly runs by local calendar days and scheduler quiet hours use local time instead of silently falling back to UTC. Pure data, offline, Public Domain, no network or account at runtime. | Hard-coded offsets (wrong for DST/timezone changes and ignores `core.timezone`); silent UTC fallback (misgroups 03:00 local runs across the UTC date boundary) | 2026-12 |

Rejected (recorded so nobody retries blindly):
`openwakeword` (unneeded: donor-proven fuzzy text matching covers wake-word
tolerance with stdlib `difflib`).

No-dependency OS facilities: screen capture uses Windows GDI via `ctypes`,
and local OCR uses the built-in Windows.Media.Ocr engine through a bounded
PowerShell child (`greatsage/vision/ocr.py`); neither adds a Python package
or a paid/network service, and both keep deterministic stubs for tests and
fallback.

## 6. Dev-Only Dependencies

`pyproject.toml [project.optional-dependencies] dev` holds `pytest`,
`pytest-cov`, `mypy` + `types-PyYAML`, and `ruff`. Dev tooling never ships
with the runtime package (wheel contains only the `greatsage` package).

## 7. Review Cadence

Every `pyproject.toml` change that adds a dependency requires an update to
§5 table and a note in the commit message. Dependency upgrades for security
fixes are always allowed; gratuitous minor bumps are avoided.