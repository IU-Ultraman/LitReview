"""Import of database exports (RIS, MEDLINE, BibTeX) and deduplication, on small inline files."""
from datetime import date

import pytest
from litkit.preparation.search import check_search_result
from litkit.schemas import Paper

from lit_review import preparation as prep
from lit_review.impl.search import deduplicate, detect_format, importer

RIS = (
    "﻿TY  - JOUR\r\n"
    "TI  - Agents in the clinic\r\n"
    "AU  - Smith, Jane\r\n"
    "AU  - Doe, J\r\n"
    "PY  - 2025\r\n"
    "T2  - Journal of Agents\r\n"
    "DO  - https://doi.org/10.1000/ABC.1\r\n"
    "AB  - First line of the abstract\r\n"
    "continues here.\r\n"
    "AN  - WOS:000111\r\n"
    "ER  - \r\n"
    "\r"  # IEEE Xplore and Web of Science also end lines with a lone \r
    "TY  - JOUR\rTI  - An arXiv preprint\rAU  - Lee, K\rPY  - 2026\rUR  - http://arxiv.org/abs/2604.27358v2\r"
    "ID  - arXiv:2604.27358v2\rER  - \r"
    # the first record again: one record listed twice
    "TY  - JOUR\nTI  - Agents in the clinic\nDO  - 10.1000/abc.1\nPY  - 2025\nER  - \n"
)

EMBASE = """TY  - JOUR
T1  - Can an agent judge plans?
Y1  - 2025
JF  - Medical Physics
UR  - https://www.embase.com/search/results?id=L1&from=export
U2  - L1
DO  - 10.1002/mp.1
N2  - Supplement abstract one.
ER  -

TY  - JOUR
T1  - A different abstract in the same supplement
Y1  - 2025
UR  - https://www.embase.com/search/results?id=L2&from=export
U2  - L2
DO  - 10.1002/mp.1
ER  -

TY  - JOUR
T1  - Indexed in MEDLINE too
Y1  - 2026
UR  - https://www.embase.com/search/results?id=L3&from=export
U2  - L3
C5  - 4000001
ER  -
"""

MEDLINE = """PMID- 4000001
OWN - NLM
DP  - 2026 Jun 2
TI  - Indexed in MEDLINE too: a title that runs
      over two lines.
LID - 10.1000/XYZ.9 [doi]
AB  - An abstract that
      continues on the next line.
FAU - Huang, Kexin
AU  - Huang K
FAU - Zhang, Serena
AU  - Zhang S
JT  - Journal of Agents
PMC - PMC123

PMID- 4000002
DP  - 2025
TI  - No DOI here.
AU  - Li R
"""

BIB = r"""@article{10.1145/1,
author = {Kumar, Harsh and Zavaleta Bernuy, Angela},
title = {{LLM} Agents for {Behavior} Change \& Mindfulness},
year = 2025,
journal = "Proc. ACM {Hum.-Comput.} Interact.",
doi = {10.1145/1},
abstract = {Braces {inside {nested}} text.}
}

@comment{ignored}

@misc{sun2026,
  title = {Safe Delegation},
  author = {Sun, Yuan},
  year = {2026},
  eprint = {2604.27358},
  archivePrefix = {arXiv},
}
"""


def load(tmp_path, name: str, text: str):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8", newline="")
    return importer(None).load(path, "db", "q AND r", date(2026, 5, 1), "run-1")


def test_ris(tmp_path):
    r = load(tmp_path, "export.ris", RIS)
    check_search_result(r)
    assert r.run.n_results == 3 and r.run.paper_ids == ["DOI:10.1000/abc.1", "arXiv:2604.27358"]
    assert (r.run.source, r.run.query, r.run.run_at, r.run.provenance.producer, r.run.provenance.run_id) == \
        ("db", "q AND r", date(2026, 5, 1), "import:ris", "run-1")
    a, b = r.papers
    assert a.title == "Agents in the clinic" and a.authors == ["Smith, Jane", "Doe, J"]
    assert a.abstract == "First line of the abstract continues here."
    assert (a.doi, a.year, a.journal, a.ids, a.source) == ("10.1000/abc.1", 2025, "Journal of Agents",
                                                          {"wos": "000111"}, "db")
    assert b.doi is None and b.ids == {"arxiv": "2604.27358"} and b.year == 2026


def test_ris_embase(tmp_path):
    r = load(tmp_path, "embase.ris", EMBASE)
    check_search_result(r)
    # one DOI on two titles (a conference supplement): two records, merged later by deduplication
    assert r.run.paper_ids == ["Embase:L1", "Embase:L2", "PMID:4000001"]
    assert r.papers[0].doi == "10.1002/mp.1" and r.papers[0].abstract == "Supplement abstract one."
    assert r.papers[2].pmid == "4000001" and r.papers[2].ids == {"embase": "L3"}


@pytest.mark.parametrize("name", ["pubmed.txt", "pubmed.nbib"])
def test_medline(tmp_path, name):
    r = load(tmp_path, name, MEDLINE.replace("\n", "\r\n"))
    check_search_result(r)
    assert r.run.provenance.producer == "import:medline" and r.run.paper_ids == ["PMID:4000001", "PMID:4000002"]
    a, b = r.papers
    assert a.title == "Indexed in MEDLINE too: a title that runs over two lines."
    assert a.abstract == "An abstract that continues on the next line."
    assert (a.doi, a.pmid, a.pmcid, a.year, a.journal) == ("10.1000/xyz.9", "4000001", "PMC123", 2026,
                                                           "Journal of Agents")
    assert a.authors == ["Huang, Kexin", "Zhang, Serena"]
    assert b.doi is None and b.authors == ["Li R"] and b.abstract is None


