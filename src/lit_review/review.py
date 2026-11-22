"""Reviewer sheets: LitKit ReviewItems out as CSV, filled rows back as HumanJudgments.

Reviewers fill `reviewer`, `role` (reviewer / adjudicator; empty = reviewer), `action`
(accept / correct / reject / abstain), `value` (for correct: a label, a value, or JSON) and,
for screening, `failed_criteria` (e.g. "E1; I2"). Rows without an action are skipped.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

from litkit.schemas import HumanJudgment, ReviewItem

from lit_review.store import append, load

JUDGMENTS = "judgments.jsonl"
PIPELINE = "lit-review"
COLUMNS = ["item_id", "subject_kind", "paper_id", "subject_key", "target_id", "context_hash", "reason",
           "model_output", "reviewer", "role", "action", "value", "failed_criteria", "notes"]


def write_sheet(path: Path, items: list[ReviewItem], shown: dict[str, str]) -> None:
    """One row per item; shown: target_id -> what the model said. Never overwrites a sheet."""
    if path.exists():
        raise FileExistsError(f"{path} exists; reviewers may have filled it")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        for i in items:
            w.writerow({"item_id": i.item_id, "subject_kind": i.subject_kind, "paper_id": i.paper_id,
                        "subject_key": i.subject_key, "target_id": i.target_id,
                        "context_hash": i.context_hash or "", "reason": "; ".join(i.reason),
                        "model_output": shown.get(i.target_id, "")})


def _value(text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def read_sheet(path: Path) -> list[HumanJudgment]:
    """HumanJudgments from the filled rows. Raises ValueError naming every bad row."""
    judgments, errors = [], []
    with path.open(newline="") as f:
        for n, row in enumerate(csv.DictReader(f), start=2):
            action = row["action"].strip()
            if not action:
                continue
            try:
                if not row["reviewer"].strip():
                    raise ValueError("reviewer is empty")
                judgments.append(HumanJudgment(
                    reviewer=row["reviewer"].strip(), purpose="correction", subject_kind=row["subject_kind"],
                    paper_id=row["paper_id"], subject_key=row["subject_key"],
                    context_hash=row["context_hash"] or None, target_id=row["target_id"], action=action,
                    value=_value(row["value"].strip()) if action == "correct" else None,
                    failed_criteria=[c.strip() for c in row["failed_criteria"].split(";") if c.strip()],
                    saw_model_output=True, notes=row["notes"],
                    extensions={PIPELINE: {"role": row["role"].strip() or "reviewer"}}))
            except ValueError as e:
                errors.append(f"row {n}: {e}")
    if errors:
        raise ValueError(f"{path}:\n" + "\n".join(errors))
    return judgments


def role(h: HumanJudgment) -> str:
    return h.extensions.get(PIPELINE, {}).get("role", "reviewer")


def import_review(data: Path, path: Path) -> list[HumanJudgment]:
    """Stores the judgments of a filled sheet."""
    judgments = read_sheet(path)
    append(data / JUDGMENTS, judgments)
    return judgments


def judgments_by_target(data: Path) -> dict[str, tuple[list[HumanJudgment], HumanJudgment | None]]:
    """target_id -> (latest judgment per reviewer, latest adjudication)."""
    reviewers: dict[str, dict[str, HumanJudgment]] = defaultdict(dict)
    adjudication: dict[str, HumanJudgment] = {}
    for h in load(data / JUDGMENTS, HumanJudgment):
        if h.target_id is None:  # independent judgments (calibration, validation) have no target
            continue
        if role(h) == "adjudicator":
            adjudication[h.target_id] = h
        else:
            reviewers[h.target_id][h.reviewer] = h
    return {t: (list(reviewers[t].values()), adjudication.get(t)) for t in {*reviewers, *adjudication}}
