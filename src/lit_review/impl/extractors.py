"""Extraction form design (LitKit `FormDesigner`) and extraction (LitKit `FormExtractor`).
They take their LLM as a LitKit `LLMClient` and locate the model's quotes with
`litkit.evidence.locate`.

Confidence is 0.9 for a value the protocol accepts and 0.5 for one that needs a person (LitKit's
review threshold, 0.8, selects those). A quote may join several passages (with "..." or across
sentences): each is looked for in the text. A value that does not fit its field's type, or none of
whose quoted passages is found once, is recorded as not_reported with confidence 0.5, the model's
value and the problem in extensions["lit-review"], so a person enters it.
"""
from __future__ import annotations

import re
from typing import Literal

from litkit.compare import normalized_compare
from litkit.evidence import locate
from litkit.llm import LLMClient, LLMRequest, LLMResponse, current_run_id
from litkit.schemas import (
    Annotations,
    Document,
    ExtractionField,
    ExtractionForm,
    ExtractionRecord,
    Provenance,
)
from pydantic import BaseModel

from lit_review.core.config import Config
from lit_review.impl import llm
from lit_review.preparation import PIPELINE

PROMPT_VERSION = "extraction-v2"
ACCEPT, REVIEW = 0.9, 0.5
MAX_CHARS = 200_000  # article text sent to a model
FIELDS_PER_CALL = 10  # fields an extractor fills in one call
NOT_REPORTED = {"", "[nr]", "not reported"}

# between passages: a location note ("(Results, p.6)", or any short note right after a sentence),
# an ellipsis, or " | "
PASSAGE_BREAK = re.compile(r"\s*\([^()]*\bp\.\s*\d+[^()]*\)\s*|(?<=[.!?])\s*\([^()]{1,80}\)\s*"
                           r"|\s*(?:\.\.\.|…)\s*|\s+\|\s+")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")
MIN_WORDS = 4  # a shorter passage is too likely to occur in several places


def passages(quote: str) -> list[str]:
    """The passages of a quote, without location notes and ellipses."""
    return [x.strip(" .;|\"'") for x in PASSAGE_BREAK.split(quote) if len(x.split()) >= MIN_WORDS]


def _find(text: str, document: Document) -> list:
    """locate, then again with hyphens between letters dropped (a parser may have joined a
    word split at a line-end hyphen: rule-|based -> rulebased)."""
    spans = locate(text, document)
    joined = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", "", text)
    return spans if spans or joined == text else locate(joined, document)


def locate_quote(quote: str, document: Document) -> tuple[list, str | None]:
    """(spans of the passages found exactly once, problem if none is). A passage not found
    whole (e.g. a page header in between) is looked for sentence by sentence."""
    if not quote:
        return [], "no quote"
    spans, ambiguous = [], False
    for x in passages(quote) or [quote]:
        found = _find(x, document)
        parts = [found] if found else [_find(y, document) for y in SENTENCE.split(x) if len(y.split()) >= MIN_WORDS]
        spans += [f[0] for f in parts if len(f) == 1]
        ambiguous |= any(len(f) > 1 for f in parts)
    spans = list({(s.start, s.end): s for s in spans}.values())
    if spans:
        return spans, None
    return [], "quote matches several places" if ambiguous else "quote not found in the text"


class FieldAnswer(BaseModel):
    field: str
    value: str  # "" when the text does not report it
    quote: str = ""  # the sentence that states the value, verbatim
    confidence: Literal["high", "low"]


class Answers(BaseModel):
    answers: list[FieldAnswer]


class JudgeAnswer(BaseModel):
    reasoning: str
    value: str
    quote: str = ""
    confidence: Literal["high", "low"]


EXTRACTOR_RULES = """You are extracting data from a scientific paper for a literature review. Fill ONLY the
fields listed, one answer per field.
Rules:
- Base every answer SOLELY on the paper text. Never infer; never use outside knowledge.
- quote: one passage of the text that states the value, copied character for character: do not
  join separate sentences, shorten it with "..." or paraphrase it.
- If the text does not report a field, return an empty value and an empty quote.
- Follow each field's type: a number only; yes or no; one of the allowed values; several values
  separated by ';'.
- confidence: high only if the quote states the value directly; low if it is ambiguous."""

JUDGE_RULES = """Two extractors disagree on one field of a scientific paper. Decide the better-supported
value based ONLY on their quotes (and the paper text, when given); never use outside knowledge.
Critical check: verify that a quote answers THIS field's definition, not merely that a similar word or
number appears in it; a value its quote does not support counts as not reported. Return the value
(empty if the paper does not report it, in the field's format), its quote copied character for
character, your reasoning and your confidence (high only if the quote states the value directly)."""


