"""Systematic reviews only (PRISMA 2020 items 12-15, 20-22): effect data, meta-analysis and
certainty of evidence. The outcomes are protocol/outcomes.md, one per row:

    | Outcome | Measure | Design | Description |
    | --- | --- | --- | --- |
    | mortality | RR | rct | All-cause mortality at 30 days |

Measure: OR, RR, RD (events and totals per group), MD, SMD (means, SDs and numbers per group),
HR or ratio (a ratio and its 95% CI), difference (a difference and its 95% CI); see
lit_review.meta. Design (rct | observational) sets where GRADE starts (high | low).

- effects: two reviewers chart every outcome's data from every included study independently (NR
  when a study does not report the outcome); disagreements go to the adjudicator;
- certainty: two reviewers judge every outcome on the GRADE domains, independently; the
  certainty follows from the design, the downgrades and (observational evidence) the upgrades.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from lit_review import meta
from lit_review import preparation as prep
from lit_review.core.config import Deviation
from lit_review.core.judged import NR, DualJudged, Item
from lit_review.core.project import Project
from lit_review.stages import extraction
from lit_review.stages.appraisal import parse_table
from lit_review.stages.base import Action, StageState

OUTCOMES_FILE = "outcomes.md"
TEMPLATE = """# Outcomes for meta-analysis: one per row. Measure: OR, RR, RD, MD, SMD, HR, ratio or
# difference; design: rct or observational (where GRADE starts).

