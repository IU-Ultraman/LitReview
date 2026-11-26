"""`litreview`: the command line. `litreview status` shows where the review stands and the
next command; every other command does one step. See docs/WORKFLOW.md."""
from __future__ import annotations

import argparse
import csv
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from lit_review import preparation as prep
from lit_review.core import sheets
from lit_review.core.agreement import kappa_text
from lit_review.core.config import implementation
from lit_review.core.project import Project, audit, init, locate
from lit_review.stages import extraction, identification, protocol, retrieval
from lit_review.stages.screening import ScreeningStage
from lit_review.workflow import render, status

STAGES = ["abstract", "fulltext"]
LLM_LOG = "runs/llm_calls.jsonl"  # model calls and their cost, under the project folder
_USER_LLM_LOG = os.environ.get("LITKIT_LLM_LOG")  # set by the user: kept


def _run_id(command: str) -> str:
    return f"{command}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}"


def _paths(paths: list[Path], project: Project) -> str:
    return "\n".join(f"  {project.rel(p)}" for p in paths) if paths else "  (nothing new)"


def cmd_init(a, _):
    p = init(locate(a.dir), a.type)
    print(f"created {p.root}: edit review.toml (reviewers, adjudicator, implementations) and protocol/*.md,\n"
          f"then run `litreview --project {p.root} protocol lock`")


def cmd_status(_, p):
    print(render(p, status(p)))


def cmd_next(_, p):
    nxt = status(p).next
    print(nxt.command if nxt else "nothing to do")


def cmd_protocol(a, p):
    v = protocol.lock(p) if a.action == "lock" else protocol.amend(p, a.reason or "")
    print(f"protocol v{v.version} locked; task versions: {v.task_hashes}")


def cmd_search(a, p):
    if a.action == "run":
        found = implementation(p.config, "searchers")
        if a.source not in found:
            raise ValueError(f"search run --source: one of {', '.join(found)} (other databases: export, then "
                             "litreview search add)")
        r = identification.run_search(p, found[a.source], query=a.query, max_results=a.max, search_round=a.round,
                                      run_id=_run_id("search"), date_from=date.fromisoformat(a.date_from)
                                      if a.date_from else None,
                                      date_to=date.fromisoformat(a.date_to) if a.date_to else None)
        print(f"round {a.round}, {r.run.source}: {r.run.n_results:,} hits, {len(r.papers):,} records; "
              "next: litreview dedup")
        return
    if not a.file or not a.date:
        raise ValueError("search add needs the export file and --date (when the search ran)")
    r = identification.add_search(p, implementation(p.config, "search_importer"), Path(a.file), source=a.source,
                                  query=a.query, run_at=date.fromisoformat(a.date), search_round=a.round,
                                  run_id=_run_id("search"), other=a.other)
    print(f"round {a.round}, {a.source}: {len(r.papers):,} records; next: litreview dedup")


def cmd_dedup(_, p):
    r = prep.run_dedup(p.data, implementation(p.config, "dedup"))
    audit(p, "dedup", unique=len(r.papers), removed=r.n_removed)
    print(f"{len(r.papers):,} unique records, {r.n_removed:,} duplicates removed")


def _given(path: str | None) -> dict[str, str] | None:
    """--papers: a CSV with paper_id (and optionally reviewer), or one paper id per line."""
    if path is None:
        return None
    lines = [x for x in Path(path).read_text(encoding="utf-8-sig").splitlines() if x.strip()]
    if lines and lines[0].split(",")[0].strip() == "paper_id":
        return {r["paper_id"].strip(): (r.get("reviewer") or "").strip() for r in csv.DictReader(lines)}
    return {x.strip(): "" for x in lines}


def cmd_calibrate(a, p):
    paths = ScreeningStage(a.stage).new_calibration_round(p, _given(a.papers))
    print("calibration sheets (one per reviewer):\n" + _paths(paths, p))


def cmd_validate(a, p):
    s = ScreeningStage(a.stage)
    if a.action == "new":
        print("validation sheets:\n" + _paths(s.new_validation_set(p, _given(a.papers), force=a.force), p))
    else:
        run = s.run_validation_ai(p, implementation(p.config, "classifier"), run_id=_run_id("validate"))
        val = s.validation(p)
        print(f"AI ({run.signature}) screened {run.n} validation papers")
        if val.ai:
            print(f"AI vs consensus: {kappa_text(val.ai)}, sensitivity {val.ai.sensitivity:.2f}, "
                  f"specificity {val.ai.specificity:.2f}, n {val.ai.n} → {'passed' if val.passed else 'failed'}")
        for r in val.reasons:
            print(f"  {r}")


def cmd_screen(a, p):
    s = ScreeningStage(a.stage)
    if a.action == "run":
        run = s.run(p, implementation(p.config, "classifier"), run_id=_run_id("screen"), force=a.force)
        print(f"{run.n:,} new AI decisions" + (" (forced: reported as a deviation)" if run.forced else ""))
    else:
        print("screening sheets:\n" + _paths(s.export(p), p))


