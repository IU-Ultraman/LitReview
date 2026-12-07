"""Screening classifiers (LitKit `Classifier`). They take their LLM as a LitKit `LLMClient`.

A screening task built from a prompt file (protocol/prompts/abstract.md, fulltext.md) is given
to the model whole, followed by the output this module asks for (OUTPUT): a decision (include
or exclude, the best judgement even when uncertain), an unsure flag, a confidence (high, medium,
low), the failed criteria (the main reason first; at full text a triggered FT criterion first)
and a rationale. An older task from criteria.md gets the built-in rules and its criteria.

A decision is accepted when it is not flagged unsure and its confidence is not low; otherwise it
needs a person. LitReview routes and scores on the label (`policy.routed`, `gates.ai_label`), so
such a decision carries the task's abstain label ("unsure"), and the label the model leaned to
is kept in extensions["lit-review"]["leaning"].

Each screening stage has its own strategy (`[llm.strategy] abstract / fulltext`) and models
(operations "abstract.reviewer_a", "fulltext.judge", ...):

- single: one model decides;
- dual (the 2026 full-text pipeline): reviewers A and B decide independently; agreement with
  high confidence is accepted. Otherwise each reconsiders once, seeing the other's decision and
  rationale; agreement that is not unsure or of low confidence is accepted. Otherwise a judge
  decides from the methods (at full text), and a person checks the judge's decision.
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Literal

from litkit.llm import LLMClient, LLMRequest, LLMResponse, current_run_id
from litkit.schemas import Classification, ClassificationTask, Document, Paper, Provenance
from pydantic import BaseModel, create_model

from lit_review.core.config import Config
from lit_review.impl import llm
from lit_review.preparation import PIPELINE

PROMPT_VERSION = "screening-v2"  # change it when a prompt changes: the validation gate is redone
ACCEPT, REVIEW = 0.9, 0.5
MAX_CHARS = 200_000  # article text sent to a model
EXCERPT_CHARS = 20_000  # methods excerpt the full-text judge reads

OUTPUT = """OUTPUT
Return one JSON object with exactly these fields:
- decision: {labels}. Your best judgement, even when you are uncertain.
- unsure: true when a person should check this paper (always when confidence is low, and as the
  rules above say), otherwise false. Where the rules above speak of an UNSURE decision, give
  your best decision and set unsure to true.
- confidence: "high", "medium" or "low".
- failed_criteria: the ids of the criteria the paper fails (inclusion criteria it does not meet,
  exclusion criteria it meets), the main reason first; at full text, a triggered full-text
  exclusion (FT) first. Required when excluding; when unsure, the criterion you are unsure
  about; empty when including.
- rationale: brief; name the criteria by id and cite the text (the abstract's words; at full
  text, the section, table or figure)."""

ABSTRACT_RULES = """- Missing information is not evidence against the article: do not assume a criterion is failed
  unless the title or abstract shows it. Exclude only on a clear disqualifying signal.
- When the text is ambiguous on a criterion, prefer include and mark it unsure: recall matters
  more than precision at this stage, and full-text screening follows."""

FULLTEXT_RULES = """- Verify every criterion in the methods and results, not only the abstract; where they
  contradict the abstract, the methods are authoritative.
- Exclude only when a specific criterion is verifiably failed; cite it and the section that
  shows it. Ambiguity about whether a criterion is met, or a section needed to verify it that is
  missing or unreadable, is unsure, not exclude."""

JUDGE = """JUDGING
Two reviewers did not agree with confidence; you adjudicate. Pick the better-supported decision
from the article text:
- A rationale that names a specific criterion and cites a specific passage or section is strong
  evidence; one that asserts a conclusion without citing the text is weak.
- Ambiguity about whether a criterion is met means unsure, not exclude. Keep exclude for
  criteria that are verifiably failed."""


def _decisions(task: ClassificationTask) -> tuple[str, ...]:
    return tuple(x for x in task.labels if x != task.abstain_label)


@lru_cache
def _verdict(labels: tuple[str, ...]) -> type[BaseModel]:
    """What a reviewer or the judge returns; decision is one of the task's labels (not the abstain one)."""
    return create_model("Verdict", decision=(Literal[labels], ...), unsure=(bool, False),
                        confidence=(Literal["high", "medium", "low"], ...), failed_criteria=(list[str], []),
                        rationale=(str, ...))


