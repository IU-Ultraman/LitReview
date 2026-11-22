"""Stage 0, protocol (R1, R2): protocol.md and criteria.md are locked before screening; every
later change is an amendment with a reason. Locking saves the screening tasks built from the
criteria; a new version changes their hashes, so earlier decisions and gates become stale."""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from litkit.schemas import ClassificationTask
from pydantic import BaseModel

from lit_review import classification as cl
from lit_review.core.config import Deviation
from lit_review.core.project import CRITERIA_TEMPLATE, Project, audit
from lit_review.stages.base import Action, StageState
from lit_review.store import append, load

VERSIONS = "protocol.jsonl"
STAGE_TASKS = {"abstract": "abstract-screening", "fulltext": "fulltext-screening"}


class ProtocolVersion(BaseModel):
    version: int
    protocol_sha256: str
    criteria_sha256: str
    protocol_text: str
    criteria_text: str
    task_hashes: dict[str, str]
    registration: str
    reason: str
    locked_at: str


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _texts(project: Project) -> tuple[str, str]:
    return ((project.protocol_dir / "protocol.md").read_text(), (project.protocol_dir / "criteria.md").read_text())


def build_tasks(project: Project, criteria: str) -> list[ClassificationTask]:
    """The screening tasks from criteria.md, with the reasons the settings require."""
    stages = {t: s for s, t in STAGE_TASKS.items()}
    return [t.model_copy(update={"reasons_required_for": getattr(project.config.stages, stages[t.task_id])
                                 .screening.require_reasons})
            for t in cl.screening_tasks(criteria)]


def versions(project: Project) -> list[ProtocolVersion]:
    return load(project.data / VERSIONS, ProtocolVersion)


def current(project: Project) -> ProtocolVersion | None:
    vs = versions(project)
    return vs[-1] if vs else None


def _check_criteria(tasks: list[ClassificationTask], criteria: str) -> None:
    if criteria.strip() == CRITERIA_TEMPLATE.strip():
        raise ValueError("protocol/criteria.md is still the template")
    t = tasks[0]
    if not t.instructions.strip():
        raise ValueError("criteria.md has no '## Question' text")
    if not any(c.kind == "inclusion" for c in t.criteria):
        raise ValueError("criteria.md has no '## Inclusion' criteria")


def _save(project: Project, reason: str) -> ProtocolVersion:
    protocol, criteria = _texts(project)
    tasks = build_tasks(project, criteria)
    _check_criteria(tasks, criteria)
    prev = current(project)
    hashes = {t.task_id: t.hash() for t in tasks}
    if prev and (prev.protocol_sha256, prev.criteria_sha256, prev.task_hashes) == (_sha(protocol), _sha(criteria), hashes):
        raise ValueError(f"nothing changed since protocol v{prev.version}")
    for t in tasks:
        cl.save_task(project.data, t)
    v = ProtocolVersion(version=prev.version + 1 if prev else 1, protocol_sha256=_sha(protocol),
                        criteria_sha256=_sha(criteria), protocol_text=protocol, criteria_text=criteria,
                        task_hashes=hashes, registration=project.config.protocol.registration, reason=reason,
                        locked_at=datetime.now(UTC).isoformat())
    append(project.data / VERSIONS, [v])
    audit(project, "protocol", version=v.version, reason=reason, task_hashes=hashes)
    return v


def lock(project: Project) -> ProtocolVersion:
    if current(project):
        raise ValueError("the protocol is already locked; use `litreview protocol amend --reason ...`")
    return _save(project, "initial version")


def amend(project: Project, reason: str) -> ProtocolVersion:
    if not current(project):
        raise ValueError("the protocol is not locked yet; use `litreview protocol lock`")
    if not reason.strip():
        raise ValueError("an amendment needs a reason")
    return _save(project, reason)


def changed_since_lock(project: Project) -> bool:
    """protocol.md, criteria.md or the settings behind the tasks differ from the locked version."""
    v = current(project)
    protocol, criteria = _texts(project)
    hashes = {t.task_id: t.hash() for t in build_tasks(project, criteria)}
    return (v.protocol_sha256, v.criteria_sha256, v.task_hashes) != (_sha(protocol), _sha(criteria), hashes)


def task(project: Project, stage: str) -> ClassificationTask:
    """The locked screening task of a stage ("abstract" or "fulltext")."""
    return cl.load_task(project.data, STAGE_TASKS[stage])


class ProtocolStage:
    name = "protocol"

    def state(self, project: Project) -> StageState:
        v = current(project)
        if v is None:
            return StageState("in-progress", "not locked", [
                Action("edit protocol/protocol.md and protocol/criteria.md"),
                Action("litreview protocol lock", "screening cannot start before the protocol is locked (R1)")])
        details = [f"v{x.version} {x.locked_at[:10]}: {x.reason}" for x in versions(project)]
        if changed_since_lock(project):
            return StageState("failed", f"protocol files or settings changed since v{v.version}",
                              [Action('litreview protocol amend --reason "..."', "record the change (R1)")], details=details)
        return StageState("done", f"v{v.version} locked {v.locked_at[:10]}", details=details)

    def deviations(self, project: Project) -> list[Deviation]:
        return []
