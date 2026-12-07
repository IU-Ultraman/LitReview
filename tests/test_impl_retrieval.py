"""The Europe PMC retriever against a mocked API (no network)."""
from pathlib import Path

import httpx
from litkit.preparation.retrieval import retrieve_with_fallbacks
from litkit.schemas import Paper

from lit_review.impl.retrieval import USER_AGENT, EuropePMCRetriever

XML = b'<?xml version="1.0"?><article><body><p>Text.</p></body></article>'


def retriever(handler, seen: list) -> EuropePMCRetriever:
    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)
    return EuropePMCRetriever(httpx.Client(transport=httpx.MockTransport(record)))


def api(request: httpx.Request) -> httpx.Response:
    """PMID 1 and DOI 10.1/oa are PMC1 (open access); PMID 2 is PMC2 (no full text)."""
    if request.url.path.endswith("/search"):
        q = request.url.params["query"]
        hits = {"EXT_ID:1 AND SRC:MED": "PMC1", 'DOI:"10.1/oa"': "PMC1", "EXT_ID:2 AND SRC:MED": "PMC2"}
        result = [{"id": "x", "pmcid": hits[q]}] if q in hits else []
        return httpx.Response(200, json={"resultList": {"result": result}})
    if request.url.path.endswith("/PMC1/fullTextXML"):
        return httpx.Response(200, content=XML)
    if request.url.path.endswith("/PMC9/fullTextXML"):
        return httpx.Response(503)
    return httpx.Response(404)


def test_pmcid_on_record(tmp_path):
    seen = []
    a = retriever(api, seen).retrieve(Paper(paper_id="a/1", title="t", pmcid="1"), tmp_path)
    assert a.status == "retrieved" and a.source == "europepmc"
    main = a.artifacts[0]
    assert (main.role, main.format, main.url) == ("main", "jats-xml", EuropePMCRetriever.fulltext_url.format(pmcid="PMC1"))
    assert Path(main.path).read_bytes() == XML and main.path.endswith("a_1.europepmc.xml")
    assert len(seen) == 1


def test_default_client_is_generic():
    assert EuropePMCRetriever().client.headers["User-Agent"] == USER_AGENT


def test_pmcid_looked_up():
    seen = []
    r = retriever(api, seen)
    assert r.pmcid(Paper(paper_id="a", title="t", pmid="1")) == "PMC1"
    assert r.pmcid(Paper(paper_id="a", title="t", pmid="7", doi="10.1/oa")) == "PMC1"  # PMID unknown, DOI found
    assert r.pmcid(Paper(paper_id="a", title="t", doi="10.1/none")) is None
    assert r.pmcid(Paper(paper_id="a", title="t")) is None
    assert len(seen) == 4


def test_not_found_and_error(tmp_path):
    r = retriever(api, [])
    assert r.retrieve(Paper(paper_id="a", title="t"), tmp_path).detail == "no PMCID"
    a = r.retrieve(Paper(paper_id="a", title="t", pmid="2"), tmp_path)
    assert (a.status, a.detail) == ("not_found", "PMC2 has no open-access full text")
    a = r.retrieve(Paper(paper_id="a", title="t", pmcid="PMC9"), tmp_path)
    assert a.status == "error" and "503" in a.detail
    assert not list(tmp_path.iterdir())


def test_fallbacks_need_upload(tmp_path):
    res = retrieve_with_fallbacks(Paper(paper_id="a", title="t", pmid="2"), [retriever(api, [])], tmp_path, "run1")
    assert res.status == "needs_upload" and res.attempts[0].status == "not_found"
