"""Input validation for the interactive code terminal.

Workspace, model, provider, session, and prompt validation stays provider- and
UI-independent so the CLI flags and slash commands share one contract.
Security decisions are not made here; paths and permissions are still checked
by the delegation layer on every run.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from greatsage.code.sessions import SESSION_ID_PATTERN
from greatsage.exceptions import CodeValidationError

MAX_PROMPT_CHARS = 16000
MAX_MODEL_CHARS = 200
_PROVIDER_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def normalize_model_selector(value: Any) -> str | None:
    """Validate an optional `provider/model#variant` model selector."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise CodeValidationError("model selector must be text")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_MODEL_CHARS:
        raise CodeValidationError(
            f"model selector must be at most {MAX_MODEL_CHARS} characters"
        )
    if any(ch.isspace() or ord(ch) < 32 for ch in cleaned):
        raise CodeValidationError(
            "model selector must not contain spaces or control characters"
        )
    return cleaned


def normalize_provider_name(value: Any) -> str:
    """Validate a provider id (registry membership is checked separately)."""
    if not isinstance(value, str):
        raise CodeValidationError("provider name must be text")
    cleaned = value.strip()
    if not _PROVIDER_PATTERN.fullmatch(cleaned):
        raise CodeValidationError(
            "provider name must be 1-64 letters, digits, '_' or '-'"
        )
    return cleaned


def resolve_workspace(value: Any, *, fallback: Path | None = None) -> Path:
    """Resolve and validate an existing workspace directory."""
    if value is None or (isinstance(value, str) and not value.strip()):
        candidate = fallback if fallback is not None else Path.cwd()
    elif isinstance(value, (str, Path)):
        raw = str(value).strip()
        if not raw:
            candidate = fallback if fallback is not None else Path.cwd()
        else:
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = Path.cwd() / candidate
    else:
        raise CodeValidationError("workspace must be a path")
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise CodeValidationError(f"workspace cannot be resolved: {exc}") from exc
    if not resolved.exists():
        raise CodeValidationError(f"workspace does not exist: {resolved}")
    if not resolved.is_dir():
        raise CodeValidationError(f"workspace is not a directory: {resolved}")
    return resolved


def normalize_prompt(value: Any) -> str:
    """Validate one user prompt for a delegated coding task."""
    if not isinstance(value, str):
        raise CodeValidationError("prompt must be text")
    cleaned = value.strip()
    if not cleaned:
        raise CodeValidationError("prompt must not be empty")
    if len(cleaned) > MAX_PROMPT_CHARS:
        raise CodeValidationError(
            f"prompt must be at most {MAX_PROMPT_CHARS} characters"
        )
    return cleaned


def normalize_session_id(value: Any) -> str:
    """Validate a local code-session id."""
    if not isinstance(value, str):
        raise CodeValidationError("session id must be text")
    cleaned = value.strip()
    if not SESSION_ID_PATTERN.fullmatch(cleaned):
        raise CodeValidationError("invalid code session id")
    return cleaned
