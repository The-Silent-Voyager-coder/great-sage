"""Doctor diagnostics: read-only checks, warnings vs failures, no secret echo."""

from __future__ import annotations

from pathlib import Path

from greatsage.interface import doctor
from greatsage.interface.doctor import format_doctor_report, run_doctor


def _config(path: Path, base: Path, extra: str = "", voice_mock: bool = True) -> Path:
    d = str(base).replace("\\", "/")
    if voice_mock:
        voice = """
voice:
  wake_word:
    enabled: true
    model: "mock"
  stt:
    engine: "mock"
    model: "base.en"
    language: "en"
  tts:
    engine: "mock"
    voice: "af_heart"
"""
    else:
        voice = """
voice:
  wake_word:
    enabled: true
    model: "fuzzy"
  stt:
    engine: "faster-whisper"
    model: "base.en"
    language: "en"
  tts:
    engine: "kokoro"
    voice: "af_heart"
"""
    path.write_text(
        f"""
core:
  name: "Great Sage Doctor Test"
  data_dir: "{d}/data"
  cache_dir: "{d}/cache"
  logs_dir: "{d}/logs"
  runtime_dir: "{d}/runtime"
  workspaces_dir: "{d}/workspaces"
  models_dir: "{d}/models"
  backups_dir: "{d}/backups"
  timezone: "UTC"
logging:
  level: "INFO"
  retention_days: 7
memory:
  enabled: false
  database_path: "{d}/data/sage-memory.db"
  auto_save_conversations: false
  default_confidence: 0.8
  retention_days: 365
tools:
  working_directory: "{d}/workspaces"
  allowed_roots: ["{d}"]
  denied_roots: []
  terminal:
    default_risk: "LOW_WRITE"
  browser:
    default_risk: "READ"
security:
  mode: "normal"
  default_mode: "ask"
  allow_auto_approve_read: true
  destructive_confirm: true
  audit_log: "{d}/data/sage-audit.log"
{voice}
{extra}
""",
        encoding="utf-8",
    )
    return path


def _by_id(report: dict) -> dict[str, dict]:
    return {item["id"]: item for item in report["checks"]}


def test_doctor_healthy_with_mock_voice(tmp_path: Path, monkeypatch) -> None:
    path = _config(tmp_path / "sage.yaml", tmp_path)
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    report = run_doctor(path, environ={})
    assert report["ok"] is True
    assert report["failures"] == 0
    checks = _by_id(report)
    assert checks["python"]["status"] == "ok"
    assert checks["config"]["status"] == "ok"
    assert checks["paths"]["status"] == "ok"
    assert "on first run" in checks["paths"]["detail"]
    assert checks["provider.local"]["status"] == "ok"
    assert checks["provider.nim"]["detail"] == "disabled"
    assert checks["voice.stt"]["detail"] == "engine=mock"
    assert checks["voice.tts"]["detail"] == "engine=mock"
    assert checks["vision"]["status"] == "ok"
    assert "not probed" in checks["ollama"]["detail"]


def test_doctor_invalid_config_reports_fail(tmp_path: Path) -> None:
    invalid = tmp_path / "bad.yaml"
    invalid.write_text("logging: [unclosed\n", encoding="utf-8")
    report = run_doctor(invalid, environ={})
    assert report["ok"] is False
    assert report["failures"] >= 1
    checks = _by_id(report)
    assert checks["config"]["status"] == "fail"
    assert "voice.stt" not in checks


def test_doctor_paths_conflict_is_failure(tmp_path: Path, monkeypatch) -> None:
    path = _config(tmp_path / "sage.yaml", tmp_path)
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    (tmp_path / "data").write_text("not a directory", encoding="utf-8")
    report = run_doctor(path, environ={})
    assert report["ok"] is False
    assert _by_id(report)["paths"]["status"] == "fail"
    assert "not a directory" in _by_id(report)["paths"]["detail"]


