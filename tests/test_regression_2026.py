"""Regression on the 2026 Agentic AI Evaluation Review: imported with
scripts/import_agentic_2026.py, the pipeline must reproduce the numbers the review reported,
and its status must list the review's deviations from the defaults. The data stays outside
the repository:

    LITREVIEW_REGRESSION_DATA="<path to '2026 - Agentic AI Evaluation Review'>" uv run pytest tests/test_regression_2026.py

Where the pipeline and the 2026 files disagree, the test pins what the pipeline computes and
says why (docs/WORKFLOW.md §9); nothing is adjusted to fit.
"""
import csv
import importlib.util
import os
from pathlib import Path

import pytest

from lit_review.core.agreement import agreement
from lit_review.core.gates import ai_label
from lit_review.core.project import Project
from lit_review.stages import identification, retrieval
from lit_review.stages.screening import ScreeningStage
from lit_review.workflow import status

DATA = os.environ.get("LITREVIEW_REGRESSION_DATA")
pytestmark = pytest.mark.skipif(not DATA, reason="set LITREVIEW_REGRESSION_DATA to the 2026 review folder")


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> Project:
    spec = importlib.util.spec_from_file_location("import_2026", Path(__file__).parents[1] / "scripts/import_agentic_2026.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.run(Path(DATA), tmp_path_factory.mktemp("ai2026") / "review")


def rows(rel: str) -> list[dict]:
    with (Path(DATA) / rel).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def k(a) -> tuple:
    return round(a.kappa, 2), round(a.kappa_low, 2), round(a.kappa_high, 2), a.n


def test_identification(project):
    assert identification.counts(project) == {1: {"identified": 1711, "unique": 1266},
                                              2: {"identified": 1020, "unique": 711}}
    from lit_review import preparation as prep
    assert prep.dedup_result(project.data).n_removed == 754


def test_abstract_calibration(project):
    cal = ScreeningStage("abstract").calibration(project)
    assert [k(r.pairs["Qinglin|Zhaohui"]) for r in cal.rounds] == [(0.89, 0.67, 1.0, 20), (0.77, 0.34, 1.0, 20)]
    assert k(cal.pooled["Qinglin|Zhaohui"]) == (0.86, 0.66, 1.0, 40)
    assert round(cal.pooled["Qinglin|Zhaohui"].pabak, 2) == 0.9
    # the two disagreements (#16, #29) were dropped in 2026, never resolved (R5)
    assert [r.unresolved for r in cal.rounds] == [["M00016"], ["M00028"]]
    assert not cal.passed


def test_abstract_validation(project):
    s = ScreeningStage("abstract")
    val, ds = s.validation(project), s.decisions(project)
    assert len(val.gold) == 138  # calibration consensus 38 + test100
    # The 2026 report gives kappa 0.881, sensitivity 0.931, specificity 0.950 for the committed
    # V5 decisions, and kappa 1.0 on the 104 not flagged unsure. The stored V5-r3 decisions
    # (V5_fullcorpus_screened.csv) give higher numbers, and 113 papers not flagged: the report
    # was probably computed on an earlier run. Pinned here: what the stored decisions give.
    committed = agreement({p: ds[p].extensions["lit-review"]["committed"] for p in val.gold}, val.gold)
    assert (round(committed.kappa, 3), round(committed.sensitivity, 3), round(committed.specificity, 3)) == \
        (0.955, 0.966, 0.988)
    drop = val.ai_views["drop"]
    assert (drop.n, drop.kappa) == (113, 1.0)
    assert round(val.ai_views["as_include"].kappa, 3) == 0.855


def test_fulltext_calibration_and_validation(project):
    s = ScreeningStage("fulltext")
    cal = s.calibration(project)
    assert k(cal.pooled["Qinglin|Zhaohui"]) == (0.83, 0.5, 1.0, 20)
    assert cal.rounds[-1].unresolved == ["M00095"]  # the "split" paper, never adjudicated
    val, ds = s.validation(project, cal), s.decisions(project)
    v6 = val.rounds[0].consensus  # 2026 scored the V6 set only, UNSURE left out
    a = agreement({p: lab for p in v6 if (lab := ai_label(ds[p], "unsure", "drop"))}, v6)
    assert (a.n, round(a.kappa, 2), round(a.sensitivity, 2), round(a.specificity, 2)) == (63, 0.90, 0.98, 0.92)


def test_abstract_finals_match_except_unresolved(project):
    finals = {f.paper_id: f.labels[0] for f in ScreeningStage("abstract").finals(project)}
    old = {r["master_id"]: r["final_decision"].lower()
           for r in rows("2. abstract screening/10. V5 full corpus run/V5_fullcorpus_final_decisions.csv")}
    assert {p for p in old if finals.get(p) != old[p]} == {"M00016", "M00028"}
    assert sum(v == "include" for v in finals.values()) == 909  # 2026: 911, with the two above


def test_fulltext_finals_and_differences(project):
    s = ScreeningStage("fulltext")
    finals = {f.paper_id: f.labels[0] for f in s.finals(project)}
    pop = set(s.population(project))
    master = {r["master_id"]: r for r in rows("3. full-text screening/combined_R1_R2/fulltext_R1_R2_master.csv")}
    outside = {p for p, r in master.items() if r["screening_status"] == "screened" and p not in pop}
    # 38 papers excluded by the V5 abstract screen were screened at full text anyway, 9 of them
    # included in 2026 (the "nine round-1 includes" of the 2026-11-15 status page); M00016 and
    # M00028 (unresolved abstract calibration) are not abstract includes yet
    assert len(outside) == 40 and sum(master[p]["final_decision"] == "include" for p in outside) == 9
    pending = pop - set(finals)
    assert len(pending) == 91  # 90 round-2 UNSURE without returned decisions + M00095
    differ = {p for p in finals if master[p]["final_decision"] != finals[p]}
    # validation papers where the one reviewer disagreed with the AI: 2026 kept the AI decision
    assert {(master[p]["run_id"], master[p]["final_decision"], finals[p]) for p in differ} == \
        {("V6_validation", "include", "exclude"), ("V6_validation", "exclude", "include")}
    assert sum(v == "include" for v in finals.values()) == 499


def test_retrieval_reasons(project):
    c = retrieval.counts(project)
    assert {x: n for x, n in c.items() if x.startswith("not retrieved")} == {
        "not retrieved (cannot-download)": 46, "not retrieved (no-identifier)": 9, "not retrieved (withdrawn)": 2,
        "not retrieved (other)": 58, "not retrieved (not-in-language)": 1}


def test_status_lists_the_deviations(project):
    st = status(project)
    found = {(d.setting, d.requirement) for d in st.deviations}
    assert {("stages.abstract.calibration.gate_on", "R4"), ("stages.abstract.validation.reviewers_per_paper", "R7"),
            ("stages.abstract.validation.min_sensitivity", "R7"), ("stages.fulltext.calibration.blind", "R8"),
            ("stages.fulltext.screening.human_policy", "R6"), ("stages.fulltext.screening.require_reasons", "R10"),
            ("protocol.registration", "R1"), ("fulltext: decisions outside the stage", "R14")} <= found
    states = dict(st.states)
    assert states["abstract"].status == "in-progress" and "disagreements" in states["abstract"].message
    assert st.next.command == "litreview adjudicate abstract"
    # the 90 round-2 UNSURE papers went out again as LitReview sheets, same reviewers as in 2026
    assert sorted(p.name for p in project.outbox.glob("*.csv")) == ["fulltext-screening-01-ai-Qinglin.csv",
                                                                     "fulltext-screening-01-ai-Zhaohui.csv"]


def test_prisma_flow(project):
    from lit_review.reports import prisma
    f = prisma.flow(project)
    t = lambda c: sum(c.values())
    assert sum(t(c) for c in f.identified.values()) == 2731
    assert (t(f.duplicates), t(f.screened), t(f.screen_excluded), t(f.screen_pending)) == (754, 1977, 1066, 2)
    assert (t(f.sought), t(f.not_retrieved), t(f.assessed), t(f.excluded), t(f.assessed_pending), t(f.included)) == \
        (909, 116, 793, 203, 91, 499)
    assert (dict(f.screened), dict(f.included)) == ({1: 1266, 2: 711}, {1: 320, 2: 179})
    assert f.outside == 40 and not f.final


def test_extraction(project):
    """The 2026 extraction: form_v1 (94 fields), the AI records of 302 papers, the reviewers'
    checks. 291 of the 302 are final includes here; the other 11 were included through the
    V8 round-2 sheets that are missing (91 papers still wait)."""
    from collections import Counter

    from lit_review.stages import extraction as ex
    f = ex.form(project)
    assert (f.version, len(f.fields)) == (1, 94)
    ai, pop = ex.ai_records(project), set(ex.population(project))
    papers = {p for p, _ in ai}
    assert (len(ai), len(papers), len(papers & pop), len(pop - papers)) == (28388, 302, 291, 208)
    acts = Counter((h.reviewer, h.action) for h in ex.judgments(project))
    assert {r: acts[(r, "correct")] for r in ("Qinglin", "Xuguang", "Yuhang", "Hao", "Zhaohui")} == \
        {"Qinglin": 51, "Xuguang": 42, "Yuhang": 116, "Hao": 39, "Zhaohui": 57}
    assert sum(acts.values()) == 16944
    fs = Counter((x.result, x.basis) for x in ex.finals(project))
    assert fs == {("accepted", "reviewer_consensus"): 16080, ("corrected", "reviewer_consensus"): 292}
    st = ex.ExtractionStage().state(project)
    assert st.message == "208 included sources of evidence without AI records"
    assert [d.requirement for d in ex.ExtractionStage().deviations(project)] == ["R11"]  # no pilot
    from lit_review.reports.pages import extraction_page
    _, _, body = extraction_page(project)
    assert "The form was not piloted" in body
