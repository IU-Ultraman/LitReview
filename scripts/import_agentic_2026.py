"""Imports the 2026 Agentic AI Evaluation Review (the folder "2026 - Agentic AI Evaluation
Review") into a new LitReview project, as it was actually done: the searches of both rounds,
the deduplication, the V5 abstract decisions, the full-text decisions (V5-V8), every human
judgment, and a review.toml with the settings the review used. `litreview status` on the new
project then shows where the review stands and every deviation from the defaults.

    uv run python scripts/import_agentic_2026.py <2026 folder> <new project folder>

Nothing is changed or made up: a human decision the 2026 files do not hold stays missing.
"""
from __future__ import annotations

import csv
import hashlib
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from litkit.schemas import (
    Artifact,
    Classification,
    DedupResult,
    Document,
    HumanJudgment,
    Paper,
    Provenance,
    RetrievalResult,
    SearchResult,
    SearchRun,
)

from lit_review import classification as cl
from lit_review import preparation as prep
from lit_review import review
from lit_review.core import sampling, sheets
from lit_review.core.project import Project, audit, init
from lit_review.stages import protocol
from lit_review.stages.screening import AIRun, Assignment, ScreeningStage
from lit_review.store import append

PIPELINE = "lit-review"
REVIEWERS = ["Zhaohui", "Qinglin"]
CONFIDENCE = {"high": 0.9, "medium": 0.6, "low": 0.3}  # 2026 confidences were words
ABSTRACT_RUN, ABSTRACT_SIGNATURE = "2026-abstract-V5", "claude-opus-4-7 / abstract_screen_prompt_V5"
FULLTEXT_VAL_RUN = "2026-fulltext-V5-V6"  # calibration (V5) and validation (V6) papers
FULLTEXT_SIGNATURE = "haiku-4.5 + gpt-5-mini, judge sonnet-4.6 / fulltext_screen_prompt_v2"

SETTINGS = """# The settings the 2026 review used (imported). Values weaker than the defaults are
# listed by `litreview status` as deviations.
[review]
reviewers = ["Zhaohui", "Qinglin"]
adjudicator = ""                     # none was named; disagreements were dropped or decided by a reviewer

[stages.abstract.calibration]
round_size = 20
gate_on = "pooled"                   # screening went ahead on the pooled kappa

[stages.abstract.validation]
reviewers_per_paper = 1              # test100: 50 / 50, one reviewer per paper
min_sensitivity = 0.0                # no sensitivity threshold was set
unsure = "drop"

[stages.abstract.screening]
human_policy = "ai_plus_uncertain"
audit_fraction = 0.0

[stages.fulltext.calibration]
blind = false                        # the sheets showed the AI decisions and rationales
gate_on = "pooled"

[stages.fulltext.validation]
reviewers_per_paper = 1              # V6: 40 / 40
blind = false
min_sensitivity = 0.0
unsure = "drop"

[stages.fulltext.screening]
human_policy = "ai_plus_uncertain"
audit_fraction = 0.0
require_reasons = []                 # round-1 human exclusions have no coded reason
"""

PROTOCOL = """# Protocol (imported from the 2026 review)

The protocol is `0. study design/AI_Agent_Healthcare_Scope_Review_Study_Design (edited by Yu).docx`
in the 2026 folder; it was not registered. criteria.md holds the eligibility criteria of
`prisma-review/agentic-ai-healthcare-eval/criteria.md` and the full-text checks FT1-FT6 of
`3. full-text screening/method/fulltext_screen_prompt_v2.md`.

Not recorded as amendments in 2026: the abstract prompt went V1 -> V3 -> V5 during screening
(V5 adopted 2026-10-08), and the full-text prompt v1 -> v2 after calibration (2026-05-22).
"""


def rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _year(text: str) -> int | None:
    m = re.match(r"\d{4}", text or "")
    return int(m.group()) if m else None


def criteria_md(src: Path) -> str:
    text = (src / "prisma-review/agentic-ai-healthcare-eval/criteria.md").read_text()

    def section(title: str) -> list[str]:
        m = re.search(rf"^## {title}\n(.*?)(?=^## |\Z)", text, re.DOTALL | re.MULTILINE)
        return [line for line in m.group(1).splitlines() if line.strip()]

    prompt = (src / "3. full-text screening/method/fulltext_screen_prompt_v2.md").read_text()
    ft = [re.sub(r"^- \*\*FT(\d)\. (.*?)\*\* ?", r"\1. \2 ", line).strip()
          for line in prompt.splitlines() if re.match(r"^- \*\*FT\d\.", line)]
    return "\n".join(["## Question", *section("Research question"), "## Inclusion", *section("Inclusion criteria"),
                      "## Exclusion", *section("Exclusion criteria"), "## Full-text exclusion", *ft, ""])


