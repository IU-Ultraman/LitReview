"""The interface every stage module implements. A stage's state is derived from the project's
data each time; nothing about it is stored separately."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from lit_review.core.config import Deviation
from lit_review.core.project import Project

Status = Literal["blocked", "in-progress", "waiting-for-people", "failed", "done"]


@dataclass(frozen=True)
class Action:
    command: str  # a litreview command, or a step for a person (e.g. "edit protocol/criteria.md")
    why: str = ""


@dataclass
class StageState:
    status: Status
    message: str
    actions: list[Action] = field(default_factory=list)  # what moves the stage on, first = next
    waiting_for: list[str] = field(default_factory=list)  # e.g. sheets a reviewer has not returned
    details: list[str] = field(default_factory=list)  # lines shown under the stage by `status`


class Stage(Protocol):
    name: str

    def state(self, project: Project) -> StageState: ...

    def deviations(self, project: Project) -> list[Deviation]:
        """What this stage did or is set to do that is weaker than the defaults."""
        ...
