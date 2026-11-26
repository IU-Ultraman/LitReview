"""Screening classifiers (LitKit `Classifier`). They take their LLM as a LitKit `LLMClient`
and locate the model's quotes with `litkit.evidence.locate`.

Prompts are built from the ClassificationTask (instructions and criteria from criteria.md); the
review-specific content stays there. Confidence is 0.9 for a decision the protocol accepts and 0.5
for one that needs a person. A decision that needs a person also carries the task's abstain label
("unsure"), because LitReview routes and scores on the label (`policy.routed`, `gates.ai_label`);
the label the model leaned to is kept in extensions["lit-review"]["leaning"].
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from litkit.evidence import locate
from litkit.llm import LLMClient, LLMRequest, LLMResponse, current_run_id
from litkit.schemas import Classification, ClassificationTask, Document, Paper, Provenance
from pydantic import BaseModel, create_model

from lit_review.core.config import Config
from lit_review.impl import llm
from lit_review.preparation import PIPELINE

PROMPT_VERSION = "screening-v1"  # change it when a prompt changes: the validation gate is redone
ACCEPT, REVIEW = 0.9, 0.5
MAX_CHARS = 200_000  # article text sent to a model
EXCERPT_CHARS = 20_000  # methods excerpt the full-text judge reads first

ABSTRACT_RULES = """- Missing information is not evidence against the article: do not assume a criterion is failed
  unless the title or abstract shows it. Exclude only on a clear disqualifying signal.
- When the text is ambiguous on a criterion, prefer include with low confidence: recall matters more
  than precision at this stage, and full-text screening follows."""

FULLTEXT_RULES = """- Verify every criterion in the methods and results, not only the abstract; where they
  contradict the abstract, the methods are authoritative.
- Exclude only when a specific criterion is verifiably failed; cite it and quote the passage that
  shows it. Ambiguity about whether a criterion is met, or a section needed to verify it that is
  missing or unreadable, is {abstain}, not exclude."""


@lru_cache
def _verdict(labels: tuple[str, ...]) -> type[BaseModel]:
    """What a reviewer or the judge returns; label is one of the task's labels."""
    return create_model("Verdict", rationale=(str, ...), failed_criteria=(list[str], []),
                        label=(Literal[labels], ...), confidence=(Literal["high", "low"], ...), quote=(str, ""))


def _screening(task: ClassificationTask) -> bool:
    return {"include", "exclude"} <= set(task.labels) and bool(task.criteria)


def _rules(task: ClassificationTask) -> str:
    stage = "title/abstract" if task.input == "abstract" else "full-text"
    lines = [(f"You are screening one article for a literature review at the {stage} stage. Assign one label "
              f"({', '.join(task.labels)}) based ONLY on the article text given. Do not use outside knowledge "
              "about the authors, journal or topic."), "", "Rules:"]
    if _screening(task):
        lines += ["- include: the article meets every inclusion criterion and no exclusion criterion.",
                  "- exclude: the article fails at least one inclusion criterion or meets an exclusion criterion."]
    if task.abstain_label:
        lines.append(f"- {task.abstain_label}: only when the text genuinely lacks the information needed to "
                     "decide, or a criterion is a genuine close call.")
    if task.criteria:
        lines.append('- failed_criteria: the ids of the inclusion criteria the article does not meet and of the '
                     'exclusion criteria it meets (e.g. ["I2", "E1"]); empty when it fails none.')
    lines += [f"- A decision labelled {label} must list failed_criteria." for label in task.reasons_required_for]
    if _screening(task):
        lines.append(ABSTRACT_RULES if task.input == "abstract"
                     else FULLTEXT_RULES.format(abstain=task.abstain_label or "low confidence"))
    lines += [("- confidence: high if the text gives clear evidence for your decision; low if it is short, "
               "ambiguous or only partly addresses the criteria."),
              ("- quote: copy, character for character, the one sentence of the article that best supports "
               "your decision; empty if there is none."),
              "- rationale: brief, naming the criteria by id."]
    return "\n".join(lines)