| Outcome | Measure | Design | Description |
| --- | --- | --- | --- |
| primary_outcome | RR | rct | Describe the outcome, its time point and how it was measured |
"""
LEVELS = ["very low", "low", "moderate", "high"]
DOWN = ("not serious", "serious", "very serious")
GRADE_DOWN = [("risk_of_bias", "Risk of bias across the studies (see the appraisal)"),
              ("inconsistency", "Unexplained heterogeneity of the results (I², overlap of CIs)"),
              ("indirectness", "Population, intervention, comparator or outcome differ from the question"),
              ("imprecision", "Wide confidence interval or few events / participants"),
              ("publication_bias", "Small-study effects or missing studies (funnel plot, Egger's test)")]
GRADE_UP = [("large_effect", "Large effect (observational evidence only)", ("no", "large", "very large")),
            ("dose_response", "Dose-response gradient (observational evidence only)", ("no", "yes")),
            ("confounding", "All plausible confounding would reduce the effect (observational only)", ("no", "yes"))]


@dataclass(frozen=True)
class Outcome:
    name: str
    measure: str
    design: str
    description: str


def outcomes(project: Project) -> list[Outcome] | None:
    path = project.protocol_dir / OUTCOMES_FILE
    if not path.exists():
        return None
    out = []
    for r in parse_table(path.read_text(encoding="utf-8"), 4):
        if r[1] not in meta.COLUMNS:
            raise ValueError(f"{OUTCOMES_FILE}: {r[0]}: measure {r[1]!r} is not one of {', '.join(meta.COLUMNS)}")
        if r[2] not in ("rct", "observational"):
            raise ValueError(f"{OUTCOMES_FILE}: {r[0]}: design must be rct or observational")
        out.append(Outcome(*r[:4]))
    if not out:
        raise ValueError(f"{OUTCOMES_FILE}: no outcomes (a markdown table: Outcome | Measure | Design | Description)")
    return out


def _hash(x) -> str:
    return hashlib.sha256(repr(x).encode()).hexdigest()[:12]


class _Systematic(DualJudged):
    def ready(self, project: Project) -> StageState | None:
        if project.config.review.type != "systematic":
            return StageState("done", "not part of a scoping review")
        if outcomes(project) is None:
            return StageState("in-progress", f"no protocol/{OUTCOMES_FILE}",
                              [Action(f"litreview {self.command} export",
                                      f"the first time, writes a template to protocol/{OUTCOMES_FILE}")])
        if not extraction.population(project):
            return StageState("blocked", "no included study yet")
        return None

    def export(self, project: Project) -> list[Path]:
        path = project.protocol_dir / OUTCOMES_FILE
        if project.config.review.type == "systematic" and not path.exists():
            path.write_text(TEMPLATE, encoding="utf-8")
            raise ValueError(f"wrote a template to protocol/{OUTCOMES_FILE}: list the outcomes, then run this again")
        return super().export(project)

    def deviations(self, project: Project) -> list[Deviation]:
        return []


class EffectsStage(_Systematic):
    name = "effects"
    command = "effects"
    what = "outcomes"

    def context(self, project: Project) -> str:
        return "effects-" + _hash(outcomes(project))

    def items(self, project: Project) -> list[Item]:
        papers, rs = {p.paper_id: p for p in prep.papers(project.data)}, prep.retrievals(project.data)
        out = []
        for pid in extraction.population(project):
            r = rs.get(pid)
            text = project.rel(Path(r.main.path)) if r and r.main else ""
            for o in outcomes(project) or []:
                out += [Item(pid, f"{o.name}:{c}", f"{o.name}: {c}",
                             f"{o.description} ({o.measure}; NR if the study does not report it)",
                             title=papers[pid].title, text=text) for c in meta.COLUMNS[o.measure]]
        return out


class CertaintyStage(_Systematic):
    name = "certainty"
    command = "certainty"
    what = "outcomes"

    def context(self, project: Project) -> str:
        return "certainty-" + _hash(outcomes(project))

    def items(self, project: Project) -> list[Item]:
        out = []
        for o in outcomes(project) or []:
            unit = f"outcome:{o.name}"
            out += [Item(unit, k, k, q, DOWN, title=o.description) for k, q in GRADE_DOWN]
            if o.design == "observational":
                out += [Item(unit, k, k, q, a, title=o.description) for k, q, a in GRADE_UP]
        return out


# --- analysis ----------------------------------------------------------------------------------


@dataclass
class Analysis:
    outcome: Outcome
    effects: list[meta.Effect] = field(default_factory=list)
    pooled: meta.Pooled | None = None
    egger: tuple[float, float] | None = None
    not_reported: list[str] = field(default_factory=list)  # studies that do not report the outcome
    awaiting: list[str] = field(default_factory=list)  # studies whose data are not final
    problems: dict[str, str] = field(default_factory=dict)  # study -> why no effect could be computed
    certainty: str | None = None  # GRADE level once every domain is final
    grade: dict[str, str] = field(default_factory=dict)


def certainty_level(design: str, grade: dict[str, str]) -> str:
    """GRADE: start high (rct) or low (observational); down 1 / 2 per serious / very serious
    domain; observational evidence up 1 / 2 for a (very) large effect and 1 each for a dose-
    response gradient and for confounding that would reduce the effect."""
    level = 3 if design == "rct" else 1
    level -= sum(DOWN.index(grade[k]) for k, _ in GRADE_DOWN)
    if design == "observational":
        level += {"no": 0, "large": 1, "very large": 2}[grade["large_effect"]]
        level += (grade["dose_response"] == "yes") + (grade["confounding"] == "yes")
    return LEVELS[max(0, min(3, level))]


def analyses(project: Project) -> list[Analysis]:
    os_ = outcomes(project) or []
    data, grade = EffectsStage().finals(project), CertaintyStage().finals(project)
    out = []
    for o in os_:
        a = Analysis(o)
        cols = meta.COLUMNS[o.measure]
        for pid in extraction.population(project):
            vals = {c: data.get((pid, f"{o.name}:{c}")) for c in cols}
            if any(v is None for v in vals.values()):
                a.awaiting.append(pid)
            elif any(v == NR for v in vals.values()):
                a.not_reported.append(pid)
            else:
                try:
                    a.effects.append(meta.effect(o.measure, {c: float(v) for c, v in vals.items()}, pid))
                except ValueError as e:
                    a.problems[pid] = str(e)
        if len(a.effects) >= 2:
            a.pooled = meta.pool(a.effects)
            a.egger = meta.egger(a.effects)
        keys = [k for k, _ in GRADE_DOWN] + ([k for k, *_ in GRADE_UP] if o.design == "observational" else [])
        a.grade = {k: grade[(f"outcome:{o.name}", k)] for k in keys if (f"outcome:{o.name}", k) in grade}
        if len(a.grade) == len(keys):
            a.certainty = certainty_level(o.design, a.grade)
        out.append(a)
    return out
