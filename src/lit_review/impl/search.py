"""Searchers (LitKit `Searcher`) and importers of manual searches (LitKit `SearchImporter`)."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from litkit.schemas import SearchResult


class PubMedSearcher:
    """NCBI E-utilities: esearch for the hit count and PMIDs, efetch for the records."""

    source = "pubmed"

    def __init__(self, api_key: str | None = None):
        self.api_key = api_key

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        raise NotImplementedError


class EuropePMCSearcher:
    """Europe PMC REST search with cursor paging."""

    source = "europepmc"

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        raise NotImplementedError


class ArxivSearcher:
    """arXiv API (Atom feed)."""

    source = "arxiv"

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        raise NotImplementedError


class RisImporter:
    """A search exported as RIS from a database's own interface (Embase, Web of Science, ...)."""

    format = "ris"

    def load(self, path: Path, source: str, query: str, run_at: date, run_id: str) -> SearchResult:
        raise NotImplementedError
