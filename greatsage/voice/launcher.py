"""Windows desktop launcher for the always-on voice loop.

The launcher is a plain ``.cmd`` file on the user's Desktop. Double-clicking
it starts ``greatsage chat --always-on`` in a console window, so the operator
can say the wake word and talk without opening a terminal first. With
``act=True`` it starts the action-mode loop (``--act``), where spoken requests
run through the agent and risky steps ask aloud for yes or no. It creates no
service, no scheduled task, and no hidden background process: closing the
window (or saying "exit") ends the session.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any

from greatsage.exceptions import VoiceValidationError

DEFAULT_SHORTCUT_NAME = "Great Sage Voice"
_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _quote(value: str) -> str:
    """Quote one Windows command-line argument."""
    return '"' + value.replace('"', '""') + '"'


def _launcher_title(name: str) -> str:
    return name.replace("&", "and").strip() or DEFAULT_SHORTCUT_NAME


def build_launcher_script(
    *,
    python: str,
    app_root: str | Path,
    config_path: str | Path | None = None,
    name: str = DEFAULT_SHORTCUT_NAME,
    act: bool = False,
) -> str:
    """Return the ``.cmd`` body for a hands-free voice session."""
    command = (
        f"{_quote(str(python))} -m greatsage chat --always-on"
    )
    if act:
        command += " --act"
    if config_path is not None:
        command += f" --config {_quote(str(config_path))}"
    lines = [
        "@echo off",
        f"title {_launcher_title(name)}",
        "color 0A",
        f"cd /d {_quote(str(app_root))}",
        command,
        "echo.",
        "pause",
    ]
    return "\r\n".join(lines) + "\r\n"


def desktop_directory() -> Path:
    """Best-effort Desktop path (OneDrive-redirected Desktops included)."""
    home = Path.home()
    candidates: list[Path] = []
    onedrive = os.environ.get("OneDrive")
    if onedrive:
        candidates.append(Path(onedrive) / "Desktop")
    candidates.append(home / "Desktop")
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[-1]


def _clean_name(name: str) -> str:
    cleaned = (name or "").strip() or DEFAULT_SHORTCUT_NAME
    if _INVALID_NAME.search(cleaned) or cleaned in {".", ".."}:
        raise VoiceValidationError(
            "shortcut name must not contain path separators or reserved characters"
        )
    return cleaned


def install_desktop_shortcut(
    *,
    config_path: str | Path | None = None,
    name: str = DEFAULT_SHORTCUT_NAME,
    desktop_dir: str | Path | None = None,
    python: str | None = None,
    app_root: str | Path | None = None,
    act: bool = False,
) -> dict[str, Any]:
    """Write ``<name>.cmd`` to the Desktop; returns a JSON-safe summary."""
    clean = _clean_name(name)
    desktop = Path(desktop_dir) if desktop_dir is not None else desktop_directory()
    if not desktop.is_dir():
        raise VoiceValidationError(f"desktop directory not found: {desktop}")
    root = (
        Path(app_root)
        if app_root is not None
        else Path(__file__).resolve().parents[2]
    )
    target = desktop / f"{clean}.cmd"
    script = build_launcher_script(
        python=python or sys.executable,
        app_root=root,
        config_path=config_path,
        name=clean,
        act=act,
    )
    target.write_bytes(script.encode("utf-8"))
    return {
        "installed": True,
        "path": str(target),
        "name": clean,
        "app_root": str(root),
        "config": str(config_path) if config_path is not None else None,
        "act": act,
    }


def remove_desktop_shortcut(
    *,
    name: str = DEFAULT_SHORTCUT_NAME,
    desktop_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Remove a previously installed launcher; missing files are not an error."""
    clean = _clean_name(name)
    desktop = Path(desktop_dir) if desktop_dir is not None else desktop_directory()
    target = desktop / f"{clean}.cmd"
    removed = False
    if target.is_file():
        target.unlink()
        removed = True
    return {"installed": False, "removed": removed, "path": str(target)}
