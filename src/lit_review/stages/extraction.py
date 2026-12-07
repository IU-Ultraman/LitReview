"""Extraction (charting, R11-R12): the form from protocol/extraction_form.md, a pilot in which
the reviewers and the AI extract the same few papers, the AI run on every included study, and a
person checking every AI record (or a sample, a deviation). Corrections go to the adjudicator
when `adjudicate_corrections` is on. The final values are data/extraction/table.csv.

Values on sheets are text: `NR` = not reported; a list is `a; b`; a boolean is yes / no. Two
values agree when they are equal after normalising case, spaces and list order. A free-text
field only has to agree on reported vs not reported: its wording is checked by the reviewer."""
from __future__ import annotations

import csv
import hashlib
import re
from collections import defaultdict
from pathlib import Path

from litkit.extraction import FormExtractor
from litkit.results import StepResult
from litkit.schemas import (
    ExtractionField,
    ExtractionForm,
    ExtractionRecord,
    FinalResult,
    HumanJudgment,
    Provenance,
)
from pydantic import BaseModel

from lit_review import extraction as ex
from lit_review import preparation as prep
from lit_review import review
from lit_review.core import sampling, sheets
from lit_review.core.config import Deviation
from lit_review.core.project import Project, audit, audit_entries
from lit_review.stages import protocol
from lit_review.stages.base import Action, StageState
from lit_review.stages.screening import ScreeningStage
from lit_review.store import append, load, write

PIPELINE = "lit-review"
FORM_FILE = "extraction_form.md"
FORM_ID = "extraction"
TABLE = "extraction/table.csv"
FINAL = "extraction/final.jsonl"
NR = "NR"
NR_WORDS = {"", "nr", "[nr]", "not reported", "none reported"}
TYPES = {"text", "number", "boolean", "category", "list"}

FORM_TEMPLATE = """# Extraction form

One row per field. Type: text | number | boolean | category: a \\| b | list | list: a \\| b
(`\\|` separates the allowed values inside the table). Confirm it with `litreview form confirm`.

| Field | Type | Description |
| --- | --- | --- |
| study_design | category: rct \\| cohort \\| case-control \\| other | Overall design of the study |
| country | list | Countries where the data were collected |
| sample_size | number | Number of participants analysed |
| aim | text | The study aim, as stated by the authors |
"""

# --- the form ------------------------------------------------------------------------


def parse_form(text: str) -> list[ExtractionField]:
    """Fields from the markdown table(s): | name | type | description |. Rows whose first cell
    is 'Field' or a rule are headers. Raises ValueError naming every bad row."""
    fields, errors = [], []
    for n, line in enumerate(text.splitlines(), start=1):
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]
        if len(cells) < 3 or cells[0].lower() == "field" or set(cells[0]) <= set("-: "):
            continue
        name, typ, desc = cells[0].strip("`"), cells[1], cells[2]
        kind, _, cats = typ.partition(":")
        kind = kind.strip().lower()
        if kind not in TYPES:
            errors.append(f"line {n}: type {typ!r} is not one of {sorted(TYPES)}")
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            errors.append(f"line {n}: field name {name!r}: letters, digits, _ . - only")
            continue
        categories = [c.strip() for c in cats.split("|") if c.strip()]
        if kind == "category" and not categories:
            errors.append(f"line {n}: a category field needs its values, e.g. category: a | b")
            continue
        fields.append(ExtractionField(name=name, description=desc, type=kind, categories=categories, required=True))
    if errors:
        raise ValueError(f"{FORM_FILE}:\n" + "\n".join(errors))
    if not fields:
        raise ValueError(f"{FORM_FILE} has no fields")
    return fields


def form(project: Project) -> ExtractionForm | None:
    """The confirmed form, if any."""
    path = project.data / ex.FORM
    return ExtractionForm.model_validate_json(path.read_text()) if path.exists() else None


def form_hash(f: ExtractionForm) -> str:
    return f"{f.form_id}-v{f.version}"


def form_changed(project: Project) -> bool:
    f, path = form(project), project.protocol_dir / FORM_FILE
    return f is not None and path.exists() and parse_form(path.read_text()) != f.fields


def confirm(project: Project) -> ExtractionForm:
    """Confirms protocol/extraction_form.md; a changed form becomes a new version (its pilot and
    AI records start again)."""
    path = project.protocol_dir / FORM_FILE
    if not path.exists():
        path.write_text(FORM_TEMPLATE)
        raise FileNotFoundError(f"wrote a template to {project.rel(path)}; edit it, then confirm again")
    fields, old = parse_form(path.read_text()), form(project)
    if old is not None and old.fields == fields:
        return old
    new = ExtractionForm(form_id=FORM_ID, version=old.version + 1 if old else 1, status="confirmed", fields=fields)
    (project.data / ex.FORM).parent.mkdir(parents=True, exist_ok=True)
    (project.data / ex.FORM).write_text(new.model_dump_json(indent=2))
    audit(project, "form-confirm", version=new.version, fields=len(fields))
    return new


