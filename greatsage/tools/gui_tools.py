"""GUI tools (roadmap: laptop control foundation).

`gui.screenshot` (MEDIUM — screenshots are secret-dense, always ASK-gated),
`gui.click` and `gui.type` (HIGH — they act on whatever is on screen).
Windows-only, standard library only (ctypes); every other platform fails
closed with a clear error instead of crashing.

Security posture (docs/SECURITY_MODEL.md §11):
- Screenshots and their pixels never enter audit events or long-term memory
  (only dimensions/byte counts); an `out` file copy requires an explicit
  path inside allowed roots and honors protected-file rules.
- Click/type go through the normal ASK gate like any HIGH tool; there is no
  silent auto-play path. Game automation additionally needs the operator's
  judgment about the game's own automation rules.
"""

from __future__ import annotations

import ctypes
import struct
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from greatsage.exceptions import VisionError
from greatsage.tools.models import BaseTool, ToolCategory, ToolContext, ToolResult, ToolRisk

_MAX_TYPE_CHARS = 500


def _windows_only(tool_id: str) -> ToolResult | None:
    if sys.platform != "win32":
        return ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} requires Windows (current platform: {sys.platform})",
        )
    return None


def _windll() -> Any:
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise OSError("ctypes.windll is not available on this platform")
    return windll


def _capture_screen_region_bmp(
    left: int, top: int, width: int, height: int
) -> tuple[int, int, bytes]:
    """Capture one virtual-screen rectangle as a top-down 24-bit BMP."""
    if width <= 0 or height <= 0:
        raise OSError("could not determine screen dimensions")
    windll = _windll()
    user32 = windll.user32
    gdi32 = windll.gdi32
    src_dc = user32.GetDC(None)
    if not src_dc:
        raise OSError("GetDC failed")
    try:
        mem_dc = gdi32.CreateCompatibleDC(src_dc)
        if not mem_dc:
            raise OSError("CreateCompatibleDC failed")
        try:
            bitmap = gdi32.CreateCompatibleBitmap(src_dc, width, height)
            if not bitmap:
                raise OSError("CreateCompatibleBitmap failed")
            try:
                old = gdi32.SelectObject(mem_dc, bitmap)
                try:
                    if not gdi32.BitBlt(
                        mem_dc, 0, 0, width, height, src_dc, left, top, 0x00CC0020
                    ):
                        raise OSError("BitBlt failed")
                    stride = ((width * 3 + 3) // 4) * 4
                    size = stride * height
                    buffer = ctypes.create_string_buffer(size)

                    class _Info(ctypes.Structure):
                        _fields_ = [
                            ("size", ctypes.c_uint32),
                            ("width", ctypes.c_int32),
                            ("height", ctypes.c_int32),
                            ("planes", ctypes.c_uint16),
                            ("bit_count", ctypes.c_uint16),
                            ("compression", ctypes.c_uint32),
                            ("size_image", ctypes.c_uint32),
                            ("x_pels", ctypes.c_int32),
                            ("y_pels", ctypes.c_int32),
                            ("clr_used", ctypes.c_uint32),
                            ("clr_important", ctypes.c_uint32),
                        ]

                    info = _Info(
                        ctypes.sizeof(_Info), width, -height, 1, 24, 0, size, 0, 0, 0, 0
                    )
                    lines = gdi32.GetDIBits(
                        mem_dc, bitmap, 0, height, buffer, ctypes.byref(info), 0
                    )
                    if not lines:
                        raise OSError("GetDIBits failed")
                    pixels = bytes(buffer.raw)
                finally:
                    gdi32.SelectObject(mem_dc, old)
            finally:
                gdi32.DeleteObject(bitmap)
        finally:
            gdi32.DeleteDC(mem_dc)
    finally:
        user32.ReleaseDC(None, src_dc)
    file_size = 14 + 40 + size
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 24, 0, size, 0, 0, 0, 0)
    return width, height, header + dib + pixels


def capture_primary_monitor_bmp() -> tuple[int, int, bytes]:
    """Capture the primary monitor; returns (width, height, BMP file bytes).

    Public helper shared by `gui.screenshot` and the vision GDI capture
    backend (same proven ctypes path, no duplication).
    """
    user32 = _windll().user32
    width = user32.GetSystemMetrics(0)
    height = user32.GetSystemMetrics(1)
    return _capture_screen_region_bmp(0, 0, width, height)


