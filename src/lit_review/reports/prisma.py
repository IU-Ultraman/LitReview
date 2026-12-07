"""PRISMA 2020 / PRISMA-ScR flow diagram (R14): the counts from the project data, split by
search round, and an inline SVG drawing of them. Papers still waiting for a decision are shown
as such: the diagram is final only when nothing waits."""
from __future__ import annotations

import textwrap
from collections import Counter
from dataclasses import dataclass, field

from lit_review import preparation as prep
from lit_review.core.project import Project
from lit_review.reports.html import esc, n
from lit_review.stages import identification, protocol, retrieval
from lit_review.stages.screening import ScreeningStage


@dataclass
class Flow:
    identified: dict[str, Counter] = field(default_factory=dict)  # database -> round -> records
    other: dict[str, Counter] = field(default_factory=dict)  # other method -> round -> records
    duplicates: Counter = field(default_factory=Counter)
    screened: Counter = field(default_factory=Counter)  # round -> records
    screen_excluded: Counter = field(default_factory=Counter)
    screen_excluded_by: Counter = field(default_factory=Counter)  # basis -> records
    screen_pending: Counter = field(default_factory=Counter)
    sought: Counter = field(default_factory=Counter)
    not_retrieved: Counter = field(default_factory=Counter)
    not_retrieved_reasons: Counter = field(default_factory=Counter)
    retrieval_pending: Counter = field(default_factory=Counter)
    assessed: Counter = field(default_factory=Counter)
    excluded: Counter = field(default_factory=Counter)
    excluded_reasons: Counter = field(default_factory=Counter)  # first criterion cited -> reports
    excluded_by: Counter = field(default_factory=Counter)
    assessed_pending: Counter = field(default_factory=Counter)
    included: Counter = field(default_factory=Counter)
    outside: int = 0  # full-text decisions on papers the abstract stage excluded (not counted)
    criteria: dict[str, str] = field(default_factory=dict)  # criterion id -> text

    @property
    def rounds(self) -> list[int]:
        return sorted(set(self.screened) | {r for c in [*self.identified.values(), *self.other.values()]
                                            for r in c}) or [1]

    @property
    def final(self) -> bool:
        return not (sum(self.screen_pending.values()) or sum(self.retrieval_pending.values())
                    or sum(self.assessed_pending.values()))


def flow(project: Project) -> Flow:
    f = Flow()
    rounds = identification.first_round(project)
    rnd = lambda p: rounds.get(p, 1)
    for r in prep.searches(project.data):
        into = f.other if prep.other_method(r) else f.identified
        into.setdefault(prep.other_method(r) or r.run.source, Counter())[prep.search_round(r)] += len(r.papers)
    for r, c in identification.counts(project).items():
        f.duplicates[r] = c["identified"] - c["unique"]
    if protocol.current(project) is None:
        f.screened = Counter(rnd(p.paper_id) for p in prep.papers(project.data))
        return f
    ab, ft = ScreeningStage("abstract"), ScreeningStage("fulltext")
    f.criteria = {c.id: c.text for c in protocol.task(project, "fulltext").criteria}
    pop = ab.population(project)
    finals = {x.paper_id: x for x in ab.finals(project)}
    for p in pop:
        f.screened[rnd(p)] += 1
        if p not in finals:
            f.screen_pending[rnd(p)] += 1
        elif finals[p].labels == ["exclude"]:
            f.screen_excluded[rnd(p)] += 1
            f.screen_excluded_by[finals[p].basis] += 1
    rs, docs = prep.retrievals(project.data), prep.fulltext_documents(project.data)
    for p in retrieval.sought(project):
        f.sought[rnd(p)] += 1
        r = rs.get(p)
        if r is not None and r.status == "not_retrieved":
            f.not_retrieved[rnd(p)] += 1
            f.not_retrieved_reasons[prep.not_retrieved_reason(r) or "reason not recorded"] += 1
        elif p not in docs:
            f.retrieval_pending[rnd(p)] += 1
    ft_pop = set(ft.population(project))
    ft_finals = {x.paper_id: x for x in ft.finals(project)}
    for p in ft_pop:
        f.assessed[rnd(p)] += 1
        x = ft_finals.get(p)
        if x is None:
            f.assessed_pending[rnd(p)] += 1
        elif x.labels == ["exclude"]:
            f.excluded[rnd(p)] += 1
            f.excluded_reasons[x.failed_criteria[0] if x.failed_criteria else "reason not recorded"] += 1
            f.excluded_by[x.basis] += 1
        elif x.labels == ["include"]:
            f.included[rnd(p)] += 1
    f.outside = len(set(ft.decisions(project)) - ft_pop)
    return f


