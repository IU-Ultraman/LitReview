"""Database searches through their APIs (LitKit `Searcher`): PubMed (NCBI E-utilities), Europe
PMC and arXiv. Each returns every record the query finds (refusing a query with more hits than
`max_results`, rather than keeping only some), records the query exactly, the date limits, the
hit count the database reports and when it ran, and saves the raw responses in `raw_dir`
(PRISMA-S: the search can be checked against what the database returned). Records are parsed
with the same rules as exported files, so an API search and an export deduplicate alike.

NCBI asks for an email and allows more requests with an API key: NCBI_EMAIL and NCBI_API_KEY in
the environment or .env (both optional).
"""
from __future__ import annotations

import os
import re
import time
import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime
from pathlib import Path
from typing import ClassVar

import httpx
from litkit.llm import current_run_id
from litkit.schemas import Paper, Provenance, SearchResult, SearchRun

from lit_review.core.config import Config
from lit_review.impl.search import _arxiv_id, _medline_paper, _medline_records, _paper, _year
from lit_review.preparation import PIPELINE

USER_AGENT = "LitReview/0.1 (literature review pipeline; python-httpx)"
MAX_RESULTS = 10_000


class _ApiSearcher:
    source: str  # the database's name, as in the PRISMA flow diagram
    name: str  # the --source value
    endpoint: str
    pause = 0.0  # seconds between requests (the API's rate limit)
    retries = (2.0, 4.0, 8.0)  # seconds to wait before each new try of a failed request

    def __init__(self, client: httpx.Client | None = None, raw_dir: Path | None = None):
        self.client = client or httpx.Client(timeout=120, follow_redirects=True, headers={"User-Agent": USER_AGENT})
        self.raw_dir = raw_dir
        self._raw: list[str] = []

    def _get(self, url: str, params: dict, name: str) -> httpx.Response:
        if self._raw and self.pause:
            time.sleep(self.pause)
        for wait in (*self.retries, None):  # a busy or briefly unavailable API (429, 5xx): try again
            r = self.client.get(url, params=params)
            if wait is None or not (r.status_code == 429 or r.status_code >= 500):
                break
            time.sleep(wait)
        r.raise_for_status()
        if self.raw_dir is not None:
            self.raw_dir.mkdir(parents=True, exist_ok=True)
            path = self.raw_dir / f"{self.name}-{len(self._raw) + 1:03d}-{name}"
            path.write_bytes(r.content)
            self._raw.append(path.name)
        return r

    def _too_many(self, n: int, max_results: int) -> None:
        if n > max_results:
            raise ValueError(f"{self.source}: {n:,} hits, more than --max {max_results:,}; narrow the query, split it "
                             "by date, or raise --max")

    def _result(self, query: str, n: int, papers: list[Paper], date_from, date_to, filters, **info) -> SearchResult:
        first: dict[str, Paper] = {}
        for p in papers:
            first.setdefault(p.paper_id, p)
        papers = list(first.values())
        run = SearchRun(source=self.source, query=query, date_from=date_from, date_to=date_to, filters=filters or {},
                        run_at=datetime.now(UTC), n_results=max(n, len(papers)), paper_ids=[p.paper_id for p in papers],
                        provenance=Provenance(producer=f"api:{self.name}", run_id=current_run_id() or "search"),
                        extensions={PIPELINE: {"api": self.endpoint, "raw": list(self._raw), **info}})
        return SearchResult(run=run, papers=papers)


class PubMedSearcher(_ApiSearcher):
    """esearch (hit count, the query as PubMed translated it, a history key), then efetch of
    every record in MEDLINE format. Date limits are on the publication date (pdat)."""

    source, name = "PubMed", "pubmed"
    endpoint = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    batch = 500

    def __init__(self, client=None, raw_dir=None, email: str | None = None, api_key: str | None = None):
        super().__init__(client, raw_dir)
        self.common = {"tool": "litreview", **({"email": email} if email else {}),
                       **({"api_key": api_key} if api_key else {})}
        self.pause = 0.11 if api_key else 0.34  # NCBI: 10 requests a second with a key, 3 without

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        params = {**self.common, "db": "pubmed", "term": query, "usehistory": "y", "retmax": 0, "retmode": "json"}
        if date_from or date_to:
            params |= {"datetype": "pdat", "mindate": (date_from or date(1800, 1, 1)).strftime("%Y/%m/%d"),
                       "maxdate": (date_to or date(3000, 1, 1)).strftime("%Y/%m/%d")}
        res = self._get(self.endpoint + "esearch.fcgi", params, "esearch.json").json()["esearchresult"]
        if "ERROR" in res:
            raise ValueError(f"PubMed: {res['ERROR']}")
        n = int(res["count"])
        self._too_many(n, max_results)
        papers = []
        for start in range(0, n, self.batch):
            text = self._get(self.endpoint + "efetch.fcgi",
                             {**self.common, "db": "pubmed", "query_key": res["querykey"], "WebEnv": res["webenv"],
                              "retstart": start, "retmax": self.batch, "rettype": "medline", "retmode": "text"},
                             f"efetch-{start}.txt").text
            papers += [_medline_paper(r, self.source) for r in _medline_records(text)]
        return self._result(query, n, papers, date_from, date_to, filters,
                            query_translation=res.get("querytranslation", ""))


