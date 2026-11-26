"""The stages of a review in order, their states, the deviations, and the next step."""
from __future__ import annotations

from dataclasses import dataclass

from lit_review.core.config import Deviation, deviations
from lit_review.core.project import Project
from lit_review.stages.base import Action, Stage, StageState
from lit_review.stages.extraction import ExtractionStage
from lit_review.stages.identification import IdentificationStage
from lit_review.stages.protocol import ProtocolStage
from lit_review.stages.retrieval import RetrievalStage
from lit_review.stages.screening import ScreeningStage


def stages(project: Project) -> list[Stage]:
    """Every stage in order; appraisal reports itself as not part of a scoping review that does
    not appraise, effects and certainty as not part of a scoping review."""
    from lit_review.stages.appraisal import AppraisalStage
    from lit_review.stages.effects import CertaintyStage, EffectsStage
    return [ProtocolStage(), IdentificationStage(), ScreeningStage("abstract"), RetrievalStage(),
            ScreeningStage("fulltext"), ExtractionStage(), AppraisalStage(), EffectsStage(), CertaintyStage()]


def stage(project: Project, name: str) -> Stage:
    for s in stages(project):
        if s.name == name:
            return s
    raise KeyError(f"unknown stage {name!r}")


@dataclass
class Status:
    states: list[tuple[str, StageState]]
    deviations: list[Deviation]

    @property
    def next(self) -> Action | None:
        for _, st in self.states:
            if st.status != "done" and st.actions:
                return st.actions[0]
        return None


def status(project: Project) -> Status:
    ss = stages(project)
    states = [(s.name, s.state(project)) for s in ss]
    devs = deviations(project.config) + [d for s in ss for d in s.deviations(project)]
    return Status(states, devs)


MARK = {"done": "✔", "in-progress": "▶", "waiting-for-people": "…", "failed": "✘", "blocked": "·"}


def render(project: Project, st: Status) -> str:
    cfg = project.config
    lines = [f"{project.root.resolve().name} · {cfg.review.type} · reviewers: {', '.join(cfg.review.reviewers) or '(none)'}"]
    for name, s in st.states:
        lines.append(f"{MARK[s.status]} {name:<15} {s.message}")
        lines += [f"      {d}" for d in s.details]
        lines += [f"      waiting for: {w}" for w in s.waiting_for]
        if s.status != "done":
            lines += [f"      → {a.command}" + (f"   ({a.why})" if a.why else "") for a in s.actions]
    if st.deviations:
        lines.append("deviations from the defaults (justify in the Methods or fix):")
        lines += [f"  {d.requirement} {d.setting} = {d.value!r} (default {d.default!r})" + (f": {d.note}" if d.note else "")
                  for d in st.deviations]
    nxt = st.next
    lines.append(f"next: {nxt.command}" if nxt else "next: nothing to do")
    return "\n".join(lines)
