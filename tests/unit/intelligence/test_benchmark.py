"""Hardware benchmark tests: read-only, no downloads, graceful absence."""

from __future__ import annotations

import sys
import time

import pytest

from greatsage.intelligence import benchmark as benchmark_module
from greatsage.intelligence.benchmark import (
    BenchmarkResult,
    collect_cpu,
    collect_memory,
    collect_platform,
    format_benchmark,
    run_benchmark,
)


def test_collect_platform() -> None:
    info = collect_platform()
    assert info["system"]
    assert info["python"]


def test_collect_cpu() -> None:
    info = collect_cpu()
    assert info["logical_cpus"] > 0


def test_collect_memory_shapes() -> None:
    info = collect_memory()
    assert isinstance(info.get("total_gib"), (int, float, type(None)))


def test_run_benchmark_never_raises() -> None:
    result = run_benchmark()
    assert isinstance(result, BenchmarkResult)
    assert result.platform_info["system"] == collect_platform()["system"]
    assert isinstance(result.notes, tuple)


def test_ollama_absence_reported() -> None:
    from greatsage.intelligence.benchmark import collect_ollama

    info = collect_ollama()
    assert "available" in info
    assert info["available"] is False or isinstance(info["models"], list)


def test_probe_captures_stdout() -> None:
    probe = benchmark_module._run_probe(
        [sys.executable, "-c", "print('probe-ok')"], 30.0
    )
    assert probe.timed_out is False
    assert probe.error is None
    assert probe.returncode == 0
    assert "probe-ok" in probe.stdout


def test_probe_timeout_is_hard_bounded() -> None:
    started = time.perf_counter()
    probe = benchmark_module._run_probe(
        [sys.executable, "-c", "import time; time.sleep(30)"], 0.4
    )
    elapsed = time.perf_counter() - started
    assert probe.timed_out is True
    assert probe.returncode is None
    assert elapsed < 20.0


def test_probe_spawn_failure_is_reported() -> None:
    probe = benchmark_module._run_probe(["greatsage-no-such-binary-xyz"], 1.0)
    assert probe.timed_out is False
    assert probe.error is not None


def test_ollama_timeout_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(benchmark_module.shutil, "which", lambda _name: "ollama")
    monkeypatch.setattr(
        benchmark_module,
        "_run_probe",
        lambda _argv, _timeout: benchmark_module._ProbeResult(None, "", timed_out=True),
    )
    info = benchmark_module.collect_ollama()
    assert info["available"] is False
    assert "timed out" in info["detail"]


def test_gpu_probe_timeout_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(benchmark_module.shutil, "which", lambda _name: "nvidia-smi")
    monkeypatch.setattr(
        benchmark_module,
        "_run_probe",
        lambda _argv, _timeout: benchmark_module._ProbeResult(None, "", timed_out=True),
    )
    assert benchmark_module.collect_gpu() == []


def test_format_benchmark_renders() -> None:
    result = BenchmarkResult(notes=("nothing detected",))
    text = format_benchmark(result)
    assert "Hardware benchmark" in text
    assert "note" in text
