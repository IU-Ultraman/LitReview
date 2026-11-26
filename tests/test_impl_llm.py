"""The LLM classifiers and extractor in impl/, with a scripted LLMClient: no network."""
import os

import pytest
from litkit.classification import check, check_evidence, classify
from litkit.extraction import extract
from litkit.llm import LLMResponse, OpenRouterClient, run_context
from litkit.schemas import (
    Document,
    ExtractionField,
    ExtractionForm,
    Paper,
    Paragraph,
    Provenance,
    Section,
    Sentence,
)
from test_workflow import calibrate, import_all, new_sheets, ok, outbox, root  # noqa: F401 (root: fixture)

from lit_review.classification import screening_tasks
from lit_review.core import gates, policy
from lit_review.core.config import defaults
from lit_review.core.project import Project
from lit_review.impl import classifiers, extractors
from lit_review.impl.classifiers import DualReviewerClassifier, LLMClassifier
from lit_review.impl.extractors import DualExtractor, SingleExtractor
from lit_review.stages.screening import ScreeningStage

NS = "lit-review"
CRITERIA = """## Question
Biobanks of adults.
## Inclusion
1. Adults
## Exclusion
1. Animal studies
## Full-text exclusion
1. No cohort data
"""
ABSTRACT, FULLTEXT = screening_tasks(CRITERIA)
PAPER = Paper(paper_id="P1", title="Biobank cohort of adults",
              abstract="We enrolled 500 participants in a biobank. Most participants were adults.")


class FakeLLM:
    """LLMClient answering from a script: per operation, a list of answers used in order, or one
    function of the request; an answer is a dict validated into the requested output type."""

    def __init__(self, script):
        self.script = {op: a if callable(a) else list(a) for op, a in script.items()}
        self.requests = []

    def complete(self, request):
        self.requests.append(request)
        answer = self.script[request.operation]
        answer = answer(request) if callable(answer) else answer.pop(0)
        return LLMResponse(output=request.output.model_validate(answer), model=f"fake/{request.operation}")

    def ops(self) -> list[str]:
        return [r.operation for r in self.requests]


def v(label, confidence="high", failed=(), quote="", rationale="because"):
    return {"label": label, "confidence": confidence, "failed_criteria": list(failed), "quote": quote,
            "rationale": rationale}


def abstract_doc(paper=PAPER) -> Document:
    return Document.from_abstract(paper, Provenance(producer="search-record", run_id="t"))


def fulltext_doc(sections: dict[str, str], paper_id="P1") -> Document:
    """A full text with one paragraph per section and sentences split at '. '."""
    text, secs = "", []
    for i, (title, body) in enumerate(sections.items()):
        start = len(text) + (2 if text else 0)
        text = f"{text}\n\n{body}" if text else body
        sents, pos = [], start
        for j, s in enumerate(body.split(". ")):
            sents.append(Sentence(id=f"s{i}.{j}", start=pos, end=pos + len(s)))
            pos += len(s) + 2
        secs.append(Section(id=f"sec{i}", title=title, paragraphs=[
            Paragraph(id=f"p{i}", start=start, end=len(text), sentences=sents)]))
    return Document(document_id=f"{paper_id}:fulltext:x", paper_id=paper_id, kind="fulltext", text=text,
                    sections=secs, parser="test", parser_version="1", provenance=Provenance(producer="t", run_id="t"))


def run(clf, document, task, paper=PAPER):
    with run_context("r1"):
        d = clf.classify(paper, document, task)
    check(d, task)
    check_evidence(d, document)
    return d


# --- classifiers -------------------------------------------------------------------


