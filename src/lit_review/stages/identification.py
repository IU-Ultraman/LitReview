"""Stage 1, identification (R3): one search per database export, in rounds (1 = the first
search, 2.. = updates), then deduplication across all rounds. Paper ids stay the same across
rounds, so a new round only adds records to screen."""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from litkit.preparation.search import SearchImporter
from litkit.schemas import SearchResult

from lit_review import preparation as prep
from lit_review.core.config import Deviation
from lit_review.core.project import Project, audit
from lit_review.stages.base import Action, StageState

# database names recognised in an export (RIS DB / DP tags, or the file name)
DATABASES = {"ieee": "IEEE Xplore", "embase": "Embase", "web of science": "Web of Science", "wos": "Web of Science",
             "scopus": "Scopus", "pubmed": "PubMed", "medline": "MEDLINE", "acm": "ACM Digital Library",
             "cinahl": "CINAHL", "psycinfo": "PsycINFO", "cochrane": "Cochrane Library", "arxiv": "arXiv",
             "europe pmc": "Europe PMC", "google scholar": "Google Scholar", "dblp": "dblp"}


def guess_source(path: Path) -> str | None:
    """The database an export came from: the RIS DB or DP tag, else a known name in the file name."""
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:200_000]
    except OSError:
        head = ""
    tags = re.findall(r"^(?:DB|DP)  - (.+)$", head, re.MULTILINE)
    for text in [*tags, path.stem.replace("_", " ").replace("-", " ")]:
        low = text.lower()
        for key, name in DATABASES.items():
            if re.search(rf"\b{re.escape(key)}\b", low):
                return name
    return tags[0].strip() if tags else None


def _check(project: Project, query: str, search_round: int, required: bool = True) -> None:
    if required and not query.strip():
        raise ValueError("the search strategy (query) is required (PRISMA 2020 item 7)")
    rounds = {prep.search_round(r) for r in prep.searches(project.data)}
    if rounds and search_round > max(rounds) + 1:
        raise ValueError(f"search round {search_round} follows round {max(rounds)}; add round {max(rounds) + 1} first")


def add_search(project: Project, importer: SearchImporter, path: Path, *, source: str | None, query: str,
               run_at: date, search_round: int, run_id: str, other: str | None = None) -> SearchResult:
    """A search run in a database's own interface, exported to a file (R3: strategy, date,
    count); other: records found another way (citation searching, websites, ...): the query
    says how. source None: read from the export (guess_source). The strategy may be given
    later (search strategy); until then the search is listed as a deviation."""
    source = (source or "").strip() or guess_source(path)
    if not source:
        raise ValueError(f"which database is {path.name} from? Give it (--source); the file does not say")
    _check(project, query, search_round, required=False)
    r = prep.import_search(project.data, importer, path, source, query, run_at, run_id=run_id,
                           search_round=search_round, other=other)
    audit(project, "search add", source=source, round=search_round, records=len(r.papers), file=str(path),
          other=other, strategy_given=bool(query.strip()))
    return r


def add_strategy(project: Project, run_id: str, query: str) -> SearchResult:
    """The strategy of a search imported without one."""
    r = prep.set_search_strategy(project.data, run_id, query)
    audit(project, "search strategy", search=run_id, source=r.run.source)
    return r


def screening_started(project: Project) -> bool:
    """Title and abstract screening has begun: a calibration round or validation set drawn, a
    sheet sent, or an AI decision made."""
    from lit_review import classification as cl
    from lit_review.core import sampling, sheets
    decided = project.data / cl.decisions_file("abstract-screening")
    return bool(sampling.samples(project, "abstract") or sheets.records(project, "abstract")
                or (decided.exists() and decided.read_text().strip()))


def withdraw_search(project: Project, run_id: str) -> SearchResult:
    """Withdraws a search (e.g. the wrong export imported), only before screening has begun:
    afterwards its records may already have been screened and the paper ids must stay. It stays
    on record, marked withdrawn; deduplication has to run again."""
    if screening_started(project):
        raise ValueError("screening has begun: a search can no longer be withdrawn (its records may have been "
                         "screened). Report the problem in the Methods instead")
    r = prep.withdraw_search(project.data, run_id, "withdrawn before screening")
    audit(project, "search withdraw", search=run_id, source=r.run.source, round=prep.search_round(r),
          records=len(r.papers))
    return r