# --- values ------------------------------------------------------------------------


def show(v) -> str:
    """A value as written on a sheet."""
    if v is None:
        return NR
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, list):
        return "; ".join(str(x) for x in v)
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def parse_value(text: str, f: ExtractionField):
    """A sheet's text as a value of the field (None = not reported). Raises ValueError."""
    t = " ".join(text.split())
    if t.lower() in NR_WORDS:
        return None
    if f.type == "number":
        try:
            return float(t)
        except ValueError:
            raise ValueError(f"{f.name}: {t!r} is not a number (or NR)") from None
    if f.type == "boolean":
        if t.lower() not in ("yes", "no", "true", "false"):
            raise ValueError(f"{f.name}: write yes, no or NR")
        return t.lower() in ("yes", "true")
    if f.type == "list":
        items = [x.strip() for x in re.split(r"[;\n]", t) if x.strip()]
        if f.categories and (bad := [x for x in items if x not in f.categories]):
            raise ValueError(f"{f.name}: {bad} not in {f.categories}")
        return items
    if f.type == "category" and t not in f.categories:
        raise ValueError(f"{f.name}: {t!r} not in {f.categories}")
    return t


def _norm(v, f: ExtractionField):
    if v is None or (isinstance(v, str) and v.strip().lower() in NR_WORDS):
        return None
    if f.type == "text":
        return "reported"
    if f.type == "list":
        items = v if isinstance(v, list) else re.split(r"[;\n]", str(v))
        return frozenset(" ".join(str(x).split()).casefold() for x in items if str(x).strip())
    if f.type == "number":
        try:
            return float(v)
        except (TypeError, ValueError):
            return str(v).strip().casefold()
    return " ".join(show(v).split()).casefold()


def same(a, b, f: ExtractionField) -> bool:
    return _norm(a, f) == _norm(b, f)


# --- data --------------------------------------------------------------------------

_MEMO: dict = {}


def _memo(fn):
    """Caches a function of the project until any file under data/ changes (status and the
    reports call the same lookups many times; tens of thousands of records are slow to read)."""
    def wrapper(project: Project):
        files = sorted((str(f), f.stat().st_mtime_ns, f.stat().st_size)
                       for f in project.data.rglob("*") if f.is_file()) if project.data.exists() else []
        key = (fn.__name__, str(project.root.resolve()), hash(tuple(files)))
        if key not in _MEMO:
            if len(_MEMO) > 64:
                _MEMO.clear()
            _MEMO[key] = fn(project)
        return _MEMO[key]
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


@_memo
def population(project: Project) -> list[str]:
    """Included studies (full-text final includes) with a parsed full text."""
    if protocol.current(project) is None:
        return []
    docs = prep.fulltext_documents(project.data)
    return sorted(f.paper_id for f in ScreeningStage("fulltext").finals(project)
                  if f.labels == ["include"] and f.paper_id in docs)


@_memo
def ai_records(project: Project) -> dict[tuple[str, str], ExtractionRecord]:
    """(paper_id, field) -> the AI record of the current form (the first occurrence)."""
    if form(project) is None:
        return {}
    out: dict[tuple[str, str], ExtractionRecord] = {}
    for r in ex.records(project.data):
        out.setdefault((r.paper_id, r.field), r)
    return out


@_memo
def judgments(project: Project) -> list[HumanJudgment]:
    return [h for h in load(project.data / review.JUDGMENTS, HumanJudgment)
            if h.subject_kind == "extraction" and h.extensions.get(PIPELINE, {}).get("stage") == "extraction"]


def _ext(h: HumanJudgment) -> dict:
    return h.extensions.get(PIPELINE, {})


def pilots(project: Project, current: bool = True) -> list[sampling.Sample]:
    f = form(project)
    return [s for s in sampling.samples(project, "extraction", "pilot")
            if not current or (f is not None and s.task_hash == form_hash(f))]


# --- pilot -------------------------------------------------------------------------


class FieldAgreement(BaseModel):
    field: str
    n: int
    human: float | None  # share of papers where the reviewers agree
    ai: float | None  # share of papers where the AI agrees with the consensus


class PilotResult(BaseModel):
    sample_id: str
    round: int
    papers: list[str]
    missing: dict[str, int]  # reviewer -> unanswered rows
    missing_ai: list[str]  # papers without AI records
    unresolved: list[tuple[str, str]]  # (paper, field) the reviewers disagree on, not adjudicated
    n: int = 0
    human: float | None = None
    ai: float | None = None
    quoted: float | None = None  # share of the AI's answers given with a quote found in the text
    fields: list[FieldAgreement] = []

    @property
    def complete(self) -> bool:
        return not any(self.missing.values()) and not self.missing_ai and not self.unresolved


