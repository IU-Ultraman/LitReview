"""LitKit module 3, extraction: the extraction form, data extraction from full texts,
review and the final table. Which papers to extract from is the caller's choice (e.g. the
included papers of a screening task, or every paper of a given study type)."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from litkit.extraction import FormDesigner, FormExtractor, _check_value, extract
from litkit.results import Failure, StepResult
from litkit.review import create_review_items, finalize
from litkit.schemas import Document, ExtractionForm, ExtractionRecord, FinalResult

from lit_review import review
from lit_review.preparation import fulltext_documents
from lit_review.store import done_ids, load, log_failures, save_complete, write

FORM = "extraction/form.json"
RECORDS = "extraction/records.jsonl"
FINAL = "extraction/final.jsonl"
TABLE = "extraction/table.csv"


def load_form(data: Path) -> ExtractionForm:
    return ExtractionForm.model_validate_json((data / FORM).read_text())


def draft_form(data: Path, designer: FormDesigner, instructions: str, *, paper_ids: set[str] | None = None,
               n_samples: int = 3) -> ExtractionForm:
    """Drafted from a few full texts of the given papers (default: any); the researcher edits
    form.json, then confirms."""
    if (data / FORM).exists():
        raise FileExistsError(f"{data / FORM} exists")
    samples = list(_documents(data, paper_ids).values())[:n_samples]
    form = designer.draft(instructions, samples)
    (data / FORM).parent.mkdir(parents=True, exist_ok=True)
    (data / FORM).write_text(form.model_dump_json(indent=2))
    return form


def confirm_form(data: Path) -> ExtractionForm:
    form = load_form(data).model_copy(update={"status": "confirmed"})
    (data / FORM).write_text(form.model_dump_json(indent=2))
    return form


def _documents(data: Path, paper_ids: set[str] | None = None) -> dict[str, Document]:
    """Current full texts of the given papers (default: all), by document_id."""
    return {d.document_id: d for pid, d in fulltext_documents(data).items() if paper_ids is None or pid in paper_ids}


def _done_step(form: ExtractionForm) -> str:
    return f"extract-{form.form_id}-v{form.version}"


def records(data: Path) -> list[ExtractionRecord]:
    """Records of the current form version from the current full texts."""
    form, docs = load_form(data), _documents(data)
    return [r for r in load(data / RECORDS, ExtractionRecord)
            if (r.form_id, r.form_version) == (form.form_id, form.version) and r.document_id in docs]


def run_extraction(data: Path, extractor: FormExtractor, *, run_id: str,
                   paper_ids: set[str] | None = None) -> StepResult[ExtractionRecord]:
    """Fills the form for the full texts of the given papers (default: all) not done yet. A
    document with any failure keeps no records and is tried again on the next run."""
    form = load_form(data)
    done = done_ids(data, _done_step(form))
    todo = [d for i, d in _documents(data, paper_ids).items() if i not in done]
    return save_complete(data, extract(todo, form, extractor, run_id=run_id), RECORDS, _done_step(form),
                         [d.document_id for d in todo], lambda r: r.document_id)


def _describe(r: ExtractionRecord) -> str:
    return " ".join([f"{r.field} = {r.value!r} (confidence {r.confidence})", *(f'"{e.text}"' for e in r.evidence)])


def export_review(data: Path, path: Path, threshold: float = 0.8) -> int:
    """Writes a sheet of the records that need a person; returns the number of rows."""
    rs = records(data)
    items = create_review_items(rs, threshold=threshold)
    review.write_sheet(path, items, {r.record_id: _describe(r) for r in rs})
    return len(items)


def finalize_extraction(data: Path, *, run_id: str, threshold: float = 0.8) -> list[FinalResult]:
    """FinalResults, applied to the records as extraction/table.csv (rejected values left out).
    Pending records wait for the next run. A corrected value that does not fit its field's
    type is left out and logged in failures.jsonl; fix the sheet and import it again."""
    rs, fields, js = records(data), {f.name: f for f in load_form(data).fields}, review.judgments_by_target(data)
    flagged = {i.target_id for i in create_review_items(rs, threshold=threshold)}
    out, rows, bad = [], [], []
    for r in rs:
        humans, adj = js.get(r.record_id, ([], None))
        f = finalize(r, humans, review_required=r.record_id in flagged, run_id=run_id,
                     adjudication=adj, field=fields[r.field])
        if f is None:
            continue
        if f.result == "corrected" and f.value is not None:
            try:
                _check_value(r.model_copy(update={"value": f.value}), fields[r.field])  # LitKit's type rule
            except ValueError as e:
                bad.append(Failure(item_id=r.record_id, stage="validation", error_type="ValueError",
                                   message=str(e), output=f.value))
                continue
        out.append(f)
        if f.result != "rejected":
            rows.append({"paper_id": r.paper_id, "field": r.field, "occurrence": json.dumps(r.occurrence),
                         "value": json.dumps(f.value), "result": f.result})
    write(data / FINAL, out)
    log_failures(data, "finalize_extraction", run_id, bad)
    with (data / TABLE).open("w", newline="") as fh:
        w = csv.DictWriter(fh, ["paper_id", "field", "occurrence", "value", "result"])
        w.writeheader()
        w.writerows(rows)
    return out