def test_dual_agree():
    llm = FakeLLM({"screening.reviewer_a": [v("include", quote="We enrolled 500 participants in a biobank.")],
                   "screening.reviewer_b": [v("include")]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, len(d.components), llm.ops()) == (["include"], 0.9, 2, [
        "screening.reviewer_a", "screening.reviewer_b"])
    assert d.extensions[NS]["pathway"] == "dual-agree" and d.evidence[0].text.startswith("We enrolled 500")
    assert d.provenance.producer == "dual-reviewer+judge" and d.provenance.run_id == "r1"
    assert d.components[0].provenance.model == "fake/screening.reviewer_a"
    assert "I1. Adults" in llm.requests[0].messages[1]["content"]  # criteria from the task
    assert "recall matters more" in llm.requests[0].messages[0]["content"]  # abstract-stage lenience


def test_dual_reconcile():
    llm = FakeLLM({"screening.reviewer_a": [v("include"), v("include")],
                   "screening.reviewer_b": [v("exclude", "low", ["E1"], rationale="maybe mice"), v("include")]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, d.extensions[NS]["pathway"], len(d.components)) == (
        ["include"], 0.9, "dual-reconciled", 4)
    assert "maybe mice" in llm.requests[2].messages[-1]["content"]  # A sees B's rationale
    assert [c.provenance.producer.split(".")[1] for c in d.components] == [
        "reviewer_a", "reviewer_b", "reviewer_a_reconsidered", "reviewer_b_reconsidered"]


def test_dual_judge():
    llm = FakeLLM({"screening.reviewer_a": [v("include")] * 2,
                   "screening.reviewer_b": [v("exclude", failed=["E1: animals"])] * 2,
                   "screening.judge": [v("exclude", failed=["E1"])]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.failed_criteria, d.confidence, d.extensions[NS]["pathway"], len(d.components)) == (
        ["exclude"], ["E1"], 0.9, "judge", 5)
    assert d.components[1].failed_criteria == ["E1"]  # "E1: animals" read as E1
    assert "Reviewer B: exclude" in llm.requests[-1].messages[1]["content"]


def test_unsure_judge_goes_to_a_person():
    llm = FakeLLM({"screening.reviewer_a": [v("include")] * 2, "screening.reviewer_b": [v("unsure", "low")] * 2,
                   "screening.judge": [v("include", "low")]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, d.extensions[NS]["leaning"]) == (["unsure"], 0.5, "include")
    assert d.components[-1].labels == ["include"]  # the judge's own decision is kept
    cfg = defaults().stages.abstract
    assert policy.routed(d, ABSTRACT, cfg.screening.model_copy(update={"human_policy": "ai_plus_uncertain"}))
    assert gates.ai_label(d, "unsure", cfg.validation.unsure) == "include"


def test_exclusion_without_criteria_is_asked_again():
    llm = FakeLLM({"screening.reviewer_a": [v("exclude"), v("exclude", failed=["FT1"]), v("exclude", failed=["FT1"])],
                   "screening.reviewer_b": [v("exclude"), v("exclude"), v("exclude", failed=["E1"])]})
    doc = fulltext_doc({"Results": "We report cohort data from 500 adults."})
    d = run(DualReviewerClassifier(llm), doc, FULLTEXT)
    assert "must list the failed criteria by id (I1, E1, FT1)" in llm.requests[1].messages[-1]["content"]
    a, b = d.components[:2]
    assert (a.labels, a.failed_criteria) == (["exclude"], ["FT1"])  # named one when asked again
    assert (b.labels, b.confidence, b.failed_criteria) == (["unsure"], 0.5, [])  # never named one
    assert (d.labels, d.failed_criteria, d.extensions[NS]["pathway"]) == (["exclude"], ["FT1", "E1"],
                                                                         "dual-reconciled")


def test_evidence_located_or_not():
    doc = abstract_doc()
    for quote, status, n in [("most participants WERE adults", "located", 1), ("Mice were fed", "not_found", 0),
                             ("participants", "ambiguous", 0), ("", "none", 0)]:
        llm = FakeLLM({"screening.reviewer_a": [v("include", quote=quote)],
                       "screening.reviewer_b": [v("include", quote=quote)]})
        d = run(DualReviewerClassifier(llm), doc, ABSTRACT)
        assert (d.extensions[NS]["quote_status"], len(d.evidence)) == (status, n), quote


def test_fulltext_judge_reads_methods_then_whole_text():
    doc = fulltext_doc({"Introduction": "Biobanks matter.", "Methods": "We enrolled 500 adults in a cohort.",
                        "Results": "Mice were used in a substudy."})
    llm = FakeLLM({"screening.reviewer_a": [v("include")] * 2,
                   "screening.reviewer_b": [v("exclude", failed=["E1"])] * 2,
                   "screening.judge": [v("include", "low"), v("include", quote="We enrolled 500 adults in a cohort")]})
    d = run(DualReviewerClassifier(llm), doc, FULLTEXT)
    first, second = [r.messages[1]["content"] for r in llm.requests if r.operation == "screening.judge"]
    assert "methods section only" in first and "We enrolled 500 adults" in first and "Mice" not in first
    assert "Mice were used" in second
    assert (d.labels, d.confidence, d.extensions[NS]["pathway"], len(d.components)) == (
        ["include"], 0.9, "judge-fulltext", 6)
    assert d.evidence[0].sentence_ids == ["s1.0"]
    assert "methods are authoritative" in llm.requests[0].messages[0]["content"]  # full-text rules


def test_llm_classifier_single_model():
    llm = FakeLLM({"screening.reviewer_a": [v("exclude", failed=["E1"]), v("include", "low")]})
    clf = LLMClassifier(llm)
    assert run(clf, abstract_doc(), ABSTRACT).labels == ["exclude"]
    d = run(clf, abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, d.extensions[NS]["leaning"]) == (["unsure"], 0.5, "include")


def test_classify_entry_point_accepts_the_decisions():
    mice = Paper(paper_id="P3", title="Diet in mice", abstract="Mice were fed a high fat diet.")

    def answer(request):
        mouse = "Mice were fed" in request.messages[1]["content"]
        return v("exclude", failed=["E1"], quote="Mice were fed") if mouse else v("include", quote="500 participants")

    llm = FakeLLM({op: answer for op in DualReviewerClassifier.operations})
    docs = {p.paper_id: abstract_doc(p) for p in (PAPER, mice)}
    res = classify([PAPER, mice], ABSTRACT, DualReviewerClassifier(llm), run_id="r2", documents=docs)
    assert res.failures == []
    assert {d.paper_id: d.labels[0] for d in res.outputs} == {"P1": "include", "P3": "exclude"}


def test_validation_run_through_the_screening_stage(root):  # noqa: F811
    for _ in range(2):
        calibrate(root, "abstract")
    before = outbox(root)
    ok(root, "validate", "new", "abstract")
    import_all(root, new_sheets(root, before))

    def answer(request):
        text = request.messages[1]["content"]
        if "Mice were fed" in text:
            return v("exclude", failed=["E1"], quote="Mice were fed a high fat diet.")
        return v("include", "low" if "unclear" in text else "high")

    clf = DualReviewerClassifier(FakeLLM({op: answer for op in DualReviewerClassifier.operations}))
    stage, project = ScreeningStage("abstract"), Project.open(root)
    run = stage.run_validation_ai(project, clf, run_id="val-1")
    assert run.signature == clf.signature and run.n > 0
    gate = stage.validation(project)
    assert gate.passed, gate.reasons
    assert stage.gate_problems(project, clf) == []
    labels = {d.labels[0] for d in stage.decisions(project).values()}
    assert labels <= {"include", "exclude", "unsure"} and "exclude" in labels


# --- extractor ---------------------------------------------------------------------

FORM = ExtractionForm(form_id="f", version=1, status="confirmed", fields=[
    ExtractionField(name="sample_size", description="Participants", type="number", required=True),
    ExtractionField(name="design", description="Study design", type="category", categories=["cohort", "RCT"],
                    required=True),
    ExtractionField(name="funding", description="Funder", required=True)])
DOC = fulltext_doc({"Methods": "We enrolled 1,200 adults in a cohort. The cohort ran for ten years",
                    "Results": "Of these, 1,150 completed follow-up."})


def ans(field, value="", quote="", confidence="high"):
    return {"field": field, "value": value, "quote": quote, "confidence": confidence}


def judge(value="", quote="", confidence="high"):
    return {"reasoning": "why", "value": value, "quote": quote, "confidence": confidence}


SIZE_Q, DESIGN_Q = "We enrolled 1,200 adults in a cohort", "The cohort ran for ten years"


def run_extractor(llm, cls=DualExtractor):
    with run_context("r1"):
        records = cls(llm).extract(DOC, FORM, None)
    return {r.field: r for r in records}


def test_extractor_agree_and_not_reported_in_one_call():
    a = {"answers": [ans("sample_size", "1,200", SIZE_Q), ans("design", "Cohort", DESIGN_Q), ans("funding")]}
    b = {"answers": [ans("sample_size", "1200", SIZE_Q), ans("design", "cohort", DESIGN_Q)]}  # funding left out
    llm = FakeLLM({"extraction.extractor_a": [a], "extraction.extractor_b": [b]})
    rs = run_extractor(llm)
    assert llm.ops() == ["extraction.extractor_a", "extraction.extractor_b"]  # all fields in one call each
    assert (rs["sample_size"].value, rs["sample_size"].confidence, rs["design"].value) == (1200.0, 0.9, "cohort")
    assert rs["sample_size"].evidence[0].text == SIZE_Q and len(rs["sample_size"].components) == 2
    assert (rs["funding"].status, rs["funding"].value, rs["funding"].confidence) == ("not_reported", None, 0.9)
    assert rs["sample_size"].record_id == f"{DOC.document_id}:sample_size"


def test_extractor_disagree_goes_to_the_judge():
    a = {"answers": [ans("sample_size", "1200", SIZE_Q), ans("design", "cohort", DESIGN_Q), ans("funding")]}
    b = {"answers": [ans("sample_size", "1150", "Of these, 1,150 completed follow-up"),
                     ans("design", "cohort", DESIGN_Q, "low"), ans("funding")]}
    llm = FakeLLM({"extraction.extractor_a": [a], "extraction.extractor_b": [b], "extraction.judge": [
        judge("1200", SIZE_Q), judge("cohort", DESIGN_Q, "low"), judge("cohort", DESIGN_Q, "low")]})
    rs = run_extractor(llm)
    size, design = rs["sample_size"], rs["design"]
    assert (size.value, size.confidence, len(size.components)) == (1200.0, 0.9, 3)
    assert size.extensions[NS]["agreement"] == "judge"
    assert (design.value, design.confidence, len(design.components)) == ("cohort", 0.5, 4)  # judge read the text
    judge_requests = [r for r in llm.requests if r.operation == "extraction.judge"]
    assert "Paper text" not in judge_requests[0].messages[1]["content"]
    assert "Paper text" in judge_requests[2].messages[1]["content"]


def test_extractor_type_errors_and_unlocated_quotes_need_a_person():
    a = {"answers": [ans("sample_size", "many", SIZE_Q), ans("design", "case report", DESIGN_Q), ans("funding")]}
    b = {"answers": [ans("sample_size", "many", SIZE_Q), ans("design", "cohort", "not in the paper"),
                     ans("funding")]}
    llm = FakeLLM({"extraction.extractor_a": [a], "extraction.extractor_b": [b],
                   "extraction.judge": [judge(confidence="low"), judge(confidence="low"),
                                        judge("cohort", "missing quote")]})
    rs = run_extractor(llm)
    size, design = rs["sample_size"], rs["design"]
    assert size.components[0].extensions[NS]["problem"].startswith("could not convert")
    assert (size.status, size.confidence) == ("not_reported", 0.5)
    assert design.components[0].extensions[NS]["problem"] == "'case report' is not one of ['cohort', 'RCT']"
    assert design.components[1].extensions[NS]["problem"] == "quote not found in the text"
    assert (design.status, design.confidence) == ("not_reported", 0.5)


def test_single_extractor_low_confidence_or_unlocated_needs_a_person():
    a = {"answers": [ans("sample_size", "1,200", SIZE_Q), ans("design", "cohort", DESIGN_Q, "low"),
                     ans("funding", "NIH", "not in the paper")]}
    llm = FakeLLM({"extraction.extractor_a": [a]})
    rs = run_extractor(llm, SingleExtractor)
    assert llm.ops() == ["extraction.extractor_a"]
    assert (rs["sample_size"].value, rs["sample_size"].confidence, len(rs["sample_size"].components)) == (1200.0, 0.9, 1)
    assert rs["sample_size"].extensions[NS]["agreement"] == "single"
    assert (rs["design"].value, rs["design"].confidence) == ("cohort", 0.5)
    assert (rs["funding"].status, rs["funding"].confidence) == ("not_reported", 0.5)
    assert rs["funding"].record_id == f"{DOC.document_id}:funding"
    res = extract([DOC], FORM, SingleExtractor(FakeLLM({"extraction.extractor_a": [a]})), run_id="r4")
    assert res.failures == [] and len(res.outputs) == 3


def test_extract_entry_point_accepts_the_records():
    a = {"answers": [ans("sample_size", "1200", SIZE_Q), ans("design", "RCT", DESIGN_Q), ans("funding")]}
    b = {"answers": [ans("sample_size", "1200", SIZE_Q), ans("design", "cohort", DESIGN_Q), ans("funding")]}
    llm = FakeLLM({"extraction.extractor_a": [a], "extraction.extractor_b": [b],
                   "extraction.judge": [judge("cohort", DESIGN_Q)]})
    res = extract([DOC], FORM, DualExtractor(llm), run_id="r3")
    assert res.failures == [] and len(res.outputs) == 3


# --- factories -----------------------------------------------------------------------


def test_factories_build_from_the_defaults():
    cfg = defaults()
    clf, ext = classifiers.classifier(cfg), extractors.extractor(cfg)
    assert isinstance(clf, DualReviewerClassifier) and isinstance(ext, DualExtractor)
    assert isinstance(clf.client, OpenRouterClient) and clf.client.models == cfg.llm.models
    assert clf.signature == ("dual-reviewer+judge screening-v1 screening.reviewer_a=claude_haiku_4_5,"
                             "screening.reviewer_b=gemini_2_5_flash,screening.judge=claude_sonnet_4_6")
    assert LLMClassifier(FakeLLM({})).signature == "llm-single screening-v1"  # a client without model names
    single = cfg.model_copy(update={"llm": cfg.llm.model_copy(update={"strategy": "single"})})
    clf, ext = classifiers.classifier(single), extractors.extractor(single)
    assert isinstance(clf, LLMClassifier) and isinstance(ext, SingleExtractor)
    assert clf.signature == "llm-single screening-v1 screening.reviewer_a=claude_haiku_4_5"
    with pytest.raises(NotImplementedError, match="form.json"):
        extractors.LLMFormDesigner(None).draft("", [])


def test_llm_log_goes_to_the_project_folder(root, monkeypatch, tmp_path):  # noqa: F811
    from lit_review import cli
    monkeypatch.delenv("LITKIT_LLM_LOG", raising=False)
    monkeypatch.setattr(cli, "_USER_LLM_LOG", None)
    ok(root, "status")
    assert os.environ["LITKIT_LLM_LOG"] == str(root.resolve() / "runs" / "llm_calls.jsonl")
    monkeypatch.setattr(cli, "_USER_LLM_LOG", str(tmp_path / "mine.jsonl"))
    ok(root, "status")
    assert os.environ["LITKIT_LLM_LOG"] == str(tmp_path / "mine.jsonl")
