"""Replay: a classifier and an extractor that give recorded AI outputs instead of calling a
model, e.g. to rerun an earlier review through the pipeline or to simulate one. The folder is
named by the environment variable LITREVIEW_REPLAY:

- classification.jsonl: {"task_id", "paper_id", "label", "confidence" (0-1), "failed_criteria",
  "rationale", "quote"}, one line per task and paper;
- extraction.jsonl: {"paper_id", "field", "value" (text, "" = not reported), "quote",
  "confidence" (0-1)}, one line per paper and field;
- signature.txt (optional): what produced the outputs, shown as the classifier's signature.

A paper with no recorded output raises (the step reports it as a failure). The outputs go
through the same checks as a model's: an exclusion without a known criterion where the task
requires one becomes the abstain label; an extracted value that does not fit its field's type,
or none of whose quoted passages is found once in the document, is recorded as not reported
with confidence 0.5 and the problem in extensions["lit-review"], so a person enters it. A
recorded quote may hold several passages, separated by location notes such as "(Results,
p.6)" or by an ellipsis: each passage is located on its own.

    [implementations]
    classifier = "lit_review.impl.replay:classifier"
    extractor = "lit_review.impl.replay:extractor"
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from litkit.evidence import locate
from litkit.llm import current_run_id
from litkit.schemas import (
    Annotations,
    Classification,
    ClassificationTask,
    Document,
    ExtractionForm,
    ExtractionRecord,
    Paper,
    Provenance,
)

from lit_review.core.config import Config
from lit_review.impl.extractors import coerce, passages  # noqa: F401 (passages: tests)
from lit_review.impl.extractors import locate_quote as _locate
from lit_review.preparation import PIPELINE

ENV = "LITREVIEW_REPLAY"
REVIEW = 0.5
def _folder() -> Path:
    if not os.environ.get(ENV):
        raise ValueError(f"set {ENV} to the folder of recorded outputs (lit_review.impl.replay)")
    return Path(os.environ[ENV])


def _lines(name: str) -> list[dict]:
    path = _folder() / name
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []


def _signature(strategy: str) -> str:
    path = _folder() / "signature.txt"
    return f"{strategy} {path.read_text().strip() if path.exists() else _folder().name}"


def _provenance(run: str) -> Provenance:
    return Provenance(producer="replay", run_id=current_run_id() or run)


class ReplayClassifier:
    strategy = "replay"

    def __init__(self):
        self.outputs = {(x["task_id"], x["paper_id"]): x for x in _lines("classification.jsonl")}
        self.signature = _signature(self.strategy)

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        x = self.outputs.get((task.task_id, paper.paper_id))
        if x is None:
            raise LookupError(f"no recorded {task.task_id} output for {paper.paper_id}")
        known = {c.id for c in task.criteria}
        label, failed = x["label"], [c for c in x.get("failed_criteria", []) if c in known]
        confidence, note = x.get("confidence"), ""
        if label in task.reasons_required_for and not failed and task.abstain_label:
            label, confidence, note = task.abstain_label, REVIEW, f"[{x['label']} without a criterion] "
        spans = locate(x["quote"], document) if x.get("quote") and document else []
        return Classification(
            paper_id=paper.paper_id, document_id=document.document_id if document else None, task_id=task.task_id,
            task_hash=task.hash(), labels=[label], failed_criteria=[] if label == task.abstain_label else failed,
            evidence=spans if len(spans) == 1 else [], rationale=note + x.get("rationale", ""), confidence=confidence,
            provenance=_provenance("replay"), extensions={PIPELINE: {"replayed": x}})


class ReplayExtractor:
    strategy = "replay"

    def __init__(self):
        self.outputs: dict[str, dict[str, dict]] = {}
        for x in _lines("extraction.jsonl"):
            self.outputs.setdefault(x["paper_id"], {})[x["field"]] = x
        self.signature = _signature(self.strategy)

    def extract(self, document: Document, form: ExtractionForm, annotations: Annotations | None
                ) -> list[ExtractionRecord]:
        given = self.outputs.get(document.paper_id)
        if given is None:
            raise LookupError(f"no recorded extraction for {document.paper_id}")
        out = []
        for f in form.fields:
            x = given.get(f.name, {"value": ""})
            raw, quote, problem, value, spans = str(x.get("value") or "").strip(), x.get("quote") or "", None, None, []
            if raw:
                try:
                    value = coerce(raw, f)
                except ValueError as e:
                    problem = str(e)
                spans, missing = _locate(quote, document)
                problem = problem or missing
            reported = value is not None and problem is None
            conf = x.get("confidence")
            out.append(ExtractionRecord(
                record_id=f"{document.document_id}:{f.name}", paper_id=document.paper_id,
                document_id=document.document_id, form_id=form.form_id, form_version=form.version, field=f.name,
                status="reported" if reported else "not_reported", value=value if reported else None,
                evidence=spans if reported else [], confidence=REVIEW if problem else conf,
                provenance=_provenance("replay"),
                extensions={PIPELINE: {"raw_value": raw, "quote": quote, **({"problem": problem} if problem else {})}}))
        return out


def classifier(cfg: Config) -> ReplayClassifier:
    return ReplayClassifier()


def extractor(cfg: Config) -> ReplayExtractor:
    return ReplayExtractor()