def _criteria(task: ClassificationTask) -> str:
    out = [task.instructions.strip()]
    for kind, title in (("inclusion", "Inclusion criteria (all must be met)"),
                        ("exclusion", "Exclusion criteria (any one excludes)")):
        if cs := [f"{c.id}. {c.text}" for c in task.criteria if c.kind == kind]:
            out.append(f"{title}:\n" + "\n".join(cs))
    out.append("Labels: " + "; ".join(f"{x} ({task.label_names[x]})" if x in task.label_names else x
                                      for x in task.labels))
    return "\n\n".join(x for x in out if x)


def _article(paper: Paper, text: str, what: str = "Article") -> str:
    cut = text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n[... truncated ...]"
    meta = f"Authors: {', '.join(paper.authors[:10])}\nYear: {paper.year or ''} | Journal: {paper.journal or ''}"
    return f"{what}:\n{meta}\n\n{cut}"


def _messages(task: ClassificationTask, system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": f"{_criteria(task)}\n\n{user}"}]


def _methods(document: Document) -> str:
    """The methods section(s) of a full text, at most EXCERPT_CHARS; "" if it has none."""
    text = "\n\n".join(document.text[p.start:p.end] for s, p in document.paragraphs() if "method" in s.title.lower())
    return text[:EXCERPT_CHARS]


def _ids(raw: list[str], task: ClassificationTask) -> list[str]:
    """The known criterion ids in a model's failed_criteria ("E1", "E1: animal studies", ...)."""
    known = {c.id.upper(): c.id for c in task.criteria}
    found = [known[m.upper()] for s in raw for m in re.findall(r"[A-Za-z]+\d+", s) if m.upper() in known]
    return list(dict.fromkeys(found))


def _confident(v: BaseModel, task: ClassificationTask) -> bool:
    return v.confidence == "high" and v.label != task.abstain_label


def _ask(client: LLMClient, op: str, messages: list[dict], task: ClassificationTask,
         paper: Paper) -> tuple[BaseModel, LLMResponse]:
    """One verdict. A label that must cite criteria but cites none is asked again once; still none
    gives the abstain label with low confidence (an exclusion without a reason cannot stand)."""
    schema = _verdict(tuple(task.labels))

    def missing(v: BaseModel) -> bool:
        return v.label in task.reasons_required_for and not _ids(v.failed_criteria, task)

    r = client.complete(LLMRequest(op, messages, schema, metadata={"paper_id": paper.paper_id}))
    if missing(v := r.output):
        known = ", ".join(c.id for c in task.criteria)
        r = client.complete(LLMRequest(op, [*messages, {"role": "assistant", "content": v.model_dump_json()},
                                            {"role": "user", "content": f"A decision labelled {v.label} must list the "
                                             f"failed criteria by id ({known}). Answer again."}],
                                       schema, metadata={"paper_id": paper.paper_id}))
        if missing(v := r.output):
            if task.abstain_label is None:
                raise ValueError(f"{op}: {v.label} without failed criteria")
            v = v.model_copy(update={"label": task.abstain_label, "confidence": "low",
                                     "rationale": f"[{v.label} without a criterion] {v.rationale}"})
    return v, r


def _decision(producer: str, v: BaseModel, r: LLMResponse, paper: Paper, document: Document,
              task: ClassificationTask) -> Classification:
    quote = v.quote.strip()
    spans = locate(quote, document) if quote else []
    status = "none" if not quote else {0: "not_found", 1: "located"}.get(len(spans), "ambiguous")
    return Classification(
        paper_id=paper.paper_id, document_id=document.document_id, task_id=task.task_id, task_hash=task.hash(),
        labels=[v.label], failed_criteria=[] if v.label == task.abstain_label else _ids(v.failed_criteria, task),
        evidence=spans if len(spans) == 1 else [], rationale=v.rationale,
        confidence=ACCEPT if v.confidence == "high" else REVIEW,
        provenance=r.provenance(producer=producer, run_id=current_run_id(), prompt_version=PROMPT_VERSION,
                                input_hash=document.source_sha256),
        extensions={PIPELINE: {"quote": v.quote, "quote_status": status}})


def _settle(d: Classification, accepted: bool, task: ClassificationTask, **info) -> Classification:
    """ACCEPT; or REVIEW with the abstain label (when the task has one) and the model's leaning."""
    ext = {**d.extensions.get(PIPELINE, {}), **info}
    update = {"confidence": ACCEPT if accepted else REVIEW}
    if not accepted and task.abstain_label:
        ext["leaning"] = d.labels[0]
        update |= {"labels": [task.abstain_label], "failed_criteria": []}
    return d.model_copy(update={**update, "extensions": {**d.extensions, PIPELINE: ext}})


def _check(paper: Paper, document: Document | None, task: ClassificationTask) -> Document:
    if document is None:
        raise ValueError(f"{paper.paper_id} has no {task.input} document")
    if task.multi_label:
        raise ValueError(f"task {task.task_id} is multi-label; these classifiers give one label")
    return document


def _signature(strategy: str, client: LLMClient, ops: list[str]) -> str:
    """Strategy, prompt version and, when the client names them, the models: what the validation
    gate was passed with."""
    models = getattr(client, "models", None) or {}
    used = ",".join(f"{op}={models.get(op) or models.get('default')}" for op in ops) if models else ""
    return " ".join(x for x in (strategy, PROMPT_VERSION, used) if x)


class LLMClassifier:
    """One model assigns the task's labels (any single-label task: screening, study type, ...),
    citing failed criteria when the task has criteria. Operation: screening.reviewer_a."""

    strategy = "llm-single"
    operation = "screening.reviewer_a"

    def __init__(self, client: LLMClient):
        self.client = client
        self.signature = _signature(self.strategy, client, [self.operation])

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        document = _check(paper, document, task)
        messages = _messages(task, _rules(task), _article(paper, document.text))
        v, r = _ask(self.client, self.operation, messages, task, paper)
        return _settle(_decision(self.strategy, v, r, paper, document, task), _confident(v, task), task)


class DualReviewerClassifier:
    """Reviewer A and B decide independently; agreement with high confidence is accepted.
    Otherwise each reconsiders once, seeing the other's decision and rationale; agreement with
    high confidence is accepted. Otherwise a judge decides; at full text it first reads the
    methods section, then the whole text if not confident. A judge that is not confident leaves
    the decision to a person. Every decision is kept in `components`.
    Operations: screening.reviewer_a, screening.reviewer_b, screening.judge."""

    strategy = "dual-reviewer+judge"
    operations = ("screening.reviewer_a", "screening.reviewer_b", "screening.judge")

    def __init__(self, client: LLMClient):
        self.client = client
        self.signature = _signature(self.strategy, client, self.operations)

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        document = _check(paper, document, task)
        op_a, op_b, _ = self.operations
        base = _messages(task, _rules(task), _article(paper, document.text))

        def part(role: str, v: BaseModel, r: LLMResponse) -> Classification:
            return _decision(f"{self.strategy}.{role}", v, r, paper, document, task)

        (a, ra), (b, rb) = _ask(self.client, op_a, base, task, paper), _ask(self.client, op_b, base, task, paper)
        parts = [part("reviewer_a", a, ra), part("reviewer_b", b, rb)]
        if a.label == b.label and _confident(a, task) and _confident(b, task):
            return self._agreed(parts, parts[0], parts[1], task, document, "dual-agree")

        (a, ra), (b, rb) = (_ask(self.client, op_a, self._reconsider(base, a, b), task, paper),
                            _ask(self.client, op_b, self._reconsider(base, b, a), task, paper))
        parts += [part("reviewer_a_reconsidered", a, ra), part("reviewer_b_reconsidered", b, rb)]
        if a.label == b.label and _confident(a, task) and _confident(b, task):
            return self._agreed(parts, parts[-2], parts[-1], task, document, "dual-reconciled")

        excerpt = _methods(document) if task.input == "fulltext" else ""
        j, rj = self._judge(task, paper, a, b, excerpt or document.text,
                            "Article (methods section only)" if excerpt else "Article")
        parts.append(part("judge", j, rj))
        pathway = "judge"
        if excerpt and not _confident(j, task):
            j, rj = self._judge(task, paper, a, b, document.text, "Article (full text)")
            parts.append(part("judge_fulltext", j, rj))
            pathway = "judge-fulltext"
        return _settle(self._final(parts[-1], parts, document), _confident(j, task), task, pathway=pathway)

    @staticmethod
    def _reconsider(base: list[dict], own: BaseModel, other: BaseModel) -> list[dict]:
        return [*base, {"role": "assistant", "content": own.model_dump_json()}, {"role": "user", "content": (
            f"The other reviewer decided: {other.label} (confidence {other.confidence}; failed criteria: "
            f"{', '.join(other.failed_criteria) or 'none'}).\nTheir rationale: \"{other.rationale}\"\n"
            "Reconsider your decision in light of their reasoning. If you now agree, give their label; "
            "otherwise keep yours and say briefly why.")}]

    def _judge(self, task: ClassificationTask, paper: Paper, a: BaseModel, b: BaseModel, text: str,
               what: str) -> tuple[BaseModel, LLMResponse]:
        rule = ("If neither reviewer ties their rationale to a specific criterion, prefer include: full-text "
                "screening follows." if task.input == "abstract" and _screening(task) else "")
        system = (_rules(task) + "\n\nTwo reviewers did not agree with confidence; you adjudicate. Pick the "
                  "better-supported decision from the article text. Check that each rationale actually maps to "
                  f"the criteria: a confident rationale that cites no criterion is weak evidence. {rule}").strip()
        reviewers = "\n".join(f"Reviewer {n}: {v.label} (confidence {v.confidence}; failed criteria: "
                              f"{', '.join(v.failed_criteria) or 'none'}). Rationale: {v.rationale}"
                              for n, v in (("A", a), ("B", b)))
        return _ask(self.client, self.operations[2],
                    _messages(task, system, f"{_article(paper, text, what)}\n\n{reviewers}"), task, paper)

    def _final(self, basis: Classification, parts: list[Classification], document: Document,
               failed: list[str] | None = None) -> Classification:
        return Classification(
            paper_id=basis.paper_id, document_id=basis.document_id, task_id=basis.task_id,
            task_hash=basis.task_hash, labels=basis.labels,
            failed_criteria=basis.failed_criteria if failed is None else failed,
            evidence=basis.evidence, rationale=basis.rationale, components=parts,
            provenance=Provenance(producer=self.strategy, run_id=current_run_id(), prompt_version=PROMPT_VERSION,
                                  input_hash=document.source_sha256),
            extensions={PIPELINE: dict(basis.extensions[PIPELINE])})

    def _agreed(self, parts: list[Classification], a: Classification, b: Classification,
                task: ClassificationTask, document: Document, pathway: str) -> Classification:
        """The agreed label; evidence from the first reviewer whose quote was located."""
        basis = a if a.evidence or not b.evidence else b
        failed = list(dict.fromkeys(a.failed_criteria + b.failed_criteria))
        return _settle(self._final(basis, parts, document, failed), True, task, pathway=pathway)


def classifier(cfg: Config) -> LLMClassifier | DualReviewerClassifier:
    """`[llm] strategy`: single -> LLMClassifier, dual -> DualReviewerClassifier."""
    return (LLMClassifier if cfg.llm.strategy == "single" else DualReviewerClassifier)(llm.client(cfg))
