"""Read-only installation diagnostics (`greatsage doctor`).

Checks Python, configuration, storage paths, provider key presence (never
values), voice engine packages/model assets, and vision backend selection.
Never mutates files, starts the runtime, downloads models, or sends prompts;
the optional local-provider probe is a bounded loopback HTTP GET only.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from greatsage.configuration.loader import load_config
from greatsage.configuration.model import SageConfig
from greatsage.exceptions import ConfigurationError

Status = str  # "ok" | "warn" | "fail"


def _check(check_id: str, status: Status, detail: str) -> dict[str, str]:
    return {"id": check_id, "status": status, "detail": detail}


def _module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _check_python() -> dict[str, str]:
    version = sys.version_info
    label = f"{version.major}.{version.minor}.{version.micro}"
    if version >= (3, 11):
        return _check("python", "ok", f"Python {label}")
    return _check("python", "fail", f"Python {label}; Great Sage requires 3.11+")


def _check_paths(config: SageConfig) -> dict[str, str]:
    missing: list[str] = []
    problems: list[str] = []
    for directory in config.core.directories:
        if directory.exists():
            if not directory.is_dir():
                problems.append(f"{directory} is not a directory")
            elif not os.access(directory, os.W_OK):
                problems.append(f"{directory} is not writable")
        else:
            missing.append(str(directory))
    if problems:
        return _check("paths", "fail", "; ".join(problems[:5]))
    if missing:
        return _check(
            "paths",
            "ok",
            f"{len(missing)} directories will be created on first run "
            f"(e.g. {missing[0]})",
        )
    return _check("paths", "ok", "all configured directories exist and are writable")


def _has_env(environ: Mapping[str, str], name: str) -> bool:
    if not name:
        return False
    return bool(str(environ.get(name, "")).strip())


def _check_secrets(
    config: SageConfig, environ: Mapping[str, str]
) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    ai = config.ai
    local = ai.local
    if local.enabled:
        checks.append(_check("provider.local", "ok", f"Ollama at {local.base_url}"))
    else:
        checks.append(_check("provider.local", "ok", "disabled"))

    if ai.opencode.enabled:
        key_env = ai.opencode.api_key_env
        if key_env and not _has_env(environ, key_env):
            checks.append(
                _check(
                    "provider.opencode",
                    "warn",
                    f"enabled but environment variable {key_env} is unset "
                    "(set it in the process environment)",
                )
            )
        else:
            checks.append(
                _check(
                    "provider.opencode",
                    "ok",
                    f"enabled; key variable {key_env or '(none)'} is set"
                    if key_env
                    else "enabled; no password variable configured",
                )
            )
    else:
        checks.append(_check("provider.opencode", "ok", "disabled"))

    if ai.nim.enabled:
        key_env = ai.nim.api_key_env
        if not _has_env(environ, key_env):
            checks.append(
                _check(
                    "provider.nim",
                    "fail",
                    f"enabled but environment variable {key_env} is unset",
                )
            )
        else:
            checks.append(
                _check(
                    "provider.nim",
                    "ok",
                    f"enabled; key variable {key_env} is set (value hidden)",
                )
            )
    else:
        checks.append(_check("provider.nim", "ok", "disabled"))

    if config.telegram.enabled:
        token_env = config.telegram.token_env
        has_token = _has_env(environ, token_env)
        has_chats = bool(config.telegram.allowed_chat_ids)
        if not has_token or not has_chats:
            missing = []
            if not has_token:
                missing.append(f"{token_env} unset")
            if not has_chats:
                missing.append("no allowed_chat_ids")
            checks.append(
                _check("telegram", "warn", f"enabled but {', '.join(missing)}")
            )
        else:
            checks.append(
                _check("telegram", "ok", "token variable set; chat allowlist present")
            )
    return checks


def _check_voice(config: SageConfig) -> list[dict[str, str]]:
    checks: list[dict[str, str]] = []
    voice = config.voice
    stt_engine = voice.stt.engine.strip().lower()
    if stt_engine in ("mock", "offline"):
        checks.append(_check("voice.stt", "ok", f"engine={stt_engine}"))
    elif stt_engine == "faster-whisper":
        if not _module_available("faster_whisper"):
            checks.append(
                _check(
                    "voice.stt",
                    "fail",
                    "faster-whisper package is not installed; "
                    "run pip install -e .",
                )
            )
        else:
            cache = config.core.models_dir / "whisper"
            cached = cache.is_dir() and any(cache.iterdir())
            if cached:
                checks.append(
                    _check(
                        "voice.stt",
                        "ok",
                        f"faster-whisper ready; model cache at {cache}",
                    )
                )
            else:
                checks.append(
                    _check(
                        "voice.stt",
                        "warn",
                        f"faster-whisper installed but model {voice.stt.model!r} "
                        f"is not cached under {cache}; run `greatsage voice warmup`",
                    )
                )
    else:
        checks.append(
            _check("voice.stt", "fail", f"unknown STT engine {voice.stt.engine!r}")
        )

    tts_engine = voice.tts.engine.strip().lower()
    if tts_engine in ("mock", "offline"):
        checks.append(_check("voice.tts", "ok", f"engine={tts_engine}"))
    elif tts_engine in ("kokoro", "kokoro-onnx"):
        problems: list[str] = []
        if not _module_available("kokoro_onnx"):
            problems.append("kokoro-onnx package is not installed")
        kokoro_dir = config.core.models_dir / "kokoro"
        for filename in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
            if not (kokoro_dir / filename).is_file():
                problems.append(f"missing {kokoro_dir / filename}")
        if problems:
            checks.append(
                _check(
                    "voice.tts",
                    "warn",
                    "Kokoro TTS not ready: " + "; ".join(problems),
                )
            )
        else:
            checks.append(
                _check(
                    "voice.tts",
                    "ok",
                    f"Kokoro ready (voice={voice.tts.voice}, dir={kokoro_dir})",
                )
            )
    elif tts_engine == "piper":
        if not _module_available("piper"):
            checks.append(
                _check("voice.tts", "fail", "piper-tts package is not installed")
            )
        else:
            voice_path = (
                config.core.models_dir / "piper" / f"{voice.tts.voice}.onnx"
            )
            if voice_path.is_file():
                checks.append(
                    _check("voice.tts", "ok", f"Piper ready ({voice_path})")
                )
            else:
                checks.append(
                    _check(
                        "voice.tts",
                        "warn",
                        f"Piper voice file missing: {voice_path}",
                    )
                )
    else:
        checks.append(
            _check("voice.tts", "fail", f"unknown TTS engine {voice.tts.engine!r}")
        )

    if _module_available("sounddevice") and _module_available("numpy"):
        checks.append(_check("voice.audio", "ok", "sounddevice + numpy installed"))
    else:
        checks.append(
            _check(
                "voice.audio",
                "warn",
                "sounddevice or numpy is not installed; microphone capture and "
                "playback will be unavailable",
            )
        )
    return checks


def _check_vision() -> dict[str, str]:
    from greatsage.vision.capture import build_capture_backend
    from greatsage.vision.ocr import build_ocr_backend

    capture = build_capture_backend()
    ocr = build_ocr_backend()
    ocr_ready = ocr.is_available()
    detail = f"capture={capture.name}, ocr={ocr.name}"
    if ocr.name == "windows" and not ocr_ready:
        detail += " (unavailable)"
    return _check("vision", "ok", detail)


def _probe_local(config: SageConfig) -> dict[str, str]:
    from greatsage.intelligence import transport

    local = config.ai.local
    try:
        data = transport.request_json(
            f"{local.base_url.rstrip('/')}/api/tags", timeout=2.0, default_timeout=2.0
        )
    except Exception as exc:
        return _check(
            "ollama",
            "warn",
            f"Ollama not reachable at {local.base_url} ({type(exc).__name__}); "
            "local model features are unavailable until it starts",
        )
    if not isinstance(data, dict):
        return _check("ollama", "warn", "Ollama returned an unexpected /api/tags reply")
    names = {
        str(item.get("name", "")).split(":")[0]
        for item in data.get("models", [])
        if isinstance(item, dict)
    }
    if local.model:
        wanted = local.model.split(":")[0]
        if wanted in names:
            return _check("ollama", "ok", f"Ollama reachable; model {local.model} present")
        return _check(
            "ollama",
            "warn",
            f"Ollama reachable but model {local.model!r} is not pulled",
        )
    return _check(
        "ollama",
        "ok",
        f"Ollama reachable ({len(names)} model(s) installed)",
    )


def run_doctor(
    config_path: str | Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
    probe_local: bool = False,
    probe: Callable[[SageConfig], dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Build a read-only diagnostic report; never raises on config errors."""
    env = os.environ if environ is None else environ
    checks: list[dict[str, str]] = [_check_python()]
    try:
        loaded = load_config(config_path, environ=env)
    except ConfigurationError as exc:
        checks.append(_check("config", "fail", str(exc)[:400]))
        return _finalize(checks, source="invalid")
    config = loaded.config
    checks.append(_check("config", "ok", f"valid ({loaded.source})"))
    checks.append(_check_paths(config))
    checks.extend(_check_secrets(config, env))
    checks.extend(_check_voice(config))
    checks.append(_check_vision())
    if probe_local or probe is not None:
        checks.append(probe(config) if probe is not None else _probe_local(config))
    else:
        checks.append(
            _check(
                "ollama",
                "ok",
                f"not probed (use --probe to check {config.ai.local.base_url})",
            )
        )
    return _finalize(checks, source=str(loaded.source))


def _finalize(checks: list[dict[str, str]], *, source: str) -> dict[str, Any]:
    failures = sum(1 for item in checks if item["status"] == "fail")
    warnings = sum(1 for item in checks if item["status"] == "warn")
    return {
        "ok": failures == 0,
        "failures": failures,
        "warnings": warnings,
        "source": source,
        "checks": checks,
    }


def format_doctor_report(report: Mapping[str, Any]) -> str:
    lines = ["Great Sage Doctor"]
    marks = {"ok": "OK", "warn": "WARN", "fail": "FAIL"}
    for item in report.get("checks", []):
        status = str(item.get("status", "warn"))
        mark = marks.get(status, status.upper())
        lines.append(f"  [{mark:<4}] {item.get('id', '-'):<16} {item.get('detail', '')}")
    lines.append(
        f"  result: {'healthy' if report.get('ok') else 'problems found'} "
        f"({report.get('failures', 0)} failure(s), {report.get('warnings', 0)} warning(s))"
    )
    return "\n".join(lines)