def pilot_values(project: Project, s: sampling.Sample) -> tuple[dict, dict]:
    """(paper, field) -> {reviewer: value}, and (paper, field) -> adjudicated value."""
    humans: dict[tuple[str, str], dict[str, object]] = defaultdict(dict)
    adj: dict[tuple[str, str], object] = {}
    for h in judgments(project):
        if _ext(h).get("sample_id") != s.sample_id or h.target_id is not None:
            continue
        if _ext(h).get("role") == "adjudicator":
            adj[(h.paper_id, h.subject_key)] = h.value
        else:
            humans[(h.paper_id, h.subject_key)][h.reviewer] = h.value
    return humans, adj


QUOTE_PROBLEMS = ("no quote", "quote not found in the text", "quote matches several places")


def ai_answer(r: ExtractionRecord, f: ExtractionField) -> tuple[object, bool]:
    """(the AI's answer, whether its quote was found). An answer set aside only because its quote
    was not found is still the AI's answer: the pilot judges the answer and reports the quotes
    on their own (checkers see the quote, or its absence, on every value)."""
    ext = r.extensions.get(PIPELINE, {})
    if r.value is None and ext.get("problem") in QUOTE_PROBLEMS and ext.get("raw_value"):
        try:
            return parse_value(ext["raw_value"], f), False
        except ValueError:
            return None, False
    return r.value, r.value is not None


def ai_value(project: Project, r: ExtractionRecord) -> object:
    """The AI's value of a record. Its quote not found in the text: kept unless the settings
    require quotes ([stages.extraction.run] require_quotes); LitKit's record then stays not
    reported, with the value in extensions."""
    if r.value is not None or project.config.stages.extraction.run.require_quotes:
        return r.value
    f = next((x for x in form(project).fields if x.name == r.field), None)
    return ai_answer(r, f)[0] if f is not None else None


def evaluate_pilot(project: Project, s: sampling.Sample) -> PilotResult:
    f = form(project)
    fields = {x.name: x for x in f.fields}
    humans, adj = pilot_values(project, s)
    ai = ai_records(project)
    reviewers = list(s.assignments)
    missing = {r: sum(1 for p in s.paper_ids for x in fields if r not in humans.get((p, x), {})) for r in reviewers}
    missing_ai = [p for p in s.paper_ids if not any((p, x) in ai for x in fields)]
    res = PilotResult(sample_id=s.sample_id, round=s.round, papers=s.paper_ids, missing=missing, missing_ai=missing_ai,
                      unresolved=[])
    per: dict[str, list[tuple[bool, bool | None]]] = defaultdict(list)
    answered = []  # per AI answer that is not "not reported": was its quote found
    for p in s.paper_ids:
        for name, fd in fields.items():
            vals = humans.get((p, name), {})
            if len(vals) < len(reviewers):
                continue
            vs = list(vals.values())
            agree = all(same(v, vs[0], fd) for v in vs)
            if agree:
                consensus = vs[0]
            elif (p, name) in adj:
                consensus = adj[(p, name)]
            else:
                res.unresolved.append((p, name))
                per[name].append((agree, None))
                continue
            rec = ai.get((p, name))
            value, quoted = ai_answer(rec, fd) if rec is not None else (None, False)
            if value is not None:
                answered.append(quoted)
            per[name].append((agree, None if rec is None else same(value, consensus, fd)))
    rows = [x for v in per.values() for x in v]
    res.n = len(rows)
    res.human = sum(a for a, _ in rows) / len(rows) if rows else None
    scored = [b for _, b in rows if b is not None]
    res.ai = sum(scored) / len(scored) if scored else None
    res.quoted = sum(answered) / len(answered) if answered else None
    for name in fields:
        v = per.get(name, [])
        sc = [b for _, b in v if b is not None]
        res.fields.append(FieldAgreement(field=name, n=len(v), human=sum(a for a, _ in v) / len(v) if v else None,
                                         ai=sum(sc) / len(sc) if sc else None))
    return res


def pilot_passed(project: Project, r: PilotResult) -> bool:
    thr = project.config.stages.extraction.pilot.field_agreement_threshold
    return r.complete and r.human is not None and r.ai is not None and r.human >= thr and r.ai >= thr


def _doc_path(project: Project, paper_id: str) -> str:
    r = prep.retrievals(project.data).get(paper_id)
    return project.rel(Path(r.main.path)) if r and r.main else ""


def _check_form(project: Project) -> ExtractionForm:
    f = form(project)
    if f is None or form_changed(project):
        raise ValueError(f"confirm protocol/{FORM_FILE} first: litreview form confirm")
    if len(project.config.review.reviewers) < 2:
        raise ValueError("set review.reviewers in review.toml (at least two people)")
    return f


