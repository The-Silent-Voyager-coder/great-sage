"""Desktop voice launcher tests (no COM, no real Desktop, no process)."""

from __future__ import annotations

from pathlib import Path

import pytest

from greatsage.exceptions import VoiceValidationError
from greatsage.voice.launcher import (
    build_launcher_script,
    install_desktop_shortcut,
    remove_desktop_shortcut,
)


def test_script_contains_voice_command_and_quotes() -> None:
    script = build_launcher_script(
        python="C:/Program Files/Python/python.exe",
        app_root="C:/GREATSAGE/app",
        config_path="C:/GREATSAGE/app/config/sage.yaml",
    )
    assert script.startswith("@echo off\r\n")
    assert '"C:/Program Files/Python/python.exe" -m greatsage chat --always-on' in script
    assert '--config "C:/GREATSAGE/app/config/sage.yaml"' in script
    assert 'cd /d "C:/GREATSAGE/app"' in script
    assert "pause" in script


def test_install_and_remove_shortcut(tmp_path: Path) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    result = install_desktop_shortcut(
        config_path=tmp_path / "sage.yaml",
        name="Great Sage Voice",
        desktop_dir=desktop,
        python="C:/Python/python.exe",
        app_root=tmp_path / "app",
    )
    target = Path(result["path"])
    assert result["installed"] is True
    assert target == desktop / "Great Sage Voice.cmd"
    assert target.is_file()
    assert "chat --always-on" in target.read_text(encoding="utf-8")

    removed = remove_desktop_shortcut(
        name="Great Sage Voice", desktop_dir=desktop
    )
    assert removed["removed"] is True
    assert not target.exists()
    assert remove_desktop_shortcut(
        name="Great Sage Voice", desktop_dir=desktop
    )["removed"] is False


def test_invalid_shortcut_name_rejected(tmp_path: Path) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    with pytest.raises(VoiceValidationError):
        install_desktop_shortcut(
            name="../escape",
            desktop_dir=desktop,
            python="C:/Python/python.exe",
            app_root=tmp_path,
        )


def test_action_launcher_uses_act_flag() -> None:
    script = build_launcher_script(
        python="C:/Python/python.exe",
        app_root="C:/GREATSAGE/app",
        act=True,
    )
    assert "chat --always-on --act" in script
    assert "chat --always-on --config" not in script


def test_install_action_shortcut(tmp_path: Path) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    result = install_desktop_shortcut(
        name="Great Sage Actions",
        desktop_dir=desktop,
        python="C:/Python/python.exe",
        app_root=tmp_path / "app",
        act=True,
    )
    target = Path(result["path"])
    assert result["act"] is True
    assert target == desktop / "Great Sage Actions.cmd"
    assert "chat --always-on --act" in target.read_text(encoding="utf-8")
