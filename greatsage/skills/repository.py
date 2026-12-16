"""Skills repository abstraction."""

from __future__ import annotations

import abc
from dataclasses import dataclass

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


class SkillRepository(abc.ABC):
    @abc.abstractmethod
    def initialize(self) -> None: ...

    @abc.abstractmethod
    def close(self) -> None: ...

    @abc.abstractmethod
    def add(self, skill: Skill) -> None: ...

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
    def health(self) -> SkillRepositoryHealth: ...
