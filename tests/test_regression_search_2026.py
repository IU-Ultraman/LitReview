"""Regression of the export importer and dedup (lit_review.impl.search) on the raw database
exports of the 2026 Agentic AI Evaluation Review, against the team's merged files:

    LITREVIEW_REGRESSION_DATA="<path to '2026 - Agentic AI Evaluation Review'>" uv run pytest tests/test_regression_search_2026.py -s

The review reported 2,731 records identified (1,711 + 1,020) and 754 duplicates removed
(1,977 unique). Record counts and titles must match the team's merge exactly; where our
dedup groups differently, the test bounds the difference and prints it.
"""
import csv
import os
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from lit_review.impl.search import deduplicate, importer, norm_doi, norm_title

DATA = os.environ.get("LITREVIEW_REGRESSION_DATA")
pytestmark = pytest.mark.skipif(not DATA, reason="set LITREVIEW_REGRESSION_DATA to the 2026 review folder")

DIRS = {1: "1. paper collection/1. first round 20260501", 2: "1. paper collection/2. second round 20261008"}
MERGED = {1: "merged_all_sources_1711.csv", 2: "merged_all_sources_round2.csv"}
# The searches (summary.md of each round); acm.bib holds the same 40 records as round 1's acm.ris.
FILES = {
    1: {"pubmed-AIagenttia-set.txt": 206, "embase records.ris": 405, "savedrecs.ris": 406,
        "IEEE Xplore 1 Citation RIS Download 2026.5.12.9.50.18.ris": 100,
        "IEEE Xplore 2 Citation RIS Download 2026.5.12.9.50.43.ris": 71, "acm.ris": 40,
        "arxiv_20260501_102551.ris": 483},
    2: {"pubmed_20261008.txt": 233, "embase records.ris": 284, "savedrecs.ris": 157,
        "IEEE Xplore Citation RIS Download 2026.10.8.15.14.15.ris": 92, "acm.ris": 18, "arxiv_20261008.ris": 236},
}


def rows(rel: str) -> list[dict]:
    with (Path(DATA) / rel).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load(rnd: int, name: str):
    return importer(None).load(Path(DATA) / DIRS[rnd] / name, name, "see summary.md", date(2026, 5, 1), "reg")


@pytest.fixture(scope="module")
def searches() -> dict[tuple[int, str], object]:
    return {(rnd, name): load(rnd, name) for rnd, files in FILES.items() for name in files}


@pytest.fixture(scope="module")
def merged() -> dict[int, list[dict]]:
    return {rnd: rows(f"{DIRS[rnd]}/{MERGED[rnd]}") for rnd in DIRS}


def test_per_file_counts(searches, merged):
    for rnd, files in FILES.items():
        theirs = defaultdict(int)
        for r in merged[rnd]:
            theirs[r["source_file"]] += 1
        assert dict(theirs) == files
        for name, n in files.items():
            r = searches[(rnd, name)]
            # no file lists a record twice; one DOI on several titles is a conference supplement
            assert r.run.n_results == len(r.papers) == n, name
    totals = {rnd: sum(searches[(rnd, f)].run.n_results for f in files) for rnd, files in FILES.items()}
    print(f"\nrecords identified: {totals} = {sum(totals.values())} (2026: 1,711 + 1,020 = 2,731)")
    assert totals == {1: 1711, 2: 1020}


def test_records_match_merged_csv(searches, merged):
    """Record n of each file is row n of that file in the team's merge: same title and DOI."""
    for rnd in FILES:
        for r in merged[rnd]:
            p = searches[(rnd, r["source_file"])].papers[int(r["source_record_no"]) - 1]
            assert norm_title(p.title) == norm_title(r["title"]), (r["merge_id"], p.title, r["title"])
            assert p.doi == norm_doi(r["doi"]), (r["merge_id"], p.doi, r["doi"])


def test_acm_bib_equals_acm_ris(searches):
    bib = load(1, "acm.bib")
    assert bib.run.provenance.producer == "import:bibtex"
    ris = searches[(1, "acm.ris")]
    assert bib.run.paper_ids == ris.run.paper_ids
    assert [norm_title(p.title) for p in bib.papers] == [norm_title(p.title) for p in ris.papers]


def test_dedup_against_2026(searches, merged):
    # the team's final groups: round 1 by Covidence record, round 2 by group unless it matched round 1
    coll = {r["round2_group_id"]: r["round1_covidence_ids"].split("; ")[0]
            for r in rows("1. paper collection/_verification/round2_vs_round1_collisions.csv")}
    records, theirs = [], []
    for rnd in FILES:
        for r in merged[rnd]:
            records.append((rnd, searches[(rnd, r["source_file"])].papers[int(r["source_record_no"]) - 1]))
            theirs.append(r["covidence_id_final"] if rnd == 1 else
                          r["round1_covidence_id"] or coll.get(r["dup_group"]) or r["dup_group"])
    assert len(set(theirs)) == len(rows("1. paper collection/master_sheet.csv")) == 1977

    d = deduplicate([p for _, p in records])
    kept = {p.paper_id: p.paper_id for p in d.papers} | {i: k for k, ids in d.merged.items() for i in ids}
    ours = [kept[p.paper_id] for _, p in records]
    assert d.n_removed == len(records) - len(d.papers)
    r1 = deduplicate([p for rnd, p in records if rnd == 1])
    r1_ids = {kept[p.paper_id] for rnd, p in records if rnd == 1}
    print(f"\nunique: {len(d.papers)} (2026: 1,977); duplicates removed: {d.n_removed} (2026: 754)")
    print(f"round 1: {len(r1.papers)} unique (2026: 1,266); "
          f"round 2 net new: {len(d.papers) - len(r1_ids)} (2026: 711)")

    def split(a, b):
        """Groups of a whose records b puts in more than one group."""
        g = defaultdict(list)
        for i, x in enumerate(a):
            g[x].append(i)
        return [ix for ix in g.values() if len({b[i] for i in ix}) > 1]

    we_merge, they_merge = split(ours, theirs), split(theirs, ours)
    for label, groups in (("we merge, the team kept apart", we_merge),
                          ("the team merged, we keep apart", they_merge)):
        print(f"{label}: {len(groups)} groups")
        for ix in groups:
            for i in ix:
                rnd, p = records[i]
                print(f"  round {rnd} {p.source:28.28} {p.paper_id:34} team={theirs[i]:8} {p.title[:70]}")
    assert abs(len(d.papers) - 1977) <= 20
    assert len(we_merge) + len(they_merge) <= 10
