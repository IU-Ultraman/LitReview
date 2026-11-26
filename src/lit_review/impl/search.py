"""Import of database export files (LitKit `SearchImporter`) and deduplication across searches.

Formats: RIS (Embase, Web of Science, IEEE Xplore, ACM, arXiv), PubMed MEDLINE (`PMID- `) and
BibTeX (ACM). Paper ids: `PMID:<pmid>`, else `DOI:<doi>`, else another identifier the database
gives (arXiv, Web of Science, Embase, IEEE), else a hash of the normalized title and year.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from datetime import date
from pathlib import Path

from litkit.preparation.search import SearchImporter
from litkit.schemas import DedupResult, Paper, Provenance, SearchResult, SearchRun

from lit_review.core.config import Config

# --- identifiers -------------------------------------------------------------------------


def norm_title(t: str) -> str:
    """Lower case, markup and every non-alphanumeric character removed."""
    return "".join(ch for ch in re.sub(r"<[^>]+>", "", t).casefold() if ch.isalnum())


def norm_doi(d: str | None) -> str | None:
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", (d or "").strip(), flags=re.IGNORECASE).lower()
    return d if d.startswith("10.") else None


def _year(s: str | None) -> int | None:
    m = re.search(r"(?<!\d)(1[89]|20)\d\d(?!\d)", s or "")
    return int(m.group()) if m else None


def _clean(s: str | None) -> str:
    return " ".join((s or "").split())


_ID_ORDER = [("arxiv", "arXiv"), ("wos", "WOS"), ("embase", "Embase"), ("ieee", "IEEE")]


def paper_id(title: str, year: int | None, doi: str | None, pmid: str | None, ids: dict[str, str]) -> str:
    if pmid:
        return f"PMID:{pmid}"
    if doi:
        return f"DOI:{doi}"
    for key, prefix in _ID_ORDER:
        if ids.get(key):
            return f"{prefix}:{ids[key]}"
    return "TITLE:" + hashlib.sha256(f"{norm_title(title)}|{year or ''}".encode()).hexdigest()[:16]


def _paper(source: str, title: str, abstract: str | None, authors: list[str], doi: str | None,
           pmid: str | None, pmcid: str | None, year: int | None, journal: str | None,
           ids: dict[str, str]) -> Paper:
    title, doi, ids = _clean(title), norm_doi(doi), {k: v for k, v in ids.items() if v}
    return Paper(paper_id=paper_id(title, year, doi, pmid, ids), title=title, abstract=_clean(abstract) or None,
                 authors=[a for a in map(_clean, authors) if a], doi=doi, pmid=pmid or None,
                 pmcid=pmcid or None, year=year, journal=_clean(journal) or None, ids=ids, source=source)


def _arxiv_id(s: str) -> str:
    m = re.search(r"(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})(v\d+)?", s)
    return m.group(1) if m else ""


# --- formats -----------------------------------------------------------------------------


def _lines(text: str) -> list[str]:
    """Exports mix \\r\\n, \\n and lone \\r (Web of Science, IEEE Xplore)."""
    return re.split(r"\r\n|\r|\n", text.lstrip("\ufeff"))


_RIS_TAG = re.compile(r"^([A-Z][A-Z0-9])  -(?: (.*))?$")


def _ris_records(text: str) -> list[dict[str, list[str]]]:
    """Tag -> values per record; untagged lines continue the previous value."""
    records, cur, last = [], None, ""
    for line in _lines(text):
        m = _RIS_TAG.match(line)
        if m:
            last, value = m.group(1), (m.group(2) or "").strip()
            if last == "TY":
                cur = {"TY": [value]}
            elif last == "ER":
                if cur is not None:
                    records.append(cur)
                cur = None
            elif cur is not None:
                cur.setdefault(last, []).append(value)
        elif cur is not None and line.strip() and last in cur:
            cur[last][-1] += " " + line.strip()
    return records


def _ris_paper(r: dict[str, list[str]], source: str) -> Paper:
    def first(*tags: str) -> str:
        return next((v for t in tags for v in r.get(t, []) if v), "")

    urls = " ".join(r.get("UR", []))
    ids = {"arxiv": _arxiv_id(first("ID") + " " + urls) if "arxiv" in (first("ID") + urls).lower() else "",
           "wos": first("AN").removeprefix("WOS:") if first("AN").startswith("WOS:") else ""}
    pmid = ""
    if "embase.com" in urls:  # Embase: U2 is the accession number, C5 the MEDLINE PMID
        ids["embase"] = first("U2")
        pmid = first("C5") if first("C5").isdigit() else ""
    if m := re.search(r"/document/(\d+)|arnumber=(\d+)", urls):
        ids["ieee"] = m.group(1) or m.group(2)
    return _paper(source, first("TI", "T1"), " ".join(r.get("AB", []) or r.get("N2", [])),
                  r.get("AU", []) + r.get("A1", []), first("DO"), pmid, "", _year(first("PY", "Y1", "DA")),
                  first("JF", "T2", "JO", "JA"), ids)


_MEDLINE_TAG = re.compile(r"^([A-Z][A-Z0-9]{1,3}) *- (.*)$")


def _medline_records(text: str) -> list[dict[str, list[str]]]:
    records, cur, last = [], None, ""
    for line in _lines(text):
        m = _MEDLINE_TAG.match(line)
        if m and len(line) > 4 and line[4] == "-":
            last, value = m.group(1), m.group(2).strip()
            if last == "PMID":
                cur = {}
                records.append(cur)
            if cur is not None:
                cur.setdefault(last, []).append(value)
        elif cur is not None and line.startswith("      ") and last in cur:
            cur[last][-1] += " " + line.strip()
    return records


def _medline_paper(r: dict[str, list[str]], source: str) -> Paper:
    def first(*tags: str) -> str:
        return next((v for t in tags for v in r.get(t, []) if v), "")

    doi = next((v.removesuffix(" [doi]") for v in r.get("LID", []) + r.get("AID", []) if v.endswith(" [doi]")), "")
    return _paper(source, first("TI", "BTI"), " ".join(r.get("AB", [])), r.get("FAU") or r.get("AU", []),
                  doi, first("PMID"), first("PMC"), _year(first("DP")), first("JT", "TA"), {})


def _bib_value(text: str, i: int) -> tuple[str, int]:
    """A {braced}, "quoted" or bare value starting at i, and the index after it."""
    if text[i] in "{\"":
        end, depth = "}" if text[i] == "{" else "\"", 0
        for j in range(i + 1, len(text)):
            if depth == 0 and text[j] == end:
                return text[i + 1:j], j + 1
            depth += (text[j] == "{") - (text[j] == "}")
        raise ValueError("unbalanced braces in BibTeX entry")
    m = re.match(r"[^,}\s]*", text[i:])
    return m.group(), i + m.end()


_BIB_FIELD = re.compile(r"\s*(\w[\w\-]*)\s*=\s*")
_BIB_SEP = re.compile(r"\s*,?")


def _bib_records(text: str) -> list[dict[str, list[str]]]:
    records, pos = [], 0
    for m in re.finditer(r"@(\w+)\s*\{", text):
        if m.start() < pos or m.group(1).lower() in ("comment", "string", "preamble"):
            continue
        rec: dict[str, list[str]] = {}
        i = text.index(",", m.end()) + 1
        while f := _BIB_FIELD.match(text, i):
            value, i = _bib_value(text, f.end())
            rec[f.group(1).lower()] = [re.sub(r"\\([&%$#_])", r"\1", value).replace("{", "").replace("}", "")]
            i = _BIB_SEP.match(text, i).end()
        pos = i
        records.append(rec)
    return records


def _bib_paper(r: dict[str, list[str]], source: str) -> Paper:
    def first(*tags: str) -> str:
        return next((v for t in tags for v in r.get(t, []) if v), "")

    arxiv = first("eprint") if first("archiveprefix").lower() == "arxiv" else ""
    return _paper(source, first("title"), first("abstract"), re.split(r"\s+and\s+", first("author")) if
                  first("author") else [], first("doi"), first("pmid"), first("pmcid"), _year(first("year")),
                  first("journal", "booktitle"), {"arxiv": arxiv})


CSV_COLUMNS = ["title", "authors", "year", "journal", "doi", "pmid", "abstract", "id"]


def _csv_records(text: str) -> list[dict[str, list[str]]]:
    """A table any source can be put into: a header row with title (required) and any of
    authors (separated by ';'), year, journal, doi, pmid, abstract, id; other columns ignored,
    header names in any case."""
    import csv
    rows = list(csv.DictReader(text.lstrip("\ufeff").splitlines()))
    if not rows or "title" not in {k.strip().lower() for k in rows[0] if k}:
        raise ValueError(f"a CSV export needs a header row with a title column (and any of {', '.join(CSV_COLUMNS[1:])})")
    return [{k.strip().lower(): [(v or "").strip()] for k, v in r.items() if k} for r in rows]


def _csv_paper(r: dict[str, list[str]], source: str) -> Paper:
    get = lambda k: r.get(k, [""])[0]
    return _paper(source, get("title"), get("abstract"), [a for a in get("authors").split(";") if a.strip()],
                  get("doi"), get("pmid"), "", _year(get("year")), get("journal"),
                  {"arxiv": _arxiv_id(get("id")) if "arxiv" in get("id").lower() else ""})


FORMATS = {"ris": (_ris_records, _ris_paper), "medline": (_medline_records, _medline_paper),
           "bibtex": (_bib_records, _bib_paper), "csv": (_csv_records, _csv_paper)}
_EXTENSIONS = {".ris": "ris", ".nbib": "medline", ".bib": "bibtex", ".csv": "csv"}


def detect_format(path: Path, text: str) -> str:
    """By extension, else by the first line with content."""
    if fmt := _EXTENSIONS.get(path.suffix.lower()):
        return fmt
    head = next((ln.strip() for ln in _lines(text) if ln.strip()), "")
    if head.startswith("PMID-"):
        return "medline"
    if _RIS_TAG.match(head):
        return "ris"
    if head.startswith("@"):
        return "bibtex"
    raise ValueError(f"{path}: not a RIS, MEDLINE, BibTeX or CSV export")


class ExportImporter:
    """A search exported from a database's own interface; the format is picked per file."""

    format = "ris|medline|bibtex|csv"

    def load(self, path: Path, source: str, query: str, run_at: date, run_id: str) -> SearchResult:
        text = Path(path).read_text(encoding="utf-8-sig")
        fmt = detect_format(Path(path), text)
        parse, to_paper = FORMATS[fmt]
        records = [to_paper(r, source) for r in parse(text)]
        titles: dict[str, set[str]] = {}
        for p in records:
            titles.setdefault(p.paper_id, set()).add(norm_title(p.title))
        # one DOI on different titles: abstracts of a conference supplement, not one record listed twice
        records = [p.model_copy(update={"paper_id": paper_id(p.title, p.year, None, p.pmid, p.ids)})
                   if p.paper_id.startswith("DOI:") and len(titles[p.paper_id]) > 1 else p for p in records]
        first: dict[str, Paper] = {}
        for p in records:  # a record listed twice: the first
            first.setdefault(p.paper_id, p)
        papers = list(first.values())
        return SearchResult(
            run=SearchRun(source=source, query=query, run_at=run_at, n_results=len(records),
                          paper_ids=[p.paper_id for p in papers],
                          provenance=Provenance(producer=f"import:{fmt}", run_id=run_id)),
            papers=papers,
        )


