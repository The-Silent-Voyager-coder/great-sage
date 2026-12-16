"""Skills limits (compiled procedures)."""

from __future__ import annotations

MAX_SKILL_STEPS_DEFAULT = 12
MAX_SKILL_STEPS_CEILING = 25
MAX_SKILLS_DEFAULT = 200
MAX_SKILLS_CEILING = 500


def check_bounded(name: str, value: float | int, ceiling: float | int) -> None:
    if value > ceiling:
        raise ValueError(f"{name} value {value} exceeds ceiling {ceiling} (at most {ceiling})")
