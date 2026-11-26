"""Critical appraisal (PRISMA 2020 item 11, PRISMA-ScR item 12; R13): two reviewers judge every
included study on every domain of the appraisal tool, independently; disagreements go to the
adjudicator. On for systematic reviews, optional for scoping reviews ([stages.appraisal]
enabled). The tool is protocol/appraisal_tool.md, one domain per row, its judgements from best
to worst:

    | Domain | Question | Judgements |
    | --- | --- | --- |
    | D1 Randomisation | Bias arising from the randomisation process? | low \\| some concerns \\| high |

A study's overall judgement is its worst domain (as RoB 2 and ROBINS-I do by default); the
reviewers record any other overall rule in the Methods.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from lit_review import preparation as prep
from lit_review.core.config import Deviation
from lit_review.core.judged import DualJudged, Item
from lit_review.core.project import Project
from lit_review.stages import extraction
from lit_review.stages.base import Action, StageState

TOOL_FILE = "appraisal_tool.md"
TEMPLATE = """# Appraisal tool: RoB 2 (randomised trials). Replace with the tool of the protocol
# (e.g. ROBINS-I, a JBI checklist); one domain per row, the judgements from best to worst.

| Domain | Question | Judgements |
| --- | --- | --- |
| D1 Randomisation | Bias arising from the randomisation process? | low \\| some concerns \\| high |
| D2 Deviations | Bias due to deviations from the intended interventions? | low \\| some concerns \\| high |
| D3 Missing data | Bias due to missing outcome data? | low \\| some concerns \\| high |
| D4 Measurement | Bias in measurement of the outcome? | low \\| some concerns \\| high |
| D5 Selection | Bias in selection of the reported result? | low \\| some concerns \\| high |
"""


@dataclass(frozen=True)
class Domain:
    name: str
    question: str
    judgements: tuple[str, ...]  # best to worst


def _cells(line: str) -> list[str]:
    parts, cur, i = [], "", 0
    s = line.strip().strip("|")
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s) and s[i + 1] == "|":
            cur += "|"
            i += 2
            continue
        if s[i] == "|":
            parts.append(cur.strip())
            cur = ""
        else:
            cur += s[i]
        i += 1
    return [*parts, cur.strip()]


def parse_table(text: str, columns: int) -> list[list[str]]:
    """The body rows of the first markdown table (header and rule skipped), `\\|` inside a cell."""
    rows = [_cells(x) for x in text.splitlines() if x.strip().startswith("|")]
    return [r for r in rows[2:] if len(r) >= columns and r[0]]


def tool(project: Project) -> list[Domain] | None:
    path = project.protocol_dir / TOOL_FILE
    if not path.exists():
        return None
    out = []
    for r in parse_table(path.read_text(encoding="utf-8"), 3):
        js = tuple(j.strip() for j in r[2].split("|") if j.strip())
        if len(js) < 2:
            raise ValueError(f"{TOOL_FILE}: domain {r[0]!r} needs at least two judgements")
        out.append(Domain(r[0], r[1], js))
    if not out:
        raise ValueError(f"{TOOL_FILE}: no domains (a markdown table: Domain | Question | Judgements)")
    return out


class AppraisalStage(DualJudged):
    name = "appraisal"
    command = "appraise"
    what = "appraisal tool"

    def ready(self, project: Project) -> StageState | None:
        if not project.config.appraisal_on():
            return StageState("done", "not part of this review (scoping review; [stages.appraisal] enabled = false)")
        if tool(project) is None:
            return StageState("in-progress", f"no protocol/{TOOL_FILE}",
                              [Action("litreview appraise export", f"the first time, writes a template to protocol/{TOOL_FILE}")])
        if not extraction.population(project):
            return StageState("blocked", "no included study yet")
        return None

    def export(self, project: Project) -> list[Path]:
        path = project.protocol_dir / TOOL_FILE
        if project.config.appraisal_on() and not path.exists():
            path.write_text(TEMPLATE, encoding="utf-8")
            raise ValueError(f"wrote a template (RoB 2) to protocol/{TOOL_FILE}: edit it to the protocol's tool, "
                             "then run this again")
        return super().export(project)

    def context(self, project: Project) -> str:
        t = tool(project) or []
        return "appraisal-" + hashlib.sha256(repr(t).encode()).hexdigest()[:12]

    def items(self, project: Project) -> list[Item]:
        papers = {p.paper_id: p for p in prep.papers(project.data)}
        rs = prep.retrievals(project.data)
        out = []
        for pid in extraction.population(project):
            r = rs.get(pid)
            text = project.rel(Path(r.main.path)) if r and r.main else ""
            out += [Item(pid, d.name, d.name, d.question, d.judgements, papers[pid].title, text)
                    for d in tool(project) or []]
        return out

    def table(self, project: Project) -> dict[str, dict[str, str | None]]:
        """study -> domain -> final judgement (None: not final yet), and "overall": the worst
        domain once every domain is final."""
        ds, finals = tool(project) or [], self.finals(project)
        out = {}
        for pid in extraction.population(project):
            row = {d.name: finals.get((pid, d.name)) for d in ds}
            done = [(d.judgements.index(row[d.name]) / (len(d.judgements) - 1), row[d.name])
                    for d in ds if row[d.name] is not None]
            row["overall"] = max(done)[1] if done and len(done) == len(ds) else None
            out[pid] = row
        return out

    def deviations(self, project: Project) -> list[Deviation]:
        return []
