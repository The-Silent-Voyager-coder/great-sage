"""Permissioned vision tools (Phase 8).

`vision.capture` / `vision.describe` run through the standard ToolService
security pipeline like every other tool: registry → policy → approval →
execution → audit events. Risk is SAFE (READ-class); path arguments are
declared in PATH_ARGUMENTS so allowed/denied roots are enforced by policy
before execution. Outputs are metadata only — pixel bytes never flow
through tool results, events, or logs.

Wire-up (for integration-qa): `register_vision_tools(registry)`.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from greatsage.exceptions import VisionError, VisionValidationError
from greatsage.tools.models import BaseTool, ToolCategory, ToolContext, ToolResult, ToolRisk
from greatsage.tools.registry import ToolRegistry
from greatsage.vision.capture import CaptureManager, StubCaptureBackend, parse_bmp_dimensions
from greatsage.vision.diff import compare_bmp_frames
from greatsage.vision.grounding import GroundingStub, OllamaGrounding
from greatsage.vision.limits import (
    DEFAULT_HEIGHT,
    DEFAULT_WIDTH,
    MAX_HEIGHT,
    MAX_WIDTH,
    VisionLimits,
    default_limits,
)
from greatsage.vision.models import VisionDescription, new_capture_id, sanitize_output_path
from greatsage.vision.ocr import OcrBackend, OcrResult, StubOcr


def _failure(tool_id: str, error: str) -> ToolResult:
    return ToolResult(request_id="", tool_id=tool_id, success=False, error=error[:500])


_CAPTURE_ID_RE = re.compile(r"^cap_[0-9a-f]{32}$")


def _capture_id_from_path(path: Path) -> str:
    """The real capture id when the filename carries one; else a stand-in."""
    stem = path.stem
    if _CAPTURE_ID_RE.match(stem):
        return stem
    return "cap_" + "0" * 32


def _region_payload(
    description: VisionDescription,
    width: int,
    height: int,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> list[dict[str, Any]]:
    """Serialize grounded regions with stable indexes and screen pixel centers."""
    regions: list[dict[str, Any]] = []
    for index, region in enumerate(description.regions):
        item = region.to_dict()
        item["index"] = index
        item["center_x"] = round((region.x + region.width / 2) * width) + origin_x
        item["center_y"] = round((region.y + region.height / 2) * height) + origin_y
        regions.append(item)
    return regions


class VisionCaptureTool(BaseTool):
    """Capture a bounded local frame; returns metadata, never pixels."""

    id = "vision.capture"
    name = "Vision capture"
    description = "Capture a bounded local screen frame (GDI on Windows, stub fallback; BMP)."
    version = "1.0.0"
    # Screen pixels are secret-dense; capture is ASK-gated like gui.screenshot
    # (docs/SECURITY_MODEL.md section 11), never auto-allowed.
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ("output_path",)
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "monitor": {"type": "string"},
            "output_path": {"type": "string"},
        },
        "required": [],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "backend": {"type": "string"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "format": {"type": "string"},
            "size_bytes": {"type": "integer"},
            "monitor": {"type": "string"},
            "monitor_count": {"type": "integer"},
            "origin_x": {"type": "integer"},
            "origin_y": {"type": "integer"},
            "output_path": {"type": "string"},
        },
        "required": ["backend", "width", "height", "format", "size_bytes"],
    }

    def __init__(
        self,
        limits: VisionLimits | None = None,
        capture: CaptureManager | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._capture = capture or CaptureManager(
            limits=self._limits, backend=StubCaptureBackend()
        )

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        width = int(arguments.get("width", DEFAULT_WIDTH))
        height = int(arguments.get("height", DEFAULT_HEIGHT))
        manager = self._capture
        try:
            image, meta = manager.capture(
                width, height, monitor=arguments.get("monitor", "primary")
            )
        except VisionError as exc:
            return _failure(self.id, str(exc))
        output: dict[str, Any] = {
            "backend": meta["backend"],
            "width": meta["width"],
            "height": meta["height"],
            "format": meta["format"],
            "size_bytes": meta["size_bytes"],
            "monitor": meta["monitor"],
            "monitor_count": meta["monitor_count"],
            "origin_x": meta["origin_x"],
            "origin_y": meta["origin_y"],
        }
        raw_path = arguments.get("output_path")
        if raw_path is not None:
            try:
                target = sanitize_output_path(str(raw_path))
            except VisionError as exc:
                return _failure(self.id, str(exc))
            if not target.is_absolute():
                return _failure(self.id, "output_path must be absolute")
            if not target.parent.exists():
                return _failure(
                    self.id,
                    "output directory does not exist; create it first through the file tools",
                )
            try:
                target.write_bytes(image)
            except OSError as exc:
                return _failure(self.id, f"cannot write output_path: {exc}")
            output["output_path"] = str(target)
        _ = context
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)


class VisionDescribeTool(BaseTool):
    """OCR-free stub description of a stored BMP frame."""

    id = "vision.describe"
    name = "Vision describe"
    description = "Describe a BMP frame with deterministic layout stubs (no OCR)."
    version = "1.0.0"
    risk_level = ToolRisk.SAFE
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ("capture_path",)
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "capture_path": {"type": "string"},
            "max_regions": {"type": "integer"},
        },
        "required": ["capture_path"],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "summary": {"type": "string"},
            "regions": {"type": "array"},
            "truncated": {"type": "boolean"},
        },
        "required": ["summary", "regions", "truncated"],
    }

    def __init__(
        self,
        limits: VisionLimits | None = None,
        grounding: GroundingStub | OllamaGrounding | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._grounding = grounding or GroundingStub(limits=self._limits)

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        _ = context
        raw = arguments.get("capture_path")
        if not isinstance(raw, str) or not raw:
            return _failure(self.id, "capture_path must be a non-empty string")
        path = Path(raw)
        if path.suffix.lower() != ".bmp":
            return _failure(self.id, "capture_path must point at a .bmp file")
        try:
            image = path.read_bytes()
        except OSError as exc:
            return _failure(self.id, f"cannot read capture_path: {exc}")
        if len(image) > self._limits.max_image_bytes:
            return _failure(
                self.id,
                f"frame is {len(image)} bytes, over the {self._limits.max_image_bytes}-byte limit",
            )
        try:
            width, height = parse_bmp_dimensions(image)
        except VisionError as exc:
            return _failure(self.id, str(exc))
        if width > MAX_WIDTH or height > MAX_HEIGHT:
            return _failure(self.id, f"frame {width}x{height} exceeds {MAX_WIDTH}x{MAX_HEIGHT}")
        max_regions = arguments.get("max_regions")
        if max_regions is not None and (
            isinstance(max_regions, bool)
            or not isinstance(max_regions, int)
            or max_regions <= 0
        ):
            return _failure(self.id, "max_regions must be a positive integer")
        capture_id = _capture_id_from_path(path)
        try:
            description = self._grounding.describe(
                capture_id,
                width,
                height,
                image=image,
                max_regions=max_regions,
            )
        except Exception as exc:  # grounding failure is an honest tool failure
            return _failure(self.id, f"grounding failed: {exc}")
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "summary": description.summary,
                "regions": _region_payload(description, width, height),
                "truncated": description.truncated,
            },
        )


class VisionLocateTool(BaseTool):
    """Capture and ground in one call; returns numbered clickable regions."""

    id = "vision.locate"
    name = "Vision locate"
    description = (
        "Capture the screen and return numbered grounded regions with pixel "
        "centers (metadata only; optional .bmp output_path)."
    )
    version = "1.0.0"
    # This tool captures in one step, so it carries the same ASK gate as
    # vision.capture rather than riding on a separate approved call.
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ("output_path",)
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "monitor": {"type": "string"},
            "output_path": {"type": "string"},
            "max_regions": {"type": "integer"},
        },
        "required": [],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "capture_id": {"type": "string"},
            "backend": {"type": "string"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "format": {"type": "string"},
            "size_bytes": {"type": "integer"},
            "monitor": {"type": "string"},
            "monitor_count": {"type": "integer"},
            "origin_x": {"type": "integer"},
            "origin_y": {"type": "integer"},
            "summary": {"type": "string"},
            "regions": {"type": "array"},
            "truncated": {"type": "boolean"},
            "output_path": {"type": "string"},
        },
        "required": [
            "capture_id",
            "backend",
            "width",
            "height",
            "format",
            "size_bytes",
            "summary",
            "regions",
            "truncated",
        ],
    }

    def __init__(
        self,
        limits: VisionLimits | None = None,
        capture: CaptureManager | None = None,
        grounding: GroundingStub | OllamaGrounding | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._capture = capture or CaptureManager(
            limits=self._limits, backend=StubCaptureBackend()
        )
        self._grounding = grounding or GroundingStub(limits=self._limits)

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        width = int(arguments.get("width", DEFAULT_WIDTH))
        height = int(arguments.get("height", DEFAULT_HEIGHT))
        try:
            image, meta = self._capture.capture(
                width, height, monitor=arguments.get("monitor", "primary")
            )
        except VisionError as exc:
            return _failure(self.id, str(exc))
        capture_id = new_capture_id()
        output: dict[str, Any] = {
            "capture_id": capture_id,
            "backend": meta["backend"],
            "width": meta["width"],
            "height": meta["height"],
            "format": meta["format"],
            "size_bytes": meta["size_bytes"],
            "monitor": meta["monitor"],
            "monitor_count": meta["monitor_count"],
            "origin_x": meta["origin_x"],
            "origin_y": meta["origin_y"],
        }
        raw_path = arguments.get("output_path")
        if raw_path is not None:
            try:
                target = sanitize_output_path(str(raw_path))
            except VisionError as exc:
                return _failure(self.id, str(exc))
            if not target.is_absolute():
                return _failure(self.id, "output_path must be absolute")
            if not target.parent.exists():
                return _failure(
                    self.id,
                    "output directory does not exist; create it first through the file tools",
                )
            try:
                target.write_bytes(image)
            except OSError as exc:
                return _failure(self.id, f"cannot write output_path: {exc}")
            output["output_path"] = str(target)
        max_regions = arguments.get("max_regions")
        if max_regions is not None and (
            isinstance(max_regions, bool)
            or not isinstance(max_regions, int)
            or max_regions <= 0
        ):
            return _failure(self.id, "max_regions must be a positive integer")
        try:
            description = self._grounding.describe(
                capture_id,
                meta["width"],
                meta["height"],
                image=image,
                max_regions=max_regions,
            )
        except Exception as exc:  # grounding failure is an honest tool failure
            return _failure(self.id, f"grounding failed: {exc}")
        output["summary"] = description.summary
        output["regions"] = _region_payload(
            description,
            meta["width"],
            meta["height"],
            origin_x=meta["origin_x"],
            origin_y=meta["origin_y"],
        )
        output["truncated"] = description.truncated
        _ = context
        return ToolResult(request_id="", tool_id=self.id, success=True, output=output)


class VisionReadTool(BaseTool):
    """Capture the screen and extract readable text in one ask-gated call."""

    id = "vision.read"
    name = "Vision read"
    description = (
        "Capture the screen and read its text with local Windows OCR in one "
        "ASK-gated call (metadata + redacted text/lines, never pixels)."
    )
    version = "1.0.0"
    risk_level = ToolRisk.MEDIUM
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ()
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "monitor": {"type": "string"},
            "max_lines": {"type": "integer"},
        },
        "required": [],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "capture_id": {"type": "string"},
            "backend": {"type": "string"},
            "ocr_backend": {"type": "string"},
            "language": {"type": "string"},
            "text": {"type": "string"},
            "lines": {"type": "array"},
            "truncated": {"type": "boolean"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "monitor": {"type": "string"},
            "monitor_count": {"type": "integer"},
            "origin_x": {"type": "integer"},
            "origin_y": {"type": "integer"},
        },
        "required": [
            "capture_id",
            "backend",
            "ocr_backend",
            "language",
            "text",
            "lines",
            "truncated",
            "width",
            "height",
        ],
    }

    def __init__(
        self,
        limits: VisionLimits | None = None,
        capture: CaptureManager | None = None,
        ocr: OcrBackend | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._capture = capture or CaptureManager(
            limits=self._limits, backend=StubCaptureBackend()
        )
        self._ocr = ocr or StubOcr()

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        _ = context
        width = int(arguments.get("width", DEFAULT_WIDTH))
        height = int(arguments.get("height", DEFAULT_HEIGHT))
        max_lines = arguments.get("max_lines", 50)
        if (
            isinstance(max_lines, bool)
            or not isinstance(max_lines, int)
            or max_lines <= 0
        ):
            return _failure(self.id, "max_lines must be a positive integer")
        try:
            image, meta = self._capture.capture(
                width, height, monitor=arguments.get("monitor", "primary")
            )
        except VisionError as exc:
            return _failure(self.id, str(exc))
        try:
            result = self._ocr.recognize(
                image,
                max_lines=max_lines,
                max_chars=self._limits.max_description_chars,
            )
        except VisionError as exc:
            return _failure(self.id, f"OCR failed: {exc}")
        except Exception as exc:  # unexpected OCR failure is an honest tool failure
            return _failure(self.id, f"OCR failed: {exc}")
        origin_x = int(meta.get("origin_x", 0))
        origin_y = int(meta.get("origin_y", 0))
        lines: list[dict[str, Any]] = []
        for index, line in enumerate(result.lines):
            item = line.to_dict()
            item["index"] = index
            item["center_x"] = round((line.x + line.width / 2) * width) + origin_x
            item["center_y"] = round((line.y + line.height / 2) * height) + origin_y
            lines.append(item)
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "capture_id": new_capture_id(),
                "backend": meta["backend"],
                "ocr_backend": result.backend,
                "language": result.language,
                "text": result.text,
                "lines": lines,
                "truncated": result.truncated,
                "width": meta["width"],
                "height": meta["height"],
                "monitor": meta["monitor"],
                "monitor_count": meta["monitor_count"],
                "origin_x": origin_x,
                "origin_y": origin_y,
            },
        )


class VisionOcrTool(BaseTool):
    """Extract bounded, secret-redacted text from a stored BMP frame."""

    id = "vision.ocr"
    name = "Vision OCR"
    description = (
        "Extract on-screen text from a stored BMP frame using local Windows OCR "
        "(no network; text is secret-redacted and bounded)."
    )
    version = "1.0.0"
    risk_level = ToolRisk.SAFE
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ("capture_path",)
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "capture_path": {"type": "string"},
            "max_lines": {"type": "integer"},
        },
        "required": ["capture_path"],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "backend": {"type": "string"},
            "language": {"type": "string"},
            "text": {"type": "string"},
            "lines": {"type": "array"},
            "truncated": {"type": "boolean"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
        },
        "required": ["backend", "language", "text", "lines", "truncated"],
    }

    def __init__(
        self,
        limits: VisionLimits | None = None,
        ocr: OcrBackend | None = None,
    ) -> None:
        self._limits = limits or default_limits()
        self._ocr = ocr or StubOcr()

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        _ = context
        raw = arguments.get("capture_path")
        if not isinstance(raw, str) or not raw:
            return _failure(self.id, "capture_path must be a non-empty string")
        path = Path(raw)
        if path.suffix.lower() != ".bmp":
            return _failure(self.id, "capture_path must point at a .bmp file")
        max_lines = arguments.get("max_lines", 50)
        if (
            isinstance(max_lines, bool)
            or not isinstance(max_lines, int)
            or max_lines <= 0
        ):
            return _failure(self.id, "max_lines must be a positive integer")
        try:
            image = path.read_bytes()
        except OSError as exc:
            return _failure(self.id, f"cannot read capture_path: {exc}")
        if len(image) > self._limits.max_image_bytes:
            return _failure(
                self.id,
                f"frame is {len(image)} bytes, over the {self._limits.max_image_bytes}-byte limit",
            )
        try:
            width, height = parse_bmp_dimensions(image)
        except VisionError as exc:
            return _failure(self.id, str(exc))
        if width > self._limits.max_width or height > self._limits.max_height:
            return _failure(
                self.id,
                f"frame {width}x{height} exceeds "
                f"{self._limits.max_width}x{self._limits.max_height}",
            )
        try:
            result: OcrResult = self._ocr.recognize(
                image,
                max_lines=max_lines,
                max_chars=self._limits.max_description_chars,
            )
        except VisionError as exc:
            return _failure(self.id, f"OCR failed: {exc}")
        except Exception as exc:  # unexpected OCR failure is an honest tool failure
            return _failure(self.id, f"OCR failed: {exc}")
        lines: list[dict[str, Any]] = []
        for index, line in enumerate(result.lines):
            item = line.to_dict()
            item["index"] = index
            item["center_x"] = round((line.x + line.width / 2) * width)
            item["center_y"] = round((line.y + line.height / 2) * height)
            lines.append(item)
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "backend": result.backend,
                "language": result.language,
                "text": result.text,
                "lines": lines,
                "truncated": result.truncated,
                "width": width,
                "height": height,
            },
        )


class VisionCompareTool(BaseTool):
    """Compare two stored BMP frames; returns change metadata, never pixels."""

    id = "vision.compare"
    name = "Vision compare"
    description = (
        "Compare two BMP frames and report whether the screen changed, by how "
        "much, and where (aggregate metadata only)."
    )
    version = "1.0.0"
    risk_level = ToolRisk.SAFE
    category = ToolCategory.SYSTEM
    capabilities: tuple[str, ...] = ("observe",)
    PATH_ARGUMENTS: tuple[str, ...] = ("before_path", "after_path")
    input_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "before_path": {"type": "string"},
            "after_path": {"type": "string"},
            "pixel_threshold": {"type": "integer"},
            "max_regions": {"type": "integer"},
        },
        "required": ["before_path", "after_path"],
    }
    output_schema: dict[str, object] = {
        "type": "object",
        "properties": {
            "changed": {"type": "boolean"},
            "summary": {"type": "string"},
            "change_ratio": {"type": "number"},
            "changed_pixels": {"type": "integer"},
            "total_pixels": {"type": "integer"},
            "width": {"type": "integer"},
            "height": {"type": "integer"},
            "dimensions_changed": {"type": "boolean"},
            "regions": {"type": "array"},
        },
        "required": ["changed", "summary", "change_ratio", "regions"],
    }

    def __init__(self, limits: VisionLimits | None = None) -> None:
        self._limits = limits or default_limits()

    def _read_frame(self, raw: Any, context: ToolContext, field: str) -> bytes:
        if not isinstance(raw, str) or not raw.strip():
            raise VisionValidationError(f"{field} must be a non-empty string")
        path = Path(raw.strip())
        if not path.is_absolute():
            path = context.working_directory / path
        if path.suffix.lower() != ".bmp":
            raise VisionValidationError(f"{field} must point at a .bmp file")
        try:
            image = path.read_bytes()
        except OSError as exc:
            raise VisionValidationError(f"cannot read {field}: {exc}") from exc
        if len(image) > self._limits.max_image_bytes:
            raise VisionValidationError(
                f"{field} is {len(image)} bytes, over the "
                f"{self._limits.max_image_bytes}-byte limit"
            )
        return image

    def execute(self, arguments: dict[str, Any], context: ToolContext) -> ToolResult:
        pixel_threshold = arguments.get("pixel_threshold", 8)
        if isinstance(pixel_threshold, bool) or not isinstance(pixel_threshold, int):
            return _failure(self.id, "pixel_threshold must be an integer")
        max_regions = arguments.get("max_regions", 6)
        if isinstance(max_regions, bool) or not isinstance(max_regions, int):
            return _failure(self.id, "max_regions must be an integer")
        try:
            before = self._read_frame(arguments.get("before_path"), context, "before_path")
            after = self._read_frame(arguments.get("after_path"), context, "after_path")
            diff = compare_bmp_frames(
                before,
                after,
                pixel_threshold=pixel_threshold,
                max_regions=max_regions,
            )
        except VisionError as exc:
            return _failure(self.id, str(exc))
        except OSError as exc:
            return _failure(self.id, f"vision.compare failed: {exc}")
        return ToolResult(
            request_id="",
            tool_id=self.id,
            success=True,
            output={
                "changed": diff.changed,
                "summary": diff.summary,
                "change_ratio": round(diff.change_ratio, 6),
                "changed_pixels": diff.changed_pixels,
                "total_pixels": diff.total_pixels,
                "width": diff.width,
                "height": diff.height,
                "dimensions_changed": diff.dimensions_changed,
                "regions": [region.to_dict() for region in diff.regions],
            },
        )


def register_vision_tools(
    registry: ToolRegistry,
    *,
    limits: VisionLimits | None = None,
    capture: CaptureManager | None = None,
    grounding: GroundingStub | OllamaGrounding | None = None,
    ocr: OcrBackend | None = None,
) -> None:
    """Register Phase 8 vision tools into `registry` (duplicates raise).

    An injected capture manager is used as-is (the runtime passes one wired
    with the selected backend); omitted, the bounded stub backend is used.
    """
    registry.register(VisionCaptureTool(limits=limits, capture=capture))
    registry.register(VisionDescribeTool(limits=limits, grounding=grounding))
    registry.register(
        VisionLocateTool(limits=limits, capture=capture, grounding=grounding)
    )
    registry.register(VisionCompareTool(limits=limits))
    registry.register(VisionOcrTool(limits=limits, ocr=ocr))
    registry.register(VisionReadTool(limits=limits, capture=capture, ocr=ocr))
