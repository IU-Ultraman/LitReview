"""Stages 2 and 4, screening on titles/abstracts and on full texts (R4-R8, R10). One class, two
instances. Each runs the same parts in order:

1. calibration: rounds of papers both reviewers screen blind; disagreements are resolved; the
   gate opens when the latest round reaches the kappa and agreement thresholds (R4, R5);
2. validation: the AI and the reviewers screen a new set; the AI is scored against the human
   consensus (R7);
3. run: the AI screens every record with the validated classifier only; people judge records as
   the human policy says (R6); disagreements go to the adjudicator; final decisions follow.
"""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from litkit.classification import Classifier
from litkit.review import finalize_classification
from litkit.schemas import Classification, FinalClassification, HumanJudgment, Paper, Provenance
from pydantic import BaseModel, Field

from lit_review import classification as cl
from lit_review import preparation as prep
from lit_review import review
from lit_review.core import gates, policy, sampling, sheets
from lit_review.core.agreement import kappa_text
from lit_review.core.config import Deviation
from lit_review.core.config import ScreeningStage as Settings
from lit_review.core.project import Project, audit
from lit_review.stages import protocol
from lit_review.stages.base import Action, StageState
from lit_review.stages.identification import first_round
from lit_review.store import append, load, write

PIPELINE = gates.PIPELINE


class AIRun(BaseModel):
    run_id: str
    kind: Literal["validation", "full"]
    signature: str  # the classifier: strategy, or its own `signature` (models, prompt version)
    task_hash: str
    n: int
    forced: bool = False  # run without a passed gate (a deviation)
    at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class Assignment(BaseModel):
    """A person asked to judge an AI decision in the full run."""

    decision_id: str
    paper_id: str
    reviewer: str
    reason: Literal["policy", "audit"]
    blind: bool
    sheet: str


def signature(classifier: Classifier, stage: str) -> str:
    """What screened a stage: its own signature (strategy, prompt version, models) or its strategy."""
    if hasattr(classifier, "signature_for"):
        return classifier.signature_for(stage)
    return getattr(classifier, "signature", None) or classifier.strategy


def _describe(d: Classification) -> str:
    out = f"{', '.join(d.labels)} (confidence {d.confidence}) {'; '.join(d.failed_criteria)} {d.rationale}"
    return " ".join([out.strip(), *(f'"{e.text}"' for e in d.evidence)])


def _fmt(a) -> str:
    return f"{kappa_text(a)}, agreement {a.agreement:.0%}, n {a.n}"


def _people_decision(paper: str, task, humans: list[HumanJudgment], adj: HumanJudgment | None,
                     run_id: str) -> Classification | None:
    """The people's decision on a paper no AI screened (every record was in calibration), in the
    form LitKit finalizes: the adjudicated label, or the label the reviewers agree on."""
    if adj is not None:
        label = gates.label(adj)
    elif len({gates.label(h) for h in humans}) == 1:
        label = gates.label(humans[0])
    else:
        return None
    reasons = sorted({c for h in ([adj] if adj else humans) for c in (h.failed_criteria or [])})
    return Classification(decision_id=f"{cl.PEOPLE}:{task.hash()}:{paper}", paper_id=paper, document_id=None,
                          task_id=task.task_id, task_hash=task.hash(), labels=[label],
                          failed_criteria=reasons if label == "exclude" else [],
                          provenance=Provenance(producer="people (calibration)", run_id=run_id))