def list_monitors() -> list[dict[str, Any]]:
    """Enumerate monitors in virtual-screen order (index 1 = leftmost/topmost).

    Returns bounded metadata only: index, left/top/width/height, and whether
    the monitor is primary. Never pixel data.
    """
    windll = _windll()
    user32 = windll.user32

    class _Rect(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_int32),
            ("top", ctypes.c_int32),
            ("right", ctypes.c_int32),
            ("bottom", ctypes.c_int32),
        ]

    class _MonitorInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint32),
            ("rcMonitor", _Rect),
            ("rcWork", _Rect),
            ("dwFlags", ctypes.c_uint32),
        ]

    monitors: list[dict[str, Any]] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_Rect), ctypes.c_void_p
    )

    def _collect(
        handle: int, _hdc: int, _rect: Any, _data: Any
    ) -> int:
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        if user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            rect = info.rcMonitor
            monitors.append(
                {
                    "left": int(rect.left),
                    "top": int(rect.top),
                    "width": int(rect.right - rect.left),
                    "height": int(rect.bottom - rect.top),
                    "primary": bool(info.dwFlags & 0x1),
                }
            )
        return 1

    callback = callback_type(_collect)
    if not user32.EnumDisplayMonitors(None, None, callback, 0):
        raise OSError("EnumDisplayMonitors failed")
    if not monitors:
        raise OSError("no monitors found")
    monitors.sort(key=lambda item: (item["left"], item["top"], item["width"], item["height"]))
    for index, monitor in enumerate(monitors, start=1):
        monitor["index"] = index
    return monitors


def capture_monitor_bmp(monitor: str = "primary") -> tuple[int, int, bytes, dict[str, Any]]:
    """Capture the primary monitor, one monitor index, or the whole desktop.

    Returns (width, height, BMP bytes, metadata). Metadata carries the
    monitor layout and the captured frame origin in virtual-screen
    coordinates so a caller can translate frame-relative points to screen
    coordinates before clicking.
    """
    spec = str(monitor or "primary").strip().lower()
    monitors = list_monitors()
    primary = next((item for item in monitors if item["primary"]), monitors[0])
    if spec in ("primary", ""):
        selected = primary
        origin_x = int(selected["left"])
        origin_y = int(selected["top"])
        width, height, bmp = _capture_screen_region_bmp(
            origin_x, origin_y, int(selected["width"]), int(selected["height"])
        )
        label = "primary"
    elif spec == "all":
        origin_x = min(int(item["left"]) for item in monitors)
        origin_y = min(int(item["top"]) for item in monitors)
        right = max(int(item["left"]) + int(item["width"]) for item in monitors)
        bottom = max(int(item["top"]) + int(item["height"]) for item in monitors)
        width, height, bmp = _capture_screen_region_bmp(
            origin_x, origin_y, right - origin_x, bottom - origin_y
        )
        label = "all"
    else:
        try:
            index = int(spec)
        except ValueError as exc:
            raise OSError(
                f"invalid monitor {monitor!r}; use primary, all, or 1..{len(monitors)}"
            ) from exc
        if not 1 <= index <= len(monitors):
            raise OSError(f"monitor {index} is not available (found {len(monitors)})")
        selected = monitors[index - 1]
        origin_x = int(selected["left"])
        origin_y = int(selected["top"])
        width, height, bmp = _capture_screen_region_bmp(
            origin_x, origin_y, int(selected["width"]), int(selected["height"])
        )
        label = str(index)
    layout = [
        {
            "index": int(item["index"]),
            "left": int(item["left"]),
            "top": int(item["top"]),
            "width": int(item["width"]),
            "height": int(item["height"]),
            "primary": bool(item["primary"]),
        }
        for item in monitors
    ]
    return (
        width,
        height,
        bmp,
        {
            "monitor": label,
            "monitor_count": len(monitors),
            "origin_x": origin_x,
            "origin_y": origin_y,
            "monitors": layout,
        },
    )


def _click_at(x: int, y: int, right: bool) -> None:
    user32 = _windll().user32
    if not user32.SetCursorPos(x, y):
        raise OSError(f"SetCursorPos({x}, {y}) failed")
    time.sleep(0.05)
    down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
    user32.mouse_event(down, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(up, 0, 0, 0, 0)


def foreground_window_title() -> str:
    """Return the title of the current foreground window (empty if none)."""
    user32 = _windll().user32
    handle = user32.GetForegroundWindow()
    if not handle:
        return ""
    length = user32.GetWindowTextLengthW(handle)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(handle, buffer, length + 1)
    return buffer.value


def _window_guard(
    tool_id: str,
    arguments: dict[str, Any],
    title_getter: Callable[[], str],
) -> ToolResult | None:
    """Fail closed unless the requested window is currently in front."""
    expected = arguments.get("window")
    if expected is None:
        return None
    if not isinstance(expected, str) or not expected.strip():
        return ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} window must be a non-empty string",
        )
    expected = expected.strip()
    if len(expected) > 200:
        return ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} window is capped at 200 characters",
        )
    try:
        title = title_getter()
    except OSError as exc:
        return ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} could not read the foreground window: {exc}",
        )
    if expected.casefold() not in title.casefold():
        return ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=(
                f"{tool_id} refused: foreground window {title!r} does not "
                f"match {expected!r}"
            ),
        )
    return None


