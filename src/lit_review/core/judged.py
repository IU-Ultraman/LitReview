"""Items two reviewers judge independently, with disagreements settled by the adjudicator: the
machinery the appraisal, effect-data and certainty stages share. A stage lists its items (what
is judged, the answers allowed); `export` sends each reviewer a sheet with the items they have
not had yet, `import_rows` stores the answers, `adjudicate` sends the disagreements, and
`results` gives every item's final value (the reviewers agree, or the adjudicator decided).

An item is identified by (unit, target): unit is a paper id (or "outcome:<name>"), target the
item within it. Answers given under another version of the stage's definition (its
`context`, e.g. the appraisal tool) do not count."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from lit_review.core import sheets
from lit_review.core.project import Project, audit
from lit_review.stages.base import Action, StageState
from lit_review.store import append, load

NR = "NR"


@dataclass(frozen=True)
class Item:
    unit: str  # paper id, or "outcome:<name>"
    target: str  # the item within the unit, e.g. "D1" or "mortality:events_int"
    label: str  # what is judged, as shown on the sheet (field column)
    question: str
    allowed: tuple[str, ...] = ()  # the answers allowed; () = a number (or NR)
    title: str = ""  # the unit's title on the sheet
    text: str = ""  # where to look (e.g. the full text's file)


class Judgment(BaseModel):
    stage: str
    unit: str
    target: str
    reviewer: str
    role: str  # reviewer | adjudicator
    value: str
    notes: str = ""
    sheet: str
    context: str  # the stage's definition version the item was judged under
    at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class Result:
    values: dict[str, str] = field(default_factory=dict)  # reviewer -> answer
    adjudicated: str | None = None

    def final(self, n_reviewers: int) -> str | None:
        if self.adjudicated is not None:
            return self.adjudicated
        given = set(self.values.values())
        return given.pop() if len(self.values) >= n_reviewers and len(given) == 1 else None

    def disputed(self, n_reviewers: int) -> bool:
        return self.adjudicated is None and len(self.values) >= n_reviewers and len(set(self.values.values())) > 1


def parse(value: str, item: Item) -> str:
    """A sheet answer in its canonical form; ValueError if not allowed."""
    v = " ".join(value.split())
    if item.allowed:
        match = next((a for a in item.allowed if a.casefold() == v.casefold()), None)
        if match is None:
            raise ValueError(f"{item.label}: write one of {', '.join(item.allowed)}")
        return match
    if v.upper() == NR:
        return NR
    try:
        float(v)
    except ValueError:
        raise ValueError(f"{item.label}: write a number, or NR if not reported") from None
    return v


class DualJudged:
    """Base of a stage whose items two reviewers judge independently."""

    name: str  # stage name, also the sheet and data folder name
    command: str  # the CLI command, e.g. "appraise"
    what: str  # e.g. "appraisal"

    # --- to define in a stage ----------------------------------------------------------

    def items(self, project: Project) -> list[Item]:
        raise NotImplementedError

    def context(self, project: Project) -> str:
        raise NotImplementedError

    def ready(self, project: Project) -> StageState | None:
        """A state when the stage cannot start yet (no definition, no population, off)."""
        return None

    # --- shared ------------------------------------------------------------------------

    def reviewers(self, project: Project) -> list[str]:
        return project.config.review.reviewers[:2]

    def _file(self, project: Project) -> Path:
        return project.data / self.name / "judgments.jsonl"

    def judgments(self, project: Project) -> list[Judgment]:
        ctx = self.context(project)
        return [j for j in load(self._file(project), Judgment) if j.context == ctx]

    def results(self, project: Project) -> dict[tuple[str, str], Result]:
        out: dict[tuple[str, str], Result] = defaultdict(Result)
        for j in self.judgments(project):
            r = out[(j.unit, j.target)]
            if j.role == "adjudicator":
                r.adjudicated = j.value
            else:
                r.values[j.reviewer] = j.value
        return dict(out)

    def finals(self, project: Project) -> dict[tuple[str, str], str]:
        n = len(self.reviewers(project))
        return {k: v for k, r in self.results(project).items() if (v := r.final(n)) is not None}

    def _sent(self, project: Project) -> set[tuple[str, str, str]]:
        """(reviewer, unit, target) already on a sheet of the current context."""
        ctx = self.context(project)
        return {(s.reviewer, p, t) for s in sheets.records(project, self.name)
                if s.sample_id == ctx for p, t in s.rows}

    def _row(self, item: Item, shown: str = "") -> dict:
        return {"paper_id": item.unit, "target_id": item.target, "title": item.title, "field": item.label,
                "description": item.question, "type": " | ".join(item.allowed) or "number or NR",
                "text": item.text, "shown": shown}

    def _write(self, project: Project, reviewer: str, role: str, items: list[Item], purpose: str,
               shown: dict | None = None) -> Path:
        n = sum(1 for s in sheets.records(project, self.name, include_withdrawn=True) if s.reviewer == reviewer) + 1
        rec = sheets.SheetRecord(sheet=f"{self.name}-{purpose}-{n:02d}-{reviewer}.csv", stage=self.name,
                                 purpose=purpose, reviewer=reviewer, role=role, blind=role == "reviewer",
                                 sample_id=self.context(project), rows=[(i.unit, i.target) for i in items])
        return sheets.write(project, rec, [self._row(i, (shown or {}).get((i.unit, i.target), "")) for i in items])

    def export(self, project: Project) -> list[Path]:
        """One sheet per reviewer with the items they have not had yet (blind: neither sees the
        other's answers)."""
        if (st := self.ready(project)) is not None:
            raise ValueError(st.message)
        if len(self.reviewers(project)) < 2:
            raise ValueError("set review.reviewers in review.toml (two people judge every item)")
        items, sent, paths = self.items(project), self._sent(project), []
        for rv in self.reviewers(project):
            mine = [i for i in items if (rv, i.unit, i.target) not in sent]
            if mine:
                paths.append(self._write(project, rv, "reviewer", mine, "judgment"))
        audit(project, f"{self.command} export", sheets=[p.name for p in paths])
        return paths

    def _disputed(self, project: Project) -> list[tuple[Item, Result]]:
        n, res = len(self.reviewers(project)), self.results(project)
        sent = {(p, t) for s in sheets.records(project, self.name) if s.role == "adjudicator"
                and s.sample_id == self.context(project) for p, t in s.rows}
        return [(i, res[(i.unit, i.target)]) for i in self.items(project)
                if (i.unit, i.target) in res and res[(i.unit, i.target)].disputed(n) and (i.unit, i.target) not in sent]

    def adjudicate(self, project: Project) -> Path | None:
        todo = self._disputed(project)
        if not todo:
            return None
        who = project.config.review.adjudicator
        if not who:
            raise ValueError("set review.adjudicator in review.toml")
        shown = {(i.unit, i.target): " | ".join(f"{k}: {v}" for k, v in r.values.items()) for i, r in todo}
        path = self._write(project, who, "adjudicator", [i for i, _ in todo], "adjudication", shown)
        audit(project, f"{self.command} adjudicate", sheet=path.name, rows=len(todo))
        return path

    def import_rows(self, project: Project, record: sheets.SheetRecord, rows: list[dict]) -> int:
        if record.sample_id != self.context(project):
            raise ValueError(f"{record.sheet}: made for an earlier version of the {self.what} definition")
        items = {(i.unit, i.target): i for i in self.items(project)}
        out, errors = [], []
        for n, row in enumerate(rows, start=2):
            item = items.get((row["paper_id"], row["target_id"]))
            try:
                if item is None:
                    raise ValueError("the item is no longer part of the review")
                out.append(Judgment(stage=self.name, unit=item.unit, target=item.target, reviewer=record.reviewer,
                                    role=record.role, value=parse(row["value"], item), notes=row.get("notes", ""),
                                    sheet=record.sheet, context=record.sample_id))
            except ValueError as e:
                errors.append(f"row {n}: {e}")
        if errors:
            raise ValueError(f"{record.sheet}:\n" + "\n".join(errors))
        append(self._file(project), out)
        audit(project, "import", stage=self.name, sheet=record.sheet, judgments=len(out))
        return len(out)

    def state(self, project: Project) -> StageState:
        if (st := self.ready(project)) is not None:
            return st
        items, n = self.items(project), len(self.reviewers(project))
        res, sent = self.results(project), self._sent(project)
        final = sum(1 for i in items if (r := res.get((i.unit, i.target))) and r.final(n) is not None)
        details = [f"{len(items):,} items; final {final:,}"]
        unsent = sum(1 for i in items for rv in self.reviewers(project) if (rv, i.unit, i.target) not in sent)
        if unsent:
            return StageState("in-progress", f"{unsent:,} items to send to the reviewers",
                              [Action(f"litreview {self.command} export")], details=details)
        if self._disputed(project):
            return StageState("in-progress", f"{len(self._disputed(project))} disagreements for the adjudicator",
                              [Action(f"litreview {self.command} adjudicate")], details=details)
        if final < len(items):
            waiting = sorted({s.sheet for s in sheets.records(project, self.name) if s.sample_id == self.context(project)
                              and not (project.inbox / s.sheet).exists()})
            return StageState("waiting-for-people", f"{len(items) - final:,} items wait for a person",
                              [Action("litreview import <filled sheet>")], waiting_for=waiting, details=details)
        return StageState("done", f"{len(items):,} items final", details=details)