def _screening(task: ClassificationTask) -> bool:
    return {"include", "exclude"} <= set(task.labels) and bool(task.criteria)


def from_prompt(task: ClassificationTask) -> bool:
    """A task whose instructions are a whole screening prompt: it defines every criterion."""
    return bool(task.criteria) and all(re.search(rf"\b{re.escape(c.id)}\.", task.instructions) for c in task.criteria)


def _output(task: ClassificationTask) -> str:
    return OUTPUT.format(labels=" or ".join(f'"{x}"' for x in _decisions(task)))


def _system(task: ClassificationTask) -> str:
    """The prompt (or, for an older task, the built-in rules and the criteria) and the output."""
    if from_prompt(task):
        return f"{task.instructions.strip()}\n\n{_output(task)}"
    stage = "title/abstract" if task.input == "abstract" else "full-text"
    lines = [(f"You are screening one article for a literature review at the {stage} stage. Decide "
              f"({', '.join(_decisions(task))}) based ONLY on the article text given. Do not use outside "
              "knowledge about the authors, journal or topic."), "", "Rules:"]
    if _screening(task):
        lines += ["- include: the article meets every inclusion criterion and no exclusion criterion.",
                  "- exclude: the article fails at least one inclusion criterion or meets an exclusion criterion.",
                  ABSTRACT_RULES if task.input == "abstract" else FULLTEXT_RULES]
    return "\n".join(lines) + f"\n\n{_criteria(task)}\n\n{_output(task)}"


def _criteria(task: ClassificationTask) -> str:
    out = [task.instructions.strip()]
    for kind, title in (("inclusion", "Inclusion criteria (all must be met)"),
                        ("exclusion", "Exclusion criteria (any one excludes)")):
        if cs := [f"{c.id}. {c.text}" for c in task.criteria if c.kind == kind]:
            out.append(f"{title}:\n" + "\n".join(cs))
    if task.label_names:
        out.append("Labels: " + "; ".join(f"{x} ({task.label_names[x]})" if x in task.label_names else x
                                          for x in _decisions(task)))
    return "\n\n".join(x for x in out if x)


def _article(paper: Paper, text: str, what: str = "Article") -> str:
    cut = text if len(text) <= MAX_CHARS else text[:MAX_CHARS] + "\n[... truncated ...]"
    meta = f"Authors: {', '.join(paper.authors[:10])}\nYear: {paper.year or ''} | Journal: {paper.journal or ''}"
    return f"{what}:\n{meta}\n\n{cut}"


def _messages(system: str, user: str) -> list[dict]:
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _methods(document: Document) -> str:
    """The methods section(s) of a full text, at most EXCERPT_CHARS; "" if it has none."""
    text = "\n\n".join(document.text[p.start:p.end] for s, p in document.paragraphs() if "method" in s.title.lower())
    return text[:EXCERPT_CHARS]


def _ids(raw: list[str], task: ClassificationTask) -> list[str]:
    """The known criterion ids in a model's failed_criteria ("E1", "E1: animal studies", ...)."""
    known = {c.id.upper(): c.id for c in task.criteria}
    found = [known[m.upper()] for s in raw for m in re.findall(r"[A-Za-z]+\d+", s) if m.upper() in known]
    return list(dict.fromkeys(found))


def accepted(v: BaseModel) -> bool:
    """Not flagged unsure and not of low confidence: no person needs to check it."""
    return not v.unsure and v.confidence != "low"


