"""LitKit module 1, preparation: search, deduplication, full-text retrieval, parsing."""
from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path

from litkit.preparation.parsing import Parser, parse
from litkit.preparation.retrieval import Retriever, mark_not_retrieved, register_upload, retrieve
from litkit.preparation.search import Searcher, SearchImporter, check_search_result, search
from litkit.results import StepResult, check_run_id
from litkit.schemas import DedupResult, Document, Paper, RetrievalResult, SearchResult

from lit_review.store import LEADS, append, latest, load, log_failures, save, write

SEARCH = "search_results.jsonl"
DEDUP = "dedup.json"
PAPERS = "papers.jsonl"
RETRIEVAL = "retrieval.jsonl"
PIPELINE = "lit-review"  # key of this pipeline's fields in LitKit `extensions`
DOCUMENTS = "documents.jsonl"
NUMBERS = "numbers.json"


def _set_round(r: SearchResult, search_round: int) -> SearchResult:
    """Search round: 1 for the first search, 2.. for each update."""
    r.run.extensions.setdefault(PIPELINE, {})["round"] = search_round
    return r


def search_round(r: SearchResult) -> int:
    return r.run.extensions.get(PIPELINE, {}).get("round", 1)


def run_search(data: Path, searcher: Searcher, query: str, max_results: int, *, run_id: str,
               date_from: date | None = None, date_to: date | None = None,
               search_round: int = 1) -> StepResult[SearchResult]:
    result = search(query, searcher, max_results, run_id=run_id, date_from=date_from, date_to=date_to)
    for r in result.outputs:
        _set_round(r, search_round)
    return save(data, result, SEARCH)


def import_search(data: Path, importer: SearchImporter, path: Path, source: str, query: str, run_at: date,
                  *, run_id: str, search_round: int = 1, other: str | None = None) -> SearchResult:
    """A search a person ran in a database's own interface (SearchImporter has no entry point).
    other: records found by another method than a database search (PRISMA 2020: citation
    searching, websites, organisations, ...), counted apart in the flow diagram."""
    r = importer.load(path, source, query, run_at, run_id)
    check_run_id(r.run, run_id)
    if (r.run.source, r.run.query, r.run.run_at) != (source, query, run_at):
        raise ValueError(f"importer returned {r.run.source!r} / {r.run.query!r} / {r.run.run_at}, "
                         f"not {source!r} / {query!r} / {run_at}")
    check_search_result(r)
    if other:
        r.run.extensions.setdefault(PIPELINE, {})["other"] = other
    append(data / SEARCH, [_set_round(r, search_round)])
    return r


def set_search_strategy(data: Path, run_id: str, query: str) -> SearchResult:
    """The search strategy of an imported search, given later (it was left out at import). Only a
    search without one; the strategy is not otherwise changed after the fact."""
    rs = searches(data, include_withdrawn=True)
    found = [r for r in searches(data) if r.run.provenance.run_id == run_id]
    if not found:
        raise ValueError(f"no search {run_id!r}; the searches are: "
                         f"{', '.join(r.run.provenance.run_id for r in searches(data))}")
    r = next(x for x in rs if x.run.provenance.run_id == run_id)
    if r.run.query.strip():
        raise ValueError(f"search {run_id} already has its strategy")
    if not query.strip():
        raise ValueError("the search strategy is empty")
    r.run.query = query
    write(data / SEARCH, rs)
    return r


def how_found(r: SearchResult) -> str:
    """"API" (searched through the database's API), "export" (searched on its website), or
    "other: <method>"."""
    if other_method(r):
        return f"other: {other_method(r)}"
    return "API" if r.run.provenance.producer.startswith("api:") else "export"


def other_method(r: SearchResult) -> str | None:
    """The method of records found other than by a database search; None for a database."""
    return r.run.extensions.get(PIPELINE, {}).get("other")


def searches(data: Path, include_withdrawn: bool = False) -> list[SearchResult]:
    """The searches (without the withdrawn ones unless asked)."""
    return [r for r in load(data / SEARCH, SearchResult)
            if include_withdrawn or not r.run.extensions.get(PIPELINE, {}).get("withdrawn")]


def withdraw_search(data: Path, run_id: str, reason: str) -> SearchResult:
    """Marks a search withdrawn: it no longer counts (deduplication, flow diagram, export) but
    stays in the file, with the reason."""
    rs = searches(data, include_withdrawn=True)
    found = [r for r in searches(data) if r.run.provenance.run_id == run_id]
    if not found:
        raise ValueError(f"no search {run_id!r}; the searches are: "
                         f"{', '.join(r.run.provenance.run_id for r in searches(data))}")
    r = next(x for x in rs if x.run.provenance.run_id == run_id)
    r.run.extensions.setdefault(PIPELINE, {})["withdrawn"] = reason
    write(data / SEARCH, rs)
    return r


def run_dedup(data: Path, dedup: Callable[[list[Paper]], DedupResult]) -> DedupResult:
    """dedup: any function returning the full DedupResult, e.g. LitKit's
    `litkit.preparation.search.deduplicate` (a stub for now)."""
    result = dedup([p for r in searches(data) for p in r.papers])
    (data / DEDUP).write_text(result.model_dump_json(indent=2))
    write(data / PAPERS, result.papers)
    numbers(data)
    return result