def test_bibtex(tmp_path):
    r = load(tmp_path, "acm.bib", BIB)
    check_search_result(r)
    assert r.run.provenance.producer == "import:bibtex" and r.run.n_results == 2
    a, b = r.papers
    assert a.title == "LLM Agents for Behavior Change & Mindfulness"
    assert a.authors == ["Kumar, Harsh", "Zavaleta Bernuy, Angela"]
    assert (a.paper_id, a.year, a.journal) == ("DOI:10.1145/1", 2025, "Proc. ACM Hum.-Comput. Interact.")
    assert a.abstract == "Braces inside nested text."
    assert b.paper_id == "arXiv:2604.27358" and b.ids == {"arxiv": "2604.27358"}


def test_title_hash_id_is_stable(tmp_path):
    ids = [load(tmp_path, f"{n}.ris", f"TY  - JOUR\nTI  - {title}\nPY  - 2024\nER  - \n").run.paper_ids[0]
           for n, title in [("a", "No identifier at all"), ("b", "NO identifier, at all.")]]
    assert ids[0] == ids[1] and ids[0].startswith("TITLE:")


def test_detect_format_by_content(tmp_path):
    for text, fmt in [(MEDLINE, "medline"), (RIS, "ris"), (BIB, "bibtex")]:
        assert detect_format(tmp_path / "export.txt", text) == fmt
    with pytest.raises(ValueError):
        detect_format(tmp_path / "export.txt", "title,doi\n")  # a table needs the .csv extension
    assert detect_format(tmp_path / "export.csv", "title,doi\n") == "csv"


def test_csv_import_and_other_methods(tmp_path):
    (tmp_path / "data").mkdir()
    path = tmp_path / "hand-search.csv"
    path.write_text("Title,Authors,Year,DOI,Notes\nAn agent for triage,Lee A; Kim B,2025,https://doi.org/10.1/X,from refs\n"
                    "A second paper,,2024,,\n", encoding="utf-8")
    r = prep.import_search(tmp_path / "data", importer(None), path, "reference lists", "backward citation searching "
                           "of the included studies", date(2026, 5, 1), run_id="r1", other="citation-searching")
    assert r.papers[0].paper_id == "DOI:10.1/x" and r.papers[0].authors == ["Lee A", "Kim B"]
    assert r.papers[1].paper_id.startswith("TITLE:") and r.papers[1].year == 2024
    assert prep.other_method(prep.searches(tmp_path / "data")[0]) == "citation-searching"
    (tmp_path / "bad.csv").write_text("doi\n10.1/x\n")
    with pytest.raises(ValueError, match="title column"):
        importer(None).load(tmp_path / "bad.csv", "x", "q", date(2026, 5, 1), "r1")


def test_passes_import_search(tmp_path):
    (tmp_path / "data").mkdir()
    path = tmp_path / "export.ris"
    path.write_text(RIS, encoding="utf-8", newline="")
    r = prep.import_search(tmp_path / "data", importer(None), path, "wos", "q", date(2026, 5, 1), run_id="r1")
    assert len(prep.searches(tmp_path / "data")) == 1 and len(r.papers) == 2


def P(pid: str, title: str, **kw) -> Paper:
    return Paper(paper_id=pid, title=title, **kw)


def test_dedup():
    papers = [
        P("DOI:10.1/a", "Agents evaluate clinical workflows", doi="10.1/a", journal="J"),
        P("PMID:7", "Agents Evaluate Clinical Workflows.", pmid="7", doi="10.1/A"),
        P("arXiv:1", "Agents evaluate clinical workflows (preprint)", doi="10.1/a", abstract="abs"),
        P("WOS:9", "Agents evaluate clinical workflows"),  # same title only
        P("Embase:L1", "Supplement abstract one about agents", doi="10.2/supp"),
        P("Embase:L2", "Another study in the same supplement", doi="10.2/supp"),  # one DOI merges, any title
        P("TITLE:x", "Editorial"), P("TITLE:y", "Editorial"),  # short titles are not compared
        P("PMID:7", "Agents evaluate clinical workflows", pmid="7"),  # found again in a later round
    ]
    r = deduplicate(papers)
    assert [p.paper_id for p in r.papers] == ["PMID:7", "Embase:L1", "TITLE:x", "TITLE:y"]
    assert r.merged == {"PMID:7": ["DOI:10.1/a", "PMID:7", "WOS:9", "arXiv:1"], "Embase:L1": ["Embase:L2"]}
    assert r.n_removed == len(papers) - len(r.papers)
    kept = r.papers[0]
    assert (kept.pmid, kept.doi, kept.journal, kept.abstract) == ("7", "10.1/A", "J", "abs")
    # the kept ids and merged lists do not depend on the input order
    rev = deduplicate(papers[::-1])
    assert sorted(p.paper_id for p in rev.papers) == sorted(p.paper_id for p in r.papers)
    assert rev.merged == r.merged


def test_dedup_is_transitive():
    a = P("DOI:10.1/a", "A long enough title about agents", doi="10.1/a")
    b = P("PMID:2", "A long enough title about agents", pmid="2")
    c = P("PMID:2", "Retitled in a later version")  # joins b by id, so a too
    assert len(deduplicate([a, c, b]).papers) == 1
