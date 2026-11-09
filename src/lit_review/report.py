"""Counts for the whole review: preparation counts from LitKit, then per classification task
the final labels and the criteria behind them, and the extraction. For a screening review
these are the PRISMA flow numbers (screened, included, excluded with reasons)."""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from litkit.evaluation import summarize_preparation
from litkit.schemas import FinalResult, SearchLead

from lit_review import extraction
from lit_review.classification import decisions, finals, tasks
from lit_review.preparation import dedup_result, papers, retrievals, searches
from lit_review.store import LEADS, load

REPORT = "report.json"


def _task(data: Path, task_id: str) -> dict:
    fs = finals(data, task_id)
    return {"classified": len(decisions(data, task_id)), "final": len(fs),
            "labels": dict(Counter(label for f in fs for label in f.labels)),
            "criteria": dict(Counter(c for f in fs for c in f.failed_criteria))}


def _extraction(data: Path) -> dict | None:
    if not (data / extraction.FORM).exists():
        return None
    rs = extraction.records(data)
    current = {r.record_id for r in rs}
    return {"papers": len({r.paper_id for r in rs}), "records": len(rs),
            "final": sum(f.target_id in current for f in load(data / extraction.FINAL, FinalResult))}


def report(data: Path, *, run_id: str) -> dict:
    prep = summarize_preparation(run_id=run_id, searches=searches(data), dedup=dedup_result(data),
                                 retrievals=list(retrievals(data).values()))
    out = {"papers": len(papers(data)), "preparation": prep.model_dump(mode="json"),
           "classification": {t: _task(data, t) for t in tasks(data)},
           "extraction": _extraction(data), "leads": len(load(data / LEADS, SearchLead))}
    (data / REPORT).write_text(json.dumps(out, indent=2))
    return out
