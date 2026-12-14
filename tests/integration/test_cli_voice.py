"""CLI voice integration tests: health/listen/speak through real config."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from greatsage.cli import EXIT_INVALID, EXIT_OK, main


def write_config(tmp_path: Path) -> Path:
    d = str(tmp_path).replace("\\", "/")
    (tmp_path / "workspace").mkdir(exist_ok=True)
    path = tmp_path / "voice-cli.yaml"
    path.write_text(
        f"""
core:
  name: "Great Sage Voice CLI Test"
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


def test_voice_health(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "health", "--config", str(config)])
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Great Sage Voice Health" in out
    assert "mock" in out


def test_voice_health_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "health", "--json", "--config", str(config)])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["available"] is True
    assert data["stt_backend"] == "mock"


def test_voice_warmup_no_download_engine(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "warmup", "--json", "--config", str(config)])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data == {"engine": "mock", "model": None, "ready": True}


def test_voice_warmup_loads_whisper(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types

    captured: dict = {}

    class FakeWhisperModel:
        def __init__(self, model_name: str, **kwargs) -> None:
            captured["model"] = model_name
            captured.update(kwargs)

    monkeypatch.setitem(
        sys.modules,
        "faster_whisper",
        types.SimpleNamespace(WhisperModel=FakeWhisperModel),
    )
    config = write_config(tmp_path)
    with config.open("a", encoding="utf-8") as handle:
        handle.write(
            '\nvoice:\n  stt: {engine: "faster-whisper", '
            'model: "base.en", language: "en"}\n'
        )
    code = main(["voice", "warmup", "--json", "--config", str(config)])
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data == {"engine": "faster-whisper", "model": "base.en", "ready": True}
    assert captured["model"] == "base.en"
    assert captured["local_files_only"] is False


def test_voice_listen_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "listen", "--text", "hello sage", "--config", str(config)])
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Great Sage Voice Transcript" in out
    assert "hello sage" in out


def test_voice_listen_requires_input(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "listen", "--config", str(config)])
    assert code == EXIT_INVALID


def test_voice_listen_audio(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from greatsage.voice.tts import encode_wav

    config = write_config(tmp_path)
    audio, _ = encode_wav("hi")
    frame = tmp_path / "in.wav"
    frame.write_bytes(audio)
    code = main(["voice", "listen", "--audio-path", str(frame), "--config", str(config)])
    assert code == EXIT_OK
    assert "Voice Transcript" in capsys.readouterr().out


def test_voice_speak(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    code = main(["voice", "speak", "--text", "hello", "--config", str(config)])
    assert code == EXIT_OK
    out = capsys.readouterr().out
    assert "Great Sage Voice Speech" in out


def test_voice_speak_outside_roots_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    code = main(
        [
            "voice",
            "speak",
            "--text",
            "hi",
            "--out",
            "C:/Windows/Temp/x.wav",
            "--config",
            str(config),
        ]
    )
    assert code == EXIT_INVALID


def test_voice_speak_writes_wav(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    target = tmp_path / "workspace" / "speech.wav"
    code = main(["voice", "speak", "--text", "hi", "--out", str(target), "--config", str(config)])
    assert code == EXIT_OK
    assert target.exists()
    assert target.read_bytes()[0:4] == b"RIFF"


def test_voice_shortcut_install_and_remove(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    desktop = tmp_path / "Desktop"
    desktop.mkdir()

    code = main(
        [
            "voice",
            "shortcut",
            "--desktop",
            str(desktop),
            "--config",
            str(config),
            "--json",
        ]
    )
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    target = Path(data["path"])
    assert data["installed"] is True
    assert target.is_file()
    script = target.read_text(encoding="utf-8")
    assert "chat --always-on" in script
    assert str(config) in script

    code = main(
        [
            "voice",
            "shortcut",
            "--desktop",
            str(desktop),
            "--config",
            str(config),
            "--remove",
            "--json",
        ]
    )
    assert code == EXIT_OK
    removed = json.loads(capsys.readouterr().out)
    assert removed["removed"] is True
    assert not target.exists()


def test_voice_shortcut_action_mode(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = write_config(tmp_path)
    desktop = tmp_path / "Desktop"
    desktop.mkdir()

    code = main(
        [
            "voice", "shortcut",
            "--desktop", str(desktop),
            "--config", str(config),
            "--act", "--json",
        ]
    )
    assert code == EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["name"] == "Great Sage Actions"
    assert data["act"] is True
    target = Path(data["path"])
    assert target.name == "Great Sage Actions.cmd"
    assert "chat --always-on --act" in target.read_text(encoding="utf-8")

    code = main(
        [
            "voice", "shortcut",
            "--desktop", str(desktop),
            "--config", str(config),
            "--act", "--remove", "--json",
        ]
    )
    assert code == EXIT_OK
    removed = json.loads(capsys.readouterr().out)
    assert removed["removed"] is True
    assert not target.exists()


def test_voice_requires_subcommand(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    with pytest.raises(SystemExit):
        main(["voice", "--config", str(config)])
