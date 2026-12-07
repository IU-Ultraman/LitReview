"""Results of the review (PRISMA-ScR items 18, 20, 21): the characteristics table (one row per
included source of evidence, its bibliographic details and its charted data) and the summary
of the charted data, field by field. Computed from the final extraction values each time; a
value still waiting for a person counts as awaiting, not as not reported.

Which fields go where is set in review.toml:

    [synthesis]
    characteristics = ["study_design", "clinical_domain"]   # [] = every field of the form
    summarize = []                                          # [] = every non-text field
"""
from __future__ import annotations

import statistics
from collections import Counter
from dataclasses import dataclass, field

from litkit.schemas import ExtractionField

from lit_review import preparation as prep
from lit_review.core.project import Project
from lit_review.stages import extraction, identification

AWAITING = object()  # a field without a final value yet
BIBLIOGRAPHIC = ["paper_id", "first_author", "year", "title", "journal", "doi", "database", "search_round"]


@dataclass
class FieldSummary:
    field: str
    type: str
    description: str
    final: int  # studies with a final value
    reported: int  # of those, studies that report it
    awaiting: int  # studies still waiting for a person
    counts: list[tuple[str, int]] = field(default_factory=list)  # category / list / boolean: value -> studies
    stats: dict[str, float] = field(default_factory=dict)  # number: median, q1, q3, min, max


def values(project: Project) -> dict[str, dict[str, object]]:
    """Included study -> field -> final value (None = not reported; AWAITING if not final)."""
    f = extraction.form(project)
    if f is None:
        return {}
    ai = {r.record_id: r for r in extraction.ai_records(project).values()}
    out = {p: {x.name: AWAITING for x in f.fields} for p in extraction.population(project)}
    for x in extraction.finals(project):
        if x.paper_id in out and x.target_id in ai:
            out[x.paper_id][ai[x.target_id].field] = x.value
    return out


def _fields(project: Project, names: list[str], default) -> list[ExtractionField]:
    f = extraction.form(project)
    if f is None:
        return []
    by_name = {x.name: x for x in f.fields}
    if unknown := [n for n in names if n not in by_name]:
        raise ValueError(f"[synthesis] names fields not in the form: {', '.join(unknown)}")
    return [by_name[n] for n in names] if names else [x for x in f.fields if default(x)]


def characteristics(project: Project, fields: list[str] | None = None) -> tuple[list[str], list[list[str]]]:
    """(header, rows) of the characteristics table; fields: the form fields to show (default:
    [synthesis] characteristics, or every field)."""
    cols = _fields(project, project.config.synthesis.characteristics if fields is None else fields, lambda x: True)
    vals = values(project)
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    rounds = identification.first_round(project)
    rows = []
    for pid, v in sorted(vals.items(), key=lambda kv: (papers[kv[0]].year or 0, kv[0])):
        p = papers[pid]
        rows.append([pid, p.authors[0] if p.authors else "", str(p.year or ""), p.title, p.journal or "",
                     p.doi or "", p.source or "", str(rounds.get(pid, 1)),
                     *("" if v[c.name] is AWAITING else extraction.show(v[c.name]) for c in cols)])
    return BIBLIOGRAPHIC + [c.name for c in cols], rows


def summaries(project: Project) -> list[FieldSummary]:
    """One summary per field of [synthesis] summarize (default: every non-text field), then a
    reported / not reported count for every other field."""
    vals = list(values(project).values())
    chosen = _fields(project, project.config.synthesis.summarize, lambda x: x.type != "text")
    f = extraction.form(project)
    rest = [x for x in (f.fields if f else []) if x not in chosen]
    out = []
    for x in [*chosen, *rest]:
        final = [v[x.name] for v in vals if v[x.name] is not AWAITING]
        given = [v for v in final if v is not None]
        s = FieldSummary(x.name, x.type, x.description, len(final), len(given), len(vals) - len(final))
        if x in chosen and x.type in ("category", "boolean", "list"):
            c = Counter()
            for v in given:
                c.update({extraction.show(i) for i in v} if isinstance(v, list) else {extraction.show(v)})
            order = {k: i for i, k in enumerate(x.categories or [])}
            s.counts = sorted(c.items(), key=lambda kv: (-kv[1], order.get(kv[0], len(order)), kv[0]))
        elif x in chosen and x.type == "number":
            nums = sorted(float(v) for v in given if isinstance(v, int | float))
            if nums:
                q = statistics.quantiles(nums, n=4, method="inclusive") if len(nums) > 1 else [nums[0]] * 3
                s.stats = {"median": statistics.median(nums), "q1": q[0], "q3": q[2], "min": nums[0], "max": nums[-1]}
        out.append(s)
    return out


def years(project: Project) -> list[tuple[str, int]]:
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    c = Counter(str(papers[p].year or "unknown") for p in extraction.population(project))
    return sorted(c.items())


def results_text(project: Project) -> str:
    """A first draft of the Results paragraph on the included sources."""
    pop = extraction.population(project)
    if not pop:
        return "No sources of evidence are included yet."
    ys = sorted(int(y) for y, k in years(project) for _ in range(k) if y != "unknown")
    out = [f"{len(pop):,} sources of evidence were included"
           + (f", published between {ys[0]} and {ys[-1]} (median {int(statistics.median(ys))})" if ys else "") + "."]
    for s in summaries(project):
        if s.counts and s.final:
            top = ", ".join(f"{v} ({k:,}; {k / s.final:.0%})" for v, k in s.counts[:3])
            out.append(f"{s.field}: {top}"
                       + (f" of {s.final:,} sources with a final value" if s.awaiting else "") + ".")
        if len(out) > 6:
            break
    return " ".join(out)
