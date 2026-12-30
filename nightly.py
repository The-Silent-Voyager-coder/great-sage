"""Nightly stability proof - runs the full verification suite and logs results.

Usage:
    python nightly.py              # run once, print result
    python nightly.py --check      # exit 0 only if all consecutive greens >= N
    python nightly.py --days 30    # set the consecutive-green gate (default 30)
    python nightly.py --if-needed  # skip when today's local-day run is green
    python nightly.py --config PATH

Results append to {core.data_dir}/stability-log.jsonl (one JSON line per run),
where core.data_dir comes from the validated configuration. Streak days are
counted in core.timezone (local calendar days), not UTC.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

STABILITY_LOG_NAME = "stability-log.jsonl"


def resolve_log_path(config_path: str | Path | None = None) -> Path:
    """Derive the stability log from validated configuration (no hard-coded root)."""
    from greatsage.configuration.loader import load_config

    loaded = load_config(config_path)
    return Path(loaded.config.core.data_dir) / STABILITY_LOG_NAME


def resolve_timezone(config_path: str | Path | None = None) -> tzinfo:
    """Resolve core.timezone for local calendar-day streak accounting."""
    from greatsage.configuration.loader import load_config

    loaded = load_config(config_path)
    return _resolve_timezone(loaded.config.core.timezone)


def _resolve_timezone(name: str) -> tzinfo:
    try:
        return ZoneInfo(str(name))
    except (ZoneInfoNotFoundError, ValueError):
        return UTC


def run_check(name: str, cmd: list[str], timeout: int = 300) -> dict:
    """Run one check. Returns {name, passed, duration_ms, detail}."""
    started = time.monotonic()
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        duration = (time.monotonic() - started) * 1000
        passed = result.returncode == 0
        detail = result.stdout[-500:] if not passed else ""
        if result.stderr and not passed:
            detail += "\n" + result.stderr[-500:]
        return {
            "name": name,
            "passed": passed,
            "duration_ms": round(duration),
            "detail": detail.strip(),
        }
    except subprocess.TimeoutExpired:
        duration = (time.monotonic() - started) * 1000
        return {
            "name": name,
            "passed": False,
            "duration_ms": round(duration),
            "detail": "timeout",
        }
    except Exception as exc:
        duration = (time.monotonic() - started) * 1000
        return {
            "name": name,
            "passed": False,
            "duration_ms": round(duration),
            "detail": str(exc),
        }


def _config_check(config_path: str | Path | None) -> dict:
    cmd = [sys.executable, "-m", "greatsage", "config", "validate"]
    if config_path is not None:
        cmd.extend(["--config", str(config_path)])
    else:
        local = Path("config/sage.yaml")
        example = Path("config/sage.example.yaml")
        if local.is_file():
            cmd.extend(["--config", str(local)])
        elif example.is_file():
            cmd.extend(["--config", str(example)])
    return run_check("config", cmd, timeout=60)


def run_suite(config_path: str | Path | None = None) -> dict:
    """Run all checks and return a result record."""
    checks = [
        _config_check(config_path),
        run_check(
            "tests",
            [sys.executable, "-m", "pytest", "tests", "--tb=short", "-q"],
            timeout=600,
        ),
        run_check(
            "lint",
            [sys.executable, "-m", "ruff", "check", "greatsage", "tests"],
            timeout=60,
        ),
        run_check(
            "types",
            [sys.executable, "-m", "mypy", "greatsage"],
            timeout=120,
        ),
    ]
    all_passed = all(c["passed"] for c in checks)
    total_ms = sum(c["duration_ms"] for c in checks)
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "passed": all_passed,
        "checks": checks,
        "total_ms": total_ms,
    }


def _day_outcomes(log_path: Path, tz: tzinfo = UTC) -> dict[str, bool]:
    """Map local calendar dates to strict all-runs-passed outcomes."""
    if not log_path.exists():
        return {}

    dates: dict[str, bool] = {}
    try:
        lines = log_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            stamp = str(rec["timestamp"]).strip()
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                continue
            date_text = parsed.astimezone(tz).date().isoformat()
            passed = bool(rec.get("passed"))
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            continue
        if date_text not in dates:
            dates[date_text] = passed
        else:
            dates[date_text] = dates[date_text] and passed
    return dates


def day_is_green(
    log_path: Path, *, today: date | None = None, tz: tzinfo = UTC
) -> bool:
    """True when today's local calendar day has runs and all of them passed."""
    dates = _day_outcomes(log_path, tz)
    day = today or datetime.now(tz).date()
    return dates.get(day.isoformat()) is True


def count_consecutive_greens(
    log_path: Path, *, today: date | None = None, tz: tzinfo = UTC
) -> int:
    """Count consecutive green local calendar days ending at today (inclusive)."""
    dates = _day_outcomes(log_path, tz)
    day = today or datetime.now(tz).date()
    count = 0
    while dates.get(day.isoformat()) is True:
        count += 1
        day -= timedelta(days=1)
    return count


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Nightly stability proof")
    parser.add_argument(
        "--check", action="store_true",
        help="exit 0 only if consecutive greens >= N",
    )
    parser.add_argument(
        "--if-needed", action="store_true",
        help="skip without running when today's local calendar day is already green",
    )
    parser.add_argument(
        "--days", type=int, default=30,
        help="consecutive-green gate (default 30)",
    )
    parser.add_argument(
        "--config", default=None,
        help="configuration file path (default: repo config or built-in defaults)",
    )
    args = parser.parse_args(argv)
    if args.days < 1:
        print("nightly: --days must be >= 1", file=sys.stderr)
        return 2

    from greatsage.exceptions import ConfigurationError

    try:
        log_path = resolve_log_path(args.config)
        tz = resolve_timezone(args.config)
    except ConfigurationError as exc:
        print(f"nightly: {exc}", file=sys.stderr)
        return 2

    log_path.parent.mkdir(parents=True, exist_ok=True)

    if args.if_needed and day_is_green(log_path, tz=tz):
        print("Nightly Stability Proof: SKIPPED (today is already green)")
        return 0

    result = run_suite(args.config)

    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(result) + "\n")

    status = "PASS" if result["passed"] else "FAIL"
    print(f"\n{'=' * 50}")
    print(f"Nightly Stability Proof: {status}")
    print(f"  timestamp: {result['timestamp']}")
    print(f"  total:     {result['total_ms']}ms")
    for check in result["checks"]:
        mark = "ok" if check["passed"] else "FAIL"
        print(f"  {check['name']:10s} {mark:4s}  ({check['duration_ms']}ms)")
        if check["detail"] and not check["passed"]:
            for line in check["detail"].splitlines()[:5]:
                print(f"             {line}")

    greens = count_consecutive_greens(log_path, tz=tz)
    print(f"\n  consecutive green days: {greens}/{args.days}")

    if args.check:
        if greens >= args.days:
            print(f"  GATE PASSED: {greens} consecutive green days")
            return 0
        print(f"  GATE NOT YET: need {args.days - greens} more consecutive green days")
        return 1

    if not result["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
