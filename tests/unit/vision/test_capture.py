"""Capture tests: deterministic BMP, bounds, timeout plumbing, backend selection."""

from __future__ import annotations

import pytest

from greatsage.exceptions import VisionValidationError
from greatsage.vision.capture import (
    CaptureManager,
    GdiCaptureBackend,
    StubCaptureBackend,
    build_capture_backend,
    encode_bmp,
    parse_bmp_dimensions,
)
from greatsage.vision.limits import VisionLimits, default_limits


def test_stub_always_available() -> None:
    assert StubCaptureBackend().is_available()


def test_encode_bmp_magic_and_dims() -> None:
    image = encode_bmp(32, 20)
    assert image[0:2] == b"BM"
    assert parse_bmp_dimensions(image) == (32, 20)


def test_encode_bmp_deterministic() -> None:
    assert encode_bmp(16, 10, seed=3) == encode_bmp(16, 10, seed=3)
    assert encode_bmp(16, 10, seed=3) != encode_bmp(16, 10, seed=4)


def test_parse_rejects_non_bmp() -> None:
    with pytest.raises(VisionValidationError):
        parse_bmp_dimensions(b"not an image at all..............................")


def test_manager_enforces_dim_caps() -> None:
    manager = CaptureManager(limits=default_limits())
    with pytest.raises(VisionValidationError):
        manager.capture(100000, 10)
    with pytest.raises(VisionValidationError):
        manager.capture(0, 10)
    with pytest.raises(VisionValidationError):
        manager.capture(-4, 10)


def test_manager_enforces_byte_cap() -> None:
    tiny = VisionLimits(max_image_bytes=100)
    manager = CaptureManager(limits=tiny)
    with pytest.raises(VisionValidationError):
        manager.capture(64, 64)


def test_manager_returns_metadata() -> None:
    manager = CaptureManager(limits=default_limits())
    image, meta = manager.capture(64, 40)
    assert meta["width"] == 64
    assert meta["height"] == 40
    assert meta["size_bytes"] == len(image)
    assert meta["backend"] == "stub"


def test_manager_rejects_unavailable_backend() -> None:
    class Dead(StubCaptureBackend):
        name = "dead"

        def is_available(self) -> bool:
            return False

    manager = CaptureManager(limits=default_limits(), backend=Dead())
    with pytest.raises(VisionValidationError):
        manager.capture(32, 20)


# --- backend selection --------------------------------------------------


def test_build_capture_backend_env_stub(monkeypatch) -> None:
    monkeypatch.setenv("GREATSAGE_VISION_BACKEND", "stub")
    assert build_capture_backend().name == "stub"


def test_build_capture_backend_env_gdi(monkeypatch) -> None:
    monkeypatch.setenv("GREATSAGE_VISION_BACKEND", "gdi")
    assert build_capture_backend().name == "gdi"


@pytest.mark.skipif(
    __import__("sys").platform != "win32", reason="GDI capture is Windows-only"
)
def test_build_capture_backend_auto_prefers_gdi_on_windows(monkeypatch) -> None:
    monkeypatch.setenv("GREATSAGE_VISION_BACKEND", "auto")
    assert build_capture_backend().name == "gdi"


def test_gdi_unavailable_off_windows(monkeypatch) -> None:
    import sys

    monkeypatch.setattr(sys, "platform", "linux")
    assert not GdiCaptureBackend().is_available()
    # auto selection therefore falls back to the stub off-Windows
    monkeypatch.setenv("GREATSAGE_VISION_BACKEND", "auto")
    assert build_capture_backend().name == "stub"


# --- GDI scaling (faked screen source, no real capture) ----------------