# --- identification ------------------------------------------------------------


def import_searches(project: Project, src: Path) -> dict[str, dict]:
    """Every export record of both rounds as a search result per (round, database); the
    deduplication maps them onto the 1,977 master records (paper_id = master_id)."""
    pc = src / "1. paper collection"
    master = rows(pc / "master_sheet.csv")
    by_cov = {m["covidence_id"]: m["master_id"] for m in master if m["covidence_id"]}
    by_group = {m["round2_group_id"]: m["master_id"] for m in master if m["round2_group_id"]}
    raw = []  # (round, record, master_id)
    for r in rows(pc / "1. first round 20260501/merged_all_sources_1711.csv"):
        raw.append((1, r, by_cov[r["covidence_id_final"]]))
    for r in rows(pc / "2. second round 20261008/merged_all_sources_round2.csv"):
        mid = by_group.get(r["dup_group"]) if r["is_new_vs_round1"] == "yes" else \
            by_cov[r["round1_covidence_id"].split(";")[0].strip()]
        raw.append((2, r, mid))
    first: dict[str, str] = {}  # master_id -> the raw record that stands for it (earliest round)
    merged: dict[str, list[str]] = defaultdict(list)
    for _, r, mid in raw:
        if mid not in first:
            first[mid] = r["merge_id"]
        else:
            merged[mid].append(r["merge_id"])
    masters = {m["master_id"]: m for m in master}

    def paper(r: dict, mid: str) -> Paper:
        if first[mid] == r["merge_id"]:  # the record kept: the master's metadata, id = master_id
            m = masters[mid]
            return Paper(paper_id=mid, title=m["title"], abstract=m["abstract"] or None,
                         authors=[a.strip() for a in m["authors"].split(";") if a.strip()], doi=m["doi"] or None,
                         year=_year(m["year"]), journal=m["journal"] or None, source=r["source_db"],
                         ids={"covidence": m["covidence_id"], "merge_id": r["merge_id"]} if m["covidence_id"]
                         else {"merge_id": r["merge_id"]})
        return Paper(paper_id=r["merge_id"], title=r["title"], abstract=r["abstract"] or None,
                     authors=[a.strip() for a in r["authors"].split(";") if a.strip()], doi=r["doi"] or None,
                     year=_year(r["year"]), journal=r["journal"] or None, source=r["source_db"],
                     ids={"source_id": r["source_id"]})

    groups: dict[tuple[int, str], list[Paper]] = defaultdict(list)
    for rnd, r, mid in raw:
        groups[(rnd, r["source_db"])].append(paper(r, mid))
    run_at = {1: date(2026, 5, 1), 2: date(2026, 10, 8)}
    for (rnd, source), papers in sorted(groups.items()):
        run = SearchRun(source=source, query=f"see 1. paper collection, round {rnd} summary.md (search strategy)",
                        run_at=run_at[rnd], n_results=len(papers), paper_ids=[p.paper_id for p in papers],
                        provenance=Provenance(producer="import-2026", run_id=f"2026-search-r{rnd}"),
                        extensions={PIPELINE: {"round": rnd}})
        append(project.data / prep.SEARCH, [SearchResult(run=run, papers=papers)])
    kept = [p for ps in groups.values() for p in ps if p.paper_id in masters]
    kept.sort(key=lambda p: p.paper_id)
    prep.run_dedup(project.data, lambda _: DedupResult(papers=kept, merged=dict(merged)))
    return masters


# --- abstract screening ----------------------------------------------------------


def _judgment(stage: str, task, paper_id: str, reviewer: str, label: str, *, sheet: str, blind: bool,
              sample_id: str | None = None, target: Classification | None = None, role: str = "reviewer",
              confidence: str = "", notes: str = "", source: str = "") -> HumanJudgment:
    label = label.strip().lower()
    action = None if target is None else ("accept" if [label] == target.labels else "correct")
    return HumanJudgment(
        reviewer=reviewer, purpose="evaluation" if target is None else "correction", subject_kind="classification",
        paper_id=paper_id, subject_key=task.task_id, context_hash=task.hash(),
        target_id=target.decision_id if target else None, action=action, value=label, saw_model_output=not blind,
        notes=notes, extensions={PIPELINE: {"role": role, "stage": stage, "sheet": sheet, "sample_id": sample_id,
                                            "confidence": confidence.strip().lower(), "source": source}})