class ScreeningStage:
    def __init__(self, name: Literal["abstract", "fulltext"]):
        self.name = name
        self.task_id = protocol.STAGE_TASKS[name]

    # --- data ------------------------------------------------------------------

    def settings(self, project: Project) -> Settings:
        return getattr(project.config.stages, self.name)

    def _file(self, project: Project, name: str) -> Path:
        return project.data / "screening" / self.name / name

    def ai_runs(self, project: Project) -> list[AIRun]:
        return load(self._file(project, "ai_runs.jsonl"), AIRun)

    def assignments(self, project: Project) -> list[Assignment]:
        """People asked to judge AI decisions (not on a withdrawn sheet)."""
        sent = {s.sheet for s in sheets.records(project, self.name)}
        return [a for a in load(self._file(project, "assignments.jsonl"), Assignment) if a.sheet in sent]

    def population(self, project: Project) -> list[str]:
        """Papers this stage screens: every record (abstract), or the abstract includes with a
        parsed full text (full text)."""
        if self.name == "abstract":
            return [p.paper_id for p in prep.papers(project.data)]
        included = cl.with_label(project.data, protocol.STAGE_TASKS["abstract"], "include")
        return sorted(included & set(prep.fulltext_documents(project.data)))

    def judgments(self, project: Project) -> list[HumanJudgment]:
        return [h for h in load(project.data / review.JUDGMENTS, HumanJudgment) if gates.ext(h).get("stage") == self.name]

    def samples(self, project: Project, kind: str | None = None, current: bool = True) -> list[sampling.Sample]:
        h = protocol.task(project, self.name).hash() if current else None
        return sampling.samples(project, self.name, kind, h)

    def decisions(self, project: Project) -> dict[str, Classification]:
        return {d.paper_id: d for d in cl.decisions(project.data, self.task_id)}

    # --- gates -----------------------------------------------------------------

    def calibration(self, project: Project) -> gates.CalibrationGate:
        return gates.calibration_gate(self.samples(project, "calibration"), self.judgments(project),
                                      self.settings(project).calibration)

    def validation(self, project: Project, cal: gates.CalibrationGate | None = None) -> gates.ValidationGate:
        cal = cal or self.calibration(project)
        h = protocol.task(project, self.name).hash()
        runs = [r for r in self.ai_runs(project) if r.kind == "validation" and r.task_hash == h]
        last = runs[-1] if runs else None
        return gates.validation_gate(cal.rounds, self.samples(project, "validation"), self.judgments(project),
                                     self.decisions(project), last.run_id if last else None,
                                     last.signature if last else None, self.settings(project).validation,
                                     protocol.task(project, self.name).abstain_label or "unsure")

    # --- sheets ----------------------------------------------------------------

    def _row(self, project: Project, paper: Paper, target: Classification | None = None, show: str = "") -> dict:
        if self.name == "abstract":
            text = paper.abstract or ""
        else:
            r = prep.retrievals(project.data).get(paper.paper_id)
            text = project.rel(Path(r.main.path)) if r and r.main else ""
        return {"paper_id": paper.paper_id, "target_id": target.decision_id if target else "", "title": paper.title,
                "authors": "; ".join(paper.authors), "year": paper.year or "", "journal": paper.journal or "",
                "doi": paper.doi or "", "text": text, "shown": show}

    def _sample_sheets(self, project: Project, sample: sampling.Sample) -> list[Path]:
        papers = {p.paper_id: p for p in prep.papers(project.data)}
        ds = self.decisions(project)
        paths = []
        for reviewer, ids in sample.assignments.items():
            rec = sheets.SheetRecord(sheet=f"{sample.sample_id}-{reviewer}.csv", stage=self.name, purpose=sample.kind,
                                     reviewer=reviewer, role="reviewer", blind=sample.blind,
                                     sample_id=sample.sample_id, rows=[(p, None) for p in ids])
            rows = [self._row(project, papers[p], show="" if sample.blind or p not in ds else _describe(ds[p]))
                    for p in ids]
            paths.append(sheets.write(project, rec, rows))
        return paths

    def _check_ready(self, project: Project) -> None:
        if protocol.current(project) is None or protocol.changed_since_lock(project):
            raise ValueError("lock or amend the protocol first (`litreview status`)")
        if len(project.config.review.reviewers) < 2:
            raise ValueError("set review.reviewers in review.toml (at least two people)")

    def _given(self, project: Project, given: dict[str, str], used: set[str]) -> list[str]:
        """The papers of a given sample (paper_id -> reviewer or ""), checked."""
        pop = set(self.population(project))
        if bad := sorted(p for p in given if p not in pop):
            raise ValueError(f"not in the {self.name} population: {', '.join(bad[:10])}")
        if bad := sorted(set(given) & used):
            raise ValueError(f"already in another sample: {', '.join(bad[:10])}")
        if bad := sorted({r for r in given.values() if r and r not in project.config.review.reviewers}):
            raise ValueError(f"not a reviewer in review.toml: {', '.join(bad)}")
        return sorted(given)

    def new_calibration_round(self, project: Project, given: dict[str, str] | None = None) -> list[Path]:
        """Draws the next round (or takes the given papers) and writes one sheet per reviewer."""
        self._check_ready(project)
        cal = self.calibration(project)
        if cal.rounds and not cal.rounds[-1].complete:
            raise ValueError(f"round {cal.rounds[-1].round} is not finished: import its filled sheets, or withdraw "
                             f"it (`litreview calibrate withdraw {self.name}`)")
        cfg, reviewers = self.settings(project).calibration, project.config.review.reviewers
        used = {p for s in sampling.samples(project, self.name) for p in s.paper_ids}
        n = len(self.samples(project, "calibration")) + 1
        sid = f"{self.name}-calibration-{len(sampling.samples(project, self.name, 'calibration', include_withdrawn=True)) + 1}"
        ids = (self._given(project, given, used) if given is not None
               else sampling.draw(self.population(project), used, cfg.round_size, project.config.review.seed, sid))
        if not ids:
            raise ValueError("no papers left to draw")
        sample = sampling.Sample(sample_id=sid, stage=self.name, kind="calibration", round=n,
                                 task_hash=protocol.task(project, self.name).hash(), seed=project.config.review.seed,
                                 blind=cfg.blind, assignments={r: ids for r in reviewers}, given=given is not None)
        sampling.save_sample(project, sample)
        audit(project, "calibrate new", stage=self.name, sample=sid, papers=len(ids), given=given is not None)
        return self._sample_sheets(project, sample)

    def withdraw(self, project: Project, kind: Literal["calibration", "validation"]) -> str:
        """Withdraws the latest calibration round or the validation set while it is unfinished
        (e.g. drawn by mistake): it no longer counts, its papers can be drawn again, its sheets move
        to sheets/withdrawn/ and can no longer be imported. The sample stays on record. Returns its id."""
        self._check_ready(project)
        rounds = self.calibration(project).rounds if kind == "calibration" else self.validation(project).rounds
        what = "calibration round" if kind == "calibration" else "validation set"
        if not rounds or rounds[-1].complete:
            raise ValueError(f"no unfinished {what} to withdraw")
        sid = rounds[-1].sample_id
        moved = sheets.withdraw(project, sid, f"unfinished {what} withdrawn")
        audit(project, f"{'calibrate' if kind == 'calibration' else 'validate'} withdraw", stage=self.name, sample=sid, sheets_moved=moved)
        return sid

    def new_validation_set(self, project: Project, given: dict[str, str] | None = None,
                           force: bool = False) -> list[Path]:
        """Draws the validation set (or takes the given papers); needs a passed calibration unless
        forced (a deviation)."""
        self._check_ready(project)
        cal = self.calibration(project)
        if not cal.passed and not force:
            raise ValueError("calibration has not passed: " + "; ".join(cal.reasons)
                             + " (or --force, reported as a deviation)")
        if vals := self.samples(project, "validation"):
            sid = vals[-1].sample_id
            if not all(r.complete for r in self.validation(project, cal).rounds):
                raise ValueError(f"there is already a validation set ({sid}), not finished yet: import its filled "
                                 f"sheets, or withdraw it (`litreview validate withdraw {self.name}`)")
            raise ValueError(f"there is already a validation set ({sid}), finished by the reviewers; one is enough. "
                             f"Next: the AI screens it (`litreview validate run-ai {self.name}`)")
        cfg, reviewers, seed = self.settings(project).validation, project.config.review.reviewers, project.config.review.seed
        used = {p for s in sampling.samples(project, self.name) for p in s.paper_ids}
        sid = f"{self.name}-validation-{len(sampling.samples(project, self.name, 'validation', include_withdrawn=True)) + 1}"
        ids = (self._given(project, given, used) if given is not None
               else sampling.draw(self.population(project), used, cfg.size, seed, sid))
        if cfg.reviewers_per_paper == 2:
            assignments = {r: ids for r in reviewers}
        elif given and all(given.values()):  # the team said who screens which paper
            assignments = {r: sorted(p for p in ids if given[p] == r) for r in reviewers}
        else:
            assignments = sampling.split(ids, reviewers, seed, sid, first_round(project))
        sample = sampling.Sample(sample_id=sid, stage=self.name, kind="validation", round=1,
                                 task_hash=protocol.task(project, self.name).hash(), seed=seed, blind=cfg.blind,
                                 assignments=assignments, given=given is not None, forced=not cal.passed)
        sampling.save_sample(project, sample)
        audit(project, "validate new", stage=self.name, sample=sid, papers=len(ids), given=given is not None,
              force=not cal.passed, gate_problems=cal.reasons)
        return self._sample_sheets(project, sample)

    # --- AI runs ---------------------------------------------------------------

    def run_validation_ai(self, project: Project, classifier: Classifier, *, run_id: str) -> AIRun:
        """The AI screens every calibration and validation paper again, with this classifier."""
        vals = self.samples(project, "validation")
        if not vals:
            raise ValueError("draw the validation set first (`litreview validate new`)")
        ids = {p for s in [*self.samples(project, "calibration"), *vals] for p in s.paper_ids}
        res = cl.classify_papers(project.data, self.task_id, classifier, run_id=run_id, paper_ids=ids, redo=True)
        run = AIRun(run_id=run_id, kind="validation", signature=signature(classifier, self.name),
                    task_hash=protocol.task(project, self.name).hash(), n=len(res.outputs))
        append(self._file(project, "ai_runs.jsonl"), [run])
        self.write_finals(project)
        audit(project, "validate run-ai", stage=self.name, run_id=run_id, signature=run.signature,
              decisions=len(res.outputs), failures=len(res.failures))
        return run

    def gate_problems(self, project: Project, classifier: Classifier) -> list[str]:
        cal = self.calibration(project)
        val = self.validation(project, cal)
        nxt = {"the AI has not screened the validation set":
               f'first run "AI screens the validation set" (litreview validate run-ai {self.name})',
               "no validation set yet": f'first draw one: "New validation set" (litreview validate new {self.name})'}
        required = self.settings(project).validation.required
        out = [f"calibration: {r}" for r in cal.reasons] + [f"validation: {r}" + (f": {nxt[r]}" if r in nxt else "")
                                                            for r in (val.reasons if required else [])]
        if val.passed and val.signature != signature(classifier, self.name):
            out.append(f"the classifier {signature(classifier, self.name)!r} is not the validated one ({val.signature!r})")
        return out

    def run(self, project: Project, classifier: Classifier, *, run_id: str, force: bool = False) -> AIRun:
        """The AI screens every paper of the stage without a current decision. Refuses unless
        both gates passed for this task version and classifier (R7); force runs anyway and is
        reported as a deviation."""
        self._check_ready(project)
        problems = self.gate_problems(project, classifier)
        if problems and not force:
            raise ValueError("the gates have not passed:\n  " + "\n  ".join(problems))
        res = cl.classify_papers(project.data, self.task_id, classifier, run_id=run_id,
                                 paper_ids=set(self.population(project)))
        run = AIRun(run_id=run_id, kind="full", signature=signature(classifier, self.name),
                    task_hash=protocol.task(project, self.name).hash(), n=len(res.outputs), forced=bool(problems))
        append(self._file(project, "ai_runs.jsonl"), [run])
        audit(project, "screen run", stage=self.name, run_id=run_id, signature=run.signature,
              decisions=len(res.outputs), failures=len(res.failures), force=bool(problems), problems=problems)
        self.write_finals(project)
        return run

    # --- full run: people ------------------------------------------------------

    def _sample_papers(self, project: Project) -> set[str]:
        return {p for s in self.samples(project) for p in s.paper_ids}

    def _audited(self, project: Project, d: Classification) -> bool:
        cfg = self.settings(project).screening
        if cfg.human_policy != "ai_plus_uncertain" or d.labels != ["exclude"] \
                or policy.routed(d, protocol.task(project, self.name), cfg):
            return False
        h = hashlib.sha256(f"{project.config.review.seed}:{d.decision_id}".encode()).digest()
        return int.from_bytes(h[:8]) / 2**64 < cfg.audit_fraction

    def _run_decisions(self, project: Project) -> list[Classification]:
        """Current decisions on papers of the full run (not calibration or validation papers)."""
        skip, pop = self._sample_papers(project), set(self.population(project))
        return [d for p, d in sorted(self.decisions(project).items()) if p in pop and p not in skip]

    def _to_assign(self, project: Project) -> list[tuple[Classification, str, int]]:
        """(decision, reason, people still to assign) for the full run."""
        task, cfg = protocol.task(project, self.name), self.settings(project).screening
        have: dict[str, int] = {}
        for a in self.assignments(project):
            have[a.decision_id] = have.get(a.decision_id, 0) + 1
        out = []
        for d in self._run_decisions(project):
            need = policy.people_needed(d, task, cfg)
            reason = "policy"
            if not need and self._audited(project, d):
                need, reason = 1, "audit"
            if need > have.get(d.decision_id, 0):
                out.append((d, reason, need - have.get(d.decision_id, 0)))
        return out

    def export(self, project: Project) -> list[Path]:
        """Sheets for the people the policy asks for, one per reviewer and kind (blind or not)."""
        todo = self._to_assign(project)
        if not todo:
            return []
        cfg, reviewers, seed = self.settings(project).screening, project.config.review.reviewers, project.config.review.seed
        batch = len({s.sheet.split("-")[2] for s in sheets.records(project, self.name, include_withdrawn=True)
                     if s.purpose in ("screening", "audit")}) + 1
        salt = f"{self.name}-screening-{batch}"
        picks: list[tuple[Classification, str, str]] = []  # (decision, reviewer, reason)
        single = [(d, r) for d, r, n in todo if n == 1 and cfg.human_policy != "dual_human"]
        split = sampling.split([d.paper_id for d, _ in single], reviewers, seed, salt, first_round(project))
        owner = {p: r for r, ps in split.items() for p in ps}
        picks += [(d, owner[d.paper_id], reason) for d, reason in single]
        if cfg.human_policy == "dual_human":
            assigned = {(a.decision_id, a.reviewer) for a in self.assignments(project)}
            picks += [(d, r, reason) for d, reason, _ in todo for r in reviewers[:2] if (d.decision_id, r) not in assigned]
        papers = {p.paper_id: p for p in prep.papers(project.data)}
        paths, new = [], []
        for reviewer in reviewers:
            for blind in (True, False):
                mine = [(d, reason) for d, r, reason in picks if r == reviewer and policy.blind(cfg, reason) == blind]
                if not mine:
                    continue
                kind = "audit" if all(reason == "audit" for _, reason in mine) else "screening"
                name = f"{self.name}-{kind}-{batch:02d}-{'blind' if blind else 'ai'}-{reviewer}.csv"
                rec = sheets.SheetRecord(sheet=name, stage=self.name, purpose=kind, reviewer=reviewer, role="reviewer",
                                         blind=blind, rows=[(d.paper_id, d.decision_id) for d, _ in mine])
                rows = [self._row(project, papers[d.paper_id], d, "" if blind else _describe(d)) for d, _ in mine]
                paths.append(sheets.write(project, rec, rows))
                new += [Assignment(decision_id=d.decision_id, paper_id=d.paper_id, reviewer=reviewer, reason=reason,
                                   blind=blind, sheet=name) for d, reason in mine]
        append(self._file(project, "assignments.jsonl"), new)
        audit(project, "screen export", stage=self.name, sheets=[p.name for p in paths], rows=len(new))
        return paths

    # --- adjudication ----------------------------------------------------------

    def _to_adjudicate(self, project: Project) -> list[tuple[str, Classification | None, str]]:
        """(paper_id, AI decision or None for calibration/validation papers, what to show)."""
        out = []
        cal = self.calibration(project)
        rounds = [*cal.rounds, *self.validation(project, cal).rounds]
        for r in rounds:
            for p in r.unresolved:
                shown = " | ".join(f"{rv}: {labels[p]}" for rv, labels in r.reviewer_labels.items() if p in labels)
                out.append((p, None, shown))
        cfg, by_target = self.settings(project).screening, review.judgments_by_target(project.data)
        task = protocol.task(project, self.name)
        for d in self._run_decisions(project):
            humans, adj = by_target.get(d.decision_id, ([], None))
            need = max(policy.people_needed(d, task, cfg), 1 if self._audited(project, d) else 0)
            if adj is None and humans and len(humans) >= need and policy.needs_adjudication(d, humans, cfg):
                shown = " | ".join([f"AI: {_describe(d)}",
                                    *(f"{h.reviewer}: {gates.label(h)} {'; '.join(h.failed_criteria)} {h.notes}".strip()
                                      for h in humans)])
                out.append((d.paper_id, d, shown))
        on_sheets = {row for s in sheets.records(project, self.name) if s.purpose == "adjudication" for row in s.rows}
        return [x for x in out if (x[0], x[1].decision_id if x[1] else None) not in on_sheets]

    def adjudicate(self, project: Project) -> Path | None:
        """A sheet for the adjudicator with every disagreement not yet sent (R5)."""
        items = self._to_adjudicate(project)
        if not items:
            return None
        who = project.config.review.adjudicator
        if not who:
            raise ValueError("set review.adjudicator in review.toml")
        n = sum(s.purpose == "adjudication" for s in sheets.records(project, self.name, include_withdrawn=True)) + 1
        rec = sheets.SheetRecord(sheet=f"{self.name}-adjudication-{n:02d}.csv", stage=self.name, purpose="adjudication",
                                 reviewer=who, role="adjudicator", blind=False,
                                 rows=[(p, d.decision_id if d else None) for p, d, _ in items])
        papers = {p.paper_id: p for p in prep.papers(project.data)}
        path = sheets.write(project, rec, [self._row(project, papers[p], d, shown) for p, d, shown in items])
        audit(project, "adjudicate", stage=self.name, sheet=path.name, rows=len(items))
        return path

    # --- import ----------------------------------------------------------------

    def import_rows(self, project: Project, record: sheets.SheetRecord, rows: list[dict]) -> int:
        """Stores the filled rows as HumanJudgments. Raises ValueError naming every bad row."""
        task, cfg = protocol.task(project, self.name), self.settings(project).screening
        h = task.hash()
        all_decisions = {d.decision_id: d for d in load(project.data / cl.decisions_file(self.task_id), Classification)}
        sample_of = {p: s for s in self.samples(project) for p in s.paper_ids}
        out, errors = [], []
        for n, row in enumerate(rows, start=2):
            decision = row["decision"].strip().lower()
            fc = sheets.criteria_list(row["failed_criteria"])
            target = row["target_id"] or None
            problems = []
            if decision not in task.labels or decision == task.abstain_label:
                problems.append(f"decision {decision!r} is not one of {[x for x in task.labels if x != task.abstain_label]}")
            if unknown := task.unknown_criteria(fc):
                problems.append(f"unknown criteria {unknown}")
            if decision in cfg.require_reasons and not fc:
                problems.append(f"a {decision} decision needs failed_criteria (e.g. E1)")
            if target and (target not in all_decisions or all_decisions[target].task_hash != h):
                problems.append("the AI decision is from an earlier protocol version")
            sid = record.sample_id or (None if target else getattr(sample_of.get(row["paper_id"]), "sample_id", None))
            if not target and sid is None:
                problems.append("the paper is not in a calibration or validation set of this protocol version")
            if problems:
                errors += [f"row {n}: {p}" for p in problems]
                continue
            action = None
            if target:
                action = "accept" if [decision] == all_decisions[target].labels else "correct"
            out.append(HumanJudgment(
                reviewer=record.reviewer, purpose="correction" if target else "evaluation",
                subject_kind="classification", paper_id=row["paper_id"], subject_key=task.task_id, context_hash=h,
                target_id=target, action=action, value=decision, failed_criteria=fc,
                saw_model_output=not record.blind, notes=row["notes"],
                extensions={PIPELINE: {"role": record.role, "stage": self.name, "sheet": record.sheet,
                                       "sample_id": sid, "confidence": row["confidence"].strip()}}))
        if errors:
            raise ValueError(f"{record.sheet}:\n" + "\n".join(errors))
        append(project.data / review.JUDGMENTS, out)
        audit(project, "import", stage=self.name, sheet=record.sheet, judgments=len(out))
        self.write_finals(project)
        return len(out)

    # --- final decisions -------------------------------------------------------

    def finals(self, project: Project, run_id: str = "finalize") -> list[FinalClassification]:
        """Final decision for every paper of the stage (its population) whose current AI decision
        no longer waits for a person. Decisions on papers outside the population (e.g. full texts
        of abstract excludes) do not count."""
        task, cfg = protocol.task(project, self.name), self.settings(project).screening
        by_sample = {}
        for s in self.samples(project):
            for p, (humans, adj) in gates.sample_judgments(s, self.judgments(project)).items():
                if all(r in humans for r in s.reviewers_of(p)):
                    by_sample[p] = (list(humans.values()), adj)
        sample_papers, by_target, out = self._sample_papers(project), review.judgments_by_target(project.data), []
        pop = set(self.population(project))
        for p, d in sorted(self.decisions(project).items()):
            if p not in pop:
                continue
            if p in sample_papers:
                if p not in by_sample:
                    continue
                humans, adj = by_sample[p]
            else:
                humans, adj = by_target.get(d.decision_id, ([], None))
                need = max(policy.people_needed(d, task, cfg), 1 if self._audited(project, d) else 0)
                if adj is None and (len(humans) < need or policy.needs_adjudication(d, humans, cfg)):
                    continue
            if f := finalize_classification(d, humans, adj, task, 0.0, run_id):
                out.append(f)
        if self.all_drawn(project):  # no AI run is needed: the papers without one rest on people alone
            decided = {f.paper_id for f in out}
            for p in sorted(pop - decided):
                d = _people_decision(p, task, *by_sample[p], run_id) if p in by_sample else None
                if d is not None and (f := finalize_classification(d, *by_sample[p], task, 0.0, run_id)):
                    out.append(f)
        return out

    def all_drawn(self, project: Project) -> bool:
        """Every record of the stage has been drawn into a sample (a review smaller than the
        calibration rounds): its two reviewers' decisions, adjudicated, are final; no AI run."""
        pop = set(self.population(project))
        return bool(pop) and not pop - self._sample_papers(project)

    def write_finals(self, project: Project) -> list[FinalClassification]:
        fs = self.finals(project)
        write(project.data / cl.final_file(self.task_id), fs)
        return fs

    # --- state -----------------------------------------------------------------

    def _open_sheets(self, project: Project, sample_id: str | None = None, purposes: tuple = ()) -> list[str]:
        judged: dict[str, set] = {}
        for h in self.judgments(project):
            judged.setdefault(gates.ext(h).get("sheet"), set()).add((h.paper_id, h.target_id))
        out = []
        for s in sheets.records(project, self.name):
            if (sample_id and s.sample_id != sample_id) or (purposes and s.purpose not in purposes):
                continue
            if any(row not in judged.get(s.sheet, set()) for row in s.rows):
                out.append(project.rel(project.outbox / s.sheet))
        return out

    def _waiting_on_round(self, project: Project, r: gates.RoundResult, what: str) -> StageState:
        if any(r.missing.values()):
            open_ = self._open_sheets(project, r.sample_id)
            who = ", ".join(f"{k} ({v})" for k, v in r.missing.items() if v)
            return StageState("waiting-for-people", f"{what}: waiting for {who}",
                              [Action("litreview import <filled sheet>", "put the returned sheet in sheets/inbox/")],
                              waiting_for=open_)
        open_ = self._open_sheets(project, purposes=("adjudication",))
        if open_:
            return StageState("waiting-for-people", f"{what}: {len(r.unresolved)} disagreements with the adjudicator",
                              [Action("litreview import <filled sheet>")], waiting_for=open_)
        return StageState("in-progress", f"{what}: {len(r.unresolved)} disagreements to resolve (R5)",
                          [Action(f"litreview adjudicate {self.name}")])

    def state(self, project: Project) -> StageState:
        v = protocol.current(project)
        if v is None or protocol.changed_since_lock(project):
            return StageState("blocked", "the protocol is not locked (or changed since)")
        if not self.population(project):
            return StageState("blocked", "no records yet" if self.name == "abstract"
                              else "no abstract includes with a parsed full text yet")
        if len(project.config.review.reviewers) < 2:
            return StageState("failed", "fewer than two reviewers", [Action("set review.reviewers in review.toml")])
        cal = self.calibration(project)
        details = self._final_lines(project)
        for r in cal.rounds:
            pairs = "; ".join(_fmt(a) for a in r.pairs.values()) or "waiting"
            verdict = "" if not r.complete else (" — " + ("; ".join(r.failed) if r.failed else "passed"))
            details.append(f"calibration round {r.round}: {pairs}{verdict}")
        if not cal.passed:
            new = Action(f"litreview calibrate new {self.name}", "draw the next calibration round")
            if not cal.rounds:
                return StageState("in-progress", "calibration not started", [new], details=details)
            last = cal.rounds[-1]
            if not last.complete:
                st = self._waiting_on_round(project, last, f"calibration round {last.round}")
                st.details = details
                st.actions.append(Action(f"litreview calibrate withdraw {self.name}",
                                         "or withdraw the round, if it was drawn by mistake"))
                return st
            pop = self.population(project)
            if self.all_drawn(project) and len({f.paper_id for f in self.finals(project)}) == len(pop):
                details.append("calibration: " + "; ".join(cal.reasons))
                return StageState("done", f"{len(pop):,} records final: every record was screened by both reviewers "
                                  "in calibration (no records left for the AI)", details=details)
            failed = cal.below_threshold
            status = "failed" if failed else "in-progress"
            return StageState(status, "calibration: " + "; ".join(cal.reasons),
                              [Action("discuss the disagreements; amend the protocol if the criteria change"), new]
                              if status == "failed" else [new], details=details)
        val = self.validation(project, cal)
        for r in val.rounds:
            if r.pairs:
                details.append("validation, reviewers: " + "; ".join(_fmt(a) for a in r.pairs.values()))
        if val.ai:
            details.append(f"validation, AI vs consensus: {_fmt(val.ai)}, sensitivity {val.ai.sensitivity:.2f}, "
                           f"specificity {val.ai.specificity:.2f} ({val.signature})")
        if not val.passed and not self.settings(project).validation.required:  # optional: never blocks
            if val.rounds and not all(r.complete for r in val.rounds):
                details.append("validation (optional): waiting for its sheets")
            elif val.rounds and val.ai is None:
                details.append("validation (optional): labelled; the AI has not screened it "
                               f"(litreview validate run-ai {self.name})")
            elif val.rounds:
                details.append("validation (optional): " + "; ".join(val.reasons))
        elif not val.passed:
            if not val.rounds:
                return StageState("in-progress", "calibration passed; validation not started",
                                  [Action(f"litreview validate new {self.name}")], details=details)
            if not all(r.complete for r in val.rounds):
                st = self._waiting_on_round(project, val.rounds[-1], "validation")
                st.details = details
                st.actions.append(Action(f"litreview validate withdraw {self.name}",
                                         "or withdraw the set, if it was drawn by mistake"))
                return st
            run_ai = Action(f"litreview validate run-ai {self.name}", "the AI screens the validation papers")
            if val.ai is None:
                return StageState("in-progress", "validation labelled; the AI has not screened it", [run_ai],
                                  details=details)
            return StageState("failed", "validation: " + "; ".join(val.reasons),
                              [Action("change the classifier or its prompt (implementations.classifier)"), run_ai],
                              details=details)
        ds, pop = self.decisions(project), self.population(project)
        missing = [p for p in pop if p not in ds]
        if missing:
            return StageState("in-progress", f"gates passed; {len(missing):,} records without an AI decision",
                              [Action(f"litreview screen run {self.name}")], details=details)
        if self._to_assign(project):
            return StageState("in-progress", f"{len(self._to_assign(project)):,} AI decisions need people",
                              [Action(f"litreview screen export {self.name}")], details=details)
        open_ = self._open_sheets(project, purposes=("screening", "audit"))
        if open_:
            return StageState("waiting-for-people", "screening sheets out", [Action("litreview import <filled sheet>")],
                              waiting_for=open_, details=details)
        if self._to_adjudicate(project):
            return StageState("in-progress", "disagreements to adjudicate", [Action(f"litreview adjudicate {self.name}")],
                              details=details)
        open_ = self._open_sheets(project, purposes=("adjudication",))
        if open_:
            return StageState("waiting-for-people", "adjudication sheet out", [Action("litreview import <filled sheet>")],
                              waiting_for=open_, details=details)
        fs = self.finals(project)
        if len(fs) < len(pop):
            return StageState("in-progress", f"{len(pop) - len(fs):,} records not final", details=details)
        return StageState("done", f"{len(fs):,} records final", details=details)

    def _final_lines(self, project: Project) -> list[str]:
        fs = self.finals(project)
        if not fs:
            return []
        counts: dict[str, int] = {}
        for f in fs:
            counts[f.labels[0]] = counts.get(f.labels[0], 0) + 1
            counts[f.basis] = counts.get(f.basis, 0) + 1
        out = [f"final {len(fs):,} of {len(self.population(project)):,}: "
               + ", ".join(f"{k} {v:,}" for k, v in sorted(counts.items()))]
        if low := self.low_confidence(project):
            out.append(f"{len(low):,} final decisions rest on a low-confidence human judgment (team to decide)")
        return out

    def deviations(self, project: Project) -> list[Deviation]:
        out = [Deviation(f"{self.name}: screen run {r.run_id}", "forced", "gates passed", "R7",
                         "run without passed calibration / validation gates")
               for r in self.ai_runs(project) if r.forced]
        if protocol.current(project) is None:
            return out
        out += [Deviation(f"{self.name}: {s.sample_id}", "papers given by the team", "random draw",
                          "R4" if s.kind == "calibration" else "R7", "not a random sample")
                for s in self.samples(project) if s.given]
        out += [Deviation(f"{self.name}: {s.sample_id}", "drawn before calibration passed", "calibration passed",
                          "R4", "validation set drawn with --force") for s in self.samples(project) if s.forced]
        outside = sorted(set(self.decisions(project)) - set(self.population(project)))
        if outside and self.name == "fulltext":
            out.append(Deviation(f"{self.name}: decisions outside the stage", f"{len(outside)} papers",
                                 "abstract includes only", "R14",
                                 "screened at full text although the abstract stage excluded them; not counted"))
        return out

    def low_confidence(self, project: Project) -> list[str]:
        """Papers whose final decision rests on a person who gave low confidence."""
        js = {h.judgment_id: h for h in self.judgments(project)}
        return sorted({f.paper_id for f in self.finals(project) for j in f.source_judgment_ids
                       if j in js and gates.ext(js[j]).get("confidence") == "low"})
