"""The pipeline with fake implementations: a screening review (steps 1 -> 10) and a review of
given papers by study type."""
import csv

import pytest
from conftest import (
    TEXTS,
    FakeClassifier,
    FakeDesigner,
    FakeExtractor,
    FakeParser,
    FakeRetriever,
    FakeSearcher,
    dedup_by_doi,
    fill,
)
from litkit.schemas import ClassificationTask, Paper

from lit_review import classification as cl
from lit_review import extraction as ex
from lit_review import preparation as prep
from lit_review.report import report
from lit_review.review import import_review

CRITERIA = """## Question
Biobanks of adults.
## Inclusion
1. Adults
## Exclusion
- Animal studies
"""


def save_screening_tasks(data, criteria_md: str) -> None:
    for task in cl.screening_tasks(criteria_md):
        cl.save_task(data, task)


def test_review_end_to_end(tmp_path):
    data = tmp_path / "data"
    (tmp_path / "criteria.md").write_text(CRITERIA)
    save_screening_tasks(data, CRITERIA)
    task = cl.load_task(data, "fulltext-screening")
    assert [c.id for c in task.criteria] == ["I1", "E1"] and task.reasons_required_for == ["exclude"]

    # 2-3 search, dedup
    assert not prep.run_search(data, FakeSearcher(), "biobank", 10, run_id="r1").failures
    assert prep.run_dedup(data, dedup_by_doi).n_removed == 1

    # 4 abstract screening: P4 is "unsure" and goes to a reviewer
    assert len(cl.classify_papers(data, "abstract-screening", FakeClassifier(), run_id="r2").outputs) == 3
    assert cl.classify_papers(data, "abstract-screening", FakeClassifier(), run_id="r2b").outputs == []  # nothing left to do
    assert cl.export_review(data, "abstract-screening", tmp_path / "abs.csv") == 1
    fill(tmp_path / "abs.csv", tmp_path / "abs_done.csv", [{"reviewer": "Alice", "action": "correct", "value": "include"}])
    import_review(data, tmp_path / "abs_done.csv")
    finals = {f.paper_id: f for f in cl.finalize_task(data, "abstract-screening", run_id="r3")}
    assert {p: f.basis for p, f in finals.items()} == {"P1": "model-auto", "P3": "model-auto", "P4": "human"}
    assert cl.with_label(data, "abstract-screening", "include") == {"P1", "P4"}

    # 5-6 full text: P1 open access, P4 uploaded by hand
    res = prep.retrieve_fulltexts(data, [FakeRetriever()], run_id="r4", paper_ids=cl.with_label(data, "abstract-screening", "include"))
    assert {r.paper_id: r.status for r in res.outputs} == {"P1": "retrieved", "P4": "needs_upload"}
    (tmp_path / "P4.xml").write_text(TEXTS["P4"])
    prep.upload(data, "P4", tmp_path / "P4.xml", run_id="r5")
    assert len(prep.parse_fulltexts(data, FakeParser(), run_id="r6").outputs) == 2
    assert prep.parse_fulltexts(data, FakeParser(), run_id="r6b").outputs == []

    # 7 full-text screening
    assert len(cl.classify_papers(data, "fulltext-screening", FakeClassifier(), run_id="r7", paper_ids=cl.with_label(data, "abstract-screening", "include")).outputs) == 2
    cl.finalize_task(data, "fulltext-screening", run_id="r8")
    assert cl.with_label(data, "fulltext-screening", "include") == {"P1", "P4"}

    # 8-9 extraction: P4's value is unsure; two reviewers correct it
    ex.draft_form(data, FakeDesigner(), "biobank studies")
    with pytest.raises(ValueError, match="not confirmed"):
        ex.run_extraction(data, FakeExtractor(), run_id="r9")
    ex.confirm_form(data)
    assert len(ex.run_extraction(data, FakeExtractor(), run_id="r9").outputs) == 2
    assert ex.export_review(data, tmp_path / "ext.csv") == 1
    fill(tmp_path / "ext.csv", tmp_path / "ext_done.csv",
         [{"reviewer": r, "action": "correct", "value": "42"} for r in ("Alice", "Bob")])
    import_review(data, tmp_path / "ext_done.csv")
    results = ex.finalize_extraction(data, run_id="r10")
    assert sorted((f.result, f.value) for f in results) == [("accepted", 500.0), ("corrected", 42)]
    table = list(csv.DictReader((data / ex.TABLE).open()))
    assert sorted(r["value"] for r in table) == ["42", "500.0"]

    # 10 report
    rep = report(data, run_id="r11")
    assert rep["preparation"]["duplicates_removed"] == 1
    assert rep["classification"]["abstract-screening"] == {"classified": 3, "final": 3,
                                                           "labels": {"include": 2, "exclude": 1},
                                                           "criteria": {"E1": 1}}
    assert rep["classification"]["fulltext-screening"]["labels"] == {"include": 2}
    assert rep["extraction"] == {"papers": 2, "records": 2, "final": 2}


