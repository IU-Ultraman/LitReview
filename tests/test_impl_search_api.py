"""The API searchers (lit_review.impl.search_api) against recorded-style responses: no network."""
from datetime import date

import httpx
import pytest
from litkit.llm import run_context

from lit_review.impl.search_api import ArxivSearcher, EuropePMCSearcher, PubMedSearcher

MEDLINE = """PMID- 111
TI  - An agent for triage.
AB  - We built an agent.
FAU - Lee, Ann
DP  - 2025 Mar
JT  - J Med AI
LID - 10.1/abc [doi]

PMID- 222
TI  - Second paper.
DP  - 2024
"""


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_pubmed_fetches_every_record_and_keeps_the_raw_responses(tmp_path):
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(dict(req.url.params))
        if req.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"count": "2", "webenv": "W", "querykey": "1",
                                                               "querytranslation": "agent[All Fields]"}})
        return httpx.Response(200, text=MEDLINE)
    s = PubMedSearcher(client(handler), raw_dir=tmp_path, email="x@example.org")
    s.pause = 0
    with run_context("r1"):
        r = s.search('"agent"[tiab]', 100, date_from=date(2023, 1, 1))
    assert [p.paper_id for p in r.papers] == ["PMID:111", "PMID:222"] and r.papers[0].doi == "10.1/abc"
    assert (r.run.source, r.run.query, r.run.n_results, r.run.date_from) == ("PubMed", '"agent"[tiab]', 2,
                                                                            date(2023, 1, 1))
    assert seen[0]["mindate"] == "2023/01/01" and seen[0]["email"] == "x@example.org"
    assert r.run.extensions["lit-review"]["query_translation"] == "agent[All Fields]"
    assert sorted(x.name for x in tmp_path.iterdir()) == ["pubmed-001-esearch.json", "pubmed-002-efetch-0.txt"]


def test_too_many_hits_are_refused():
    s = PubMedSearcher(client(lambda req: httpx.Response(200, json={"esearchresult": {
        "count": "20000", "webenv": "W", "querykey": "1"}})))
    with pytest.raises(ValueError, match="more than --max"):
        s.search("cancer", 10_000)


def test_europepmc_pages_by_cursor():
    pages = {"*": ({"id": "111", "source": "MED", "pmid": "111", "title": "A", "pubYear": "2025",
                    "authorList": {"author": [{"fullName": "Lee A"}]}}, "c2"),
             "c2": ({"id": "PPR9", "source": "PPR", "doi": "10.1/p", "title": "B <i>preprint</i>",
                     "abstractText": "<p>Text</p>", "firstPublicationDate": "2026-01-02"}, "c2")}

    def handler(req):
        x, nxt = pages[req.url.params["cursorMark"]]
        return httpx.Response(200, json={"hitCount": 2, "nextCursorMark": nxt, "resultList": {"result": [x]}})
    with run_context("r1"):
        r = EuropePMCSearcher(client(handler)).search("agent", 100)
    assert [p.paper_id for p in r.papers] == ["PMID:111", "DOI:10.1/p"] and r.papers[1].year == 2026
    assert r.papers[1].abstract == "Text"


ATOM = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
 xmlns:arxiv="http://arxiv.org/schemas/atom"><opensearch:totalResults>1</opensearch:totalResults>
<entry><id>http://arxiv.org/abs/2501.01234v2</id><published>2025-01-03T00:00:00Z</published>
<title>An  agent</title><summary>Abstract.</summary><author><name>Ann Lee</name></author></entry></feed>"""


def test_arxiv_dates_go_into_the_query_sent_not_the_query_recorded():
    sent = []

    def handler(req):
        sent.append(req.url.params["search_query"])
        return httpx.Response(200, text=ATOM)
    s = ArxivSearcher(client(handler))
    s.pause = 0
    with run_context("r1"):
        r = s.search("all:agent", 100, date_from=date(2023, 1, 1))
    assert r.papers[0].paper_id == "arXiv:2501.01234" and r.papers[0].title == "An agent"
    assert r.run.query == "all:agent" and "submittedDate:[202301010000" in sent[0]


def test_api_search_and_other_methods_in_a_project(tmp_path):
    from lit_review import preparation as prep
    from lit_review.cli import main
    from lit_review.core.project import Project, init
    from lit_review.impl.search import deduplicate, importer
    from lit_review.reports import prisma
    from lit_review.stages import identification

    p = init(tmp_path / "rev", "scoping")

    def handler(req):
        if req.url.path.endswith("esearch.fcgi"):
            return httpx.Response(200, json={"esearchresult": {"count": "2", "webenv": "W", "querykey": "1"}})
        return httpx.Response(200, text=MEDLINE)

    def make(raw_dir):
        s = PubMedSearcher(client(handler), raw_dir=raw_dir)
        s.pause = 0
        return s
    r = identification.run_search(p, make, query='"agent"[tiab]', max_results=100, search_round=1, run_id="search-1")
    assert r.run.n_results == 2 and (p.data / "searches" / "search-1" / "pubmed-001-esearch.json").exists()
    csv_path = tmp_path / "refs.csv"
    csv_path.write_text("title,doi,year\nAn agent for triage,10.1/abc,2025\nFrom a reference list,10.9/z,2024\n")
    identification.add_search(p, importer(None), csv_path, source="reference lists", query="backward citation "
                              "searching", run_at=date(2026, 5, 2), search_round=1, run_id="s2",
                              other="citation searching")
    prep.run_dedup(p.data, deduplicate)
    assert len(prep.papers(p.data)) == 3  # the CSV's first record is PMID 111 again (same DOI)
    f = prisma.flow(Project.open(p.root))
    assert f.identified == {"PubMed": {1: 2}} and f.other == {"citation searching": {1: 2}}
    ident = prisma.boxes(f, True)[0][1]
    assert "Records identified from other methods (n = 2)" in ident and "citation searching (n = 2)" in ident
    assert [prep.how_found(x) for x in prep.searches(p.data)] == ["API", "other: citation searching"]
    assert main(["--project", str(p.root), "search", "run", "--source", "embase", "--round", "1", "--query", "x"]) == 1


def test_a_briefly_unavailable_api_is_tried_again():
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={"hitCount": 0, "resultList": {"result": []}})
    s = EuropePMCSearcher(client(handler))
    s.retries = (0.0,)
    with run_context("r1"):
        assert s.search("agent", 10).run.n_results == 0 and len(calls) == 2
