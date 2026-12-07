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

from lit_review.classification import screening_tasks, screening_tasks_from_prompts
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


def v(decision, confidence="high", failed=(), unsure=False, rationale="because"):
    return {"decision": decision, "unsure": unsure, "confidence": confidence, "failed_criteria": list(failed),
            "rationale": rationale}


A_OPS = {r: f"abstract.{r}" for r in ("reviewer_a", "reviewer_b", "judge")}
F_OPS = {r: f"fulltext.{r}" for r in ("reviewer_a", "reviewer_b", "judge")}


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
    llm = FakeLLM({A_OPS["reviewer_a"]: [v("include")], A_OPS["reviewer_b"]: [v("include")]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, len(d.components), llm.ops()) == (["include"], 0.9, 2, [
        "abstract.reviewer_a", "abstract.reviewer_b"])
    assert d.extensions[NS]["pathway"] == "dual-agree" and d.evidence == []
    assert d.provenance.producer == "dual-reviewer+judge" and d.provenance.run_id == "r1"
    assert d.components[0].provenance.model == "fake/abstract.reviewer_a"
    system = llm.requests[0].messages[0]["content"]
    assert "I1. Adults" in system and "recall matters" in system  # an older task: built-in rules, criteria
    assert '"include" or "exclude"' in system and "unsure:" in system  # the output asked for


def test_a_prompt_is_given_to_the_model_whole():
    a = "Screen abstracts.\n\nI1. ADULTS. Adults only.\n  I1a. detail\n\nE1. ANIMALS. Animal studies.\n"
    f = "Screen full texts.\n\n**I1. ADULTS** verified\n- **E1. ANIMALS.** in the methods\n- **FT1. NO DATA.** none\n"
    abstract, fulltext = screening_tasks_from_prompts(a, f)
    assert [(c.id, c.text) for c in abstract.criteria] == [("I1", "ADULTS. Adults only."), ("E1", "ANIMALS. Animal studies.")]
    assert [c.id for c in fulltext.criteria] == ["I1", "E1", "FT1"] and fulltext.reasons_required_for == ["exclude"]
    llm = FakeLLM({F_OPS["reviewer_a"]: [v("exclude", failed=["FT1", "E1"])]})
    d = run(LLMClassifier(llm), fulltext_doc({"Methods": "Mice only."}), fulltext)
    system, user = (m["content"] for m in llm.requests[0].messages)
    assert system.startswith("Screen full texts.") and "OUTPUT" in system and "FT) first" in system
    assert "recall matters" not in system and "Mice only." in user
    assert (d.labels, d.failed_criteria) == (["exclude"], ["FT1", "E1"])  # the main reason first
    with pytest.raises(ValueError, match="inclusion criteria differ"):
        screening_tasks_from_prompts(a, "I2. OTHER. x\nE1. ANIMALS. x\n")
    with pytest.raises(ValueError, match="belong to prompts/fulltext.md"):
        screening_tasks_from_prompts(f, f)


def test_dual_reconcile():
    llm = FakeLLM({A_OPS["reviewer_a"]: [v("include"), v("include", "medium")],
                   A_OPS["reviewer_b"]: [v("exclude", "low", ["E1"], True, "maybe mice"), v("include", "medium")]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, d.extensions[NS]["pathway"], len(d.components)) == (
        ["include"], 0.9, "dual-reconciled", 4)
    assert "maybe mice" in llm.requests[2].messages[-1]["content"]  # A sees B's rationale
    assert [c.provenance.producer.split(".")[1] for c in d.components] == [
        "reviewer_a", "reviewer_b", "reviewer_a_reconsidered", "reviewer_b_reconsidered"]


def test_a_person_checks_the_judge():
    llm = FakeLLM({A_OPS["reviewer_a"]: [v("include")] * 2,
                   A_OPS["reviewer_b"]: [v("exclude", failed=["E1: animals"])] * 2,
                   A_OPS["judge"]: [v("exclude", failed=["E1"])]})
    d = run(DualReviewerClassifier(llm), abstract_doc(), ABSTRACT)
    assert (d.labels, d.confidence, d.extensions[NS]["pathway"], len(d.components)) == (["unsure"], 0.5, "judge", 5)
    assert (d.extensions[NS]["leaning"], d.extensions[NS]["unsure_about"]) == ("exclude", ["E1"])
    assert d.components[1].failed_criteria == ["E1"]  # "E1: animals" read as E1
    assert d.components[-1].labels == ["exclude"]  # the judge's own decision is kept
    assert "Reviewer B: exclude" in llm.requests[-1].messages[1]["content"]
    cfg = defaults().stages.abstract
    assert policy.routed(d, ABSTRACT, cfg.screening.model_copy(update={"human_policy": "ai_plus_uncertain"}))
    assert gates.ai_label(d, "unsure", "as_include") == "include"
    assert gates.ai_label(d, "unsure", "leaning") == "exclude"  # as 2026 scored it


def test_exclusion_without_criteria_is_asked_again():
    llm = FakeLLM({F_OPS["reviewer_a"]: [v("exclude"), v("exclude", failed=["FT1"]), v("exclude", failed=["FT1"])],
                   F_OPS["reviewer_b"]: [v("exclude"), v("exclude"), v("exclude", failed=["E1"])]})
    doc = fulltext_doc({"Results": "We report cohort data from 500 adults."})
    d = run(DualReviewerClassifier(llm), doc, FULLTEXT)
    assert "must list the failed criteria by id (I1, E1, FT1)" in llm.requests[1].messages[-1]["content"]
    a, b = d.components[:2]
    assert (a.labels, a.failed_criteria) == (["exclude"], ["FT1"])  # named one when asked again
    assert (b.confidence, b.extensions[NS]["unsure"], b.failed_criteria) == (0.5, True, [])  # never named one
    assert (d.labels, d.failed_criteria, d.extensions[NS]["pathway"]) == (["exclude"], ["FT1", "E1"],
                                                                         "dual-reconciled")


def test_fulltext_judge_reads_the_methods():
    doc = fulltext_doc({"Introduction": "Biobanks matter.", "Methods": "We enrolled 500 adults in a cohort.",
                        "Results": "Mice were used in a substudy."})
    llm = FakeLLM({F_OPS["reviewer_a"]: [v("include")] * 2,
                   F_OPS["reviewer_b"]: [v("exclude", failed=["E1"])] * 2,
                   F_OPS["judge"]: [v("include")]})
    d = run(DualReviewerClassifier(llm), doc, FULLTEXT)
    (judged,) = [r.messages[1]["content"] for r in llm.requests if r.operation == "fulltext.judge"]
    assert "methods section" in judged and "We enrolled 500 adults" in judged and "Mice" not in judged
    assert (d.labels, d.extensions[NS]["leaning"], d.extensions[NS]["pathway"], len(d.components)) == (
        ["unsure"], "include", "judge", 5)
    assert "methods are authoritative" in llm.requests[0].messages[0]["content"]  # full-text rules


def test_llm_classifier_single_model():
    llm = FakeLLM({A_OPS["reviewer_a"]: [v("exclude", failed=["E1"]), v("include", "medium"),
                                         v("include", "high", unsure=True), v("exclude", "low", ["E1"])]})
    clf = LLMClassifier(llm)
    assert run(clf, abstract_doc(), ABSTRACT).labels == ["exclude"]
    assert run(clf, abstract_doc(), ABSTRACT).labels == ["include"]  # medium confidence stands (V5)
    for leaning in ("include", "exclude"):  # flagged unsure, or low confidence: a person decides
        d = run(clf, abstract_doc(), ABSTRACT)
        assert (d.labels, d.confidence, d.extensions[NS]["leaning"]) == (["unsure"], 0.5, leaning)


def test_each_screening_stage_has_its_own_strategy_and_models():
    cfg = defaults()
    cfg = cfg.model_copy(update={"llm": cfg.llm.model_copy(update={
        "strategy": {"abstract": "single", "fulltext": "dual", "extraction": "single"},
        "models": {**cfg.llm.models, "abstract.reviewer_a": "claude_opus_4_7"}})})
    llm = FakeLLM({A_OPS["reviewer_a"]: [v("include")], F_OPS["reviewer_a"]: [v("include")],
                   F_OPS["reviewer_b"]: [v("include")]})
    clf = classifiers.ScreeningClassifier(cfg, llm)
    run(clf, abstract_doc(), ABSTRACT)
    run(clf, fulltext_doc({"Methods": "Adults."}), FULLTEXT)
    assert llm.ops() == ["abstract.reviewer_a", "fulltext.reviewer_a", "fulltext.reviewer_b"]
    models = cfg.llm.resolved_models()
    assert (models["abstract.reviewer_a"], models["fulltext.reviewer_a"], models["fulltext.judge"]) == (
        "claude_opus_4_7", cfg.llm.models["screening.reviewer_a"], cfg.llm.models["screening.judge"])
    assert cfg.llm.model_for("abstract.judge") == cfg.llm.models["screening.judge"]


def test_classify_entry_point_accepts_the_decisions():
    mice = Paper(paper_id="P3", title="Diet in mice", abstract="Mice were fed a high fat diet.")

    def answer(request):
        mouse = "Mice were fed" in request.messages[1]["content"]
        return v("exclude", failed=["E1"]) if mouse else v("include")

    llm = FakeLLM({op: answer for op in A_OPS.values()})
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
            return v("exclude", failed=["E1"])
        return v("include", "low" if "unclear" in text else "high")

    clf = DualReviewerClassifier(FakeLLM({op: answer for op in A_OPS.values()}))
    stage, project = ScreeningStage("abstract"), Project.open(root)
    run = stage.run_validation_ai(project, clf, run_id="val-1")
    assert run.signature == clf.signature_for("abstract") and run.n > 0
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
    joined = {"answers": [ans("sample_size", "1,200", f"{SIZE_Q}. ... Of these, 1,150 completed follow-up."),
                          ans("design", "cohort"), ans("funding")]}
    rs = run_extractor(FakeLLM({"extraction.extractor_a": [joined]}), SingleExtractor)
    size = rs["sample_size"]  # two passages joined with "...": each found, so the quote counts
    assert (size.confidence, len(size.evidence), "problem" in size.extensions[NS]) == (0.9, 2, False)
    assert (rs["design"].status, rs["design"].extensions[NS]["problem"]) == ("not_reported", "no quote")
    assert rs["design"].extensions[NS]["raw_value"] == "cohort"  # the model's value, for the person
    from types import SimpleNamespace

    from lit_review.stages.extraction import _quotes, _shown
    strict = SimpleNamespace(config=SimpleNamespace(stages=SimpleNamespace(extraction=SimpleNamespace(
        run=SimpleNamespace(require_quotes=True)))))  # quotes required: the checker sees what the AI proposed
    assert _shown(strict, rs["design"]).startswith("NR (the AI proposed 'cohort'; no quote")
    assert _shown(strict, size) == "1200" and _quotes(rs["design"]).endswith("[no quote]")
    from lit_review.stages import extraction as stage
    loose = SimpleNamespace(config=SimpleNamespace(stages=SimpleNamespace(extraction=SimpleNamespace(
        run=SimpleNamespace(require_quotes=False)))))  # the default: the value counts, quote or not
    stage_form = stage.form
    stage.form = lambda _p: FORM
    try:
        assert stage.ai_value(loose, rs["design"]) == "cohort" and stage.ai_value(strict, rs["design"]) is None
        assert _shown(loose, rs["design"]) == "cohort"
    finally:
        stage.form = stage_form
    from lit_review.stages.extraction import ai_answer
    fields = {f.name: f for f in FORM.fields}  # the pilot judges the answer itself, quote found or not
    assert ai_answer(rs["design"], fields["design"]) == ("cohort", False)
    assert ai_answer(size, fields["sample_size"]) == (1200.0, True)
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
    cfg = defaults()  # every task single by default
    clf, ext = classifiers.classifier(cfg), extractors.extractor(cfg)
    assert isinstance(clf.by_stage["abstract"], LLMClassifier) and isinstance(ext, SingleExtractor)
    assert isinstance(clf.by_stage["abstract"].client, OpenRouterClient)
    assert clf.by_stage["abstract"].client.models == cfg.llm.resolved_models()
    assert clf.signature_for("fulltext") == "llm-single screening-v2 fulltext.reviewer_a=claude_haiku_4_5"
    assert LLMClassifier(FakeLLM({})).signature_for("abstract") == "llm-single screening-v2"  # no model names
    dual = cfg.model_copy(update={"llm": cfg.llm.model_copy(update={"strategy": "dual"})})  # an older review.toml
    clf, ext = classifiers.classifier(dual), extractors.extractor(dual)
    assert isinstance(clf.by_stage["fulltext"], DualReviewerClassifier) and isinstance(ext, DualExtractor)
    assert clf.signature_for("abstract") == ("dual-reviewer+judge screening-v2 abstract.reviewer_a=claude_haiku_4_5,"
                                             "abstract.reviewer_b=gemini_2_5_flash,abstract.judge=claude_sonnet_4_6")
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
