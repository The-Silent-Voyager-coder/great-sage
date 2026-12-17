"""Skills repository abstraction."""

from __future__ import annotations

import abc
import builtins
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from greatsage.skills.models import Skill


@dataclass(frozen=True)
class SkillRepositoryHealth:
    accessible: bool
    schema_valid: bool
    migrations_current: bool
    writable: bool
    schema_version: int
    detail: str
    database_path: str


@dataclass(frozen=True)
class SkillVersion:
    """Metadata for one saved definition version of a skill."""

    version: int
    created_at: str
    note: str


class SkillRepository(abc.ABC):
    @abc.abstractmethod
    def initialize(self) -> None: ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @abc.abstractmethod
    def add(self, skill: Skill) -> None: ...

    @abc.abstractmethod
    def update(self, skill: Skill, *, note: str = "") -> int:
        """Replace a stored skill and append a new version; return the version."""

    @abc.abstractmethod
    def get(self, skill_id: str) -> Skill | None: ...

    @abc.abstractmethod
    def get_by_name(self, name: str) -> Skill | None: ...

    @abc.abstractmethod
    def list(self) -> list[Skill]: ...

    @abc.abstractmethod
    def remove(self, skill_id: str) -> bool: ...

    @abc.abstractmethod
    def count(self) -> int: ...

    @abc.abstractmethod
    def list_versions(self, skill_id: str) -> builtins.list[SkillVersion]: ...

    @abc.abstractmethod
    def get_version(self, skill_id: str, version: int) -> Skill | None: ...

    @abc.abstractmethod
    def save_evaluation(self, report: Mapping[str, Any]) -> None: ...

    @abc.abstractmethod
    def list_evaluations(
        self, skill_id: str, limit: int = 20
    ) -> builtins.list[dict[str, Any]]: ...

    @abc.abstractmethod
    def health(self) -> SkillRepositoryHealth: ...