def import_abstract(project: Project, src: Path, masters: dict) -> None:
    a = src / "2. abstract screening"
    task = protocol.task(project, "abstract")
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    by_cov = {m["covidence_id"]: mid for mid, m in masters.items() if m["covidence_id"]}
    rationale = {r["master_id"]: r["screen_rationale"] for r in rows(a / "10. V5 full corpus run/V5_fullcorpus_screened.csv")}
    final = rows(a / "10. V5 full corpus run/V5_fullcorpus_final_decisions.csv")
    known = {c.id for c in task.criteria}
    decisions = {}
    for r in final:
        committed, unsure = r["V5_decision"].lower(), r["V5_unsure"] == "True"
        code = r["V5_reason_code"]
        prov = Provenance(producer="v5-single-model", model="claude-opus-4-7", prompt_version="abstract_screen_prompt_V5",
                          run_id=ABSTRACT_RUN)
        doc = Document.from_abstract(papers[r["master_id"]], prov)
        decisions[r["master_id"]] = Classification(
            paper_id=r["master_id"], document_id=doc.document_id, task_id=task.task_id, task_hash=task.hash(),
            labels=["unsure"] if unsure else [committed],
            failed_criteria=[code] if committed == "exclude" and not unsure and code in known else [],
            confidence=CONFIDENCE[r["V5_confidence"]], rationale=rationale.get(r["master_id"], ""), provenance=prov,
            extensions={PIPELINE: {"committed": committed, "reason_code": code}})
    append(project.data / cl.decisions_file(task.task_id), list(decisions.values()))
    stage = ScreeningStage("abstract")
    runs = [AIRun(run_id=ABSTRACT_RUN, kind=k, signature=ABSTRACT_SIGNATURE, task_hash=task.hash(), n=len(decisions))
            for k in ("validation", "full")]
    append(stage._file(project, "ai_runs.jsonl"), runs)

    # calibration: two rounds of 20, both reviewers, blind (forms without AI columns)
    js, samples = [], []
    cal = a / "2. calibration 40/human results"
    for n, part in ((1, "first20"), (2, "second20")):
        sid = f"abstract-calibration-{n}"
        labels = {rv: rows(cal / f"V3_screened_{part}_{rv}.csv") for rv in REVIEWERS}
        ids = sorted(by_cov[r["Covidence #"]] for r in labels[REVIEWERS[0]])
        samples.append(sampling.Sample(sample_id=sid, stage="abstract", kind="calibration", round=n,
                                       task_hash=task.hash(), seed=0, blind=True, assignments={rv: ids for rv in REVIEWERS}))
        for rv, rs in labels.items():
            js += [_judgment("abstract", task, by_cov[r["Covidence #"]], rv, r["human_decision"], blind=True,
                             sheet=f"2026:V3_screened_{part}_{rv}.csv", sample_id=sid,
                             confidence=r["human_confidence"], notes=r["human_reason"]) for r in rs]
    # validation: test100, one reviewer per paper, blind (blank forms)
    val = a / "3. test100 validation/human results"
    sets = {"Zhaohui": rows(val / "V3_test100_reviewerA_Zhaohui_final.csv"),
            "Qinglin": rows(val / "V3_test100_reviewerB_Qinglin_final.csv")}
    samples.append(sampling.Sample(sample_id="abstract-validation-1", stage="abstract", kind="validation", round=1,
                                   task_hash=task.hash(), seed=20260504, blind=True,
                                   assignments={rv: sorted(by_cov[r["Covidence #"]] for r in rs) for rv, rs in sets.items()}))
    for rv, rs in sets.items():
        js += [_judgment("abstract", task, by_cov[r["Covidence #"]], rv, r["human_decision"], blind=True,
                         sheet=f"2026:V3_test100_{rv}.csv", sample_id="abstract-validation-1",
                         confidence=r["human_confidence"], notes=r["human_reason"]) for r in rs]
    for s in samples:
        sampling.save_sample(project, s)
    in_sample = {p for s in samples for p in s.paper_ids}

    # full run: the AI decided; people decided the 414 papers flagged unsure (343 queue + 71 earlier labels)
    assignments = []
    for r in final:
        mid = r["master_id"]
        if r["decision_source"] == "v5_committed" or mid in in_sample:
            continue
        for rv in r["reviewer"].split("+"):
            js.append(_judgment("abstract", task, mid, rv, r["final_decision"], blind=False,
                                sheet=f"2026:{r['decision_source']}", target=decisions[mid],
                                confidence=r["human_confidence"], notes=r["human_reason"], source=r["decision_source"]))
            assignments.append(Assignment(decision_id=decisions[mid].decision_id, paper_id=mid, reviewer=rv,
                                          reason="policy", blind=False, sheet=f"2026:{r['decision_source']}"))
    append(project.data / review.JUDGMENTS, js)
    append(stage._file(project, "assignments.jsonl"), assignments)
    stage.write_finals(project)