def importer(cfg: Config) -> SearchImporter:
    return ExportImporter()


# --- deduplication -----------------------------------------------------------------------


def _keys(p: Paper) -> list[tuple[str, str]]:
    keys = [("id", p.paper_id)]
    if p.pmid:
        keys.append(("pmid", p.pmid))
    if len(t := norm_title(p.title)) >= 20:  # short titles ("Editorial") do not identify a paper
        keys.append(("title", t))
    return keys


def _words(t: str) -> set[str]:
    return {w for w in re.split(r"[^a-z0-9]+", t.lower()) if len(w) > 2}


def same_work(a: str, b: str) -> bool:
    """Titles of one paper under one DOI: one a prefix of the other (truncated), or at least
    half of their words shared."""
    na, nb = norm_title(a), norm_title(b)
    if min(len(na), len(nb)) >= 20 and (na.startswith(nb) or nb.startswith(na)):
        return True
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.5


def _rank(p: Paper) -> tuple[int, str]:
    """Strongest id first (PMID, then DOI), then by id, so the kept id does not depend on order."""
    return (0 if p.paper_id.startswith("PMID:") else 1 if p.paper_id.startswith("DOI:") else 2, p.paper_id)


def _merge(group: list[Paper]) -> Paper:
    """The best-ranked record's fields, gaps filled from the others, identifiers combined."""
    group = sorted(group, key=_rank)
    data = group[0].model_dump()
    for other in group[1:]:
        for k, v in other.model_dump().items():
            if data.get(k) in (None, "", [], {}):
                data[k] = v
        data["ids"] = {**other.ids, **data["ids"]}
    return Paper.model_validate(data)


