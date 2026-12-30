"""Nightly stability proof helpers (offline, no subprocesses)."""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import ModuleType
from zoneinfo import ZoneInfo

import pytest


def _load_nightly() -> ModuleType:
    root = Path(__file__).resolve().parents[3]
    spec = importlib.util.spec_from_file_location("nightly_under_test", root / "nightly.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_log(path: Path, records: list[dict]) -> None:
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )


def test_consecutive_greens_require_calendar_days_ending_today(tmp_path: Path) -> None:
    nightly = _load_nightly()
    today = date(2026, 12, 17)
    log = tmp_path / "stability.jsonl"
    records = [
        {"timestamp": f"{today - timedelta(days=2)}T06:00:00+00:00", "passed": True},
        {"timestamp": f"{today - timedelta(days=1)}T06:00:00+00:00", "passed": True},
        {"timestamp": f"{today}T06:00:00+00:00", "passed": True},
        {"timestamp": f"{today - timedelta(days=5)}T06:00:00+00:00", "passed": True},
    ]
    _write_log(log, records)
    assert nightly.count_consecutive_greens(log, today=today) == 3
    assert nightly.count_consecutive_greens(log, today=today + timedelta(days=1)) == 0


def test_consecutive_greens_break_on_gap_failure_and_bad_lines(tmp_path: Path) -> None:
    nightly = _load_nightly()
    today = date(2026, 12, 17)
    log = tmp_path / "stability.jsonl"
    log.write_text(
        "not-json\n"
        "{\"timestamp\": \"bad-date\", \"passed\": true}\n"
        + json.dumps({"timestamp": f"{today}T06:00:00+00:00", "passed": True})
        + "\n"
        + json.dumps(
            {"timestamp": f"{today - timedelta(days=1)}T06:00:00+00:00", "passed": True}
        )
        + "\n"
        + json.dumps(
            {"timestamp": f"{today - timedelta(days=2)}T06:00:00+00:00", "passed": False}
        )
        + "\n",
        encoding="utf-8",
    )
    assert nightly.count_consecutive_greens(log, today=today) == 2
    assert nightly.count_consecutive_greens(tmp_path / "missing.jsonl", today=today) == 0


def test_resolve_log_path_uses_configured_data_dir(tmp_path: Path) -> None:
    nightly = _load_nightly()
    data_dir = tmp_path / "sage-data"
    config = tmp_path / "nightly.yaml"
    config.write_text(
        f'core:\n  data_dir: "{data_dir.as_posix()}"\n',
        encoding="utf-8",
    )
    path = nightly.resolve_log_path(config)
    assert path == data_dir / "stability-log.jsonl"
    assert not path.exists()


def test_nightly_rejects_invalid_days_before_running(tmp_path: Path) -> None:
    nightly = _load_nightly()
    assert nightly.main(["--days", "0"]) == 2


def test_nightly_reports_invalid_config(tmp_path: Path) -> None:
    nightly = _load_nightly()
    bad = tmp_path / "bad.yaml"
    bad.write_text("logging:\n  level: VERBOSE\n", encoding="utf-8")
    assert nightly.main(["--config", str(bad)]) == 2


@pytest.mark.parametrize("name", ["config", "tests", "lint", "types"])
def test_run_suite_has_expected_checks(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    nightly = _load_nightly()
    calls: list[tuple[str, list[str]]] = []

    def fake_run_check(check_name: str, cmd: list[str], timeout: int = 300) -> dict:
        calls.append((check_name, cmd))
        return {"name": check_name, "passed": True, "duration_ms": 1, "detail": ""}

    monkeypatch.setattr(nightly, "run_check", fake_run_check)
    result = nightly.run_suite()
    assert result["passed"] is True
    assert [call[0] for call in calls] == ["config", "tests", "lint", "types"]
    assert any(name == "config" for name, _ in calls)


def test_consecutive_greens_use_local_calendar_days(tmp_path: Path) -> None:
    nightly = _load_nightly()
    tz = ZoneInfo("Asia/Kolkata")
    log = tmp_path / "stability.jsonl"
    _write_log(
        log,
        [
            # 2026-12-20 11:27 IST
            {"timestamp": "2026-12-20T05:57:00+00:00", "passed": True},
            # 2026-12-21 03:00 IST (the scheduled local 03:00 slot)
            {"timestamp": "2026-12-20T21:30:00+00:00", "passed": True},
        ],
    )
    assert nightly.count_consecutive_greens(log, today=date(2026, 12, 21), tz=tz) == 2
    assert nightly.day_is_green(log, today=date(2026, 12, 21), tz=tz)
    # The same log under UTC puts both runs on 2026-12-20, so no Dec 21 green.
    assert nightly.count_consecutive_greens(log, today=date(2026, 12, 21)) == 0
    assert not nightly.day_is_green(log, today=date(2026, 12, 21))


def test_day_is_green_requires_all_runs_passed(tmp_path: Path) -> None:
    nightly = _load_nightly()
    tz = ZoneInfo("Asia/Kolkata")
    log = tmp_path / "stability.jsonl"
    _write_log(
        log,
        [
            {"timestamp": "2026-12-20T05:57:00+00:00", "passed": True},
            {"timestamp": "2026-12-20T08:00:00+00:00", "passed": False},
        ],
    )
    assert not nightly.day_is_green(log, today=date(2026, 12, 20), tz=tz)


def test_if_needed_skips_when_today_already_green(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    nightly = _load_nightly()
    data_dir = tmp_path / "sage-data"
    config = tmp_path / "nightly.yaml"
    config.write_text(
        f'core:\n  data_dir: "{data_dir.as_posix()}"\n', encoding="utf-8"
    )
    tz = ZoneInfo("Asia/Kolkata")
    log = data_dir / "stability-log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    _write_log(
        log,
        [{"timestamp": datetime.now(UTC).isoformat(), "passed": True}],
    )
    called: list[bool] = []
    monkeypatch.setattr(
        nightly, "run_suite", lambda *args, **kwargs: called.append(True) or {}
    )
    assert nightly.main(["--config", str(config), "--if-needed"]) == 0
    assert called == []
    assert nightly.day_is_green(log, tz=tz)