def coerce(raw: str, field: ExtractionField) -> str | float | bool | list[str]:
    """A model's text answer as a value of the field's type; ValueError if it does not fit."""
    raw = raw.strip()
    if field.type == "number":
        return float(re.sub(r"[,\s]", "", raw))
    if field.type == "boolean":
        if raw.lower() in ("yes", "true"):
            return True
        if raw.lower() in ("no", "false"):
            return False
        raise ValueError(f"not a yes/no answer: {raw!r}")

    def allowed(x: str) -> str:
        if not field.categories:
            return x
        match = next((c for c in field.categories if c.casefold() == x.casefold()), None)
        if match is None:
            raise ValueError(f"{x!r} is not one of {field.categories}")
        return match

    if field.type == "category":
        return allowed(raw)
    if field.type == "list":
        return [allowed(x.strip()) for x in re.split(r"[;\n]", raw) if x.strip()]
    return raw


def _field_text(f: ExtractionField) -> str:
    extra = f" Allowed values: {', '.join(f.categories)}." if f.categories else ""
    kind = {"number": " A number only.", "boolean": " yes or no.", "list": " Several values separated by ';'."}
    return f'- "{f.name}" ({f.type}): {f.description}{extra}{kind.get(f.type, "")}'


def _text(document: Document) -> str:
    t = document.text
    return t if len(t) <= MAX_CHARS else t[:MAX_CHARS] + "\n[... truncated ...]"


class LLMFormDesigner:
    """Drafts the form's fields from the review question and a few included full texts."""

    def __init__(self, client: LLMClient):
        self.client = client

    def draft(self, instructions: str, samples: list[Document]) -> ExtractionForm:
        raise NotImplementedError("no LLM form designer yet: write extraction/form.json by hand "
                                  "(a LitKit ExtractionForm), then confirm it")