# --- retrieval and full-text screening -------------------------------------------


REASONS = {"not retrieved (cannot_download)": "cannot-download",
           "not retrieved (no_pmid_doi)": "no-identifier",
           "not retrieved (removed_from_publisher)": "withdrawn: removed from publisher",
           "not retrieved: PDF is a login page, re-download": "cannot-download: PDF is a login page",
           "not eligible: abstract only": "other: abstract only (no full text exists)",
           "not screened: not in English (decision pending)": "not-in-language"}


def _humans(detail: str) -> list[tuple[str, str, str]]:
    """'Zhaohui (calibration): include; Qinglin (calibration): exclude' -> [(name, kind, label)]."""
    return [(m.group(1), m.group(2), m.group(3).lower())
            for m in re.finditer(r"(\w+) \(([^)]+)\): (\w+)", detail)]


def import_fulltext(project: Project, src: Path) -> list[str]:
    ft = src / "3. full-text screening"
    master = rows(ft / "combined_R1_R2/fulltext_R1_R2_master.csv")
    task = protocol.task(project, "fulltext")
    retrievals, documents, decisions = [], [], {}
    for r in master:
        mid = r["master_id"]
        if r["screening_status"] != "screened":
            retrievals.append(RetrievalResult(paper_id=mid, status="not_retrieved",
                                              provenance=Provenance(producer="import-2026", run_id="2026-retrieval"),
                                              extensions={PIPELINE: {"reason": REASONS[r["screening_status"]]}}))
            continue
        pdf = ft / r["PDF"]
        digest = sha256(pdf)
        retrievals.append(RetrievalResult(paper_id=mid, status="retrieved", source="2026-download",
                                          artifacts=[Artifact(role="main", format="pdf", path=str(pdf), sha256=digest)],
                                          provenance=Provenance(producer="import-2026", run_id="2026-retrieval")))
        text = f"[imported 2026 full text: {r['PDF']}]"
        doc = Document(document_id=f"{mid}:fulltext:{digest[:12]}:v2026", paper_id=mid, kind="fulltext", text=text,
                       sections=[], parser="import-2026", parser_version="2026", source_sha256=digest,
                       provenance=Provenance(producer="import-2026", input_hash=digest, run_id="2026-retrieval"))
        documents.append(doc)
        run = FULLTEXT_VAL_RUN if r["run_id"] in ("V5_first10", "V5_second10", "V6_validation") else f"2026-fulltext-{r['run_id']}"
        decisions[mid] = Classification(
            paper_id=mid, document_id=doc.document_id, task_id=task.task_id, task_hash=task.hash(),
            labels=[r["ai_final_decision"]], confidence=CONFIDENCE.get(r["ai_final_confidence"]),
            failed_criteria=[c.strip() for c in r["failed_criterion"].replace(",", ";").split(";") if c.strip()],
            rationale=r["ai_rationale"],
            provenance=Provenance(producer="dual-llm-judge", model="claude-haiku-4.5 + gpt-5-mini; judge claude-sonnet-4.6",
                                  prompt_version="fulltext_screen_prompt_v2", run_id=run),
            extensions={PIPELINE: {"run": r["run_id"], "pathway": r["pathway"], "A": r["A_decision"], "B": r["B_decision"],
                                   "judge": r["judge_decision"], "search_round": r["search_round"]}})
    append(project.data / prep.RETRIEVAL, retrievals)
    append(project.data / prep.DOCUMENTS, documents)
    append(project.data / cl.decisions_file(task.task_id), list(decisions.values()))
    stage = ScreeningStage("fulltext")
    append(stage._file(project, "ai_runs.jsonl"), [
        AIRun(run_id=FULLTEXT_VAL_RUN, kind="validation", signature=FULLTEXT_SIGNATURE, task_hash=task.hash(), n=100),
        *(AIRun(run_id=f"2026-fulltext-{x}", kind="full", signature=FULLTEXT_SIGNATURE, task_hash=task.hash(),
                n=sum(r["run_id"] == x for r in master)) for x in ("V7_full_corpus", "V8_round2"))])

    # calibration (V5 first10 / second10, both reviewers) and validation (V6, 40 / 40); sheets showed the AI
    js, samples, assignments = [], {}, []
    for n, run in ((1, "V5_first10"), (2, "V5_second10")):
        ids = sorted(r["master_id"] for r in master if r["run_id"] == run)
        samples[run] = sampling.Sample(sample_id=f"fulltext-calibration-{n}", stage="fulltext", kind="calibration",
                                       round=n, task_hash=task.hash(), seed=0, blind=False,
                                       assignments={rv: ids for rv in REVIEWERS})
    v6 = [r for r in master if r["run_id"] == "V6_validation"]
    samples["V6_validation"] = sampling.Sample(
        sample_id="fulltext-validation-1", stage="fulltext", kind="validation", round=1, task_hash=task.hash(), seed=42,
        blind=False, assignments={rv: sorted(r["master_id"] for r in v6 if any(h[0] == rv for h in _humans(r["human_detail"])))
                                  for rv in REVIEWERS})
    for s in samples.values():
        sampling.save_sample(project, s)
    for r in master:
        mid = r["master_id"]
        for name, kind, label in _humans(r["human_detail"]):
            if r["run_id"] in samples and kind in ("calibration", "validation"):
                js.append(_judgment("fulltext", task, mid, name, label, blind=False, sheet=f"2026:{r['run_id']}",
                                    sample_id=samples[r["run_id"]].sample_id))
            elif r["run_id"] in samples:
                continue  # a calibration paper the AI marked unsure: its final comes from the calibration
            else:
                js.append(_judgment("fulltext", task, mid, name, label, blind=False, sheet="2026:V7 unsure queue",
                                    target=decisions[mid]))
                assignments.append(Assignment(decision_id=decisions[mid].decision_id, paper_id=mid, reviewer=name,
                                              reason="policy", blind=False, sheet="2026:V7 unsure queue"))
    append(project.data / review.JUDGMENTS, js)
    append(stage._file(project, "assignments.jsonl"), assignments)

    # round 2 (V8): 90 UNSURE papers were split 45 / 45; returned decisions are imported, the
    # others go out again as LitReview sheets with the same assignment
    waiting = []
    for rv in REVIEWERS:
        queue = rows(ft / f"round2_V8/V8_round2_human_queue_unsure_{rv}.csv")
        by_cov = {r["Covidence #"]: r["master_id"] for r in master}
        done = [r for r in queue if r["human_decision"].strip()]
        todo = [by_cov[r["Covidence #"]] for r in queue if not r["human_decision"].strip()]
        append(project.data / review.JUDGMENTS, [
            _judgment("fulltext", task, by_cov[r["Covidence #"]], rv, r["human_decision"], blind=False,
                      sheet="2026:V8 unsure queue", target=decisions[by_cov[r["Covidence #"]]],
                      confidence=r["human_confidence"], notes=r["human_reason"]) for r in done])
        append(stage._file(project, "assignments.jsonl"), [
            Assignment(decision_id=decisions[by_cov[r["Covidence #"]]].decision_id, paper_id=by_cov[r["Covidence #"]],
                       reviewer=rv, reason="policy", blind=False, sheet="2026:V8 unsure queue") for r in done])
        if todo:
            waiting.append(_send(project, stage, rv, [decisions[m] for m in todo]))
    stage.write_finals(project)
    return waiting