def new_pilot(project: Project) -> list[Path]:
    """Draws the next pilot round and writes one blind sheet per pilot reviewer (every field of
    every pilot paper)."""
    f, cfg = _check_form(project), project.config.stages.extraction.pilot
    rounds = pilots(project)
    if rounds and not evaluate_pilot(project, rounds[-1]).complete:
        raise ValueError(f"pilot round {rounds[-1].round} is not complete: import its filled sheets, or withdraw it "
                         "(`litreview extract pilot withdraw`)")
    if rounds and pilot_passed(project, evaluate_pilot(project, rounds[-1])):
        raise ValueError("the pilot has passed; run `litreview extract run`")
    if len(rounds) >= cfg.max_rounds:
        raise ValueError(f"{cfg.max_rounds} pilot rounds failed: revise protocol/{FORM_FILE}, then `litreview form confirm`")
    used = {p for s in sampling.samples(project, "extraction") for p in s.paper_ids}
    n = len(sampling.samples(project, "extraction", "pilot", include_withdrawn=True)) + 1
    ids = sampling.draw(population(project), used, cfg.size, project.config.review.seed, f"extraction-pilot-{n}")
    if not ids:
        raise ValueError("no included study with a full text is left for a pilot")
    reviewers = project.config.review.reviewers[:cfg.reviewers]
    s = sampling.Sample(sample_id=f"extraction-pilot-{n}", stage="extraction", kind="pilot", round=len(rounds) + 1,
                        task_hash=form_hash(f), seed=project.config.review.seed, blind=True,
                        assignments={r: ids for r in reviewers})
    sampling.save_sample(project, s)
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    paths = []
    for r in reviewers:
        rec = sheets.SheetRecord(sheet=f"{s.sample_id}-{r}.csv", stage="extraction", purpose="pilot", reviewer=r,
                                 role="reviewer", blind=True, sample_id=s.sample_id,
                                 rows=[(p, x.name) for p in ids for x in f.fields])
        rows = [{"paper_id": p, "target_id": x.name, "title": papers[p].title, "field": x.name,
                 "description": x.description, "type": _type(x), "text": _doc_path(project, p)}
                for p in ids for x in f.fields]
        paths.append(sheets.write(project, rec, rows))
    audit(project, "extract-pilot", sample=s.sample_id, papers=ids)
    return paths


def withdraw_pilot(project: Project) -> str:
    """Withdraws the latest pilot round while it is unfinished (e.g. drawn by mistake): it no
    longer counts (nor toward the most rounds), its papers can be drawn again, its sheets move to
    sheets/withdrawn/ and can no longer be imported. The round stays on record. Returns its id."""
    _check_form(project)
    rounds = pilots(project)
    if not rounds or evaluate_pilot(project, rounds[-1]).complete:
        raise ValueError("no unfinished pilot round to withdraw")
    sid = rounds[-1].sample_id
    moved = sheets.withdraw(project, sid, "unfinished pilot round withdrawn")
    audit(project, "extract pilot withdraw", sample=sid, sheets_moved=moved)
    return sid


def _type(f: ExtractionField) -> str:
    return f"{f.type}: {' | '.join(f.categories)}" if f.categories else f.type


def run_ai(project: Project, extractor: FormExtractor, *, run_id: str, pilot: bool = False,
           force: bool = False) -> StepResult[ExtractionRecord]:
    """The AI fills the form: for the latest pilot round, or for every included study (needs a
    passed pilot unless forced; a forced run is a deviation)."""
    _check_form(project)
    if pilot:
        rounds = pilots(project)
        if not rounds:
            raise ValueError("no pilot round yet: litreview extract pilot new")
        ids = set(rounds[-1].paper_ids)
    else:
        problems = gate_problems(project)
        if problems and not force:
            raise ValueError("; ".join(problems) + " (or --force, reported as a deviation)")
        ids = set(population(project))
    res = ex.run_extraction(project.data, extractor, run_id=run_id, paper_ids=ids)
    audit(project, "extract-pilot-ai" if pilot else "extract-run", run_id=run_id, papers=len(ids),
          records=len(res.outputs), failures=len(res.failures), force=force and not pilot,
          gate_problems=[] if pilot else gate_problems(project))
    return res


def gate_problems(project: Project) -> list[str]:
    rounds = pilots(project)
    if not rounds:
        return ["no pilot (R11)"]
    r = evaluate_pilot(project, rounds[-1])
    if not r.complete:
        return [f"pilot round {r.round} is not complete"]
    if not pilot_passed(project, r):
        return [f"pilot round {r.round} did not pass (reviewers {_pct(r.human)}, AI {_pct(r.ai)})"]
    return []


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x:.0%}"


# --- verification and adjudication ----------------------------------------------------