def by_round(c: Counter, rounds: list[int]) -> str:
    return " · ".join(f"round {r}: {n(c.get(r, 0))}" for r in rounds) if len(rounds) > 1 else ""


BASIS = {"model-auto": "the AI alone", "human": "people", "adjudicated": "adjudication"}


def short(text: str, limit: int = 60) -> str:
    """A criterion's heading: its first sentence, cut to limit characters."""
    first = text.split(". ")[0].strip().rstrip(".")
    return first if len(first) <= limit else first[: limit - 1].rstrip() + "…"


def boxes(f: Flow, scoping: bool) -> list[tuple[str, list[str], list[str]]]:
    """(phase, left box lines, right box lines) per row; the first line of a box is its title."""
    rs = f.rounds
    total = lambda c: sum(c.values())
    split = lambda c: [s] if (s := by_round(c, rs)) else []
    ident = [f"Records identified from databases (n = {n(sum(total(c) for c in f.identified.values()))})"]
    ident += [f"{db} (n = {n(total(c))})" for db, c in sorted(f.identified.items())]
    ident += split(Counter({r: sum(c.get(r, 0) for c in f.identified.values()) for r in rs}))
    if f.other:  # PRISMA 2020: records from other methods (citation searching, websites, ...), counted apart
        ident += [f"Records identified from other methods (n = {n(sum(total(c) for c in f.other.values()))})"]
        ident += [f"{m} (n = {n(total(c))})" for m, c in sorted(f.other.items())]
    removed = ["Records removed before screening:", f"Duplicate records (n = {n(total(f.duplicates))})", *split(f.duplicates)]
    screened = [f"Records screened (n = {n(total(f.screened))})", *split(f.screened)]
    excl = [f"Records excluded (n = {n(total(f.screen_excluded))})", *split(f.screen_excluded)]
    if f.screen_excluded_by:
        excl.append("by " + ", ".join(f"{BASIS.get(b, b)} {n(f.screen_excluded_by[b])}" for b in BASIS
                                      if f.screen_excluded_by.get(b)))
    if total(f.screen_pending):
        excl.append(f"Awaiting a final decision (n = {n(total(f.screen_pending))})")
    sought = [f"Reports sought for retrieval (n = {n(total(f.sought))})", *split(f.sought)]
    notret = [f"Reports not retrieved (n = {n(total(f.not_retrieved))})"]
    notret += [f"{reason} (n = {n(v)})" for reason, v in f.not_retrieved_reasons.most_common()]
    if total(f.retrieval_pending):
        notret.append(f"Awaiting retrieval or parsing (n = {n(total(f.retrieval_pending))})")
    assessed = [f"Reports assessed for eligibility (n = {n(total(f.assessed))})", *split(f.assessed)]
    ex = [f"Reports excluded (n = {n(total(f.excluded))}):"]
    ex += [f"{code}{': ' + short(f.criteria[code]) if code in f.criteria else ''} (n = {n(v)})"
           for code, v in f.excluded_reasons.most_common()]
    if total(f.assessed_pending):
        ex.append(f"Awaiting a final decision (n = {n(total(f.assessed_pending))})")
    included = [f"{'Sources of evidence' if scoping else 'Studies'} included in review (n = {n(total(f.included))})",
                *split(f.included)]
    return [("Identification", ident, removed), ("Screening", screened, excl), ("Screening", sought, notret),
            ("Screening", assessed, ex), ("Included", included, [])]