def test_unobtainable_and_bad_sheet(tmp_path):
    data = tmp_path / "data"
    save_screening_tasks(data, CRITERIA)
    prep.run_search(data, FakeSearcher(), "biobank", 10, run_id="r1")
    prep.run_dedup(data, dedup_by_doi)
    cl.classify_papers(data, "abstract-screening", FakeClassifier(), run_id="r2")
    cl.export_review(data, "abstract-screening", tmp_path / "abs.csv")
    with pytest.raises(FileExistsError):
        cl.export_review(data, "abstract-screening", tmp_path / "abs.csv")
    fill(tmp_path / "abs.csv", tmp_path / "bad.csv", [{"reviewer": "", "action": "correct", "value": "include"}])
    with pytest.raises(ValueError, match="row 2: reviewer is empty"):
        import_review(data, tmp_path / "bad.csv")
    fill(tmp_path / "abs.csv", tmp_path / "ok.csv", [{"reviewer": "Alice", "action": "correct", "value": "include"}])
    import_review(data, tmp_path / "ok.csv")
    cl.finalize_task(data, "abstract-screening", run_id="r3")
    prep.retrieve_fulltexts(data, [FakeRetriever()], run_id="r4", paper_ids=cl.with_label(data, "abstract-screening", "include"))
    assert prep.mark_unobtainable(data, "P4", run_id="r5").status == "not_retrieved"
    assert report(data, run_id="r6")["preparation"]["retrieval"]["not_retrieved"] == 1


def screened(tmp_path):
    """Abstracts screened and finalized: P1, P4 included (P4 by a reviewer), P3 excluded."""
    data = tmp_path / "data"
    save_screening_tasks(data, CRITERIA)
    prep.run_search(data, FakeSearcher(), "biobank", 10, run_id="r1")
    prep.run_dedup(data, dedup_by_doi)
    cl.classify_papers(data, "abstract-screening", FakeClassifier(), run_id="r2")
    cl.export_review(data, "abstract-screening", tmp_path / "abs.csv")
    fill(tmp_path / "abs.csv", tmp_path / "abs_done.csv", [{"reviewer": "Alice", "action": "correct", "value": "include"}])
    import_review(data, tmp_path / "abs_done.csv")
    cl.finalize_task(data, "abstract-screening", run_id="r3")
    return data


def test_revised_criteria_make_decisions_stale(tmp_path):
    data = screened(tmp_path)
    assert cl.with_label(data, "abstract-screening", "include") == {"P1", "P4"}
    save_screening_tasks(data, CRITERIA + "- Reviews\n")
    assert cl.with_label(data, "abstract-screening", "include") == set()  # old final decisions no longer count
    assert len(cl.classify_papers(data, "abstract-screening", FakeClassifier(), run_id="r4").outputs) == 3


def test_new_parser_version_reparses_and_rescreens(tmp_path):
    data = screened(tmp_path)
    prep.retrieve_fulltexts(data, [FakeRetriever()], run_id="r4", paper_ids=cl.with_label(data, "abstract-screening", "include"))
    prep.parse_fulltexts(data, FakeParser(), run_id="r5")
    assert len(cl.classify_papers(data, "fulltext-screening", FakeClassifier(), run_id="r6", paper_ids=cl.with_label(data, "abstract-screening", "include")).outputs) == 1

    class NewParser(FakeParser):
        version = "2"

    assert len(prep.parse_fulltexts(data, NewParser(), run_id="r7").outputs) == 1
    assert len(cl.classify_papers(data, "fulltext-screening", FakeClassifier(), run_id="r8", paper_ids=cl.with_label(data, "abstract-screening", "include")).outputs) == 1  # new document


