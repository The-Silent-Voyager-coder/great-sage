"""Validation tests for code terminal inputs (offline, no runtime)."""

from __future__ import annotations

from pathlib import Path

import pytest

from greatsage.code.validation import (
    normalize_model_selector,
    normalize_prompt,
    normalize_provider_name,
    normalize_session_id,
    resolve_workspace,
)
from greatsage.exceptions import CodeValidationError


def test_model_selector_accepts_opencode_shape() -> None:
    assert normalize_model_selector(None) is None
    assert normalize_model_selector("   ") is None
    assert normalize_model_selector("  opencode/muse#high  ") == "opencode/muse#high"
    assert normalize_model_selector("bare-model") == "bare-model"


@pytest.mark.parametrize(
    "value",
    ["two words", "line\nbreak", "x" * 201, 123],
)
def test_model_selector_rejects_invalid_values(value: object) -> None:
    with pytest.raises(CodeValidationError):
        normalize_model_selector(value)


def test_provider_name_validation() -> None:
    assert normalize_provider_name(" opencode ") == "opencode"
    assert normalize_provider_name("opencode-fake_2") == "opencode-fake_2"
    for value in ("", "has space", "bad/slash", "x" * 65, None):
        with pytest.raises(CodeValidationError):
            normalize_provider_name(value)


def test_resolve_workspace_requires_existing_directory(tmp_path: Path) -> None:
    workspace = tmp_path / "project"
    workspace.mkdir()
    assert resolve_workspace(workspace) == workspace.resolve()
    assert resolve_workspace(str(workspace)) == workspace.resolve()

    missing = tmp_path / "missing"
    with pytest.raises(CodeValidationError, match="does not exist"):
        resolve_workspace(missing)

    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(CodeValidationError, match="not a directory"):
        resolve_workspace(file_path)


def test_resolve_workspace_relative_uses_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = tmp_path / "relative"
    workspace.mkdir()
    monkeypatch.chdir(tmp_path)
    assert resolve_workspace("relative") == workspace.resolve()


def test_prompt_normalization_and_bounds() -> None:
    assert normalize_prompt("  fix the tests  ") == "fix the tests"
    with pytest.raises(CodeValidationError, match="empty"):
        normalize_prompt("   ")
    with pytest.raises(CodeValidationError, match="at most"):
        normalize_prompt("x" * 16001)
    with pytest.raises(CodeValidationError, match="text"):
        normalize_prompt(123)


def test_session_id_pattern() -> None:
    assert normalize_session_id("code_abc123") == "code_abc123"
    assert normalize_session_id("code_a-b_c") == "code_a-b_c"
    for value in ("chat_abc", "code_", "code_a/b", "", None):
        with pytest.raises(CodeValidationError):
            normalize_session_id(value)