def without_strategy(project: Project) -> list[SearchResult]:
    return [r for r in prep.searches(project.data) if not r.run.query.strip()]


def run_search(project: Project, make, *, query: str, max_results: int, search_round: int, run_id: str,
               date_from: date | None = None, date_to: date | None = None) -> SearchResult:
    """A search through a database's API (make: raw_dir -> Searcher); the raw responses go to
    data/searches/<run_id>/."""
    _check(project, query, search_round)
    searcher = make(project.data / "searches" / run_id)
    res = prep.run_search(project.data, searcher, query, max_results, run_id=run_id, date_from=date_from,
                          date_to=date_to, search_round=search_round)
    if res.failures:
        raise ValueError(f"{searcher.source}: {res.failures[0].message}")
    (r,) = res.outputs
    audit(project, "search run", source=searcher.source, round=search_round, hits=r.run.n_results,
          records=len(r.papers), raw=project.rel(project.data / "searches" / run_id))
    return r


def first_round(project: Project) -> dict[str, int]:
    """Kept paper_id -> the round that first found it (itself or a duplicate merged into it)."""
    found: dict[str, int] = {}
    for r in prep.searches(project.data):
        for pid in r.run.paper_ids:
            found[pid] = min(found.get(pid, prep.search_round(r)), prep.search_round(r))
    dedup = prep.dedup_result(project.data)
    if dedup is None:
        return {}
    return {p.paper_id: min(found.get(i, 10**6) for i in [p.paper_id, *dedup.merged.get(p.paper_id, [])])
            for p in dedup.papers}


def counts(project: Project) -> dict[int, dict[str, int]]:
    """Per round: records identified and unique records first found in that round."""
    out: dict[int, dict[str, int]] = {}
    for r in prep.searches(project.data):
        out.setdefault(prep.search_round(r), {"identified": 0, "unique": 0})["identified"] += len(r.papers)
    for rnd in first_round(project).values():
        out.setdefault(rnd, {"identified": 0, "unique": 0})["unique"] += 1
    return dict(sorted(out.items()))


def dedup_current(project: Project) -> bool:
    """Deduplication has seen every searched record."""
    dedup = prep.dedup_result(project.data)
    if dedup is None:
        return False
    seen = {p.paper_id for p in dedup.papers} | {i for ids in dedup.merged.values() for i in ids}
    return seen == {pid for r in prep.searches(project.data) for pid in r.run.paper_ids}  # none new, none withdrawn


class IdentificationStage:
    name = "identification"

    def state(self, project: Project) -> StageState:
        add = Action("litreview search add --round N --source <db> --query \"...\" --date YYYY-MM-DD <file>",
                     "one export per database (R3); --source and --query may wait")
        if not prep.searches(project.data):
            if prep.papers(project.data):  # a given set of papers, no search
                return StageState("done", f"{len(prep.papers(project.data))} given papers (no search)")
            return StageState("in-progress", "no searches yet", [add])
        if not dedup_current(project):
            return StageState("in-progress", "new search records not deduplicated", [Action("litreview dedup"), add])
        details = [f"round {r}: {c['identified']:,} records → {c['unique']:,} unique" for r, c in counts(project).items()]
        details += [f"no search strategy yet: {r.run.source}, round {prep.search_round(r)} ({r.run.provenance.run_id})"
                    for r in without_strategy(project)]
        actions = [add] + ([Action("litreview search strategy <search> --query \"...\"",
                                   "searches imported without their strategy (PRISMA 2020 item 7)")]
                           if without_strategy(project) else [])
        return StageState("done", f"{len(prep.papers(project.data)):,} unique records", actions, details=details)

    def deviations(self, project: Project) -> list[Deviation]:
        return [Deviation(f"identification: {r.run.source} round {prep.search_round(r)} ({r.run.provenance.run_id})",
                          "no search strategy", "the strategy exactly as run", "R3",
                          "add it: litreview search strategy <search> --query \"...\"")
                for r in without_strategy(project)]
