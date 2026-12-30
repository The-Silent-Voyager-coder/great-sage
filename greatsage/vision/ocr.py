"""Bounded local OCR for stored screen frames.

Zero-cost and local-first: the default real backend uses Windows' built-in
OCR engine (Windows.Media.Ocr) through Windows PowerShell with an explicit
argv list and a hard timeout - no shell, no network, no model download, no
paid API. The stub backend is honest and unavailable; it never fabricates
text. ``GREATSAGE_VISION_OCR`` (``auto`` | ``stub`` | ``windows``) overrides
backend selection; tests pin ``stub`` for hermetic runs.

Recognized text is untrusted, secret-dense screen content: it is redacted
for high-confidence secret formats before it leaves the backend, capped in
line count and total characters, and never written to events or logs.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from greatsage.exceptions import (
    VisionError,
    VisionTimeoutError,
    VisionUnavailableError,
    VisionValidationError,
)
from greatsage.tools.redaction import redact_secrets
from greatsage.vision.capture import parse_bmp_dimensions

log = logging.getLogger("greatsage.vision.ocr")

MAX_OCR_LINES = 100
MAX_LINE_CHARS = 400
DEFAULT_TIMEOUT_SECONDS = 20.0

# Windows PowerShell cannot reliably decode UTF-8 scripts without a BOM, so
# this script is deliberately ASCII-only. The BMP path arrives as an argv
# parameter, never interpolated into the script text.
_WINDOWS_OCR_SCRIPT = r"""
param([Parameter(Mandatory=$true)][string]$Path)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$getFile = [Windows.Storage.StorageFile]::GetFileFromPathAsync($Path)
$file = Await $getFile ([Windows.Storage.StorageFile])
$open = $file.OpenAsync([Windows.Storage.FileAccessMode]::Read)
$stream = Await $open ([Windows.Storage.Streams.IRandomAccessStream])
try {
    $create = [Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)
    $decoder = Await $create ([Windows.Graphics.Imaging.BitmapDecoder])
    $getBitmap = $decoder.GetSoftwareBitmapAsync()
    $bitmap = Await $getBitmap ([Windows.Graphics.Imaging.SoftwareBitmap])
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    if ($null -eq $engine) {
        $language = New-Object Windows.Globalization.Language("en-US")
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
    }
    if ($null -eq $engine) { throw "no OCR engine is installed for the current language profile" }
    $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
    $lines = @()
    foreach ($line in $result.Lines) {
        $minX = [double]::MaxValue
        $minY = [double]::MaxValue
        $maxX = 0.0
        $maxY = 0.0
        foreach ($word in $line.Words) {
            $r = $word.BoundingRect
            if ($r.X -lt $minX) { $minX = $r.X }
            if ($r.Y -lt $minY) { $minY = $r.Y }
            if (($r.X + $r.Width) -gt $maxX) { $maxX = $r.X + $r.Width }
            if (($r.Y + $r.Height) -gt $maxY) { $maxY = $r.Y + $r.Height }
        }
        if ($maxX -lt $minX) { $maxX = $minX }
        if ($maxY -lt $minY) { $maxY = $minY }
        $lines += [pscustomobject][ordered]@{
            text = [string]$line.Text
            x = $minX
            y = $minY
            width = $maxX - $minX
            height = $maxY - $minY
        }
    }
    $out = [pscustomobject][ordered]@{
        width = [int]$bitmap.PixelWidth
        height = [int]$bitmap.PixelHeight
        language = [string]$engine.RecognizerLanguage.LanguageTag
        lines = $lines
    }
    $out | ConvertTo-Json -Depth 5 -Compress
} finally {
    try { $stream.Dispose() } catch {}
}
""".strip()


@dataclass(frozen=True)
class OcrLine:
    """One recognized text line with normalized 0..1 bounds."""

    text: str
    x: float
    y: float
    width: float
    height: float

    def validate(self) -> None:
        if not self.text:
            raise VisionValidationError("OCR line text must not be empty")
        for name, value in (
            ("x", self.x),
            ("y", self.y),
            ("width", self.width),
            ("height", self.height),
        ):
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise VisionValidationError(f"OCR line {name} must be in 0..1, got {value}")
        if self.width <= 0.0 or self.height <= 0.0:
            raise VisionValidationError("OCR line width/height must be positive")
        if self.x + self.width > 1.0 + 1e-6:
            raise VisionValidationError(
                f"OCR line extends past right edge: x+width={self.x + self.width}"
            )
        if self.y + self.height > 1.0 + 1e-6:
            raise VisionValidationError(
                f"OCR line extends past bottom edge: y+height={self.y + self.height}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }


@dataclass(frozen=True)
class OcrResult:
    """Bounded OCR output; text is redacted and metadata-only."""

    backend: str
    language: str
    text: str
    lines: tuple[OcrLine, ...]
    truncated: bool
    width: int
    height: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "language": self.language,
            "text": self.text,
            "lines": [line.to_dict() for line in self.lines],
            "truncated": self.truncated,
            "width": self.width,
            "height": self.height,
        }


def _clamp_unit(value: float) -> float:
    return round(min(1.0, max(0.0, value)), 4)


class OcrBackend(ABC):
    """Pluggable local OCR source."""

    name: str = "abstract"

    @abstractmethod
    def is_available(self) -> bool: ...

    @abstractmethod
    def recognize(
        self,
        image: bytes,
        *,
        max_lines: int = 50,
        max_chars: int = 4000,
    ) -> OcrResult: ...


class StubOcr(OcrBackend):
    """Honest unavailable OCR stub; never fabricates recognized text."""

    name = "stub"

    def is_available(self) -> bool:
        return False

    def recognize(
        self,
        image: bytes,
        *,
        max_lines: int = 50,
        max_chars: int = 4000,
    ) -> OcrResult:
        raise VisionUnavailableError(
            "OCR backend 'stub' is selected or no local OCR engine is available "
            "(Windows OCR requires Windows 10/11 with an installed OCR language)"
        )


class WindowsOcr(OcrBackend):
    """Windows built-in OCR via Windows.Media.Ocr in a bounded PowerShell call."""

    name = "windows"

    def __init__(
        self,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        powershell: str | None = None,
    ) -> None:
        self._timeout = (
            timeout_seconds if timeout_seconds > 0 else DEFAULT_TIMEOUT_SECONDS
        )
        self._powershell = powershell

    def _executable(self) -> str | None:
        if self._powershell:
            return self._powershell
        if sys.platform != "win32":
            return None
        return shutil.which("powershell.exe") or shutil.which("powershell")

    def is_available(self) -> bool:
        return self._executable() is not None

    def recognize(
        self,
        image: bytes,
        *,
        max_lines: int = 50,
        max_chars: int = 4000,
    ) -> OcrResult:
        executable = self._executable()
        if executable is None:
            raise VisionUnavailableError(
                "Windows OCR is unavailable (requires Windows PowerShell on Windows)"
            )
        if not image:
            raise VisionValidationError("OCR requires a non-empty BMP image")
        width, height = parse_bmp_dimensions(image)
        line_cap = max(1, min(int(max_lines), MAX_OCR_LINES))
        char_cap = max(64, int(max_chars))
        with tempfile.TemporaryDirectory(prefix="sage-ocr-") as tmp:
            tmp_dir = Path(tmp)
            script_path = tmp_dir / "ocr.ps1"
            image_path = tmp_dir / "frame.bmp"
            script_path.write_text(_WINDOWS_OCR_SCRIPT, encoding="ascii")
            image_path.write_bytes(image)
            try:
                completed = subprocess.run(
                    [
                        executable,
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-File",
                        str(script_path),
                        "-Path",
                        str(image_path),
                    ],
                    capture_output=True,
                    timeout=self._timeout,
                    check=False,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired as exc:
                raise VisionTimeoutError(
                    f"OCR exceeded {self._timeout}s"
                ) from exc
            except OSError as exc:
                raise VisionUnavailableError(f"OCR could not start: {exc}") from exc
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "").strip()
            detail = redact_secrets(detail) or ""
            raise VisionError(
                "OCR failed: " + (detail[:200] or f"exit code {completed.returncode}")
            )
        output = (completed.stdout or "").strip()
        if not output:
            raise VisionError("OCR returned no output")
        try:
            payload = json.loads(output.splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise VisionError("OCR returned malformed output") from exc
        if not isinstance(payload, dict):
            raise VisionError("OCR returned malformed output")
        raw_lines = payload.get("lines") or []
        if isinstance(raw_lines, dict):
            raw_lines = [raw_lines]
        if not isinstance(raw_lines, list):
            raw_lines = []
        raw_width = payload.get("width")
        raw_height = payload.get("height")
        out_width = (
            int(raw_width)
            if isinstance(raw_width, (int, float)) and int(raw_width) > 0
            else width
        )
        out_height = (
            int(raw_height)
            if isinstance(raw_height, (int, float)) and int(raw_height) > 0
            else height
        )
        language = str(payload.get("language") or "unknown")[:32]
        truncated = len(raw_lines) > line_cap
        kept: list[OcrLine] = []
        parts: list[str] = []
        used = 0
        for item in raw_lines[:line_cap]:
            if not isinstance(item, dict):
                continue
            raw_text = redact_secrets(str(item.get("text") or "")) or ""
            text = " ".join(raw_text.split()).strip()
            if not text:
                continue
            if len(text) > MAX_LINE_CHARS:
                text = text[:MAX_LINE_CHARS]
                truncated = True
            try:
                x = float(item.get("x", 0.0))
                y = float(item.get("y", 0.0))
                line_width = float(item.get("width", 0.0))
                line_height = float(item.get("height", 0.0))
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(value) for value in (x, y, line_width, line_height)):
                continue
            if line_width <= 0.0 or line_height <= 0.0:
                continue
            line = OcrLine(
                text=text,
                x=_clamp_unit(x / out_width),
                y=_clamp_unit(y / out_height),
                width=_clamp_unit(line_width / out_width),
                height=_clamp_unit(line_height / out_height),
            )
            if line.width <= 0.0 or line.height <= 0.0:
                continue
            try:
                line.validate()
            except VisionValidationError:
                continue
            separator = 1 if parts else 0
            if used + separator + len(text) > char_cap:
                truncated = True
                break
            kept.append(line)
            parts.append(text)
            used += separator + len(text)
        result = OcrResult(
            backend=self.name,
            language=language,
            text="\n".join(parts),
            lines=tuple(kept),
            truncated=truncated,
            width=out_width,
            height=out_height,
        )
        log.debug(
            "OCR recognized lines",
            extra={"component": "vision", "lines": len(result.lines)},
        )
        return result


def build_ocr_backend() -> OcrBackend:
    """Select OCR: real Windows OCR when possible, honest stub otherwise.

    `GREATSAGE_VISION_OCR` (`auto` | `stub` | `windows`) overrides the
    automatic choice; tests pin `stub` so no test invokes the OS OCR engine.
    """
    preference = os.environ.get("GREATSAGE_VISION_OCR", "auto").strip().lower()
    if preference == "stub":
        return StubOcr()
    windows = WindowsOcr()
    if preference == "windows":
        return windows
    if windows.is_available():
        return windows
    return StubOcr()