def test_doctor_nim_enabled_requires_key_without_echo(
    tmp_path: Path, monkeypatch
) -> None:
    extra = """
ai:
  providers:
    nim:
      enabled: true
      api_key_env: "TEST_NIM_KEY"
"""
    path = _config(tmp_path / "sage.yaml", tmp_path, extra=extra)
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    missing = run_doctor(path, environ={})
    assert missing["ok"] is False
    assert _by_id(missing)["provider.nim"]["status"] == "fail"
    assert "TEST_NIM_KEY" in _by_id(missing)["provider.nim"]["detail"]
    secret = "nvapi-supersecretvalue1234567890"
    present = run_doctor(path, environ={"TEST_NIM_KEY": secret})
    assert present["ok"] is True
    assert _by_id(present)["provider.nim"]["status"] == "ok"
    assert secret not in str(present)


def test_doctor_telegram_missing_token_or_allowlist_warns(
    tmp_path: Path, monkeypatch
) -> None:
    extra = """
telegram:
  enabled: true
  token_env: "TEST_TG_TOKEN"
  allowed_chat_ids: []
"""
    path = _config(tmp_path / "sage.yaml", tmp_path, extra=extra)
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    report = run_doctor(path, environ={})
    assert report["ok"] is True
    check = _by_id(report)["telegram"]
    assert check["status"] == "warn"
    assert "TEST_TG_TOKEN unset" in check["detail"]
    assert "no allowed_chat_ids" in check["detail"]


def test_doctor_voice_missing_assets_warns_and_missing_package_fails(
    tmp_path: Path, monkeypatch
) -> None:
    extra = """
ai:
  providers:
    local:
      enabled: false
"""
    path = _config(tmp_path / "sage.yaml", tmp_path, extra=extra, voice_mock=False)
    monkeypatch.setattr(
        doctor,
        "_module_available",
        lambda name: name not in ("kokoro_onnx", "faster_whisper"),
    )
    report = run_doctor(path, environ={})
    checks = _by_id(report)
    assert checks["voice.stt"]["status"] == "fail"
    assert "faster-whisper package" in checks["voice.stt"]["detail"]
    assert checks["voice.tts"]["status"] == "warn"
    assert "Kokoro TTS not ready" in checks["voice.tts"]["detail"]
    assert report["ok"] is False


def test_doctor_probe_paths(tmp_path: Path, monkeypatch) -> None:
    path = _config(tmp_path / "sage.yaml", tmp_path)
    monkeypatch.setattr(doctor, "_module_available", lambda name: True)
    called: list[dict] = []

    def fake_probe(config):
        called.append({"default": config.ai.default_provider})
        return doctor._check("ollama", "ok", "fake probe ok")

    report = run_doctor(path, environ={}, probe=fake_probe)
    assert called == [{"default": "local"}]
    assert _by_id(report)["ollama"]["detail"] == "fake probe ok"

    class FakeTransport:
        @staticmethod
        def request_json(url, **kwargs):
            return {"models": [{"name": "qwen2.5:7b"}]}

    monkeypatch.setattr(
        "greatsage.intelligence.transport.request_json",
        FakeTransport.request_json,
    )
    probed = run_doctor(path, environ={}, probe_local=True)
    assert _by_id(probed)["ollama"]["status"] == "ok"
    assert "reachable" in _by_id(probed)["ollama"]["detail"]

    def broken(url, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("greatsage.intelligence.transport.request_json", broken)
    down = run_doctor(path, environ={}, probe_local=True)
    check = _by_id(down)["ollama"]
    assert check["status"] == "warn"
    assert "not reachable" in check["detail"]
    assert down["ok"] is True


def test_format_doctor_report() -> None:
    text = format_doctor_report(
        {
            "ok": False,
            "failures": 1,
            "warnings": 1,
            "checks": [
                {"id": "python", "status": "ok", "detail": "Python 3.12.0"},
                {"id": "voice.tts", "status": "warn", "detail": "missing files"},
                {"id": "config", "status": "fail", "detail": "bad value"},
            ],
        }
    )
    assert "Great Sage Doctor" in text
    assert "[OK  ] python" in text
    assert "[WARN] voice.tts" in text
    assert "[FAIL] config" in text
    assert "problems found (1 failure(s), 1 warning(s))" in text