def deduplicate(papers: list[Paper]) -> DedupResult:
    """Merge records that share a paper id, PMID, normalized title, or a DOI with a similar
    title (a conference supplement gives one DOI to many abstracts); transitively. `merged`
    maps each kept id to the ids of the records merged into it; a record with the kept id
    itself (the same paper found in another search) is listed too, so that n_removed =
    records in - records out."""
    parent = list(range(len(papers)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i: int, j: int) -> None:
        a, b = find(i), find(j)
        parent[max(a, b)] = min(a, b)

    first: dict[tuple[str, str], int] = {}
    by_doi: dict[str, list[int]] = {}
    for i, p in enumerate(papers):
        for k in _keys(p):
            union(i, first.setdefault(k, i))
        if doi := norm_doi(p.doi):
            for j in by_doi.setdefault(doi, []):
                if same_work(p.title, papers[j].title):
                    union(i, j)
            by_doi[doi].append(i)
    groups: dict[int, list[Paper]] = {}
    for i, p in enumerate(papers):
        groups.setdefault(find(i), []).append(p)
    kept, merged = [], {}
    for group in groups.values():
        paper = _merge(group)
        kept.append(paper)
        removed = sorted(p.paper_id for p in group)
        removed.remove(paper.paper_id)
        if removed:
            merged[paper.paper_id] = removed
    return DedupResult(papers=kept, merged=merged)


def dedup(cfg: Config) -> Callable[[list[Paper]], DedupResult]:
    return deduplicate
