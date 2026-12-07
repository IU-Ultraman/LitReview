"""Full-text retrievers (LitKit `Retriever`): open-access sources only. A paper none of them
provides becomes needs_upload, and a person uploads it (`litreview fulltext upload`)."""
from __future__ import annotations

import re
from pathlib import Path

import httpx
from litkit.llm import current_run_id
from litkit.preparation.retrieval import file_sha256
from litkit.schemas import Artifact, Paper, Provenance, RetrievalAttempt

USER_AGENT = "LitReview/0.1 (literature review pipeline; python-httpx)"
_SAFE = re.compile(r"[^\w.-]+")  # characters not kept in file names


class EuropePMCRetriever:
    """JATS full text of open-access papers from Europe PMC. The PMCID comes from the record,
    or from a Europe PMC search by PMID, then DOI."""

    name = "europepmc"
    search_url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
    fulltext_url = "https://www.ebi.ac.uk/europepmc/webservices/rest/{pmcid}/fullTextXML"

    def __init__(self, client: httpx.Client | None = None):
        self.client = client or httpx.Client(timeout=60, follow_redirects=True, headers={"User-Agent": USER_AGENT})

    def _attempt(self, paper: Paper, status: str, detail: str = "", artifacts=()) -> RetrievalAttempt:
        return RetrievalAttempt(paper_id=paper.paper_id, source=self.name, status=status, detail=detail,
                                artifacts=list(artifacts),
                                provenance=Provenance(producer=self.name, run_id=current_run_id() or "retrieve"))

    def pmcid(self, paper: Paper) -> str | None:
        if paper.pmcid:
            return paper.pmcid if paper.pmcid.upper().startswith("PMC") else f"PMC{paper.pmcid}"
        for query in ([f"EXT_ID:{paper.pmid} AND SRC:MED"] if paper.pmid else []) + \
                     ([f'DOI:"{paper.doi}"'] if paper.doi else []):
            r = self.client.get(self.search_url, params={"query": query, "format": "json", "resultType": "lite"})
            r.raise_for_status()
            hit = next((x["pmcid"] for x in r.json().get("resultList", {}).get("result", []) if x.get("pmcid")), None)
            if hit:
                return hit
        return None

    def retrieve(self, paper: Paper, out_dir: Path) -> RetrievalAttempt:
        try:
            pmcid = self.pmcid(paper)
            if not pmcid:
                return self._attempt(paper, "not_found", "no PMCID")
            url = self.fulltext_url.format(pmcid=pmcid)
            r = self.client.get(url)
            if r.status_code == 404 or (r.is_success and not r.content.lstrip().startswith(b"<")):
                return self._attempt(paper, "not_found", f"{pmcid} has no open-access full text")
            r.raise_for_status()
        except httpx.HTTPError as e:
            return self._attempt(paper, "error", repr(e))
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"{_SAFE.sub('_', paper.paper_id)}.{self.name}.xml"
        path.write_bytes(r.content)
        return self._attempt(paper, "retrieved", artifacts=[
            Artifact(role="main", format="jats-xml", path=str(path), sha256=file_sha256(path), url=url)])


def retrievers(cfg) -> list:
    return [EuropePMCRetriever()]
