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
    """The stages of this review, in order: a scoping review stops at charting (appraisal only
    when [stages.appraisal] enabled = true); a systematic review adds risk of bias, effect data
    and GRADE."""
    from lit_review.stages.appraisal import AppraisalStage
    from lit_review.stages.effects import CertaintyStage, EffectsStage
    cfg = project.config
    return [ProtocolStage(), IdentificationStage(), ScreeningStage("abstract"), RetrievalStage(),
            ScreeningStage("fulltext"), ExtractionStage(),
            *([AppraisalStage()] if cfg.appraisal_on() else []),
            *([EffectsStage(), CertaintyStage()] if cfg.review.type == "systematic" else [])]


KINDS = {"scoping": "scoping review (JBI, PRISMA-ScR)", "systematic": "systematic review (PRISMA 2020)"}
TITLES = {  # stage -> its name in this type of review: (scoping, systematic)
    "protocol": ("Protocol", "Protocol"),
    "identification": ("Searches", "Searches"),
    "abstract": ("Title and abstract screening", "Title and abstract screening"),
    "retrieval": ("Full-text retrieval", "Full-text retrieval"),
    "fulltext": ("Full-text screening", "Full-text screening"),
    "extraction": ("Data charting", "Data extraction"),
    "appraisal": ("Critical appraisal", "Risk of bias"),
    "effects": ("Effect data and meta-analysis", "Effect data and meta-analysis"),
    "certainty": ("Certainty of evidence (GRADE)", "Certainty of evidence (GRADE)"),
}


def title(project: Project, name: str) -> str:
    return TITLES[name][project.config.review.type == "systematic"]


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
    lines = [(f"{project.root.resolve().name} · {KINDS[cfg.review.type]} · reviewers: "
              f"{', '.join(cfg.review.reviewers) or '(none)'}")]
    labels = {name: f"{title(project, name)} [{name}]" for name, _ in st.states}
    width = max(map(len, labels.values()), default=0)
    for name, s in st.states:
        lines.append(f"{MARK[s.status]} {labels[name]:<{width}}  {s.message}")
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