def _send(project: Project, stage: ScreeningStage, reviewer: str, ds: list[Classification]) -> str:
    """A LitReview sheet for decisions still waiting for a person (same reviewer as in 2026)."""
    from lit_review.stages.screening import _describe

    name = f"fulltext-screening-01-ai-{reviewer}.csv"
    rec = sheets.SheetRecord(sheet=name, stage="fulltext", purpose="screening", reviewer=reviewer, role="reviewer",
                             blind=False, rows=[(d.paper_id, d.decision_id) for d in ds])
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    path = sheets.write(project, rec, [stage._row(project, papers[d.paper_id], d, _describe(d)) for d in ds])
    append(stage._file(project, "assignments.jsonl"), [
        Assignment(decision_id=d.decision_id, paper_id=d.paper_id, reviewer=reviewer, reason="policy", blind=False,
                   sheet=name) for d in ds])
    return project.rel(path)


def run(src: Path, dest: Path) -> Project:
    project = init(dest, "scoping")
    (dest / "review.toml").write_text(SETTINGS)
    (dest / "protocol" / "criteria.md").write_text(criteria_md(src))
    (dest / "protocol" / "protocol.md").write_text(PROTOCOL)
    project = Project.open(dest)
    protocol.lock(project)
    masters = import_searches(project, src)
    import_abstract(project, src, masters)
    waiting = import_fulltext(project, src)
    audit(project, "import-2026", source=str(src), sheets_out=waiting)
    return project


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    p = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"imported into {p.root}; run `litreview --project {p.root} status`")