def cmd_adjudicate(a, p):
    path = ScreeningStage(a.stage).adjudicate(p)
    print(f"adjudication sheet: {p.rel(path)}" if path else "nothing to adjudicate")


def _judged(stage: str):
    from lit_review.stages.appraisal import AppraisalStage
    from lit_review.stages.effects import CertaintyStage, EffectsStage
    return {"appraisal": AppraisalStage, "appraise": AppraisalStage, "effects": EffectsStage,
            "certainty": CertaintyStage}[stage]()


def cmd_judged(a, p):
    s = _judged(a.command)
    if a.action == "export":
        print("sheets (one per reviewer, blind):\n" + _paths(s.export(p), p))
    else:
        path = s.adjudicate(p)
        print(f"adjudication sheet: {p.rel(path)}" if path else "nothing to adjudicate")


def cmd_import(a, p):
    for f in a.files:
        record, rows = sheets.read(p, Path(f))
        if record.stage in sheets.JUDGED:
            n = _judged(record.stage).import_rows(p, record, rows)
        elif record.stage == "extraction":
            n = extraction.import_rows(p, record, rows)
        else:
            n = ScreeningStage(record.stage).import_rows(p, record, rows)
        print(f"{record.sheet}: {n} judgments from {record.reviewer}")


def cmd_fulltext(a, p):
    rid = _run_id("fulltext")
    if a.action in ("upload", "unavailable") and not a.paper:
        raise ValueError(f"fulltext {a.action} needs a paper id")
    if a.action == "upload" and not a.file:
        raise ValueError("fulltext upload needs the file")
    if a.action == "unavailable" and not a.reason:
        raise ValueError(f"fulltext unavailable needs --reason ({', '.join(retrieval.REASONS)})")
    if a.action == "retrieve":
        res = retrieval.retrieve(p, implementation(p.config, "retrievers"), run_id=rid)
        print(f"{len(res.outputs):,} papers tried")
    elif a.action == "upload":
        retrieval.upload(p, a.paper, Path(a.file), run_id=rid)
        print(f"{a.paper}: uploaded")
    elif a.action == "unavailable":
        retrieval.unavailable(p, a.paper, a.reason, run_id=rid, note=a.note or "")
        print(f"{a.paper}: not retrieved ({a.reason})")
    else:
        print(f"{retrieval.parse(p, implementation(p.config, 'parsers'), run_id=rid):,} documents parsed")


def cmd_form(_, p):
    f = extraction.confirm(p)
    print(f"extraction form v{f.version} confirmed: {len(f.fields)} fields")


def cmd_extract(a, p):
    if a.action == "pilot":
        if a.what is None:
            raise ValueError("extract pilot new | run-ai")
        if a.what == "new":
            print("pilot sheets:\n" + _paths(extraction.new_pilot(p), p))
            return
        res = extraction.run_ai(p, implementation(p.config, "extractor"), run_id=_run_id("extract-pilot"), pilot=True)
    elif a.action == "run":
        res = extraction.run_ai(p, implementation(p.config, "extractor"), run_id=_run_id("extract"), force=a.force)
    elif a.action == "export":
        print("verification sheets:\n" + _paths(extraction.export(p), p))
        return
    else:
        path = extraction.adjudicate(p)
        print(f"adjudication sheet: {p.rel(path)}" if path else "nothing to adjudicate")
        return
    print(f"{len(res.outputs):,} records, {len(res.failures):,} failures (see data/failures.jsonl)")


def cmd_report(a, p):
    from lit_review import reports
    paths = reports.write(p, a.which or None)
    print("reports:\n" + _paths(paths, p))


