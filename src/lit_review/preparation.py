"""LitKit module 1, preparation: search, deduplication, full-text retrieval, parsing."""
from __future__ import annotations

from collections.abc import Callable
from datetime import date
from pathlib import Path

from litkit.preparation.parsing import Parser, parse
from litkit.preparation.retrieval import Retriever, mark_not_retrieved, register_upload, retrieve
from litkit.preparation.search import Searcher, SearchImporter, check_search_result, search
from litkit.results import StepResult, check_run_id
from litkit.schemas import DedupResult, Document, Paper, RetrievalResult, SearchResult

from lit_review.store import append, latest, load, save, write

SEARCH = "search_results.jsonl"
DEDUP = "dedup.json"
PAPERS = "papers.jsonl"
RETRIEVAL = "retrieval.jsonl"
PIPELINE = "lit-review"  # key of this pipeline's fields in LitKit `extensions`
DOCUMENTS = "documents.jsonl"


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
                  *, run_id: str, search_round: int = 1) -> SearchResult:
    """A search a person ran in a database's own interface (SearchImporter has no entry point)."""
    r = importer.load(path, source, query, run_at, run_id)
    check_run_id(r.run, run_id)
    if (r.run.source, r.run.query, r.run.run_at) != (source, query, run_at):
        raise ValueError(f"importer returned {r.run.source!r} / {r.run.query!r} / {r.run.run_at}, "
                         f"not {source!r} / {query!r} / {run_at}")
    check_search_result(r)
    append(data / SEARCH, [_set_round(r, search_round)])
    return r


def searches(data: Path) -> list[SearchResult]:
    return load(data / SEARCH, SearchResult)


def run_dedup(data: Path, dedup: Callable[[list[Paper]], DedupResult]) -> DedupResult:
    """dedup: any function returning the full DedupResult, e.g. LitKit's
    `litkit.preparation.search.deduplicate` (a stub for now)."""
    result = dedup([p for r in searches(data) for p in r.papers])
    (data / DEDUP).write_text(result.model_dump_json(indent=2))
    write(data / PAPERS, result.papers)
    return result


def dedup_result(data: Path) -> DedupResult | None:
    path = data / DEDUP
    return DedupResult.model_validate_json(path.read_text()) if path.exists() else None


def import_papers(data: Path, papers_jsonl: Path) -> list[Paper]:
    """Instead of search and dedup: a given set of papers (LitKit `Paper` records as JSONL),
    e.g. the articles a person wants reviewed or another pipeline's output."""
    ps = load(papers_jsonl, Paper)
    write(data / PAPERS, ps)
    return ps


def papers(data: Path) -> list[Paper]:
    return load(data / PAPERS, Paper)


def retrievals(data: Path) -> dict[str, RetrievalResult]:
    """Latest retrieval state per paper_id."""
    return latest(load(data / RETRIEVAL, RetrievalResult), lambda r: r.paper_id)


def retrieve_fulltexts(data: Path, retrievers: list[Retriever], *, run_id: str,
                       paper_ids: set[str] | None = None) -> StepResult[RetrievalResult]:
    """Full texts of the given papers (default: all; e.g. only the included ones) that have no
    retrieval state yet."""
    have = retrievals(data)
    todo = [p for p in papers(data) if (paper_ids is None or p.paper_id in paper_ids) and p.paper_id not in have]
    return save(data, retrieve(todo, retrievers, data / "files", run_id=run_id), RETRIEVAL)


def upload(data: Path, paper_id: str, path: Path, *, run_id: str) -> RetrievalResult:
    prev = retrievals(data).get(paper_id)
    r = register_upload(paper_id, path, run_id, attempts=prev.attempts if prev else [])
    append(data / RETRIEVAL, [r])
    return r


def mark_unobtainable(data: Path, paper_id: str, *, run_id: str, reason: str = "") -> RetrievalResult:
    """reason: why the full text could not be obtained (PRISMA reports not retrieved, by reason)."""
    r = mark_not_retrieved(retrievals(data)[paper_id], run_id)
    if reason:
        r.extensions.setdefault(PIPELINE, {})["reason"] = reason
    append(data / RETRIEVAL, [r])
    return r


def not_retrieved_reason(r: RetrievalResult) -> str:
    return r.extensions.get(PIPELINE, {}).get("reason", "")


def parse_fulltexts(data: Path, parser: Parser, *, run_id: str) -> StepResult[Document]:
    """Parses each retrieved main file once per parser version (a new upload or a new parser
    version is parsed again)."""
    parsed = {(d.paper_id, d.source_sha256, d.parser, d.parser_version) for d in load(data / DOCUMENTS, Document)}
    todo = [r for r in retrievals(data).values() if r.status == "retrieved"
            and (r.paper_id, r.main.sha256, parser.name, parser.version) not in parsed]
    return save(data, parse(todo, parser, run_id=run_id), DOCUMENTS)


def fulltext_documents(data: Path) -> dict[str, Document]:
    """Latest parsed full text per paper_id."""
    return latest(load(data / DOCUMENTS, Document), lambda d: d.paper_id)