def _type_text(text: str, enter: bool) -> None:
    user32 = _windll().user32
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    VK_RETURN = 0x0D
    for char in text:
        user32.keybd_event(0, 0, KEYEVENTF_UNICODE, ord(char))
        user32.keybd_event(0, 0, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, ord(char))
    if enter:
        user32.keybd_event(VK_RETURN, 0, 0, 0)
        user32.keybd_event(VK_RETURN, 0, KEYEVENTF_KEYUP, 0)


def _verify_options(
    tool_id: str, arguments: dict[str, Any]
) -> tuple[bool, int, ToolResult | None]:
    """Validate `verify`/`wait_ms` and return (verify, wait_ms, error)."""
    verify = arguments.get("verify", False)
    if not isinstance(verify, bool):
        return False, 0, ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} verify must be a boolean",
        )
    wait_ms = arguments.get("wait_ms", 400)
    if isinstance(wait_ms, bool) or not isinstance(wait_ms, int):
        return False, 0, ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} wait_ms must be an integer",
        )
    if not 0 <= wait_ms <= 3000:
        return False, 0, ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} wait_ms must be in 0..3000",
        )
    return verify, wait_ms, None


def _capture_before(
    tool_id: str,
    capture: Callable[[], tuple[int, int, bytes]],
) -> tuple[bytes | None, ToolResult | None]:
    """Capture the pre-action frame; a failure means the action must not run."""
    try:
        _width, _height, bmp = capture()
    except OSError as exc:
        return None, ToolResult(
            request_id="", tool_id=tool_id, success=False,
            error=f"{tool_id} verify capture before action failed: {exc}",
        )
    return bmp, None


def _verification_output(
    tool_id: str,
    before: bytes,
    capture: Callable[[], tuple[int, int, bytes]],
    sleep: Callable[[float], None],
    wait_ms: int,
) -> dict[str, Any]:
    """Wait, capture the post-action frame, and summarize the visual delta."""
    from greatsage.vision.diff import compare_bmp_frames

    sleep(wait_ms / 1000)
    try:
        _width, _height, after = capture()
    except OSError as exc:
        return {
            "verified": False,
            "verify_error": f"{tool_id} verify capture after action failed: {exc}",
        }
    try:
        diff = compare_bmp_frames(before, after)
    except VisionError as exc:
        return {
            "verified": False,
            "verify_error": f"{tool_id} verify comparison failed: {exc}",
        }
    return {
        "verified": True,
        "screen_changed": diff.changed,
        "change_ratio": round(diff.change_ratio, 6),
        "changed_pixels": diff.changed_pixels,
        "summary": diff.summary,
    }


class GuiScreenshotTool(BaseTool):
    id = "gui.screenshot"
    name = "GUI screenshot"
    description = "Capture the primary monitor (metadata unless saved; ASK-gated)."
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.GUI
    capabilities = ("observe",)
    PATH_ARGUMENTS = ("out",)
    input_schema = {
        "type": "object",
        "properties": {"out": {"type": "string"}},
        "required": [],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "bytes": {"type": "integer"},
            "saved_to": {"type": "string"},
        },
        "required": ["width", "height", "bytes"],
    }

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        gated = _windows_only(self.id)
        if gated is not None:
            return gated
        out = arguments.get("out")
        if out is not None and (not isinstance(out, str) or not out.strip()):
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.screenshot out must be a non-empty path")
        try:
            width, height, bmp = capture_primary_monitor_bmp()
        except OSError as exc:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error=f"gui.screenshot capture failed: {exc}")
        output: dict[str, Any] = {"width": width, "height": height, "bytes": len(bmp)}
        if out:
            # Path policy (allowed/denied roots, protected files) is enforced
            # by the pipeline before execute(); resolve defensively anyway.
            target = Path(out.strip())
            if not target.is_absolute():
                target = context.working_directory / target
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bmp)
            except OSError as exc:
                return ToolResult(request_id="", tool_id=self.id, success=False,
                                  error=f"gui.screenshot could not save: {exc}")
            output["saved_to"] = str(target)
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)


