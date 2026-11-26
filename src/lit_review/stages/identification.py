"""Stage 1, identification (R3): one search per database export, in rounds (1 = the first
search, 2.. = updates), then deduplication across all rounds. Paper ids stay the same across
rounds, so a new round only adds records to screen."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from litkit.preparation.search import SearchImporter
from litkit.schemas import SearchResult

from lit_review import preparation as prep
from lit_review.core.config import Deviation
from lit_review.core.project import Project, audit
from lit_review.stages.base import Action, StageState


def _check(project: Project, query: str, search_round: int) -> None:
    if not query.strip():
        raise ValueError("the search strategy (query) is required (PRISMA 2020 item 7)")
    rounds = {prep.search_round(r) for r in prep.searches(project.data)}
    if rounds and search_round > max(rounds) + 1:
        raise ValueError(f"search round {search_round} follows round {max(rounds)}; add round {max(rounds) + 1} first")


def add_search(project: Project, importer: SearchImporter, path: Path, *, source: str, query: str,
               run_at: date, search_round: int, run_id: str, other: str | None = None) -> SearchResult:
    """A search run in a database's own interface, exported to a file (R3: strategy, date,
    count); other: records found another way (citation searching, websites, ...): the query
    says how."""
    _check(project, query, search_round)
    r = prep.import_search(project.data, importer, path, source, query, run_at, run_id=run_id,
                           search_round=search_round, other=other)
    audit(project, "search add", source=source, round=search_round, records=len(r.papers), file=str(path),
          other=other)
    return r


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
    return all(pid in seen for r in prep.searches(project.data) for pid in r.run.paper_ids)


class IdentificationStage:
    name = "identification"

    def state(self, project: Project) -> StageState:
        add = Action("litreview search add --round N --source <db> --query \"...\" --date YYYY-MM-DD <file>",
                     "one export per database (R3)")
        if not prep.searches(project.data):
            if prep.papers(project.data):  # a given set of papers, no search
                return StageState("done", f"{len(prep.papers(project.data))} given papers (no search)")
            return StageState("in-progress", "no searches yet", [add])
        if not dedup_current(project):
            return StageState("in-progress", "new search records not deduplicated", [Action("litreview dedup"), add])
        details = [f"round {r}: {c['identified']:,} records → {c['unique']:,} unique" for r, c in counts(project).items()]
        return StageState("done", f"{len(prep.papers(project.data)):,} unique records", [add], details=details)

    def deviations(self, project: Project) -> list[Deviation]:
        return []
