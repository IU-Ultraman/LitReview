"""Reviewer sheets (CSV). Every sheet the pipeline writes is registered with what it is for,
so a returned sheet can be read back without the user saying what it is, and `status` knows
which sheets are still out. Reviewers fill `decision`, and where asked `confidence`,
`failed_criteria` (e.g. "E1; I2") and `notes`; they leave the other columns as they are.
Extraction sheets have their own columns: reviewers fill `value` (pilot) or `check` and, for a
correction, `value` (verification and adjudication)."""
from __future__ import annotations

import csv
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from lit_review.core.project import Project
from lit_review.store import append, load

SHEETS = "sheets.jsonl"
COLUMNS = ["sheet", "paper_id", "target_id", "reviewer", "title", "authors", "year", "journal", "doi", "text",
           "shown", "decision", "confidence", "failed_criteria", "notes"]
EXTRACTION_COLUMNS = ["sheet", "paper_id", "target_id", "reviewer", "title", "field", "description", "type", "text",
                      "shown", "evidence", "check", "value", "notes"]

Purpose = Literal["calibration", "validation", "screening", "audit", "adjudication", "pilot", "verification", "judgment"]
JUDGED = {"appraisal", "effects", "certainty"}  # stages of lit_review.core.judged: answers in `value`


class SheetRecord(BaseModel):
    sheet: str  # file name, unique in the project
    stage: str
    purpose: Purpose
    reviewer: str
    role: Literal["reviewer", "adjudicator"]
    blind: bool  # the sheet does not show the model's output
    sample_id: str | None = None  # calibration / validation sheets
    rows: list[tuple[str, str | None]]  # (paper_id, target_id) per row
    created_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


def records(project: Project, stage: str | None = None) -> list[SheetRecord]:
    return [s for s in load(project.data / SHEETS, SheetRecord) if stage is None or s.stage == stage]


def columns(record: SheetRecord) -> list[str]:
    return EXTRACTION_COLUMNS if record.stage == "extraction" or record.stage in JUDGED else COLUMNS


def _filled(record: SheetRecord) -> str:
    """The column that marks a row as answered."""
    if record.stage in JUDGED:
        return "value"
    if record.stage != "extraction":
        return "decision"
    return "value" if record.purpose == "pilot" else "check"


def write(project: Project, record: SheetRecord, rows: list[dict]) -> Path:
    """Writes sheets/outbox/<record.sheet> and registers it. Never overwrites a sheet."""
    path = project.outbox / record.sheet
    if path.exists() or any(r.sheet == record.sheet for r in records(project)):
        raise FileExistsError(f"{path} exists; reviewers may have filled it")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        cols = columns(record)
        w = csv.DictWriter(f, cols)
        w.writeheader()
        for row in rows:
            w.writerow({c: row.get(c, "") for c in cols} | {"sheet": record.sheet, "reviewer": record.reviewer})
    append(project.data / SHEETS, [record])
    return path


def read(project: Project, path: Path) -> tuple[SheetRecord, list[dict]]:
    """The sheet's record and its filled rows (a decision, value or check given). Raises ValueError naming
    every row whose fixed columns were changed."""
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    names = {r.get("sheet", "") for r in rows}
    known = {r.sheet: r for r in records(project)}
    if len(names) != 1 or (name := names.pop()) not in known:
        raise ValueError(f"{path}: not a sheet written by this project (column 'sheet')")
    record = known[name]
    expected = {(p, t or "") for p, t in record.rows}
    errors = [f"row {n}: paper {r['paper_id']} / target {r['target_id']} is not on this sheet"
              for n, r in enumerate(rows, start=2) if (r["paper_id"], r["target_id"]) not in expected]
    errors += [f"row {n}: reviewer changed to {r['reviewer']!r}" for n, r in enumerate(rows, start=2)
               if r["reviewer"] != record.reviewer]
    if errors:
        raise ValueError(f"{path}:\n" + "\n".join(errors))
    return record, [r for r in rows if r[_filled(record)].strip()]


def criteria_list(text: str) -> list[str]:
    return [c.strip() for c in text.replace(",", ";").split(";") if c.strip()]