def cmd_export(a, p):
    from lit_review import export
    out = export.export(p)
    print(f"results: {p.rel(out)}/ (start with {p.rel(out / 'README.md')})")


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="litreview", description=__doc__)
    ap.add_argument("--project", default=".", help="project folder (default: the current folder); a bare name "
                    "is a project under reviews/ in the LitReview folder (or $LITREVIEW_HOME)")
    sub = ap.add_subparsers(dest="command", required=True)

    s = sub.add_parser("init", help="create a project folder")
    s.add_argument("dir", help="a bare name goes under reviews/ in the LitReview folder (or $LITREVIEW_HOME); "
                   "a path (./x, ~/x, /x, a/b) is used as given")
    s.add_argument("--type", choices=["scoping", "systematic"], default="scoping")
    s.set_defaults(func=cmd_init, needs_project=False)
    sub.add_parser("status", help="every stage, what it waits for, the next command").set_defaults(func=cmd_status)
    sub.add_parser("next", help="the next command only").set_defaults(func=cmd_next)

    s = sub.add_parser("protocol", help="lock the protocol, or amend it with a reason")
    s.add_argument("action", choices=["lock", "amend"])
    s.add_argument("--reason")
    s.set_defaults(func=cmd_protocol)

    s = sub.add_parser("search", help="add: import a database export; run: search a database through its API")
    s.add_argument("action", choices=["add", "run"])
    s.add_argument("file", nargs="?", help="add: the export (RIS, PubMed MEDLINE, BibTeX or CSV)")
    s.add_argument("--round", type=int, required=True)
    s.add_argument("--source", required=True, help="add: the database, e.g. Embase; run: pubmed, europepmc or arxiv")
    s.add_argument("--query", required=True, help="the search strategy exactly as run")
    s.add_argument("--date", help="add: when the search ran, YYYY-MM-DD")
    s.add_argument("--other", help="add: records found another way than a database search, e.g. citation-searching, "
                   "websites, organisations, experts (counted apart in the PRISMA flow diagram)")
    s.add_argument("--from", dest="date_from", help="run: publication date from, YYYY-MM-DD")
    s.add_argument("--to", dest="date_to", help="run: publication date to, YYYY-MM-DD")
    s.add_argument("--max", type=int, default=10_000, help="run: refuse a query with more hits (default 10000)")
    s.set_defaults(func=cmd_search)
    sub.add_parser("dedup", help="deduplicate all search rounds").set_defaults(func=cmd_dedup)

    s = sub.add_parser("calibrate", help="draw the next calibration round of a stage")
    s.add_argument("action", choices=["new"])
    s.add_argument("stage", choices=STAGES)
    s.add_argument("--papers", help="use these papers instead of a random draw (a deviation): CSV with paper_id")
    s.set_defaults(func=cmd_calibrate)

    s = sub.add_parser("validate", help="draw the validation set, or let the AI screen it")
    s.add_argument("action", choices=["new", "run-ai"])
    s.add_argument("stage", choices=STAGES)
    s.add_argument("--papers", help="new: use these papers instead of a random draw (a deviation): CSV with "
                   "paper_id and, with one reviewer per paper, reviewer")
    s.add_argument("--force", action="store_true", help="new: draw although calibration has not passed (a deviation)")
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("screen", help="AI full run, or export the sheets the human policy asks for")
    s.add_argument("action", choices=["run", "export"])
    s.add_argument("stage", choices=STAGES)
    s.add_argument("--force", action="store_true", help="run without passed gates (reported as a deviation)")
    s.set_defaults(func=cmd_screen)

    s = sub.add_parser("adjudicate", help="sheet of the disagreements for the adjudicator")
    s.add_argument("stage", choices=STAGES)
    s.set_defaults(func=cmd_adjudicate)

    s = sub.add_parser("import", help="read filled sheets back")
    s.add_argument("files", nargs="+")
    s.set_defaults(func=cmd_import)

    s = sub.add_parser("form", help="confirm protocol/extraction_form.md (a changed form is a new version)")
    s.add_argument("action", choices=["confirm"])
    s.set_defaults(func=cmd_form)

    s = sub.add_parser("extract", help="pilot of the form, AI run, verification sheets, adjudication")
    s.add_argument("action", choices=["pilot", "run", "export", "adjudicate"])
    s.add_argument("what", nargs="?", choices=["new", "run-ai"], help="pilot: new (draw a round) or run-ai")
    s.add_argument("--force", action="store_true", help="run without a passed pilot (reported as a deviation)")
    s.set_defaults(func=cmd_extract)

    for name, what in (("appraise", "critical appraisal: two reviewers per study and domain (protocol/appraisal_tool.md)"),
                       ("effects", "systematic reviews: effect data per study and outcome (protocol/outcomes.md)"),
                       ("certainty", "systematic reviews: GRADE certainty per outcome")):
        s = sub.add_parser(name, help=what)
        s.add_argument("action", choices=["export", "adjudicate"])
        s.set_defaults(func=cmd_judged)

    s = sub.add_parser("report", help="write the HTML reports and the PRISMA diagram to reports/")
    s.add_argument("which", nargs="*", help="e.g. prisma status abstract-calibration (default: all)")
    s.set_defaults(func=cmd_report)
    sub.add_parser("export", help="the whole review, start to end, as files in results/").set_defaults(
        func=cmd_export)

    s = sub.add_parser("fulltext", help="retrieve, upload, mark unavailable, parse")
    s.add_argument("action", choices=["retrieve", "upload", "unavailable", "parse"])
    s.add_argument("paper", nargs="?")
    s.add_argument("file", nargs="?")
    s.add_argument("--reason", choices=retrieval.REASONS)
    s.add_argument("--note")
    s.set_defaults(func=cmd_fulltext)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        if getattr(a, "needs_project", True):
            p = Project.open(locate(a.project))
            os.environ["LITKIT_LLM_LOG"] = _USER_LLM_LOG or str(p.root.resolve() / LLM_LOG)
            a.func(a, p)
        else:
            a.func(a, None)
    except (ValueError, LookupError, FileExistsError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