def _fake_source(w: int, h: int, rows: list[tuple[int, int, int]]) -> tuple[int, int, bytes]:
    """Top-down 24-bit BMP in the same shape gui_tools writes (negative DIB)."""
    import struct

    stride = ((w * 3 + 3) // 4) * 4
    pixels = b"".join(bytes(color) * w + b"\x00" * (stride - w * 3) for color in rows)
    size = len(pixels)
    header = struct.pack("<2sIHHI", b"BM", 54 + size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 24, 0, size, 0, 0, 0, 0)
    return w, h, header + dib + pixels


def _fake_monitor_source(
    w: int, h: int, rows: list[tuple[int, int, int]], monitor: str = "primary"
) -> tuple[int, int, bytes, dict]:
    source = _fake_source(w, h, rows)
    return (
        *source,
        {
            "monitor": monitor,
            "monitor_count": 1,
            "origin_x": 0,
            "origin_y": 0,
            "monitors": [
                {
                    "index": 1,
                    "left": 0,
                    "top": 0,
                    "width": w,
                    "height": h,
                    "primary": True,
                }
            ],
        },
    )


def _row_colors(image: bytes, width: int, height: int) -> list[bytes]:
    """BGR pixels grouped per row, in file (bottom-up) order."""
    stride = ((width * 3 + 3) // 4) * 4
    pixels = image[54:]
    return [pixels[y * stride : y * stride + width * 3] for y in range(height)]


def test_gdi_scales_and_writes_bottom_up(monkeypatch) -> None:
    red, green, blue, white = (0, 0, 255), (0, 255, 0), (255, 0, 0), (255, 255, 255)
    source_rows = [red, green, blue, white]
    monkeypatch.setattr(
        "greatsage.tools.gui_tools.capture_monitor_bmp",
        lambda monitor="primary": _fake_monitor_source(8, 4, source_rows, monitor),
    )
    image = GdiCaptureBackend().capture(4, 2)
    assert parse_bmp_dimensions(image) == (4, 2)
    rows = _row_colors(image, 4, 2)
    # bottom-up file order: first file row is the bottom target row.
    # y=1 → source row 1*4//2 = 2 (blue); y=0 → source row 0 (red).
    assert rows[0] == bytes(blue) * 4
    assert rows[1] == bytes(red) * 4


def test_gdi_nearest_neighbor_columns(monkeypatch) -> None:
    # 2x1 source with two distinct pixels → 4x1 keeps column blocks.
    row = (10, 20, 30) + (40, 50, 60)
    monkeypatch.setattr(
        "greatsage.tools.gui_tools.capture_monitor_bmp",
        lambda monitor="primary": _fake_monitor_source(2, 1, [row], monitor),
    )
    image = GdiCaptureBackend().capture(4, 1)
    pixels = _row_colors(image, 4, 1)[0]
    assert pixels == bytes((10, 20, 30)) * 2 + bytes((40, 50, 60)) * 2


def test_gdi_capture_failure_is_validation_error(monkeypatch) -> None:
    def boom(monitor: str = "primary") -> tuple[int, int, bytes, dict]:
        raise OSError("GetDC failed")

    monkeypatch.setattr("greatsage.tools.gui_tools.capture_monitor_bmp", boom)
    with pytest.raises(VisionValidationError, match="screen capture failed"):
        GdiCaptureBackend().capture(8, 8)


def test_manager_metadata_includes_monitor_layout() -> None:
    manager = CaptureManager(limits=default_limits())
    image, meta = manager.capture(32, 20)
    assert parse_bmp_dimensions(image) == (32, 20)
    assert meta["monitor"] == "primary"
    assert meta["monitor_count"] == 1
    assert meta["origin_x"] == 0 and meta["origin_y"] == 0
    assert meta["monitors"][0]["index"] == 1


def test_manager_monitor_validation_and_stub_limits() -> None:
    manager = CaptureManager(limits=default_limits())
    for spec in ("primary", "all", "1"):
        _image, meta = manager.capture(16, 10, monitor=spec)
        assert meta["monitor"] == spec
    with pytest.raises(VisionValidationError, match="monitor"):
        manager.capture(16, 10, monitor="2")
    with pytest.raises(VisionValidationError, match="monitor"):
        manager.capture(16, 10, monitor="left")
    with pytest.raises(VisionValidationError, match="monitor"):
        manager.capture(16, 10, monitor=True)


def test_manager_allows_large_bounded_capture() -> None:
    manager = CaptureManager(limits=default_limits())
    # 800x600 used to exceed the old 1 MiB default while under the old
    # dimension caps; the raised defaults fit it.
    image, meta = manager.capture(800, 600)
    assert parse_bmp_dimensions(image) == (800, 600)
    assert meta["size_bytes"] == len(image) <= default_limits().max_image_bytes
    with pytest.raises(VisionValidationError):
        manager.capture(1601, 600)


def test_gdi_multi_monitor_origin_and_layout(monkeypatch) -> None:
    red = (0, 0, 255)
    info = {
        "monitor": "2",
        "monitor_count": 2,
        "origin_x": 1920,
        "origin_y": 0,
        "monitors": [
            {"index": 1, "left": 0, "top": 0, "width": 1920, "height": 1080, "primary": True},
            {"index": 2, "left": 1920, "top": 0, "width": 1280, "height": 1024, "primary": False},
        ],
    }
    seen: list[str] = []

    def fake_capture(monitor: str = "primary") -> tuple[int, int, bytes, dict]:
        seen.append(monitor)
        w, h, bmp = _fake_source(4, 2, [red, red])
        return w, h, bmp, info

    monkeypatch.setattr("greatsage.tools.gui_tools.capture_monitor_bmp", fake_capture)
    image, meta = GdiCaptureBackend().capture_frame(8, 4, "2")
    assert seen == ["2"]
    assert parse_bmp_dimensions(image) == (8, 4)
    assert meta["origin_x"] == 1920
    assert meta["monitor_count"] == 2
    assert [m["index"] for m in meta["monitors"]] == [1, 2]
