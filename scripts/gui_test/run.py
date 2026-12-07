"""A whole scoping review, from a new project to the reports, run through the web window as an
operator would: every step is a click in the page (Playwright), the AI steps call the real models
(an OpenRouter key must be set), and the people are simulated by people.py. Screenshots of each
step go to --shots; the end prints `litreview status`.

    uv run --with playwright python scripts/gui_test/run.py <kit> \\
        [--name agentic-demo] [--port 8790] [--shots <folder>] [--chromium <path>] [--replay <folder>]

With --replay the AI steps give recorded outputs instead of calling a model (lit_review.impl.replay:
classification.jsonl and extraction.jsonl in the folder), and the screening prompts come from the
kit (prompts/abstract.md, prompts/fulltext.md), written in the page as a team would: no API call.

<kit> is the folder kit.py makes from the 2026 review (exports, PDFs, protocol, form and what the
2026 people decided); kit.py is not in the repository. The project is created as <name> in the
projects folder and must not exist yet.

The charting pilot compares the AI with the reviewers (who give the 2026 values); with 3 papers a
round it rarely passes, and after its last round the AI run goes ahead with `extract run --force`
on the command line, which status lists as a deviation.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

from drive import UI, people

from lit_review.core.project import reviews_home

NOT_RETRIEVED = {  # 2026 status -> (reason, note)
    "not retrieved (cannot_download)": ("cannot-download", ""),
    "not retrieved (no_pmid_doi)": ("no-identifier", ""),
    "not retrieved (removed_from_publisher)": ("withdrawn", "removed from publisher"),
    "not retrieved: PDF is a login page, re-download": ("cannot-download", "PDF is a login page"),
    "not eligible: abstract only": ("other", "abstract only (no full text exists)"),
}
REPLAY = {"lit_review.impl.classifiers:classifier": "lit_review.impl.replay:classifier",  # recorded AI outputs
          "lit_review.impl.extractors:extractor": "lit_review.impl.replay:extractor"}       # (LITREVIEW_REPLAY)
QUERY_STARTS = {  # the search string of each database in the 2026 protocol starts so
    "PubMed": '( "AI agent"[tiab]', "Embase": "('ai agent*'", "IEEE Xplore": '("Abstract":"AI agent*"',
    "ACM DL": "[[Abstract:", "arXiv": "Query: order", "Web of Science": "((AB=",
}


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def log(*a):
    print(*a, flush=True)


def until_done(u: UI, stage: str, project: Path, kit: Path, labels: tuple[str, ...], first_shot: str = "") -> None:
    """Sends the sheets the stage asks for (labels, in order of preference), lets the people fill
    them and imports them, until none is asked for."""
    for i in range(12):
        u.stage(stage)
        label = next((x for x in labels if u.enabled(x)), None)
        if label is None:
            return
        out = u.act(label)
        u.close_modals()
        log(label, "->", out.replace("\n", " ")[:200])
        if not out.startswith("Done"):  # refused: the window says why
            return
        log(people(project, kit))
        log("import:", u.import_inbox(stage, shot=first_shot if i == 0 and first_shot else None).replace("\n", " ")[:200])


def calibrate(u: UI, stage: str, project: Path, kit: Path, shot: str = "") -> None:
    for n in range(1, 8):
        until_done(u, stage, project, kit, ("Send disagreements",))
        u.stage(stage)
        if not u.enabled("New calibration round"):
            return
        log(u.message())
        out = u.act("New calibration round")
        if n == 1 and shot:
            u.shot(shot)
        u.close_modals()
        if not out.startswith("Done"):  # refused: the window says why
            log("calibration round refused:", out.replace("\n", " ")[:200])
            return
        log(people(project, kit))
        log("import:", u.import_inbox(stage).replace("\n", " ")[:200])


def run(a) -> None:
    kit, project = a.kit.resolve(), reviews_home() / a.name
    if project.exists():
        sys.exit(f"{project} exists; give another --name")
    papers = json.loads((kit / "papers.json").read_text())
    u = UI(a.port, a.shots, a.chromium)
    t0 = time.time()

    # 1. the project, the settings, the protocol
    u.page.locator("#proj").click()
    u.page.wait_for_timeout(600)
    u.page.locator(".modal button", has_text="New review").click()
    u.page.wait_for_timeout(500)
    u.page.locator(".modal input[value=scoping]").check()
    u.page.locator(".modal input[type=text]").fill(a.name)
    u.shot("01-new-review")
    u.modal_button("Create")
    u.page.wait_for_timeout(1500)
    u.close_modals()
    u.tool("settings")
    m = u.page.locator(".modal").last
    field = lambda name: m.locator(".field", has=u.page.locator("span.name", has_text=name)).first
    field("Reviewers").locator("textarea").fill("Ana\nBen")
    field("Adjudicator").locator("input").fill("Chen")
    u.shot("02-settings")
    u.modal_button("Save")
    u.page.wait_for_timeout(1000)
    if a.replay:  # the recorded AI outputs answer for the models
        u.stage("Protocol")
        toml = (project / "review.toml").read_text()
        for built_in, replay in REPLAY.items():
            assert built_in in toml, built_in
            toml = toml.replace(built_in, replay)
        u.edit_file("Edit review.toml", toml)
    u.stage("Protocol")
    u.edit_file("Edit the protocol (protocol.md)", (kit / "protocol.md").read_text(), shot="03-protocol")
    u.stage("Protocol")
    if a.replay:  # the prompts written by the team (no model drafts them)
        u.edit_file("Edit the title and abstract prompt", (kit / "prompts/abstract.md").read_text(), shot="04-prompt")
        u.stage("Protocol")
        u.edit_file("Edit the full-text prompt", (kit / "prompts/fulltext.md").read_text())
    else:
        log("prompts:", u.act("AI writes the screening prompts").replace("\n", " ")[:200])
        u.close_modals()
        u.stage("Protocol")
        u.edit_file("Edit the title and abstract prompt", shot="04-prompt")
    log("lock:", u.act("Lock the protocol").replace("\n", " ")[:200])
    u.close_modals()

    # 2. the searches: the exports go in the searches folder, then each is imported
    proto = (kit / "protocol.md").read_text().splitlines()
    query = {db: next(x for x in proto if x.lstrip("- ").startswith(s)).lstrip("- ").strip()
             for db, s in QUERY_STARTS.items()}
    searches = json.loads((kit / "searches.json").read_text())
    for s in searches:
        rnd, name = s["file"].split("/", 1)
        s["name"] = f"r{rnd[-1]}-{name}"
        shutil.copy(kit / "exports" / s["file"], project / "searches" / s["name"])
    for i, s in enumerate(searches):
        u.stage("Searches")
        out = u.act("Import a database export", {"Export": s["name"], "Database": s["source"], "Search round": s["round"],
                                                  "When the search ran": s["date"], "Search strategy": query[s["source"]]},
                    form_shot="05-import" if i == 0 else None)
        log(s["name"], "->", out.splitlines()[1:2])
        u.close_modals()
    u.stage("Searches")
    log("dedup:", u.act("Deduplicate").replace("\n", " ")[:200])
    u.close_modals()

    # 3. title and abstract screening
    calibrate(u, "Title and abstract", project, kit, shot="06-calibration-sent")
    u.stage("Title and abstract")
    if u.enabled("AI screens every record"):  # not when every record was in calibration
        log("AI:", u.act("AI screens every record").replace("\n", " ")[:200])
        u.close_modals()
    else:
        log("no AI run:", u.message())
    until_done(u, "Title and abstract", project, kit, ("Send screening sheets", "Send disagreements"))
    u.stage("Title and abstract")
    log(u.message())
    u.shot("07-abstract-done")

    # 4. full texts: open access first, then the PDFs saved as <number>.pdf, the rest unavailable
    u.stage("Full-text retrieval")
    log("retrieve:", u.act("Download open-access full texts").replace("\n", " ")[:200])
    u.close_modals()
    u.stage("Full-text retrieval")
    u.act("List the full texts to find")
    u.close_modals()
    by_doi = {v["doi"]: m for m, v in papers.items() if v["doi"]}
    by_title = {norm(v["title"]): m for m, v in papers.items()}
    unavailable = defaultdict(list)
    for r in csv.DictReader((project / "fulltexts" / "to-find.csv").open(encoding="utf-8-sig")):
        mid = by_doi.get(r["doi"].lower()) or by_title.get(norm(r["title"]))
        pdf = kit / "pdfs" / f"{mid}.pdf"
        if pdf.exists():
            shutil.copy(pdf, project / "fulltexts" / r["save as"])
        else:
            unavailable[NOT_RETRIEVED.get(papers[mid]["fulltext_status"], ("other", "not found"))].append(r["number"])
    u.stage("Full-text retrieval")
    log("upload:", u.act("Upload the full texts in the fulltexts folder").replace("\n", " ")[:200])
    u.close_modals()
    for (reason, note), nums in unavailable.items():
        u.stage("Full-text retrieval")
        values = {"Papers": [f"{n}. " for n in nums], "Reason": reason} | ({"Note": note} if note else {})
        log("unavailable:", u.act("Mark full texts unavailable", values).replace("\n", " ")[:200])
        u.close_modals()
    u.stage("Full-text retrieval")
    log("parse:", u.act("Parse full texts").replace("\n", " ")[:200])
    u.close_modals()

    # 5. full-text screening
    calibrate(u, "Full-text screening", project, kit)
    u.stage("Full-text screening")
    if u.enabled("AI screens every record"):  # not when every record was in calibration
        log("AI:", u.act("AI screens every record").replace("\n", " ")[:200])
        u.close_modals()
    else:
        log("no AI run:", u.message())
    until_done(u, "Full-text screening", project, kit, ("Send screening sheets", "Send disagreements"))
    u.stage("Full-text screening")
    log(u.message())

    # 6. data charting: the form, the pilot, the AI run, the checks
    u.stage("Data charting")
    u.edit_file("Edit the form", (kit / "extraction_form.md").read_text(), shot="08-form")
    u.stage("Data charting")
    log("form:", u.act("Confirm the").replace("\n", " ")[:200])
    u.close_modals()
    for _ in range(4):
        u.stage("Data charting")
        if u.enabled("New pilot round"):
            out = u.act("New pilot round")
            u.close_modals()
            if not out.startswith("Done"):  # refused (e.g. the last pilot round failed): on to the AI run
                log("pilot round refused:", out.replace("\n", " ")[:200])
                break
            log(people(project, kit))
            log("import:", u.import_inbox("Data charting").replace("\n", " ")[:200])
            u.stage("Data charting")
        if u.enabled("AI charts the pilot"):
            u.act("AI charts the pilot")
            u.close_modals()
        until_done(u, "Data charting", project, kit, ("Send disagreements",))
        u.stage("Data charting")
        log(u.message())
        if not u.enabled("New pilot round"):
            break
    u.stage("Data charting")
    if u.enabled("AI charts every"):
        log("AI:", u.act("AI charts every").replace("\n", " ")[:200])
        u.close_modals()
    else:  # the pilot did not pass: forced on the command line, listed as a deviation
        u.shot("09-pilot-failed")
        r = subprocess.run(["uv", "run", "litreview", "--project", str(project), "extract", "run", "--force"],
                           check=False, capture_output=True, text=True, env=a.env)
        log("forced AI run:", (r.stdout + r.stderr).strip()[-300:])
    until_done(u, "Data charting", project, kit, ("Send checking sheets", "Send disagreements"))
    u.stage("Data charting")
    log(u.message())
    u.shot("10-charting-done")

    # 7. reports and results
    with u.page.context.expect_page() as tab:
        u.tool("reports")
    u.wait_job()
    u.close_modals()
    report = tab.value
    report.wait_for_load_state()
    report.goto(report.url.replace("status.html", "prisma.html"))
    report.wait_for_timeout(800)
    report.screenshot(path=str(a.shots / "11-prisma.png"), full_page=True)
    u.tool("export")
    u.wait_job()
    u.close_modals()
    log(f"done in {time.time() - t0:,.0f} s; page errors: {u.errors or 'none'}")
    u.close()
    log(subprocess.run(["uv", "run", "litreview", "--project", str(project), "status"],
                       check=False, capture_output=True, text=True).stdout)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("kit", type=Path)
    ap.add_argument("--name", default="agentic-demo")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--shots", type=Path, default=Path("gui-test-shots"))
    ap.add_argument("--chromium", help="a Chromium to use instead of Playwright's own")
    ap.add_argument("--replay", type=Path, help="recorded AI outputs to give back instead of calling a model")
    a = ap.parse_args()
    a.env = os.environ | ({"LITREVIEW_REPLAY": str(a.replay.resolve())} if a.replay else {})
    server = subprocess.Popen(["uv", "run", "litreview", "gui", "--port", str(a.port), "--no-browser"], env=a.env)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{a.port}/", timeout=1)
                break
            except OSError:
                time.sleep(0.5)
        run(a)
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
