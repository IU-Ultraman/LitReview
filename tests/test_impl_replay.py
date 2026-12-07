"""lit_review.impl.replay: recorded AI outputs given back through the pipeline's checks."""
import json

from litkit.classification import check
from litkit.extraction import extract
from litkit.llm import run_context
from test_impl_llm import ABSTRACT, DOC, FORM, PAPER, abstract_doc

from lit_review.impl import replay


def write(tmp_path, monkeypatch, classification=(), extraction=()):
    for name, lines in (("classification.jsonl", classification), ("extraction.jsonl", extraction)):
        (tmp_path / name).write_text("".join(json.dumps(x) + "\n" for x in lines))
    (tmp_path / "signature.txt").write_text("test outputs")
    monkeypatch.setenv(replay.ENV, str(tmp_path))


def test_passages_split_on_location_notes_and_ellipses():
    q = "We enrolled 1,200 adults in a cohort. (Methods, p.3) The cohort ran for ten years ... Of these, 1,150 completed"
    assert replay.passages(q) == ["We enrolled 1,200 adults in a cohort", "The cohort ran for ten years",
                                  "Of these, 1,150 completed"]


def test_passages_after_a_sentence_note_or_bar_and_found_by_sentence(tmp_path):
    q = "The cohort ran for ten years. (Methods, Design) | Of these, 1,150 completed follow-up."
    assert replay.passages(q) == ["The cohort ran for ten years", "Of these, 1,150 completed follow-up"]
    # a passage that is not in the text whole: its sentences are looked for one by one
    spans, problem = replay._locate("We enrolled 1,200 adults in a cohort. A page header here. The cohort ran "
                                    "for ten years", DOC)
    assert problem is None and [s.text for s in spans] == ["We enrolled 1,200 adults in a cohort.",
                                                           "The cohort ran for ten years"]
    spans, _ = replay._locate("We enrolled 1,200 adults in a co-hort", DOC)  # a hyphen the parser joined
    assert [s.text for s in spans] == ["We enrolled 1,200 adults in a cohort"]


def test_replay_classifier(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, classification=[
        {"task_id": ABSTRACT.task_id, "paper_id": "P1", "label": "exclude", "confidence": 0.9,
         "failed_criteria": ["E1", "X9"], "rationale": "animals"}])
    clf = replay.classifier(None)
    assert clf.signature == "replay test outputs"
    with run_context("r1"):
        d = clf.classify(PAPER, abstract_doc(), ABSTRACT)
    check(d, ABSTRACT)
    assert (d.labels, d.failed_criteria, d.provenance.run_id) == (["exclude"], ["E1"], "r1")


def test_replay_extractor_locates_each_passage(tmp_path, monkeypatch):
    write(tmp_path, monkeypatch, extraction=[
        {"paper_id": "P1", "field": "sample_size", "value": "1,200", "confidence": 0.9,
         "quote": "We enrolled 1,200 adults in a cohort (Methods, p.1) not in the paper at all here"},
        {"paper_id": "P1", "field": "design", "value": "cohort", "confidence": 0.9, "quote": "nowhere in this text"},
        {"paper_id": "P1", "field": "funding", "value": "", "confidence": 0.9, "quote": ""}])
    res = extract([DOC], FORM, replay.extractor(None), run_id="r2")
    assert res.failures == []
    rs = {r.field: r for r in res.outputs}
    assert (rs["sample_size"].value, rs["sample_size"].confidence) == (1200.0, 0.9)
    assert [e.text for e in rs["sample_size"].evidence] == ["We enrolled 1,200 adults in a cohort"]
    assert (rs["design"].status, rs["design"].confidence) == ("not_reported", 0.5)
    assert rs["design"].extensions["lit-review"]["problem"] == "quote not found in the text"
    assert (rs["funding"].status, rs["funding"].confidence) == ("not_reported", 0.9)