class DualExtractor:
    """Extractor A and B fill the form independently, several fields per call. Per field: the
    same value (or both not reported) given with high confidence is accepted; otherwise a judge
    picks from the two values and quotes, and reads the whole text if not confident; a judge that
    is still not confident leaves the value to a person. One record per field; its components are
    the A, B and judge records. Operations: extraction.extractor_a, extraction.extractor_b,
    extraction.judge."""

    strategy = "dual-extractor+judge"
    operations = ("extraction.extractor_a", "extraction.extractor_b", "extraction.judge")

    def __init__(self, client: LLMClient):
        self.client = client

    def extract(self, document: Document, form: ExtractionForm,
                annotations: Annotations | None) -> list[ExtractionRecord]:
        if many := [f.name for f in form.fields if f.cardinality == "many"]:
            raise ValueError(f"fields with cardinality 'many' are not supported by {self.strategy}: {many}")
        out = []
        for i in range(0, len(form.fields), FIELDS_PER_CALL):
            chunk = form.fields[i:i + FIELDS_PER_CALL]
            user = "Fields to extract:\n" + "\n".join(map(_field_text, chunk)) + f"\n\nPaper text:\n{_text(document)}"
            out += self._chunk(chunk, user, document, form)
        return out

    def _chunk(self, chunk: list[ExtractionField], user: str, document: Document,
               form: ExtractionForm) -> list[ExtractionRecord]:
        ra, rb = (self._ask(op, EXTRACTOR_RULES, user, Answers, document) for op in self.operations[:2])
        a, b = self._by_field(ra.output, chunk), self._by_field(rb.output, chunk)
        return [self._field(f, (a[f.name], ra), (b[f.name], rb), document, form) for f in chunk]

    @staticmethod
    def _by_field(answers: Answers, fields: list[ExtractionField]) -> dict[str, FieldAnswer]:
        """The answer per field; a field the model left out counts as not reported, low confidence."""
        given = {a.field: a for a in answers.answers}
        return {f.name: given.get(f.name) or FieldAnswer(field=f.name, value="", confidence="low") for f in fields}

    def _ask(self, op: str, system: str, user: str, schema: type[BaseModel], document: Document) -> LLMResponse:
        return self.client.complete(LLMRequest(op, [{"role": "system", "content": system},
                                                    {"role": "user", "content": user}], schema,
                                               metadata={"paper_id": document.paper_id}))

    def _record(self, role: str, ans: FieldAnswer | JudgeAnswer, r: LLMResponse, field: ExtractionField,
                document: Document, form: ExtractionForm) -> ExtractionRecord:
        raw, quote, problem, value, spans = ans.value.strip(), ans.quote.strip(), None, None, []
        if raw.lower() not in NOT_REPORTED:
            try:
                value = coerce(raw, field)
            except ValueError as e:
                problem = str(e)
            if value is not None:
                spans, problem = locate_quote(quote, document)
        reported = value is not None and problem is None  # LitKit: a reported value has evidence
        return ExtractionRecord(
            record_id=f"{document.document_id}:{field.name}:{role}", paper_id=document.paper_id,
            document_id=document.document_id, form_id=form.form_id, form_version=form.version, field=field.name,
            status="reported" if reported else "not_reported", value=value if reported else None,
            evidence=spans if reported else [],
            confidence=ACCEPT if ans.confidence == "high" and problem is None else REVIEW,
            provenance=r.provenance(producer=f"{self.strategy}.{role}", run_id=current_run_id(),
                                    prompt_version=PROMPT_VERSION, input_hash=document.source_sha256),
            extensions={PIPELINE: {"raw_value": raw, "quote": ans.quote, **({"problem": problem} if problem else {})}})

    def _field(self, field: ExtractionField, a: tuple[FieldAnswer, LLMResponse], b: tuple[FieldAnswer, LLMResponse],
               document: Document, form: ExtractionForm) -> ExtractionRecord:
        (va, ra), (vb, rb) = a, b
        parts = [self._record("extractor_a", va, ra, field, document, form),
                 self._record("extractor_b", vb, rb, field, document, form)]
        pa, pb = parts
        usable = "problem" not in pa.extensions[PIPELINE] and "problem" not in pb.extensions[PIPELINE]
        if usable and normalized_compare(pa.value, pb.value, field) and \
                (pa.value is None or va.confidence == vb.confidence == "high"):
            return self._final(pa, parts, document, field, True, agreement="agree")

        given = (f"Field:\n{_field_text(field)}\n\nExtractor A: value={va.value!r}\nQuote A: {va.quote!r}\n\n"
                 f"Extractor B: value={vb.value!r}\nQuote B: {vb.quote!r}")
        r = self._ask(self.operations[2], JUDGE_RULES, given, JudgeAnswer, document)
        parts.append(self._record("judge", r.output, r, field, document, form))
        if r.output.confidence != "high":
            r = self._ask(self.operations[2], JUDGE_RULES, f"{given}\n\nPaper text:\n{_text(document)}",
                          JudgeAnswer, document)
            parts.append(self._record("judge_fulltext", r.output, r, field, document, form))
        accepted = r.output.confidence == "high" and "problem" not in parts[-1].extensions[PIPELINE]
        return self._final(parts[-1], parts, document, field, accepted, agreement="judge",
                           judge_reasoning=r.output.reasoning)

    def _final(self, basis: ExtractionRecord, parts: list[ExtractionRecord], document: Document,
               field: ExtractionField, accepted: bool, **info) -> ExtractionRecord:
        return basis.model_copy(update={
            "record_id": f"{document.document_id}:{field.name}",
            "confidence": ACCEPT if accepted else REVIEW,
            "components": parts,
            "provenance": Provenance(producer=self.strategy, run_id=current_run_id(), prompt_version=PROMPT_VERSION,
                                     input_hash=document.source_sha256),
            "extensions": {PIPELINE: {**basis.extensions[PIPELINE], **info}},
        })


class SingleExtractor(DualExtractor):
    """One model fills the form, several fields per call. A value given with high confidence whose
    quote is located is accepted; anything else is left to a person. Operation:
    extraction.extractor_a."""

    strategy = "llm-single"
    operations = ("extraction.extractor_a",)

    def _chunk(self, chunk: list[ExtractionField], user: str, document: Document,
               form: ExtractionForm) -> list[ExtractionRecord]:
        r = self._ask(self.operations[0], EXTRACTOR_RULES, user, Answers, document)
        answers, out = self._by_field(r.output, chunk), []
        for f in chunk:
            rec = self._record("extractor", answers[f.name], r, f, document, form)
            out.append(self._final(rec, [rec], document, f, rec.confidence == ACCEPT, agreement="single"))
        return out


def extractor(cfg: Config) -> SingleExtractor | DualExtractor:
    """`[llm.strategy] extraction`: single -> SingleExtractor, dual -> DualExtractor."""
    return (SingleExtractor if cfg.llm.strategy_for("extraction") == "single" else DualExtractor)(llm.client(cfg))