def _ask(client: LLMClient, op: str, messages: list[dict], task: ClassificationTask,
         paper: Paper) -> tuple[BaseModel, LLMResponse]:
    """One verdict. A decision that must cite criteria but cites none is asked again once; still
    none flags it unsure with low confidence (an exclusion without a reason cannot stand)."""
    schema = _verdict(_decisions(task))

    def missing(v: BaseModel) -> bool:
        return v.decision in task.reasons_required_for and not _ids(v.failed_criteria, task)

    r = client.complete(LLMRequest(op, messages, schema, metadata={"paper_id": paper.paper_id}))
    if missing(v := r.output):
        known = ", ".join(c.id for c in task.criteria)
        r = client.complete(LLMRequest(op, [*messages, {"role": "assistant", "content": v.model_dump_json()},
                                            {"role": "user", "content": f"A decision {v.decision} must list the "
                                             f"failed criteria by id ({known}). Answer again."}],
                                       schema, metadata={"paper_id": paper.paper_id}))
        if missing(v := r.output):
            v = v.model_copy(update={"unsure": True, "confidence": "low",
                                     "rationale": f"[{v.decision} without a criterion] {v.rationale}"})
    return v, r


def _decision(producer: str, v: BaseModel, r: LLMResponse, paper: Paper, document: Document,
              task: ClassificationTask) -> Classification:
    """One model's verdict as a decision. A decision that needs failed criteria and has none (the
    model never named one) cannot stand: it carries the abstain label, the decision as leaning."""
    failed, label, ext = _ids(v.failed_criteria, task), v.decision, {"unsure": v.unsure, "confidence": v.confidence}
    if label in task.reasons_required_for and not failed and task.abstain_label:
        label, ext = task.abstain_label, {**ext, "leaning": v.decision}
    return Classification(
        paper_id=paper.paper_id, document_id=document.document_id, task_id=task.task_id, task_hash=task.hash(),
        labels=[label], failed_criteria=[] if label == task.abstain_label else failed, rationale=v.rationale,
        confidence=ACCEPT if accepted(v) else REVIEW,
        provenance=r.provenance(producer=producer, run_id=current_run_id(), prompt_version=PROMPT_VERSION,
                                input_hash=document.source_sha256),
        extensions={PIPELINE: ext})


def _settle(d: Classification, ok: bool, task: ClassificationTask, **info) -> Classification:
    """ACCEPT; or REVIEW with the abstain label (when the task has one), the model's leaning and
    the criteria it was unsure about."""
    ext = {**d.extensions.get(PIPELINE, {}), **info}
    update = {"confidence": ACCEPT if ok else REVIEW}
    if not ok and task.abstain_label:
        ext |= {"leaning": ext.get("leaning") or d.labels[0], "unsure_about": d.failed_criteria}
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
    """One model decides (any single-label task: screening, study type, ...), citing failed
    criteria when the task has criteria. Operation: <stage>.reviewer_a (abstract or fulltext)."""

    strategy = "llm-single"
    roles = ("reviewer_a",)

    def __init__(self, client: LLMClient):
        self.client = client

    def signature_for(self, stage: str) -> str:
        return _signature(self.strategy, self.client, [f"{stage}.{r}" for r in self.roles])

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        document = _check(paper, document, task)
        messages = _messages(_system(task), _article(paper, document.text))
        v, r = _ask(self.client, f"{task.input}.reviewer_a", messages, task, paper)
        return _settle(_decision(self.strategy, v, r, paper, document, task), accepted(v), task)