def svg(f: Flow, scoping: bool) -> str:
    """The flow diagram as inline SVG; colours come from the page's CSS."""
    rows = boxes(f, scoping)
    lh, pad, gap, lx, lw, rx, rw, top = 17, 10, 34, 52, 420, 520, 430, 10

    def wrap(lines: list[str], width_px: int) -> list[str]:
        out = []
        for line in lines:  # about 6.9px a character at 13px; capitals (criterion names) about 9.2px
            caps = sum(c.isupper() for c in line) / max(1, sum(c.isalpha() for c in line))
            cols = max(20, int(width_px / (6.9 + 2.3 * caps)))
            out += textwrap.wrap(line, cols, subsequent_indent="  ") or [""]
        return out

    parts, y, phase_spans = [], top, []
    for phase, left, right in rows:
        lw_lines, rw_lines = wrap(left, lw - 2 * pad), wrap(right, rw - 2 * pad)
        h = max(len(lw_lines), len(rw_lines)) * lh + 2 * pad
        hl = len(lw_lines) * lh + 2 * pad
        parts.append((y, h, hl, lw_lines, rw_lines))
        phase_spans.append((phase, y, h))
        y += h + gap
    height = y - gap + top
    out = [(f'<svg viewBox="0 0 {rx + rw + 10} {height}" width="100%" role="img" '
            f'aria-label="PRISMA flow diagram" xmlns="http://www.w3.org/2000/svg">'),
           ('<defs><marker id="arrowhead" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'
            '<path d="M0,0 L8,4 L0,8 z" fill="currentColor"/></marker></defs>')]
    # phase bands
    merged: list[list] = []
    for phase, y0, h in phase_spans:
        if merged and merged[-1][0] == phase:
            merged[-1][2] = y0 + h - merged[-1][1]
        else:
            merged.append([phase, y0, h])
    for phase, y0, h in merged:
        out.append(f'<rect class="phase" x="4" y="{y0}" width="34" height="{h}" rx="4"/>')
        out.append(f'<text x="21" y="{y0 + h / 2}" font-size="13" font-weight="600" text-anchor="middle" '
                   f'transform="rotate(-90 21 {y0 + h / 2})" dominant-baseline="middle">{esc(phase)}</text>')
    for i, (y0, h, hl, left, right) in enumerate(parts):
        out.append(f'<rect class="box" x="{lx}" y="{y0}" width="{lw}" height="{hl}" rx="3"/>')
        for j, line in enumerate(left):
            weight = ' font-weight="600"' if j == 0 else ""
            out.append(f'<text x="{lx + pad}" y="{y0 + pad + (j + 0.8) * lh}" font-size="13"{weight}>{esc(line)}</text>')
        if right:
            hr = len(right) * lh + 2 * pad
            out.append(f'<rect class="box" x="{rx}" y="{y0}" width="{rw}" height="{hr}" rx="3"/>')
            for j, line in enumerate(right):
                cls = ' class="pending"' if line.startswith("Awaiting") else ""
                weight = ' font-weight="600"' if j == 0 else ""
                out.append(f'<text x="{rx + pad}" y="{y0 + pad + (j + 0.8) * lh}" font-size="13"{weight}{cls}>'
                           f'{esc(line)}</text>')
            ym = y0 + min(hl, hr) / 2
            out.append(f'<path class="arrow" d="M{lx + lw} {ym} L{rx - 2} {ym}"/>')
        if i + 1 < len(parts):
            out.append(f'<path class="arrow" d="M{lx + lw / 2} {y0 + hl} L{lx + lw / 2} {parts[i + 1][0] - 2}"/>')
    out.append("</svg>")
    return "\n".join(out)