def test_correction_of_the_wrong_type_is_not_applied(tmp_path):
    data = screened(tmp_path)
    prep.retrieve_fulltexts(data, [FakeRetriever()], run_id="r4", paper_ids=cl.with_label(data, "abstract-screening", "include"))
    (tmp_path / "P4.xml").write_text(TEXTS["P4"])
    prep.upload(data, "P4", tmp_path / "P4.xml", run_id="r5")
    prep.parse_fulltexts(data, FakeParser(), run_id="r6")
    cl.classify_papers(data, "fulltext-screening", FakeClassifier(), run_id="r7", paper_ids=cl.with_label(data, "abstract-screening", "include"))
    cl.finalize_task(data, "fulltext-screening", run_id="r8")
    ex.draft_form(data, FakeDesigner(), "biobank studies")
    ex.confirm_form(data)
    ex.run_extraction(data, FakeExtractor(), run_id="r9")
    assert ex.run_extraction(data, FakeExtractor(), run_id="r9b").outputs == []  # done documents are skipped
    ex.export_review(data, tmp_path / "ext.csv")
    fill(tmp_path / "ext.csv", tmp_path / "ext_done.csv",
         [{"reviewer": r, "action": "correct", "value": "about forty"} for r in ("Alice", "Bob")])
    import_review(data, tmp_path / "ext_done.csv")
    ex.finalize_extraction(data, run_id="r10")
    assert [r["paper_id"] for r in csv.DictReader((data / ex.TABLE).open())] == ["P1"]
    assert "cannot hold 'about forty'" in (data / "failures.jsonl").read_text()


STUDY_TYPE = ClassificationTask(task_id="study-type", input="abstract", instructions="What kind of study is it?",
                                labels=["primary", "review", "other"])


def test_given_papers_by_study_type(tmp_path):
    """No search and no screening: a given set of papers, classified by study type; only the
    primary studies are retrieved and extracted."""
    data = tmp_path / "data"
    given = [Paper(paper_id="P1", title="Biobank cohort of adults", abstract=TEXTS["P1"].split(". ", 1)[1]),
             Paper(paper_id="R1", title="Biobanks: a review", abstract="We review 20 biobanks.")]
    (tmp_path / "given.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in given))
    prep.import_papers(data, tmp_path / "given.jsonl")
    cl.save_task(data, STUDY_TYPE)
    cl.classify_papers(data, "study-type", FakeClassifier(), run_id="r1")
    cl.finalize_task(data, "study-type", run_id="r2")
    primary = cl.with_label(data, "study-type", "primary")
    assert primary == {"P1"} and cl.with_label(data, "study-type", "review") == {"R1"}

    assert [r.paper_id for r in prep.retrieve_fulltexts(data, [FakeRetriever()], run_id="r3",
                                                        paper_ids=primary).outputs] == ["P1"]
    prep.parse_fulltexts(data, FakeParser(), run_id="r4")
    ex.draft_form(data, FakeDesigner(), "cohort size", paper_ids=primary)
    ex.confirm_form(data)
    assert [r.paper_id for r in ex.run_extraction(data, FakeExtractor(), run_id="r5", paper_ids=primary).outputs] == ["P1"]
    rep = report(data, run_id="r6")
    assert rep["papers"] == 2 and rep["classification"]["study-type"]["labels"] == {"primary": 1, "review": 1}


def test_task_id_must_be_a_plain_name(tmp_path):
    bad = STUDY_TYPE.model_copy(update={"task_id": "../../extraction"})
    with pytest.raises(ValueError, match="letters, digits"):
        cl.save_task(tmp_path / "data", bad)


def test_metadata_only_decisions_count_as_done(tmp_path):
    """A classifier may decide from metadata alone (document_id None); re-runs skip those papers."""
    data = tmp_path / "data"
    prep.run_search(data, FakeSearcher(), "biobank", 10, run_id="r1")
    prep.run_dedup(data, dedup_by_doi)
    cl.save_task(data, STUDY_TYPE)

    class FromMetadata(FakeClassifier):
        def classify(self, paper, document, task):
            return super().classify(paper, document, task).model_copy(update={"document_id": None, "evidence": []})

    assert len(cl.classify_papers(data, "study-type", FromMetadata(), run_id="r2").outputs) == 3
    assert cl.classify_papers(data, "study-type", FromMetadata(), run_id="r3").outputs == []