def dedup_result(data: Path) -> DedupResult | None:
    path = data / DEDUP
    return DedupResult.model_validate_json(path.read_text()) if path.exists() else None


def import_papers(data: Path, papers_jsonl: Path) -> list[Paper]:
    """Instead of search and dedup: a given set of papers (LitKit `Paper` records as JSONL),
    e.g. the articles a person wants reviewed or another pipeline's output."""
    ps = load(papers_jsonl, Paper)
    write(data / PAPERS, ps)
    numbers(data)
    return ps


def papers(data: Path) -> list[Paper]:
    return load(data / PAPERS, Paper)


def numbers(data: Path) -> dict[str, int]:
    """paper id -> the paper's number (1, 2, ...), e.g. to name its full text 12.pdf. Given
    after deduplication in the order of the papers, new papers of a later search after the
    last number; a number never changes and is never given again."""
    path = data / NUMBERS
    out: dict[str, int] = json.loads(path.read_text()) if path.exists() else {}
    new = [p.paper_id for p in papers(data) if p.paper_id not in out]
    if new:
        start = max(out.values(), default=0) + 1
        out |= {pid: start + i for i, pid in enumerate(new)}
        path.write_text(json.dumps(out, indent=1))
    return out


def _paths(r: RetrievalResult, fn) -> RetrievalResult:
    """r with fn applied to the path of every artifact (main, supplements, attempts)."""
    arts = lambda xs: [a.model_copy(update={"path": fn(a.path)}) for a in xs]
    return r.model_copy(update={"artifacts": arts(r.artifacts),
                                "attempts": [t.model_copy(update={"artifacts": arts(t.artifacts)}) for t in r.attempts]})


def store_retrievals(data: Path, results: list[RetrievalResult]) -> None:
    """Appends retrieval states with the paths of files inside the project relative to the
    project folder, so the project can be moved or shared."""
    root = data.parent.resolve()

    def rel(p: str) -> str:
        try:
            return str(Path(p).resolve().relative_to(root))
        except ValueError:
            return p  # a file outside the project stays as it is
    append(data / RETRIEVAL, [_paths(r, rel) for r in results])


def retrievals(data: Path) -> dict[str, RetrievalResult]:
    """Latest retrieval state per paper_id, file paths as paths that can be opened."""
    root = data.parent
    return {k: _paths(r, lambda p: p if Path(p).is_absolute() else str(root / p))
            for k, r in latest(load(data / RETRIEVAL, RetrievalResult), lambda r: r.paper_id).items()}


def retrieve_fulltexts(data: Path, retrievers: list[Retriever], *, run_id: str,
                       paper_ids: set[str] | None = None) -> StepResult[RetrievalResult]:
    """Full texts of the given papers (default: all; e.g. only the included ones) that have no
    retrieval state yet."""
    have = retrievals(data)
    todo = [p for p in papers(data) if (paper_ids is None or p.paper_id in paper_ids) and p.paper_id not in have]
    result = retrieve(todo, retrievers, data / "files", run_id=run_id)
    store_retrievals(data, result.outputs)
    append(data / LEADS, result.leads)
    log_failures(data, result.step, result.run_id, result.failures)
    return result


def upload(data: Path, paper_id: str, path: Path, *, run_id: str) -> RetrievalResult:
    prev = retrievals(data).get(paper_id)
    r = register_upload(paper_id, path, run_id, attempts=prev.attempts if prev else [])
    store_retrievals(data, [r])
    return r


def mark_unobtainable(data: Path, paper_id: str, *, run_id: str, reason: str = "") -> RetrievalResult:
    """reason: why the full text could not be obtained (PRISMA reports not retrieved, by reason)."""
    r = mark_not_retrieved(retrievals(data)[paper_id], run_id)
    if reason:
        r.extensions.setdefault(PIPELINE, {})["reason"] = reason
    store_retrievals(data, [r])
    return r


def not_retrieved_reason(r: RetrievalResult) -> str:
    return r.extensions.get(PIPELINE, {}).get("reason", "")


def parse_fulltexts(data: Path, parser: Parser, *, run_id: str) -> StepResult[Document]:
    """Parses each retrieved main file of a format the parser reads, once per parser version (a
    new upload or a new parser version is parsed again)."""
    parsed = {(d.paper_id, d.source_sha256, d.parser, d.parser_version) for d in load(data / DOCUMENTS, Document)}
    todo = [r for r in retrievals(data).values() if r.status == "retrieved" and r.main.format in parser.formats
            and (r.paper_id, r.main.sha256, parser.name, parser.version) not in parsed]
    return save(data, parse(todo, parser, run_id=run_id), DOCUMENTS)


def fulltext_documents(data: Path) -> dict[str, Document]:
    """Latest parsed full text per paper_id."""
    return latest(load(data / DOCUMENTS, Document), lambda d: d.paper_id)