class EuropePMCSearcher(_ApiSearcher):
    """The Europe PMC search (MEDLINE, PMC, preprints, ...), every page by cursor. Date limits
    are added to the query as FIRST_PDATE (the query recorded is the one given)."""

    source, name = "Europe PMC", "europepmc"
    endpoint = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    page = 1000

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        q = query
        if date_from or date_to:
            q = f"({query}) AND (FIRST_PDATE:[{date_from or '1800-01-01'} TO {date_to or '3000-01-01'}])"
        cursor, n, papers, k = "*", None, [], 0
        while True:
            k += 1
            data = self._get(self.endpoint, {"query": q, "format": "json", "resultType": "core", "pageSize": self.page,
                                             "cursorMark": cursor}, f"page-{k}.json").json()
            if n is None:
                n = int(data.get("hitCount", 0))
                self._too_many(n, max_results)
            results = data.get("resultList", {}).get("result", [])
            papers += [self._paper(x) for x in results]
            nxt = data.get("nextCursorMark")
            if not results or not nxt or nxt == cursor or len(papers) >= n:
                break
            cursor = nxt
        return self._result(query, n or 0, papers, date_from, date_to, filters, query_sent=q)

    def _paper(self, x: dict) -> Paper:
        authors = [a.get("fullName") or a.get("lastName", "") for a in x.get("authorList", {}).get("author", [])]
        abstract = re.sub(r"<[^>]+>", " ", x.get("abstractText") or "")
        journal = (x.get("journalInfo", {}).get("journal", {}).get("title") or x.get("bookOrReportDetails", {})
                   .get("publisher") or "")
        ids = {"europepmc": f"{x.get('source')}:{x.get('id')}"} if x.get("source") == "PPR" else {}
        return _paper(self.source, x.get("title", ""), abstract, authors, x.get("doi"), x.get("pmid"),
                      x.get("pmcid"), _year(x.get("pubYear") or x.get("firstPublicationDate")), journal, ids)


class ArxivSearcher(_ApiSearcher):
    """The arXiv API (Atom), every page, sorted by submission date so pages are stable; 3
    seconds between requests as arXiv asks. Date limits are added to the query as
    submittedDate."""

    source, name = "arXiv", "arxiv"
    endpoint = "https://export.arxiv.org/api/query"
    page, pause = 500, 3.0
    ns: ClassVar[dict[str, str]] = {"a": "http://www.w3.org/2005/Atom", "os": "http://a9.com/-/spec/opensearch/1.1/",
          "ax": "http://arxiv.org/schemas/atom"}

    def search(self, query: str, max_results: int, date_from: date | None = None, date_to: date | None = None,
               filters: dict[str, str] | None = None) -> SearchResult:
        q = query
        if date_from or date_to:
            lo = (date_from or date(1991, 1, 1)).strftime("%Y%m%d") + "0000"
            hi = (date_to or date(3000, 1, 1)).strftime("%Y%m%d") + "2359"
            q = f"({query}) AND submittedDate:[{lo} TO {hi}]"
        n, papers, start = None, [], 0
        while n is None or start < n:
            root = ET.fromstring(self._get(self.endpoint, {"search_query": q, "start": start, "max_results": self.page,
                                                           "sortBy": "submittedDate", "sortOrder": "ascending"},
                                           f"page-{start}.xml").content)
            if n is None:
                n = int(root.findtext("os:totalResults", "0", self.ns))
                self._too_many(n, max_results)
            entries = root.findall("a:entry", self.ns)
            if not entries:
                break
            papers += [self._paper(e) for e in entries]
            start += len(entries)
        return self._result(query, n or 0, papers, date_from, date_to, filters, query_sent=q)

    def _paper(self, e: ET.Element) -> Paper:
        t = lambda path: (e.findtext(path, "", self.ns) or "").strip()
        return _paper(self.source, t("a:title"), t("a:summary"), [a.findtext("a:name", "", self.ns)
                                                                   for a in e.findall("a:author", self.ns)],
                      t("ax:doi"), "", "", _year(t("a:published")), t("ax:journal_ref"), {"arxiv": _arxiv_id(t("a:id"))})


def searchers(cfg: Config) -> dict:
    """--source name -> a function (raw_dir) -> Searcher."""
    from dotenv import find_dotenv, load_dotenv
    load_dotenv(find_dotenv(usecwd=True))
    return {"pubmed": lambda raw_dir: PubMedSearcher(raw_dir=raw_dir, email=os.environ.get("NCBI_EMAIL"),
                                                     api_key=os.environ.get("NCBI_API_KEY")),
            "europepmc": lambda raw_dir: EuropePMCSearcher(raw_dir=raw_dir),
            "arxiv": lambda raw_dir: ArxivSearcher(raw_dir=raw_dir)}