class DualReviewerClassifier:
    """Reviewer A and B, reconsidering, a judge (see the module docstring). Every decision is
    kept in `components`. Operations: <stage>.reviewer_a, <stage>.reviewer_b, <stage>.judge."""

    strategy = "dual-reviewer+judge"
    roles = ("reviewer_a", "reviewer_b", "judge")

    def __init__(self, client: LLMClient):
        self.client = client

    def signature_for(self, stage: str) -> str:
        return _signature(self.strategy, self.client, [f"{stage}.{r}" for r in self.roles])

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        document = _check(paper, document, task)
        op_a, op_b, op_j = (f"{task.input}.{r}" for r in self.roles)
        base = _messages(_system(task), _article(paper, document.text))

        def part(role: str, v: BaseModel, r: LLMResponse) -> Classification:
            return _decision(f"{self.strategy}.{role}", v, r, paper, document, task)

        def agree(a: BaseModel, b: BaseModel, strict: bool) -> bool:
            sure = (lambda v: accepted(v) and v.confidence == "high") if strict else accepted
            return a.decision == b.decision and sure(a) and sure(b)

        (a, ra), (b, rb) = _ask(self.client, op_a, base, task, paper), _ask(self.client, op_b, base, task, paper)
        parts = [part("reviewer_a", a, ra), part("reviewer_b", b, rb)]
        if agree(a, b, strict=True):
            return self._agreed(parts, parts[0], parts[1], task, document, "dual-agree")

        (a, ra), (b, rb) = (_ask(self.client, op_a, self._reconsider(base, a, b), task, paper),
                            _ask(self.client, op_b, self._reconsider(base, b, a), task, paper))
        parts += [part("reviewer_a_reconsidered", a, ra), part("reviewer_b_reconsidered", b, rb)]
        if agree(a, b, strict=False):
            return self._agreed(parts, parts[-2], parts[-1], task, document, "dual-reconciled")

        excerpt = _methods(document) if task.input == "fulltext" else ""
        reviewers = "\n".join(f"Reviewer {n}: {v.decision} (unsure {str(v.unsure).lower()}, confidence "
                               f"{v.confidence}; failed criteria: {', '.join(v.failed_criteria) or 'none'}). "
                               f"Rationale: {v.rationale}" for n, v in (("A", a), ("B", b)))
        what = "Article (methods section)" if excerpt else "Article"
        j, rj = _ask(self.client, op_j, _messages(f"{_system(task)}\n\n{JUDGE}",
                                                  f"{_article(paper, excerpt or document.text, what)}\n\n{reviewers}"),
                     task, paper)
        parts.append(part("judge", j, rj))
        # 2026: a person checks every decision the judge made
        return _settle(self._final(parts[-1], parts, document), False, task, pathway="judge")

    @staticmethod
    def _reconsider(base: list[dict], own: BaseModel, other: BaseModel) -> list[dict]:
        return [*base, {"role": "assistant", "content": own.model_dump_json()}, {"role": "user", "content": (
            f"The other reviewer decided: {other.decision} (unsure {str(other.unsure).lower()}, confidence "
            f"{other.confidence}; failed criteria: {', '.join(other.failed_criteria) or 'none'}).\n"
            f"Their rationale: \"{other.rationale}\"\n"
            "Reconsider your decision in light of their reasoning and the article. If you now agree, give "
            "their decision; otherwise keep yours and say briefly why.")}]

    def _final(self, basis: Classification, parts: list[Classification], document: Document,
               failed: list[str] | None = None) -> Classification:
        return Classification(
            paper_id=basis.paper_id, document_id=basis.document_id, task_id=basis.task_id,
            task_hash=basis.task_hash, labels=basis.labels,
            failed_criteria=basis.failed_criteria if failed is None else failed,
            rationale=basis.rationale, components=parts,
            provenance=Provenance(producer=self.strategy, run_id=current_run_id(), prompt_version=PROMPT_VERSION,
                                  input_hash=document.source_sha256),
            extensions={PIPELINE: dict(basis.extensions[PIPELINE])})

    def _agreed(self, parts: list[Classification], a: Classification, b: Classification,
                task: ClassificationTask, document: Document, pathway: str) -> Classification:
        """The agreed decision, with the failed criteria of both (A's first)."""
        failed = list(dict.fromkeys(a.failed_criteria + b.failed_criteria))
        return _settle(self._final(a, parts, document, failed), True, task, pathway=pathway)


class ScreeningClassifier:
    """The strategy of each screening stage ([llm.strategy] abstract / fulltext): the task's
    input ("abstract" or "fulltext") picks it."""

    strategy = "per-stage"

    def __init__(self, cfg: Config, client: LLMClient | None = None):
        client = client or llm.client(cfg)
        self.by_stage = {stage: (LLMClassifier if cfg.llm.strategy_for(stage) == "single"
                                 else DualReviewerClassifier)(client) for stage in ("abstract", "fulltext")}

    def signature_for(self, stage: str) -> str:
        return self.by_stage[stage].signature_for(stage)

    def classify(self, paper: Paper, document: Document | None, task: ClassificationTask) -> Classification:
        return self.by_stage[task.input].classify(paper, document, task)


def classifier(cfg: Config) -> ScreeningClassifier:
    """`[llm.strategy] abstract / fulltext`: single -> LLMClassifier, dual -> DualReviewerClassifier."""
    return ScreeningClassifier(cfg)
