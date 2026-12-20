"""OCR backend + vision.ocr tool tests (fake subprocess; no real screen/OS OCR)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from greatsage.exceptions import (
    VisionError,
    VisionTimeoutError,
    VisionUnavailableError,
)
from greatsage.vision.capture import CaptureManager, StubCaptureBackend, encode_bmp
from greatsage.vision.ocr import (
    OcrBackend,
    StubOcr,
    WindowsOcr,
    build_ocr_backend,
)
from greatsage.vision.tools import VisionOcrTool


def _completed(stdout: str = "", stderr: str = "", returncode: int = 0):
    return subprocess.CompletedProcess(
        args=["powershell.exe"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def test_stub_is_honestly_unavailable() -> None:
    stub = StubOcr()
    assert not stub.is_available()
    with pytest.raises(VisionUnavailableError, match="stub"):
        stub.recognize(encode_bmp(16, 10))


def test_build_ocr_backend_env_selection(monkeypatch) -> None:
    monkeypatch.setenv("GREATSAGE_VISION_OCR", "stub")
    assert isinstance(build_ocr_backend(), StubOcr)
    monkeypatch.setenv("GREATSAGE_VISION_OCR", "windows")
    assert isinstance(build_ocr_backend(), WindowsOcr)


def test_windows_ocr_unavailable_off_windows(monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    assert not WindowsOcr().is_available()
    with pytest.raises(VisionUnavailableError):
        WindowsOcr().recognize(encode_bmp(16, 10))


def test_windows_ocr_recognize_normalizes_and_redacts(monkeypatch) -> None:
    calls: list[list[str]] = []
    payload = {
        "width": 200,
        "height": 100,
        "language": "en-US",
        "lines": [
            {"text": "Hello window", "x": 20, "y": 10, "width": 100, "height": 20},
            {
                "text": "token sk-abcdefghijklmnopqrstuvwxyz123456",
                "x": 0,
                "y": 50,
                "width": 200,
                "height": 10,
            },
            {"text": "", "x": 0, "y": 0, "width": 10, "height": 10},
            {"text": "bad box", "x": 0, "y": 0, "width": 0, "height": 10},
            {"text": "past right edge", "x": 180, "y": 0, "width": 50, "height": 10},
            {"text": "past bottom edge", "x": 0, "y": 90, "width": 50, "height": 30},
        ],
    }

    def fake_run(args, **kwargs):
        calls.append(list(args))
        assert kwargs["timeout"] == 20.0
        return _completed(stdout=json.dumps(payload))

    monkeypatch.setattr("greatsage.vision.ocr.subprocess.run", fake_run)
    ocr = WindowsOcr(powershell="powershell.exe")
    result = ocr.recognize(encode_bmp(200, 100), max_lines=10, max_chars=1000)
    assert calls and calls[0][0] == "powershell.exe"
    assert "-NoProfile" in calls[0] and "-ExecutionPolicy" in calls[0]
    assert result.backend == "windows"
    assert result.language == "en-US"
    assert result.width == 200 and result.height == 100
    assert len(result.lines) == 2
    first = result.lines[0]
    assert (first.x, first.y, first.width, first.height) == (0.1, 0.1, 0.5, 0.2)
    assert "[REDACTED:" in result.lines[1].text
    assert "sk-abc" not in result.text
    assert "Hello window" in result.text
    assert result.truncated is False


def test_windows_ocr_handles_single_line_object_and_truncation(monkeypatch) -> None:
    payload = {
        "width": 100,
        "height": 100,
        "language": "en-US",
        "lines": {"text": "only line", "x": 10, "y": 10, "width": 20, "height": 10},
    }
    monkeypatch.setattr(
        "greatsage.vision.ocr.subprocess.run",
        lambda args, **kwargs: _completed(stdout=json.dumps(payload)),
    )
    result = WindowsOcr(powershell="powershell.exe").recognize(
        encode_bmp(100, 100), max_lines=5, max_chars=1000
    )
    assert len(result.lines) == 1
    assert result.text == "only line"


def test_windows_ocr_line_and_char_caps(monkeypatch) -> None:
    lines = [
        {"text": f"line {index} " + ("x" * 20), "x": 0, "y": index, "width": 10, "height": 1}
        for index in range(5)
    ]
    payload = {"width": 100, "height": 100, "language": "en-US", "lines": lines}
    monkeypatch.setattr(
        "greatsage.vision.ocr.subprocess.run",
        lambda args, **kwargs: _completed(stdout=json.dumps(payload)),
    )
    ocr = WindowsOcr(powershell="powershell.exe")
    capped = ocr.recognize(encode_bmp(100, 100), max_lines=2, max_chars=1000)
    assert len(capped.lines) == 2
    assert capped.truncated is True
    chars = ocr.recognize(encode_bmp(100, 100), max_lines=5, max_chars=64)
    assert chars.truncated is True
    assert len(chars.text) <= 64


def test_windows_ocr_maps_process_failures_honestly(monkeypatch) -> None:
    secret = "sk-" + "abcdefghijklmnopqrstuvwxyz123456"
    monkeypatch.setattr(
        "greatsage.vision.ocr.subprocess.run",
        lambda args, **kwargs: _completed(returncode=1, stderr=f"engine {secret}"),
    )
    with pytest.raises(VisionError, match="OCR failed"):
        WindowsOcr(powershell="powershell.exe").recognize(encode_bmp(16, 10))

    monkeypatch.setattr(
        "greatsage.vision.ocr.subprocess.run",
        lambda args, **kwargs: _completed(stdout="not json"),
    )
    with pytest.raises(VisionError, match="malformed"):
        WindowsOcr(powershell="powershell.exe").recognize(encode_bmp(16, 10))

    def timeout(args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=1)

    monkeypatch.setattr("greatsage.vision.ocr.subprocess.run", timeout)
    with pytest.raises(VisionTimeoutError):
        WindowsOcr(powershell="powershell.exe", timeout_seconds=1).recognize(
            encode_bmp(16, 10)
        )


class _FakeOcr(OcrBackend):
    name = "fake"

    def is_available(self) -> bool:
        return True

    def recognize(self, image: bytes, *, max_lines: int = 50, max_chars: int = 4000):
        from greatsage.vision.ocr import OcrLine, OcrResult

        return OcrResult(
            backend="fake",
            language="en-US",
            text="Open Notepad",
            lines=(
                OcrLine(text="Open Notepad", x=0.1, y=0.2, width=0.5, height=0.1),
            ),
            truncated=False,
            width=200,
            height=100,
        )


def _context(tmp_path: Path):
    from greatsage.tools.models import ToolContext

    (tmp_path / "workspace").mkdir(exist_ok=True)
    return ToolContext(
        working_directory=tmp_path / "workspace",
        environment={},
        timeout_seconds=5.0,
        max_output_bytes=65536,
    )


def test_vision_ocr_tool_success_and_clickable_centers(tmp_path: Path) -> None:
    frame = tmp_path / "workspace" / "frame.bmp"
    frame.parent.mkdir(exist_ok=True)
    frame.write_bytes(encode_bmp(200, 100))
    tool = VisionOcrTool(ocr=_FakeOcr())
    result = tool.execute({"capture_path": str(frame)}, _context(tmp_path))
    assert result.success
    assert result.output is not None
    assert result.output["backend"] == "fake"
    assert result.output["text"] == "Open Notepad"
    line = result.output["lines"][0]
    assert line["index"] == 0
    assert line["center_x"] == round((0.1 + 0.25) * 200)
    assert line["center_y"] == round((0.2 + 0.05) * 100)
    assert "image" not in result.output and "pixels" not in result.output


def test_vision_ocr_tool_validation_and_stub_failure(tmp_path: Path) -> None:
    frame = tmp_path / "workspace" / "frame.bmp"
    frame.parent.mkdir(exist_ok=True)
    frame.write_bytes(encode_bmp(32, 20))
    tool = VisionOcrTool(ocr=_FakeOcr())
    context = _context(tmp_path)
    assert not tool.execute({}, context).success
    assert not tool.execute({"capture_path": "relative.txt"}, context).success
    assert not tool.execute({"capture_path": str(frame), "max_lines": 0}, context).success
    assert not tool.execute({"capture_path": str(frame), "max_lines": True}, context).success
    assert not tool.execute(
        {"capture_path": str(tmp_path / "workspace" / "ghost.bmp")}, context
    ).success
    stub_result = VisionOcrTool().execute({"capture_path": str(frame)}, context)
    assert stub_result.success is False
    assert "OCR failed" in (stub_result.error or "")


def test_vision_read_captures_and_ocrs_in_one_call(tmp_path: Path) -> None:
    from greatsage.vision.tools import VisionReadTool

    tool = VisionReadTool(ocr=_FakeOcr())
    result = tool.execute(
        {"width": 64, "height": 40, "monitor": "all", "max_lines": 5},
        _context(tmp_path),
    )
    assert result.success
    assert result.output is not None
    assert result.output["backend"] == "stub"
    assert result.output["ocr_backend"] == "fake"
    assert result.output["monitor"] == "all"
    assert result.output["text"] == "Open Notepad"
    line = result.output["lines"][0]
    assert line["center_x"] == round((0.1 + 0.25) * 64)
    assert line["center_y"] == round((0.2 + 0.05) * 40)
    assert "image" not in result.output and "pixels" not in result.output
    bad_monitor = tool.execute({"monitor": "2"}, _context(tmp_path))
    assert bad_monitor.success is False
    bad_lines = tool.execute({"max_lines": 0}, _context(tmp_path))
    assert bad_lines.success is False
    stub = VisionReadTool().execute({}, _context(tmp_path))
    assert stub.success is False
    assert "OCR failed" in (stub.error or "")


def test_locate_offsets_region_centers_by_capture_origin(tmp_path: Path) -> None:
    from greatsage.vision.tools import VisionLocateTool

    class OffsetBackend(StubCaptureBackend):
        def capture_frame(self, width: int, height: int, monitor: str = "primary"):
            image, meta = super().capture_frame(width, height, "primary")
            meta.update(
                monitor="2",
                monitor_count=2,
                origin_x=1920,
                origin_y=0,
            )
            return image, meta

    capture = CaptureManager(backend=OffsetBackend())
    tool = VisionLocateTool(capture=capture)
    result = tool.execute(
        {"width": 32, "height": 20, "monitor": "2", "max_regions": 2},
        _context(tmp_path),
    )
    assert result.success
    assert result.output is not None
    assert result.output["origin_x"] == 1920
    assert result.output["monitor_count"] == 2
    for region in result.output["regions"]:
        assert region["center_x"] >= 1920
        assert region["center_y"] < 20
