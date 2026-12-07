"""The review workflow through the command line, with fake implementations: protocol, search
rounds, calibration and validation gates, the three human policies, adjudication, retrieval."""
import csv
import math
from pathlib import Path

import pytest
from conftest import corpus, extraction_gold, gold

from lit_review import classification as cl
from lit_review import preparation as prep
from lit_review.cli import main
from lit_review.core.agreement import agreement, passes
from lit_review.core.config import load_config
from lit_review.core.project import Project
from lit_review.workflow import status

CRITERIA = """## Question
Biobanks of adults.
## Inclusion
1. Adults
## Exclusion
1. Animal studies
"""  # an older project's criteria.md
PROMPTS = {"abstract": "Screen the title and abstract: biobanks of adults.\n\nI1. ADULTS. Studies of adults.\n\n"
                       "E1. ANIMALS. Animal studies.\n",
           "fulltext": "Screen the full text: biobanks of adults.\n\nI1. ADULTS. Verified in the methods.\n\n"
                       "E1. ANIMALS. Animal studies.\n\nFT1. NO DATA. No biobank data in the methods.\n"}


def write_prompts(root: Path, extra: str = "") -> None:
    for stage, text in PROMPTS.items():
        (root / "protocol" / "prompts" / f"{stage}.md").write_text(text + extra)

SETTINGS = """
[review]
reviewers = ["Ann", "Ben"]
adjudicator = "Cat"
[protocol]
registration = "OSF-TEST"
[implementations]
classifier = "conftest:make_classifier"
extractor = "conftest:make_extractor"
search_importer = "conftest:make_importer"
dedup = "conftest:make_dedup"
retrievers = "conftest:make_retrievers"
parsers = "conftest:make_parsers"
[stages.abstract.calibration]
round_size = 8
[stages.abstract.validation]
required = true
size = 8
[stages.fulltext.calibration]
round_size = 6
[stages.fulltext.validation]
required = true
size = 6
"""


def cli(root: Path, *args) -> int:
    return main(["--project", str(root), *args])


def ok(root: Path, *args) -> None:
    assert cli(root, *args) == 0, args


def answer(root: Path, sheet: Path, decide=None, reviewer_flip: set[str] = frozenset()) -> Path:
    """Fills a sheet from sheets/outbox into sheets/inbox: gold labels, except papers in
    reviewer_flip, which get the other label. decide(row) overrides."""
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    for r in rows:
        label = decide(r) if decide else gold(r["paper_id"], sheet.name.split("-")[0])
        if r["paper_id"] in reviewer_flip:
            label = "include" if label == "exclude" else "exclude"
        r["decision"], r["failed_criteria"] = label, "E1" if label == "exclude" else ""
    out = root / "sheets" / "inbox" / sheet.name
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    return out


def new_sheets(root: Path, before: set[Path]) -> list[Path]:
    return sorted(set((root / "sheets" / "outbox").glob("*.csv")) - before)


def outbox(root: Path) -> set[Path]:
    return set((root / "sheets" / "outbox").glob("*.csv"))


def stage_state(root: Path, name: str):
    return dict(status(Project.open(root)).states)[name]


def import_all(root: Path, sheets: list[Path], **kw) -> None:
    if sheets:
        ok(root, "import", *[str(answer(root, s, **kw)) for s in sheets])