class GuiClickTool(BaseTool):
    id = "gui.click"
    name = "GUI click"
    description = (
        "Click at screen coordinates (acts on the machine; always ASK-gated). "
        "Set verify=true to capture before/after and report whether the screen changed. "
        "Optional window binds the click to a foreground window title."
    )
    version = "1.2.0"
    risk_level = ToolRisk.HIGH
    category = ToolCategory.GUI
    capabilities = ("act",)
    input_schema = {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "button": {"type": "string"},
            "window": {"type": "string"},
            "verify": {"type": "boolean"},
            "wait_ms": {"type": "integer"},
        },
        "required": ["x", "y"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "x": {"type": "integer"},
            "y": {"type": "integer"},
            "button": {"type": "string"},
            "verified": {"type": "boolean"},
            "screen_changed": {"type": "boolean"},
            "change_ratio": {"type": "number"},
            "changed_pixels": {"type": "integer"},
            "summary": {"type": "string"},
        },
        "required": ["x", "y", "button"],
    }

    def __init__(
        self,
        *,
        capture: Callable[[], tuple[int, int, bytes]] | None = None,
        click: Callable[[int, int, bool], None] | None = None,
        sleep: Callable[[float], None] | None = None,
        window_title: Callable[[], str] | None = None,
    ) -> None:
        self._capture = capture or capture_primary_monitor_bmp
        self._click = click or _click_at
        self._sleep = sleep or time.sleep
        self._window_title = window_title or foreground_window_title

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        gated = _windows_only(self.id)
        if gated is not None:
            return gated
        x, y = arguments.get("x"), arguments.get("y")
        if isinstance(x, bool) or not isinstance(x, int):
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.click x must be an integer")
        if isinstance(y, bool) or not isinstance(y, int):
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.click y must be an integer")
        if not 0 <= x <= 7680 or not 0 <= y <= 4320:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.click coordinates out of plausible range")
        button = str(arguments.get("button", "left")).strip().lower()
        if button not in ("left", "right"):
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.click button must be left or right")
        window_error = _window_guard(self.id, arguments, self._window_title)
        if window_error is not None:
            return window_error
        verify, wait_ms, invalid = _verify_options(self.id, arguments)
        if invalid is not None:
            return invalid
        before: bytes | None = None
        if verify:
            before, capture_error = _capture_before(self.id, self._capture)
            if capture_error is not None:
                return capture_error
        try:
            self._click(x, y, button == "right")
        except OSError as exc:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error=f"gui.click failed: {exc}")
        output: dict[str, Any] = {"x": x, "y": y, "button": button}
        if verify and before is not None:
            output.update(
                _verification_output(self.id, before, self._capture, self._sleep, wait_ms)
            )
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)


class GuiTypeTool(BaseTool):
    id = "gui.type"
    name = "GUI type"
    description = (
        "Type text into the focused window (acts on the machine; always ASK-gated). "
        "Set verify=true to capture before/after and report whether the screen changed. "
        "Optional window binds the typing to a foreground window title."
    )
    version = "1.2.0"
    risk_level = ToolRisk.HIGH
    category = ToolCategory.GUI
    capabilities = ("act",)
    input_schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "enter": {"type": "boolean"},
            "window": {"type": "string"},
            "verify": {"type": "boolean"},
            "wait_ms": {"type": "integer"},
        },
        "required": ["text"],
    }
    output_schema = {
        "type": "object",
        "properties": {
            "typed_chars": {"type": "integer"},
            "enter": {"type": "boolean"},
            "verified": {"type": "boolean"},
            "screen_changed": {"type": "boolean"},
            "change_ratio": {"type": "number"},
            "changed_pixels": {"type": "integer"},
            "summary": {"type": "string"},
        },
        "required": ["typed_chars", "enter"],
    }

    def __init__(
        self,
        *,
        capture: Callable[[], tuple[int, int, bytes]] | None = None,
        type_text: Callable[[str, bool], None] | None = None,
        sleep: Callable[[float], None] | None = None,
        window_title: Callable[[], str] | None = None,
    ) -> None:
        self._capture = capture or capture_primary_monitor_bmp
        self._type_text = type_text or _type_text
        self._sleep = sleep or time.sleep
        self._window_title = window_title or foreground_window_title

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        gated = _windows_only(self.id)
        if gated is not None:
            return gated
        text = arguments.get("text")
        if not isinstance(text, str) or not text:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.type requires non-empty text")
        if len(text) > _MAX_TYPE_CHARS:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error=f"gui.type text capped at {_MAX_TYPE_CHARS} chars")
        enter = arguments.get("enter", False)
        if not isinstance(enter, bool):
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error="gui.type enter must be a boolean")
        window_error = _window_guard(self.id, arguments, self._window_title)
        if window_error is not None:
            return window_error
        verify, wait_ms, invalid = _verify_options(self.id, arguments)
        if invalid is not None:
            return invalid
        before: bytes | None = None
        if verify:
            before, capture_error = _capture_before(self.id, self._capture)
            if capture_error is not None:
                return capture_error
        try:
            self._type_text(text, enter)
        except OSError as exc:
            return ToolResult(request_id="", tool_id=self.id, success=False,
                              error=f"gui.type failed: {exc}")
        output: dict[str, Any] = {"typed_chars": len(text), "enter": enter}
        if verify and before is not None:
            output.update(
                _verification_output(self.id, before, self._capture, self._sleep, wait_ms)
            )
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)