def _sampled(record_id: str, fraction: float) -> bool:
    return int(hashlib.sha256(record_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < fraction


@_memo
def to_verify(project: Project) -> list[ExtractionRecord]:
    """AI records of included studies that a person must check (all, or the sample)."""
    run = project.config.stages.extraction.run
    pop = set(population(project))
    return [r for (p, _), r in sorted(ai_records(project).items()) if p in pop
            and (run.verification == "every_record" or _sampled(r.record_id, run.sample_fraction))]


def _on_sheets(project: Project, purpose: str) -> set[str]:
    return {t for s in sheets.records(project, "extraction") if s.purpose == purpose for _, t in s.rows}


def export(project: Project) -> list[Path]:
    """Verification sheets for the records not sent yet: all records of a paper to one reviewer,
    the papers dealt among the reviewers."""
    f = _check_form(project)
    if gate_problems(project) and not ex_records_exist(project):
        raise ValueError("run the AI first: litreview extract run")
    sent = _on_sheets(project, "verification")
    todo = [r for r in to_verify(project) if r.record_id not in sent]
    if not todo:
        return []
    batch = len({s.sheet.rsplit("-", 1)[0] for s in sheets.records(project, "extraction", include_withdrawn=True)
                 if s.purpose == "verification"}) + 1
    by_paper: dict[str, list[ExtractionRecord]] = defaultdict(list)
    for r in todo:
        by_paper[r.paper_id].append(r)
    deal = sampling.split(sorted(by_paper), project.config.review.reviewers, project.config.review.seed,
                          f"extraction-verification-{batch}")
    papers, fields = {p.paper_id: p for p in prep.papers(project.data)}, {x.name: x for x in f.fields}
    paths = []
    for reviewer, ps in deal.items():
        recs = [r for p in ps for r in by_paper[p]]
        if not recs:
            continue
        rec = sheets.SheetRecord(sheet=f"extraction-verification-{batch:02d}-{reviewer}.csv", stage="extraction",
                                 purpose="verification", reviewer=reviewer, role="reviewer", blind=False,
                                 rows=[(r.paper_id, r.record_id) for r in recs])
        paths.append(sheets.write(project, rec, [_verify_row(project, papers, fields, r) for r in recs]))
    audit(project, "extract-export", records=len(todo), sheets=[p.name for p in paths])
    return paths


def ex_records_exist(project: Project) -> bool:
    pop = set(population(project))
    return any(p in pop for p, _ in ai_records(project))


def _shown(project: Project, r: ExtractionRecord) -> str:
    """The AI value; for one set aside (its quote not found, or the wrong type), what the AI proposed."""
    ext = r.extensions.get(PIPELINE, {})
    if r.value is None and ext.get("problem") and ext.get("raw_value"):
        if (v := ai_value(project, r)) is not None:  # quotes optional: the value counts; checked as any
            return show(v)
        return (f"NR (the AI proposed {ext['raw_value']!r}; {ext['problem']}: if it is right, "
                "write wrong and enter it)")
    return show(r.value)


def _quotes(r: ExtractionRecord) -> str:
    quoted = " … ".join(e.text for e in r.evidence) or r.extensions.get(PIPELINE, {}).get("quote", "")
    problem = r.extensions.get(PIPELINE, {}).get("problem")
    return f"{quoted}  [{problem}]" if problem in QUOTE_PROBLEMS else quoted


def _verify_row(project, papers, fields, r: ExtractionRecord, shown: str | None = None) -> dict:
    x = fields[r.field]
    return {"paper_id": r.paper_id, "target_id": r.record_id, "title": papers[r.paper_id].title, "field": r.field,
            "description": x.description, "type": _type(x), "text": _doc_path(project, r.paper_id),
            "shown": shown if shown is not None else _shown(project, r), "evidence": _quotes(r)}


@_memo
def corrections(project: Project) -> dict[str, tuple[HumanJudgment | None, HumanJudgment | None]]:
    """record_id -> (latest reviewer judgment, latest adjudication)."""
    rev: dict[str, HumanJudgment] = {}
    adj: dict[str, HumanJudgment] = {}
    for h in judgments(project):
        if h.target_id is None:
            continue
        (adj if _ext(h).get("role") == "adjudicator" else rev)[h.target_id] = h
    return {t: (rev.get(t), adj.get(t)) for t in {*rev, *adj}}


def _to_adjudicate(project: Project) -> list[tuple[str, str, str, str]]:
    """(paper, target, field, what is shown) for pilot disagreements of the latest round and,
    when adjudicate_corrections is on, reviewer corrections without an adjudication."""
    out = []
    rounds = pilots(project)
    if rounds:
        s = rounds[-1]
        humans, _ = pilot_values(project, s)
        for p, name in evaluate_pilot(project, s).unresolved:
            out.append((p, f"{s.sample_id}:{name}", name,
                        " | ".join(f"{r}: {show(v)}" for r, v in sorted(humans[(p, name)].items()))))
    if project.config.stages.extraction.run.adjudicate_corrections:
        ai = {r.record_id: r for r in ai_records(project).values()}
        for t, (h, a) in sorted(corrections(project).items()):
            if h is not None and h.action == "correct" and a is None and t in ai:
                out.append((h.paper_id, t, ai[t].field, f"AI: {show(ai_value(project, ai[t]))} | {h.reviewer}: {show(h.value)}"))
    return [o for o in out if (o[0], o[1]) not in _sent_rows(project)]


def _sent_rows(project: Project) -> set[tuple[str, str]]:
    return {row for s in sheets.records(project, "extraction") if s.purpose == "adjudication" for row in s.rows}


def adjudicate(project: Project) -> Path | None:
    """One sheet for the adjudicator with every open disagreement. In `check` they write the name
    of the reviewer (or `ai`) whose value is right, or `value` and the right value."""
    if not project.config.review.adjudicator:
        raise ValueError("set review.adjudicator in review.toml")
    items = _to_adjudicate(project)
    if not items:
        return None
    f = {x.name: x for x in form(project).fields}
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    n = sum(1 for s in sheets.records(project, "extraction", include_withdrawn=True) if s.purpose == "adjudication") + 1
    rec = sheets.SheetRecord(sheet=f"extraction-adjudication-{n:02d}.csv", stage="extraction", purpose="adjudication",
                             reviewer=project.config.review.adjudicator, role="adjudicator", blind=False,
                             rows=[(p, t) for p, t, _, _ in items])
    rows = [{"paper_id": p, "target_id": t, "title": papers[p].title, "field": name, "description": f[name].description,
             "type": _type(f[name]), "text": _doc_path(project, p), "shown": shown} for p, t, name, shown in items]
    path = sheets.write(project, rec, rows)
    audit(project, "extract-adjudicate", items=len(items))
    return path


def import_rows(project: Project, record: sheets.SheetRecord, rows: list[dict]) -> int:
    """Stores the filled rows of a pilot, verification or adjudication sheet as HumanJudgments.
    Raises ValueError naming every bad row."""
    f = form(project)
    if f is None:
        raise ValueError("no confirmed extraction form")
    fields, h = {x.name: x for x in f.fields}, form_hash(f)
    ai = {r.record_id: r for r in ai_records(project).values()}
    samples = {s.sample_id: s for s in pilots(project)}
    out, errors = [], []
    for n, row in enumerate(rows, start=2):
        try:
            out.append(_judgment(record, row, fields, h, ai, samples, project))
        except ValueError as e:
            errors.append(f"row {n}: {e}")
    if errors:
        raise ValueError(f"{record.sheet}:\n" + "\n".join(errors))
    append(project.data / review.JUDGMENTS, out)
    audit(project, "import", stage="extraction", sheet=record.sheet, judgments=len(out))
    write_finals(project)
    return len(out)


def _judgment(record, row, fields, h, ai, samples, project) -> HumanJudgment:
    base = {"reviewer": record.reviewer, "subject_kind": "extraction", "paper_id": row["paper_id"],
            "context_hash": h, "notes": row.get("notes", "")}
    ext = {"role": record.role, "stage": "extraction", "sheet": record.sheet}
    check, target = row["check"].strip().lower(), row["target_id"]
    if record.purpose == "pilot":
        if record.sample_id not in samples:
            raise ValueError("the pilot round is for an earlier form version")
        x = fields.get(target)
        if x is None:
            raise ValueError(f"field {target!r} is not in the form")
        return HumanJudgment(**base, purpose="evaluation", subject_key=target, value=parse_value(row["value"], x),
                             saw_model_output=False, extensions={PIPELINE: ext | {"sample_id": record.sample_id}})
    if record.purpose == "adjudication" and target not in ai:  # a pilot disagreement: "<sample>:<field>"
        sid, _, name = target.rpartition(":")
        if sid not in samples:
            raise ValueError("the pilot round is for an earlier form version")
        humans, _ = pilot_values(project, samples[sid])
        vals = humans.get((row["paper_id"], name), {})
        pick = {r.lower(): v for r, v in vals.items()}
        if check == "value":
            value = parse_value(row["value"], fields[name])
        elif check in pick:
            value = pick[check]
        else:
            raise ValueError(f"check: write one of {sorted(vals)} or 'value' (and the value)")
        return HumanJudgment(**base, purpose="evaluation", subject_key=name, value=value, saw_model_output=False,
                             extensions={PIPELINE: ext | {"sample_id": sid}})
    r = ai.get(target)
    if r is None:
        raise ValueError("the AI record is from an earlier form version or full text")
    x = fields[r.field]
    if record.purpose == "verification":
        if check not in ("correct", "wrong"):
            raise ValueError("check: write correct or wrong (and the right value)")
        if check == "wrong" and not row["value"].strip():
            raise ValueError("a wrong value needs the right one in `value` (NR if not reported)")
        value = None if check == "correct" else parse_value(row["value"], x)
        if check == "wrong" and same(value, ai_value(project, r), x) and x.type != "text":
            check = "correct"
    else:  # adjudication of a correction: ai | reviewer | value
        rev, _ = corrections(project).get(target, (None, None))
        if check == "ai":
            value = None
        elif check in ("reviewer", (rev.reviewer.lower() if rev else "")):
            value = rev.value if rev else None
        elif check == "value":
            value = parse_value(row["value"], x)
        else:
            raise ValueError("check: write ai, reviewer or value (and the value)")
        check = "correct" if check == "ai" else "wrong"
    return HumanJudgment(**base, purpose="correction", subject_key=r.field, target_id=target,
                         action="accept" if check == "correct" else "correct",
                         value=None if check == "correct" else value, saw_model_output=True,
                         extensions={PIPELINE: ext})


# --- final values -----------------------------------------------------------------------


@_memo
def finals(project: Project) -> list[FinalResult]:
    """A final value for every AI record of an included study that no longer waits for a person."""
    run, out = project.config.stages.extraction.run, []
    checked = {r.record_id for r in to_verify(project)}
    by_target = corrections(project)
    pop = set(population(project))
    for (p, _), r in sorted(ai_records(project).items()):
        if p not in pop:
            continue
        h, a = by_target.get(r.record_id, (None, None))
        if a is not None:
            res, value, basis, js = ("accepted", ai_value(project, r), "adjudicator", [a.judgment_id]) \
                if a.action == "accept" \
                else ("corrected", a.value, "adjudicator", [a.judgment_id])
            js = ([h.judgment_id] if h else []) + js
        elif h is not None and (h.action == "accept" or not run.adjudicate_corrections):
            res, value, basis, js = ("accepted", ai_value(project, r), "reviewer_consensus", [h.judgment_id]) \
                if h.action == "accept" else ("corrected", h.value, "reviewer_consensus", [h.judgment_id])
        elif h is None and r.record_id not in checked:
            res, value, basis, js = "accepted", ai_value(project, r), "model", []
        else:
            continue
        out.append(FinalResult(kind="extraction", paper_id=p, target_id=r.record_id, result=res, value=value,
                               basis=basis, judgments=js, provenance=Provenance(producer="lit-review", run_id="finalize")))
    return out


def write_finals(project: Project) -> list[FinalResult]:
    """data/extraction/final.jsonl and table.csv (one row per study, one column per field;
    a field waiting for a person is empty)."""
    f = form(project)
    if f is None:
        return []
    fs = finals(project)
    write(project.data / FINAL, fs)
    ai = {r.record_id: r for r in ai_records(project).values()}
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    table: dict[str, dict] = {p: {"paper_id": p, "title": papers[p].title} for p in population(project)}
    for x in fs:
        table[x.paper_id][ai[x.target_id].field] = show(x.value)
    path = project.data / TABLE
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["paper_id", "title", *(x.name for x in f.fields)])
        w.writeheader()
        w.writerows(table.values())
    return fs


# --- state ------------------------------------------------------------------------------


def _open_sheets(project: Project, purpose: str) -> list[str]:
    answered: dict[str, set] = defaultdict(set)
    for h in judgments(project):
        answered[_ext(h).get("sheet")].add((h.paper_id, h.target_id or h.subject_key))
    out, ids = [], {r.record_id for r in ai_records(project).values()}
    for s in sheets.records(project, "extraction"):
        if s.purpose != purpose:
            continue
        rows = {(p, t.rpartition(":")[2] if purpose == "adjudication" and t not in ids else t) for p, t in s.rows}
        if rows - answered.get(s.sheet, set()):
            out.append(project.rel(project.outbox / s.sheet))
    return out


class ExtractionStage:
    name = "extraction"

    def state(self, project: Project) -> StageState:
        scoping = project.config.review.type == "scoping"
        studies, form_name = ("sources of evidence", "charting form") if scoping else ("studies", "extraction form")
        pop = population(project)
        if not pop:
            return StageState("blocked", f"no included {studies} with a parsed full text yet")
        f = form(project)
        if f is None or form_changed(project):
            what = "the form changed since it was confirmed" if f else f"no confirmed {form_name}"
            return StageState("in-progress", what, [Action(f"edit protocol/{FORM_FILE}"), Action("litreview form confirm")])
        details = [f"form v{f.version}: {len(f.fields)} fields; {len(pop):,} included {studies}"]
        forced = any(e.get("command") == "extract-run" and e.get("force") for e in audit_entries(project))
        rounds = pilots(project)
        for s in rounds:
            r = evaluate_pilot(project, s)
            details.append(f"pilot round {r.round}: {len(r.papers)} papers, reviewers agree {_pct(r.human)}, "
                           f"AI agrees with them {_pct(r.ai)}"
                           + (f" ({_pct(r.quoted)} of its answers with a quote found)" if r.quoted is not None else "")
                           + ("" if r.complete else " (incomplete)"))
        if not ex_records_exist(project) or (not forced and gate_problems(project)):
            st = self._pilot_state(project, rounds)
            if st is not None:
                st.details = details + st.details
                return st
        ai = ai_records(project)
        missing = [p for p in pop if not any((p, x.name) in ai for x in f.fields)]
        fs = {x.target_id for x in finals(project)}
        sent, pop_set = _on_sheets(project, "verification"), set(pop)
        todo = [r for r in to_verify(project) if r.record_id not in sent]
        n_records = sum(1 for (p, _) in ai if p in pop_set)
        details.append(f"AI records: {n_records:,}; final: {len(fs):,}")
        if missing:
            return StageState("in-progress", f"{len(missing):,} included {studies} without AI records",
                              [Action("litreview extract run")], details=details)
        if todo:
            return StageState("in-progress", f"{len(todo):,} AI records to send for checking (R12)",
                              [Action("litreview extract export")], details=details)
        waiting = _open_sheets(project, "verification") + _open_sheets(project, "adjudication")
        adj = _to_adjudicate(project)
        if adj:
            return StageState("in-progress", f"{len(adj)} corrections for the adjudicator",
                              [Action("litreview extract adjudicate")], waiting_for=waiting, details=details)
        if waiting:
            return StageState("waiting-for-people", "checking of AI records", [Action("litreview import <filled sheet>")],
                              waiting_for=waiting, details=details)
        if len(fs) < n_records:
            return StageState("waiting-for-people", f"{n_records - len(fs):,} records wait for a person",
                              details=details)
        return StageState("done", f"{len(pop):,} {studies} {'charted' if scoping else 'extracted'} ({project.rel(project.data / TABLE)})",
                          details=details)

    def _pilot_state(self, project: Project, rounds: list[sampling.Sample]) -> StageState | None:
        cfg = project.config.stages.extraction.pilot
        if not rounds:
            return StageState("in-progress", "pilot of the form (R11)", [Action("litreview extract pilot new")])
        r = evaluate_pilot(project, rounds[-1])
        what = f"pilot round {r.round}"
        if any(r.missing.values()):
            who = ", ".join(f"{k} ({v} rows)" for k, v in r.missing.items() if v)
            return StageState("waiting-for-people", f"{what}: waiting for {who}",
                              [Action("litreview import <filled sheet>")] +
                              ([Action("litreview extract pilot run-ai")] if r.missing_ai else []) +
                              [Action("litreview extract pilot withdraw",
                                      "or withdraw the round, if it was drawn by mistake")],
                              waiting_for=_open_sheets(project, "pilot"))
        if r.missing_ai:
            return StageState("in-progress", f"{what}: the AI has not extracted the pilot papers",
                              [Action("litreview extract pilot run-ai")])
        if r.unresolved:
            open_ = _open_sheets(project, "adjudication")
            if open_:
                return StageState("waiting-for-people", f"{what}: {len(r.unresolved)} disagreements with the adjudicator",
                                  [Action("litreview import <filled sheet>")], waiting_for=open_)
            return StageState("in-progress", f"{what}: {len(r.unresolved)} disagreements to resolve",
                              [Action("litreview extract adjudicate")])
        if pilot_passed(project, r):
            return None
        low = [x.field for x in r.fields if (x.human is not None and x.human < cfg.field_agreement_threshold)
               or (x.ai is not None and x.ai < cfg.field_agreement_threshold)]
        msg = (f"{what} did not pass (reviewers {_pct(r.human)}, AI {_pct(r.ai)}; threshold "
               f"{cfg.field_agreement_threshold:.0%}); fields below: {', '.join(low[:8])}{' …' if len(low) > 8 else ''}")
        if r.round >= cfg.max_rounds:
            return StageState("failed", msg, [Action(f"revise protocol/{FORM_FILE}"), Action("litreview form confirm")])
        return StageState("failed", msg, [Action("litreview extract pilot new", "after clarifying the field descriptions"),
                                          Action(f"or revise protocol/{FORM_FILE}, then litreview form confirm")])

    def deviations(self, project: Project) -> list[Deviation]:
        out = []
        for e in audit_entries(project):
            if e.get("command") == "extract-run" and e.get("force"):
                out.append(Deviation("extract run --force", "; ".join(e.get("gate_problems", [])), "a passed pilot",
                                     "R11", f"AI extraction ran without a passed pilot ({e.get('run_id')})"))
        return out