@pytest.fixture
def root(tmp_path) -> Path:
    root = tmp_path / "review"
    main(["init", str(root), "--type", "scoping"])
    (root / "review.toml").write_text(SETTINGS)
    write_prompts(root)
    (tmp_path / "round1.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in corpus(48)))
    ok(root, "protocol", "lock")
    ok(root, "search", "add", str(tmp_path / "round1.jsonl"), "--round", "1", "--source", "pubmed",
       "--query", "biobank[tiab]", "--date", "2026-05-01")
    ok(root, "dedup")
    return root


def calibrate(root: Path, stage: str, flip: set[str] = frozenset()) -> None:
    before = outbox(root)
    ok(root, "calibrate", "new", stage)
    a, b = new_sheets(root, before)
    import_all(root, [a])
    ok(root, "import", str(answer(root, b, reviewer_flip=flip)))


def pass_gates(root: Path, stage: str) -> None:
    for _ in range(2):
        calibrate(root, stage)
    before = outbox(root)
    ok(root, "validate", "new", stage)
    import_all(root, new_sheets(root, before))
    ok(root, "validate", "run-ai", stage)


def finish_screening(root: Path, stage: str) -> None:
    before = outbox(root)
    ok(root, "screen", "export", stage)
    # a sheet sent by mistake is withdrawn: its rows go out again on a new sheet with the next export
    first, *rest = new_sheets(root, before)
    rows = sorted(r["paper_id"] for r in csv.DictReader(first.open()))
    ok(root, "withdraw", first.name)
    gone = root / "sheets" / "withdrawn" / first.name
    assert not first.exists() and cli(root, "import", str(gone)) == 1
    assert cli(root, "withdraw", first.name) == 1  # already withdrawn
    before = outbox(root)
    ok(root, "screen", "export", stage)
    again = new_sheets(root, before)  # dealt between the reviewers again
    assert sorted(r["paper_id"] for f in again for r in csv.DictReader(f.open())) == rows
    import_all(root, [*rest, *again])
    assert cli(root, "withdraw", again[0].name) == 1  # returned: no longer withdrawable
    before = outbox(root)
    ok(root, "adjudicate", stage)
    import_all(root, new_sheets(root, before))


# --- pieces ----------------------------------------------------------------------


def test_agreement_by_hand():
    a = {f"P{i}": x for i, x in enumerate(["include"] * 3 + ["exclude"] * 7)}
    b = {f"P{i}": x for i, x in enumerate(["include"] * 2 + ["exclude"] * 8)}
    g = agreement(a, b)
    # po 0.9, pe 0.3*0.2 + 0.7*0.8 = 0.62, kappa = 0.28 / 0.38
    assert (g.n, g.agreement, round(g.kappa, 4), g.pabak) == (10, 0.9, 0.7368, pytest.approx(0.8))
    assert (g.sensitivity, g.specificity, g.disagreements) == (1.0, 7 / 8, ["P2"])
    same = agreement({"P1": "include", "P2": "include"}, {"P1": "include", "P2": "include"})
    assert math.isnan(same.kappa) and same.agreement == 1.0
    assert passes(same, 0.80, 0.75) == []  # one label throughout, 100% agreement: the round passes
    assert passes(agreement({"P1": "include", "P2": "exclude"}, {"P1": "include", "P2": "include"}), 0.80)


def test_config_rejects_unknown_settings_and_lists_deviations(tmp_path):
    p = tmp_path / "review.toml"
    p.write_text("[stages.abstract.calibration]\nkapa_threshold = 0.7\n")
    with pytest.raises(ValueError, match="kapa_threshold"):
        load_config(p)
    p.write_text('[stages.abstract.calibration]\nkappa_threshold = 0.7\n'
                 '[stages.fulltext.screening]\nhuman_policy = "ai_plus_uncertain"\nrequire_reasons = []\n')
    from lit_review.core.config import deviations
    found = {(d.setting, d.requirement) for d in deviations(load_config(p))}
    assert {("stages.abstract.calibration.kappa_threshold", "R4"), ("stages.fulltext.screening.human_policy", "R6"),
            ("stages.fulltext.screening.require_reasons", "R10"), ("protocol.registration", "R1")} <= found


def test_protocol_lock_and_amend(tmp_path, capsys):
    root = tmp_path / "r"
    main(["init", str(root), "--type", "scoping"])
    ok(root, "status")  # a new project: every stage reports, nothing fails
    ok(root, "report")
    assert "next: edit protocol/protocol.md" in capsys.readouterr().out  # first the protocol; the AI drafts the prompts
    assert cli(root, "protocol", "lock") == 1  # the prompts are still the templates
    assert "still the template" in capsys.readouterr().err
    write_prompts(root)
    ok(root, "protocol", "lock")
    assert cli(root, "protocol", "lock") == 1
    write_prompts(root, "\nI2. HUMANS. Human participants.\n")
    assert stage_state(root, "protocol").status == "failed"
    assert cli(root, "protocol", "amend") == 1  # no reason
    ok(root, "protocol", "amend", "--reason", "add I2")
    st = stage_state(root, "protocol")
    assert st.status == "done" and st.message.startswith("v2")
    tasks = {t.task_id: t for t in cl.tasks(root / "data").values()}
    assert [c.id for c in tasks["abstract-screening"].criteria] == ["I1", "E1", "I2"]
    assert [c.id for c in tasks["fulltext-screening"].criteria] == ["I1", "E1", "FT1", "I2"]
    assert tasks["fulltext-screening"].instructions.startswith("Screen the full text")
    # the two prompts must define the same inclusion and exclusion criteria; FT only at full text
    (root / "protocol" / "prompts" / "abstract.md").write_text(PROMPTS["abstract"])
    assert stage_state(root, "protocol").status == "failed"
    assert cli(root, "protocol", "amend", "--reason", "x") == 1
    assert "the inclusion criteria differ" in capsys.readouterr().err
    (root / "protocol" / "prompts" / "abstract.md").write_text(PROMPTS["fulltext"] + "I2. HUMANS. x\n")
    assert cli(root, "protocol", "amend", "--reason", "x") == 1
    assert "belong to prompts/fulltext.md" in capsys.readouterr().err


def test_the_ai_drafts_the_screening_prompts_from_the_protocol(tmp_path):
    from litkit.llm import LLMResponse

    from lit_review.core.project import Project
    from lit_review.stages import protocol
    root = tmp_path / "r"
    main(["init", str(root), "--type", "scoping"])
    p = Project.open(root)
    asked = []

    class FakeAI:  # first a draft whose criteria differ, then a good one
        def complete(self, request):
            asked.append(request)
            bad = len(asked) == 1
            return LLMResponse(output=request.output(abstract=PROMPTS["abstract"] + ("I2. EXTRA. x\n" if bad else ""),
                                                     fulltext=PROMPTS["fulltext"]))
    with pytest.raises(ValueError, match="protocol.md first"):
        protocol.draft_prompts(p, FakeAI())  # nothing to draft from yet
    (root / "protocol" / "protocol.md").write_text("# Protocol\n\n## Review question\nAdults with asthma.\n")
    assert stage_state(root, "protocol").actions[0].command == "litreview protocol draft-prompts"
    (root / "protocol" / "prompts" / "abstract.md").write_text("my own edits\n")
    assert protocol.draft_prompts(p, FakeAI()) == ["protocol/prompts/abstract.md", "protocol/prompts/fulltext.md"]
    assert len(asked) == 2 and "the inclusion criteria differ" in asked[1].messages[-1]["content"]  # sent back once
    assert "Adults with asthma" in asked[0].messages[1]["content"] and asked[0].operation == "protocol.prompts"
    assert (root / "protocol" / "prompts" / "abstract.md").read_text().strip() == PROMPTS["abstract"].strip()
    kept = list((root / "protocol" / "prompts" / "previous").iterdir())
    assert [f.read_text() for f in kept] == ["my own edits\n"]  # the team's edits are kept
    st = stage_state(root, "protocol")
    assert st.actions[0].command.startswith("edit protocol/prompts/abstract.md") and st.actions[1].command == \
        "litreview protocol lock"
    ok(root, "protocol", "lock")

    # after the lock too, with the team's own instructions (notes left out, placeholders filled)
    drafting = root / "protocol" / "prompts" / "drafting.md"
    assert "precision first" in drafting.read_text()  # written with the default the first time
    drafting.write_text("<!-- a note -->\nOur rules for a {kind} review ({frame}).\n")
    asked.clear()
    protocol.draft_prompts(p, FakeAI())
    assert asked[0].messages[0]["content"] == "Our rules for a scoping review (PCC: population, concept, context)."
    drafting.write_text("")  # emptied: the default again
    assert "precision first" in protocol.drafting_instructions(p)


def test_an_older_project_screens_with_criteria_md(tmp_path):
    import shutil
    root = tmp_path / "old"
    main(["init", str(root), "--type", "scoping"])
    shutil.rmtree(root / "protocol" / "prompts")
    (root / "protocol" / "criteria.md").write_text(CRITERIA)
    ok(root, "protocol", "lock")
    tasks = cl.tasks(root / "data")
    assert [c.id for c in tasks["abstract-screening"].criteria] == ["I1", "E1"]
    assert tasks["abstract-screening"].instructions == "Biobanks of adults."


# --- a whole review --------------------------------------------------------------


def test_review_with_ai_as_second_reviewer(root, capsys):
    assert stage_state(root, "abstract").actions[0].command == "litreview calibrate new abstract"
    assert cli(root, "screen", "run", "abstract") == 1  # no gate passed yet

    # calibration round 1: Ben disagrees on one paper; the adjudicator resolves it
    before = outbox(root)
    ok(root, "calibrate", "new", "abstract")
    a, b = new_sheets(root, before)
    first = next(csv.DictReader(a.open()))["paper_id"]
    import_all(root, [a])
    assert stage_state(root, "abstract").status == "waiting-for-people"
    ok(root, "import", str(answer(root, b, reviewer_flip={first})))
    assert "disagreements to resolve" in stage_state(root, "abstract").message
    before = outbox(root)
    ok(root, "adjudicate", "abstract")
    import_all(root, new_sheets(root, before))
    st = stage_state(root, "abstract")
    assert st.status == "failed" and "κ" in st.message  # 7 of 8 agree: kappa below 0.80
    calibrate(root, "abstract")
    calibrate(root, "abstract")  # the latest round passes, at least two rounds
    assert "validation not started" in stage_state(root, "abstract").message

    before = outbox(root)
    ok(root, "validate", "new", "abstract")
    import_all(root, new_sheets(root, before))
    ok(root, "validate", "run-ai", "abstract")
    assert stage_state(root, "abstract").actions[0].command == "litreview screen run abstract"

    ok(root, "screen", "run", "abstract")
    finish_screening(root, "abstract")
    st = stage_state(root, "abstract")
    assert st.status == "done", st
    data = root / "data"
    assert cl.with_label(data, "abstract-screening", "include") == {p.paper_id for p in corpus(48)
                                                                     if gold(p.paper_id) == "include"}
    bases = {f.basis for f in cl.finals(data, "abstract-screening")}
    assert bases == {"human", "adjudicated"}  # never the AI alone

    # retrieval: papers ending in 9 need an upload; three are uploaded, one is unavailable
    ok(root, "fulltext", "retrieve")
    st = stage_state(root, "retrieval")
    assert st.status == "waiting-for-people" and st.waiting_for == ["9.pdf  Study 9", "19.pdf  Study 19", "29.pdf  Study 29", "39.pdf  Study 39"]  # by number
    for p in ("W009", "W019", "W029"):
        (root / f"{p}.xml").write_text(f"Study {p}. We enrolled 500 participants in a biobank.")
        ok(root, "fulltext", "upload", p, str(root / f"{p}.xml"))
    assert cli(root, "fulltext", "upload", "W039", str(root / "W009.xml").replace(".xml", ".txt")) == 1
    assert cli(root, "fulltext", "unavailable", "W039") == 1  # needs a reason
    ok(root, "fulltext", "unavailable", "W039", "--reason", "cannot-download")
    ok(root, "fulltext", "parse")
    assert stage_state(root, "retrieval").status == "done"

    pass_gates(root, "fulltext")
    ok(root, "screen", "run", "fulltext")
    finish_screening(root, "fulltext")
    assert stage_state(root, "fulltext").status == "done"
    assert all(f.failed_criteria for f in cl.finals(data, "fulltext-screening") if f.labels == ["exclude"])

    extract(root, capsys)

    ok(root, "report")
    from lit_review.reports import builders, prisma
    assert len(list((root / "reports").glob("*.html"))) == len(builders(Project.open(root))) == 15
    f = prisma.flow(Project.open(root))
    total = lambda c: sum(c.values())
    included = cl.with_label(data, "fulltext-screening", "include")
    assert f.final and (total(f.screened), total(f.screen_excluded), total(f.sought), total(f.not_retrieved),
                        total(f.assessed), total(f.included)) == (48, 12, 36, 1, 35, len(included))
    assert total(f.excluded) + total(f.included) == total(f.assessed)
    html = (root / "reports" / "prisma.html").read_text()
    assert "Records screened (n = 48)" in html and "Not final" not in html

    capsys.readouterr()
    ok(root, "status")
    out = capsys.readouterr().out
    assert "next: nothing to do" in out
    assert "R4 stages.abstract.calibration.round_size = 8 (default 25)" in out  # smaller than JBI's 25

    systematic(root, capsys)


def fill_value(root: Path, sheet: Path, answer) -> Path:
    """answer(row) -> value (None: leave the row empty); writes the filled copy to sheets/inbox."""
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    for r in rows:
        r["value"] = answer(r) or ""
    out = root / "sheets" / "inbox" / sheet.name
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    return out


TOOL = """| Domain | Question | Judgements |
| --- | --- | --- |
| D1 Selection | Bias in the selection of participants? | low \\| some concerns \\| high |
| D2 Measurement | Bias in measurement of the outcome? | low \\| some concerns \\| high |
"""
OUTCOMES = """| Outcome | Measure | Design | Description |
| --- | --- | --- | --- |
| response | RR | rct | Response at 12 weeks |
| score | MD | observational | Symptom score at 12 weeks |
"""


def systematic(root: Path, capsys) -> None:
    """The same review as a systematic review: appraisal, effect data, meta-analysis, GRADE."""
    from lit_review.stages.appraisal import AppraisalStage
    from lit_review.stages.effects import analyses
    (root / "review.toml").write_text(SETTINGS.replace("[review]\n", '[review]\ntype = "systematic"\n'))
    assert stage_state(root, "appraisal").actions[0].command == "litreview appraise export"
    assert cli(root, "appraise", "export") == 1  # writes the RoB 2 template first
    assert "RoB 2" in (root / "protocol" / "appraisal_tool.md").read_text()
    (root / "protocol" / "appraisal_tool.md").write_text(TOOL)

    # appraisal: Ann and Ben agree except on one study's D2; the adjudicator decides it
    before = outbox(root)
    ok(root, "appraise", "export")
    ann, ben = new_sheets(root, before)
    pids = sorted({r["paper_id"] for r in csv.DictReader(ann.open())})
    judge = lambda r: "high" if r["paper_id"] == pids[0] and r["target_id"] == "D2 Measurement" else "low"
    ok(root, "import", str(fill_value(root, ann, judge)),
       str(fill_value(root, ben, lambda r: "some concerns" if (r["paper_id"], r["target_id"]) == (pids[0], "D2 Measurement")
                      else judge(r))))
    st = stage_state(root, "appraisal")
    assert [a.command for a in st.actions] == ["litreview appraise adjudicate"], st
    before = outbox(root)
    ok(root, "appraise", "adjudicate")
    (adj,) = new_sheets(root, before)
    ok(root, "import", str(fill_value(root, adj, lambda r: "some concerns")))
    assert stage_state(root, "appraisal").status == "done"
    tab = AppraisalStage().table(Project.open(root))
    assert tab[pids[0]] == {"D1 Selection": "low", "D2 Measurement": "some concerns", "overall": "some concerns"}
    assert all(r["overall"] == "low" for p, r in tab.items() if p != pids[0])

    # effect data: both reviewers chart the same numbers; one study does not report the score
    (root / "protocol" / "outcomes.md").write_text(OUTCOMES)
    nums = {pid: i for i, pid in enumerate(pids)}

    def data(r):
        i, (outcome, col) = nums[r["paper_id"]], r["target_id"].split(":")
        if outcome == "score":
            return "NR" if i == 0 else {"mean_int": 10 + i % 3, "sd_int": 2, "n_int": 30, "mean_ctl": 11,
                                        "sd_ctl": 2.5, "n_ctl": 30}[col]
        return {"events_int": i % 5 + 2, "total_int": 50, "events_ctl": i % 7 + 5, "total_ctl": 50}[col]
    before = outbox(root)
    ok(root, "effects", "export")
    ok(root, "import", *[str(fill_value(root, s, lambda r: str(data(r)))) for s in new_sheets(root, before)])
    assert stage_state(root, "effects").status == "done"

    # GRADE: both outcomes downgraded once (imprecision); the observational one also upgraded once
    before = outbox(root)
    ok(root, "certainty", "export")
    grade = lambda r: {"imprecision": "serious", "large_effect": "large", "dose_response": "no",
                       "confounding": "no"}.get(r["target_id"], "not serious")
    ok(root, "import", *[str(fill_value(root, s, grade)) for s in new_sheets(root, before)])
    an = {a.outcome.name: a for a in analyses(Project.open(root))}
    assert (len(an["response"].effects), len(an["score"].effects)) == (len(pids), len(pids) - 1)
    assert an["score"].not_reported == [pids[0]]
    assert (an["response"].certainty, an["score"].certainty) == ("moderate", "low")  # high-1; low-1+1
    assert an["response"].pooled.k == len(pids) and 0 <= an["response"].pooled.i2 <= 1

    ok(root, "report")
    html = (root / "reports" / "meta-analysis.html").read_text()
    assert "Summary of findings" in html and "<svg" in html
    assert "Two reviewers independently appraised" in (root / "reports" / "appraisal.html").read_text()
    ok(root, "export")
    for f in ("11-appraisal/table.csv", "12-meta-analysis/summary_of_findings.csv",
              "12-meta-analysis/study_effects.csv", "12-meta-analysis/grade.csv"):
        assert (root / "results" / f).exists(), f
    for st in ("appraisal", "effects", "certainty"):
        assert stage_state(root, st).status == "done", st
    figs = root / "results" / "figures"
    for name in ("prisma-flow", "sources-by-year", "field-setting", "appraisal-traffic-light", "appraisal-summary",
                 "forest-response", "forest-score"):
        for fmt in ("pdf", "png", "svg"):
            assert (figs / f"{name}.{fmt}").stat().st_size > 1000, f"{name}.{fmt}"
    assert (figs / "funnel-response.png").exists() == (len(pids) >= 10)


FORM = """| Field | Type | Description |
| --- | --- | --- |
| sample_size | number | Number of participants |
| setting | category: biobank \\| clinic | Where the data come from |
"""


def fill_extraction(root: Path, sheet: Path, answer) -> Path:
    """answer(row) -> (check, value); writes the filled copy to sheets/inbox."""
    rows = list(csv.DictReader(sheet.open(encoding="utf-8")))
    for r in rows:
        r["check"], r["value"] = answer(r)
    out = root / "sheets" / "inbox" / sheet.name
    with out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    return out


def extract(root: Path, capsys) -> None:
    """Extraction after full-text screening: form, pilot with one disagreement, AI run, every
    record checked, one correction settled by the adjudicator."""
    from lit_review.stages import extraction
    st = stage_state(root, "extraction")
    assert st.actions[0].command == "edit protocol/extraction_form.md"
    assert cli(root, "extract", "pilot", "new") == 1  # no form yet
    (root / "protocol" / "extraction_form.md").write_text(FORM)
    ok(root, "form", "confirm")
    assert stage_state(root, "extraction").actions[0].command == "litreview extract pilot new"
    assert cli(root, "extract", "run") == 1  # no pilot yet

    # a round drawn by mistake is withdrawn: its sheets leave the outbox and cannot be imported
    assert cli(root, "extract", "pilot", "withdraw") == 1  # nothing to withdraw
    before = outbox(root)
    ok(root, "extract", "pilot", "new")
    mistaken = new_sheets(root, before)
    ok(root, "extract", "pilot", "withdraw")
    assert not any(s.exists() for s in mistaken)
    gone = root / "sheets" / "withdrawn" / mistaken[0].name
    assert gone.exists() and cli(root, "import", str(gone)) == 1

    before = outbox(root)
    ok(root, "extract", "pilot", "new")
    ann, ben = new_sheets(root, before)
    first = next(csv.DictReader(ann.open()))
    gold_ = lambda r: ("", extraction_gold(r["paper_id"], r["field"]))
    wrong = lambda r: ("", "7") if (r["paper_id"], r["field"]) == (first["paper_id"], "sample_size") else gold_(r)
    ok(root, "import", str(fill_extraction(root, ann, gold_)), str(fill_extraction(root, ben, wrong)))
    ok(root, "extract", "pilot", "run-ai")
    assert stage_state(root, "extraction").actions[0].command == "litreview extract adjudicate"
    before = outbox(root)
    ok(root, "extract", "adjudicate")
    (adj,) = new_sheets(root, before)
    ok(root, "import", str(fill_extraction(root, adj, lambda r: ("ann", ""))))
    p = Project.open(root)
    r = extraction.evaluate_pilot(p, extraction.pilots(p)[-1])
    assert r.complete and r.ai == 1.0 and r.human < 1.0
    assert stage_state(root, "extraction").actions[0].command == "litreview extract run"

    ok(root, "extract", "run")
    before = outbox(root)
    ok(root, "extract", "export")
    sheets_ = new_sheets(root, before)
    target = next(csv.DictReader(sheets_[0].open()))
    corr = lambda r: ("wrong", "501") if r["target_id"] == target["target_id"] else ("correct", "")
    ok(root, "import", *[str(fill_extraction(root, s, corr)) for s in sheets_])
    before = outbox(root)
    ok(root, "extract", "adjudicate")
    (adj,) = new_sheets(root, before)
    ok(root, "import", str(fill_extraction(root, adj, lambda r: ("ai", ""))))
    st = stage_state(root, "extraction")
    assert st.status == "done", st
    table = list(csv.DictReader((root / "data" / "extraction" / "table.csv").open()))
    assert len(table) == len(extraction.population(p)) and all(t["sample_size"] for t in table)

    ok(root, "export")  # the whole review as files, start to end
    res = root / "results"
    for f in ("00-protocol/prompts/abstract.md", "01-identification/searches.csv", "02-deduplication/unique_records.csv",
              "03-abstract-screening/7-final_decisions.csv", "04-fulltext-retrieval/retrieval.csv",
              "05-fulltext-screening/7-final_decisions.csv", "06-extraction/2-pilot_1.csv",
              "06-extraction/7-data_table.csv", "07-prisma/flow.csv", "08-reports/prisma.html",
              "09-audit/audit.csv", "README.md"):
        assert (res / f).exists(), f
    finals_ = list(csv.DictReader((res / "03-abstract-screening/7-final_decisions.csv").open()))
    assert len(finals_) == len(prep.papers(root / "data"))
    assert len(list(csv.DictReader((res / "06-extraction/5-final_values.csv").open()))) == \
        len(table) * len(extraction.form(p).fields)
    assert "NOT FINAL" not in (res / "README.md").read_text()

    # results: characteristics table and summary of the charted data (PRISMA-ScR 18, 20, 21)
    from lit_review import synthesis as sy
    chars = list(csv.DictReader((res / "10-synthesis/characteristics.csv").open()))
    assert len(chars) == len(table) and {"first_author", "year", "sample_size", "setting"} <= set(chars[0])
    summary = {(r["field"], r["value"]): int(r["sources"]) for r in csv.DictReader((res / "10-synthesis/summary.csv").open())}
    biobank = sum(t["setting"] == "biobank" for t in table)
    assert summary[("setting", "biobank")] == biobank and summary[("setting", "not reported")] == len(table) - biobank
    (size,) = list(csv.DictReader((res / "10-synthesis/numbers.csv").open()))
    sizes = sorted(float(t["sample_size"]) for t in table)
    assert (float(size["min"]), float(size["max"]), int(size["reported"])) == (sizes[0], sizes[-1], len(sizes))
    assert sy.results_text(p).startswith(f"{len(table)} sources of evidence were included")
    assert "Characteristics of the included sources" in (root / "reports" / "synthesis.html").read_text()


def test_validation_is_optional_and_import_reads_the_inbox(root):
    (root / "review.toml").write_text(SETTINGS.replace("required = true", "required = false"))
    assert cli(root, "screen", "run", "abstract") == 1  # calibration stays required
    before = outbox(root)
    ok(root, "calibrate", "new", "abstract")
    for s in new_sheets(root, before):
        answer(root, s)  # filled into sheets/inbox
    (root / "sheets" / "inbox" / "notes.csv").write_text("a,b\n1,2\n")
    assert cli(root, "import") == 1  # every sheet in sheets/inbox; the one that is no sheet is refused
    assert [f.name for f in (root / "sheets" / "inbox").iterdir()] == ["notes.csv"]  # the others moved away
    assert len(list((root / "sheets" / "imported").iterdir())) == 2
    (root / "sheets" / "inbox" / "notes.csv").unlink()
    calibrate(root, "abstract")
    st = stage_state(root, "abstract")
    assert st.actions[0].command == "litreview screen run abstract"  # no validation set needed
    ok(root, "screen", "run", "abstract")


def test_failed_gate_blocks_the_run_unless_forced(root, capsys):
    calibrate(root, "abstract", flip=set())
    before = outbox(root)
    ok(root, "calibrate", "new", "abstract")
    a, b = new_sheets(root, before)
    ids = [r["paper_id"] for r in csv.DictReader(a.open())]
    import_all(root, [a])
    ok(root, "import", str(answer(root, b, reviewer_flip=set(ids[:3]))))
    ok(root, "adjudicate", "abstract")
    st = stage_state(root, "abstract")
    assert st.status == "waiting-for-people"
    sheet = root / "sheets" / "outbox" / "abstract-adjudication-01.csv"
    ok(root, "import", str(answer(root, sheet)))
    assert stage_state(root, "abstract").status == "failed"
    assert cli(root, "screen", "run", "abstract") == 1
    ok(root, "screen", "run", "abstract", "--force")
    assert cli(root, "validate", "new", "abstract") == 1  # calibration failed
    used = set(ids) | {r["paper_id"] for s in (root / "sheets" / "outbox").glob("abstract-calibration-1-*.csv")
                       for r in csv.DictReader(s.open())}
    given = root / "given.csv"
    pick = sorted({p.paper_id for p in prep.papers(root / "data")} - used)[:4]
    given.write_text("paper_id\n" + "\n".join(pick) + "\n")
    before = outbox(root)
    ok(root, "validate", "new", "abstract", "--papers", str(given), "--force")
    assert {r["paper_id"] for s in new_sheets(root, before) for r in csv.DictReader(s.open())} == set(pick)
    capsys.readouterr()
    ok(root, "status")
    out = capsys.readouterr().out
    assert "R7 abstract: screen run" in out
    assert "abstract: abstract-validation-1 = 'papers given by the team'" in out
    assert "abstract: abstract-validation-1 = 'drawn before calibration passed'" in out


def test_ai_plus_uncertain_routes_unsure_and_audits_excludes(root):
    (root / "review.toml").write_text(SETTINGS + '[stages.abstract.screening]\nhuman_policy = "ai_plus_uncertain"\n'
                                      "audit_fraction = 0.5\n")
    pass_gates(root, "abstract")
    ok(root, "screen", "run", "abstract")
    before = outbox(root)
    ok(root, "screen", "export", "abstract")
    made = new_sheets(root, before)
    project = Project.open(root)
    from lit_review.stages.screening import ScreeningStage
    s = ScreeningStage("abstract")
    run = {d.decision_id: d for d in s._run_decisions(project)}
    by_reason = {}
    for a in s.assignments(project):
        by_reason.setdefault(a.reason, []).append(run[a.decision_id])
    assert all(d.labels == ["unsure"] for d in by_reason["policy"])
    assert by_reason["audit"] and all(d.labels == ["exclude"] for d in by_reason["audit"])
    assert len(by_reason["policy"]) == sum(d.labels == ["unsure"] for d in run.values())
    shown = [r["shown"] for f in made if "-ai-" in f.name for r in csv.DictReader(f.open())]
    assert shown and all(x.startswith("unsure") for x in shown)  # routed papers show the AI output
    assert all(not r["shown"] for f in made if "-blind-" in f.name for r in csv.DictReader(f.open()))
    import_all(root, made)
    assert stage_state(root, "abstract").status == "done"
    assert "model-auto" in {f.basis for f in cl.finals(root / "data", "abstract-screening")}


def test_dual_human_asks_both_reviewers(root):
    (root / "review.toml").write_text(SETTINGS + '[stages.abstract.screening]\nhuman_policy = "dual_human"\n')
    pass_gates(root, "abstract")
    ok(root, "screen", "run", "abstract")
    before = outbox(root)
    ok(root, "screen", "export", "abstract")
    made = new_sheets(root, before)
    papers = [{r["paper_id"] for r in csv.DictReader(f.open())} for f in made]
    assert len(made) == 2 and papers[0] == papers[1]
    import_all(root, made)
    assert stage_state(root, "abstract").status == "done"


def test_search_update_reuses_the_gates(root, tmp_path):
    pass_gates(root, "abstract")
    ok(root, "screen", "run", "abstract")
    finish_screening(root, "abstract")
    (tmp_path / "round2.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in corpus(10, start=45)))
    ok(root, "search", "add", str(tmp_path / "round2.jsonl"), "--round", "2", "--source", "pubmed",
       "--query", "biobank[tiab]", "--date", "2026-10-08")
    assert stage_state(root, "identification").actions[0].command == "litreview dedup"
    ok(root, "dedup")
    assert stage_state(root, "identification").details == ["round 1: 48 records → 48 unique",
                                                            "round 2: 10 records → 6 unique"]
    assert "6 records without an AI decision" in stage_state(root, "abstract").message
    ok(root, "screen", "run", "abstract")  # same task, same classifier: the gates still hold
    finish_screening(root, "abstract")
    assert stage_state(root, "abstract").status == "done"


def test_amendment_needs_new_calibration(root):
    pass_gates(root, "abstract")
    write_prompts(root, "\nE2. CHILDREN. Studies of children only.\n")
    assert stage_state(root, "abstract").status == "blocked"
    ok(root, "protocol", "amend", "--reason", "add E2")
    assert stage_state(root, "abstract").message == "calibration not started"


def test_bad_sheet_rows_are_refused(root):
    before = outbox(root)
    ok(root, "calibrate", "new", "abstract")
    sheet = new_sheets(root, before)[0]
    assert cli(root, "import", str(answer(root, sheet, decide=lambda r: "unsure"))) == 1  # people decide
    rows = list(csv.DictReader(sheet.open()))
    rows[0]["paper_id"] = "W999"
    bad = root / "sheets" / "inbox" / "bad.csv"
    with bad.open("w", newline="") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)
    assert cli(root, "import", str(bad)) == 1


def test_a_bare_project_name_goes_under_the_reviews_home(tmp_path, monkeypatch, capsys):
    from lit_review.core.project import locate, reviews_home
    monkeypatch.setenv("LITREVIEW_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    assert main(["init", "rev1", "--type", "scoping"]) == 0
    assert (tmp_path / "home" / "rev1" / "review.toml").exists()
    assert main(["--project", "rev1", "next"]) == 0
    assert main(["init", "./here", "--type", "scoping"]) == 0 and (tmp_path / "here" / "review.toml").exists()
    assert locate("here") == Path("here")  # a project in the current folder wins
    assert locate("sub/x") == Path("sub/x") and locate("/abs") == Path("/abs")
    monkeypatch.delenv("LITREVIEW_HOME")
    assert reviews_home() == Path(__file__).resolve().parents[1] / "reviews"  # the LitReview folder


def test_the_type_of_review_is_chosen_at_the_start(tmp_path, monkeypatch, capsys):
    import sys

    from lit_review.workflow import render
    # no --type and no terminal: an error, not a silent default
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert main(["init", str(tmp_path / "none")]) == 1
    assert "--type scoping or --type systematic" in capsys.readouterr().err
    assert not (tmp_path / "none" / "review.toml").exists()
    # in a terminal: asked
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter(["3", "2"])  # a wrong answer is asked again
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert main(["init", str(tmp_path / "sys")]) == 0
    assert "Which type of review?" in capsys.readouterr().out
    assert main(["init", str(tmp_path / "sco"), "--type", "scoping"]) == 0

    sys_, sco = Project.open(tmp_path / "sys"), Project.open(tmp_path / "sco")
    assert sys_.config.review.type == "systematic" and sco.config.review.type == "scoping"
    # the protocol templates of each type
    assert "PICO" in (sys_.root / "protocol" / "protocol.md").read_text()
    assert "PRISMA 2020" in (sys_.root / "protocol" / "protocol.md").read_text()
    assert "PCC" in (sco.root / "protocol" / "protocol.md").read_text()
    assert "PRISMA-ScR" in (sco.root / "protocol" / "protocol.md").read_text()
    assert "PICO" in (sys_.root / "protocol" / "prompts" / "abstract.md").read_text()
    assert "FT1." in (sys_.root / "protocol" / "prompts" / "fulltext.md").read_text()
    for p in (sys_, sco):  # either template is refused at the lock
        assert main(["--project", str(p.root), "protocol", "lock"]) == 1
        assert "still the template" in capsys.readouterr().err

    # the stages of each type, named as in that type of review
    base = ["protocol", "identification", "abstract", "retrieval", "fulltext", "extraction"]
    assert [n for n, _ in status(sco).states] == base
    assert [n for n, _ in status(sys_).states] == [*base, "appraisal", "effects", "certainty"]
    toml = sco.root / "review.toml"
    toml.write_text(toml.read_text().replace("[stages.appraisal]\nenabled = false", "[stages.appraisal]\nenabled = true"))
    sco = Project.open(sco.root)
    assert [n for n, _ in status(sco).states] == [*base, "appraisal"]
    text = render(sco, status(sco))
    assert "scoping review (JBI, PRISMA-ScR)" in text and "Data charting [extraction]" in text
    assert "Critical appraisal [appraisal]" in text
    text = render(sys_, status(sys_))
    assert "systematic review (PRISMA 2020)" in text and "Data extraction [extraction]" in text
    assert "Risk of bias [appraisal]" in text and "Certainty of evidence (GRADE) [certainty]" in text


def test_a_search_is_withdrawn_only_before_screening(root, tmp_path):
    from lit_review import preparation as prep
    (tmp_path / "wrong.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in corpus(10, start=100)))
    ok(root, "search", "add", str(tmp_path / "wrong.jsonl"), "--round", "1", "--source", "embase",
       "--query", "x", "--date", "2026-05-01")
    ok(root, "dedup")
    assert len(prep.papers(Project.open(root).data)) == 58
    wrong = prep.searches(Project.open(root).data)[-1].run.provenance.run_id
    ok(root, "search", "withdraw", wrong)  # deduplicates again without it
    data = Project.open(root).data
    assert len(prep.papers(data)) == 48 and len(prep.searches(data, include_withdrawn=True)) == 2
    assert stage_state(root, "identification").details == ["round 1: 48 records → 48 unique"]
    assert cli(root, "search", "withdraw", wrong) == 1  # already withdrawn
    ok(root, "calibrate", "new", "abstract")
    first = prep.searches(data)[0].run.provenance.run_id
    assert cli(root, "search", "withdraw", first) == 1  # screening has begun


# --- small reviews and short calibration rounds -----------------------------------------


def small_review(tmp_path: Path, n: int) -> Path:
    root = tmp_path / f"small-{n}"
    main(["init", str(root), "--type", "scoping"])
    (root / "review.toml").write_text(SETTINGS.replace("required = true", "required = false"))
    write_prompts(root)
    (tmp_path / f"r{n}.jsonl").write_text("".join(p.model_dump_json() + "\n" for p in corpus(n)))
    ok(root, "protocol", "lock")
    ok(root, "search", "add", str(tmp_path / f"r{n}.jsonl"), "--round", "1", "--source", "pubmed", "--query", "q",
       "--date", "2026-05-01")
    ok(root, "dedup")
    return root


def calibration_round(root: Path, flip: int = 0) -> None:
    """A round: Ann answers gold, Ben gives the other label on the first `flip` papers; the
    adjudicator (gold) settles them."""
    before = outbox(root)
    ok(root, "calibrate", "new", "abstract")
    ann, ben = new_sheets(root, before)
    ids = [r["paper_id"] for r in csv.DictReader(ann.open())]
    ok(root, "import", str(answer(root, ann)), str(answer(root, ben, reviewer_flip=set(ids[:flip]))))
    if flip:
        before = outbox(root)
        ok(root, "adjudicate", "abstract")
        import_all(root, new_sheets(root, before))


def test_a_review_smaller_than_the_calibration_rounds_ends_on_the_peoples_decisions(tmp_path):
    from lit_review.gui import availability
    from lit_review.stages import retrieval
    root = small_review(tmp_path, 6)  # rounds of 8: the first round takes every record
    calibration_round(root, flip=1)
    p, st = Project.open(root), stage_state(root, "abstract")
    off = availability.disabled(p, "abstract", st)
    assert "no papers left" in off["calibrate-abstract"]  # greyed with the reason, not a failing button
    assert cli(root, "calibrate", "new", "abstract") == 1
    assert st.status == "done" and "screened by both reviewers" in st.message  # no AI run: none is left to screen
    from lit_review.stages.screening import ScreeningStage
    fs = ScreeningStage("abstract").finals(p)
    assert len(fs) == 6 and {f.basis for f in fs} <= {"human", "adjudicated"}
    assert retrieval.sought(p) == {f.paper_id for f in fs if f.labels == ["include"]}  # the next stage sees them
    ok(root, "report")
    assert "no records were left for AI screening" in (root / "reports" / "abstract-screening.html").read_text()


def test_a_short_last_calibration_round_is_judged_with_the_earlier_rounds(tmp_path):
    from lit_review.stages.screening import ScreeningStage
    root = small_review(tmp_path, 10)  # rounds of 8: the second round has 2 papers
    calibration_round(root, flip=3)
    calibration_round(root)  # both reviewers agree on 2 papers: κ undefined, 100% agreement
    cal = ScreeningStage("abstract").calibration(Project.open(root))
    assert [r.n for r in cal.rounds] == [8, 2] and not cal.rounds[1].failed  # alone it would pass
    assert cal.judged_pooled and not cal.passed  # pooled with round 1 it does not
    assert any("fewer than 8" in r for r in cal.reasons)


def test_no_new_pilot_round_after_the_last_one_failed(monkeypatch):
    from types import SimpleNamespace

    from lit_review.gui import availability
    from lit_review.stages import extraction
    failed = SimpleNamespace(complete=True, missing_ai=[])
    for name, value in {"form": SimpleNamespace(fields=[]), "form_changed": False, "pilots": [1, 2, 3],
                        "evaluate_pilot": failed, "gate_problems": ["pilot round 3 did not pass"], "ai_records": {},
                        "population": []}.items():
        monkeypatch.setattr(extraction, name, lambda *a, v=value: v)
    project = SimpleNamespace(config=SimpleNamespace(stages=SimpleNamespace(extraction=SimpleNamespace(
        pilot=SimpleNamespace(max_rounds=3)))))
    reason = availability._extraction(project, "extraction")["pilot-new"]()
    assert reason and "3 pilot rounds failed" in reason  # greyed, as `extract pilot new` refuses it
