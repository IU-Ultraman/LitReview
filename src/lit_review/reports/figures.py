"""Figures for the manuscript, drawn with matplotlib from the project data and saved as PDF
(vector), PNG (300 dpi) and SVG: the PRISMA flow diagram, sources by year, the distribution of
each charted field, and, when the review has them, the appraisal (traffic-light and summary
plots) and each outcome's forest and funnel plots."""
from __future__ import annotations

import io
import textwrap
from collections.abc import Iterator
from pathlib import Path

import matplotlib
import matplotlib.lines
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch

from lit_review.core.project import Project

FORMATS = ("pdf", "png", "svg")
DPI = 300
BAR = "#3b6ea5"
JUDGEMENT = ["#2e7d32", "#f9a825", "#c62828", "#6a1b9a"]  # best .. worst
plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False,
                     "svg.fonttype": "none", "pdf.fonttype": 42})


def _new(size: tuple[float, float]):
    """A figure outside pyplot's registry (nothing to close, no limit on open figures)."""
    fig = Figure(figsize=size)
    return fig, fig.subplots()


def _study(paper) -> str:
    """A study as in a figure: first author's surname and year, else its id."""
    if not paper.authors:
        return paper.paper_id
    name = paper.authors[0].split(",")[0].strip()
    name = name.split()[-1] if "," not in paper.authors[0] and " " in name else name
    return f"{name} {paper.year or ''}".strip()


def _ratio_axis(ax) -> None:
    """A log axis labelled with plain numbers (0.1, 0.5, 1, 2), not powers of ten."""
    ax.set_xscale("log")
    ax.xaxis.set_major_locator(matplotlib.ticker.LogLocator(subs=(1.0, 2.0, 5.0)))
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())


def _wrap(lines: list[str], width: int) -> str:
    return "\n".join(textwrap.fill(x, width) for x in lines)


def prisma(project: Project) -> Figure:
    """The PRISMA 2020 / PRISMA-ScR flow diagram: one row per phase, the main boxes on the left
    with arrows down, the excluded records on the right."""
    from lit_review.reports import prisma as pr
    f = pr.flow(project)
    rows = pr.boxes(f, project.config.review.type == "scoping")
    texts = [(phase, _wrap(left, 52), _wrap(right, 56)) for phase, left, right in rows]
    heights = [max(t[1].count("\n"), t[2].count("\n")) + 2.2 for t in texts]  # in text lines, with padding
    total = sum(heights) + 1.6 * (len(rows) - 1) + (1.8 if not f.final else 0)
    fig = Figure(figsize=(7.5, total * 0.128 + 0.2))  # 7.5 pt text: about 0.128 in a line
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_xlim(0, 100)
    ax.set_ylim(-0.4, total)
    ax.axis("off")
    y, prev = total, None
    if not f.final:
        ax.text(50, y - 0.7, "Not final: records still wait for a decision", ha="center", va="center",
                color="#c62828", style="italic")
        y -= 1.8
    for (phase, left, right), h in zip(texts, heights, strict=True):
        top, mid = y, y - h / 2
        ax.add_patch(FancyBboxPatch((1, y - h), 6, h, boxstyle="round,pad=0,rounding_size=0.6", fc="#dde6f0",
                                    ec="none"))
        ax.text(4, mid, phase, rotation=90, ha="center", va="center", fontsize=7.5, weight="bold")
        ax.add_patch(FancyBboxPatch((10, y - h), 40, h, boxstyle="square,pad=0", fc="white", ec="black", lw=0.8))
        ax.text(11.5, mid, left, ha="left", va="center", fontsize=7.5)
        if right:
            ax.add_patch(FancyBboxPatch((58, y - h), 41, h, boxstyle="square,pad=0", fc="white", ec="black", lw=0.8))
            ax.text(59.5, mid, right, ha="left", va="center", fontsize=7.5)
            ax.annotate("", (58, mid), (50, mid), arrowprops={"arrowstyle": "-|>", "lw": 0.8, "color": "black"})
        if prev is not None:
            ax.annotate("", (30, top), (30, prev), arrowprops={"arrowstyle": "-|>", "lw": 0.8, "color": "black"})
        prev = y - h
        y -= h + 1.6
    return fig


def bars(labels: list[str], values: list[int], title: str, xlabel: str, of: int | None = None,
         horizontal: bool = True) -> Figure:
    """A bar chart; with `of`, each bar is labelled with its count and percentage of `of`."""
    n = len(labels)
    if horizontal:
        fig, ax = _new((6.5, 0.32 * n + 1.1))
        pos = list(range(n))[::-1]
        ax.barh(pos, values, color=BAR)
        ax.set_yticks(pos, [textwrap.shorten(x, 48, placeholder="…") for x in labels])
        ax.set_xlabel(xlabel)
        for p, v in zip(pos, values, strict=True):
            ax.text(v, p, f" {v:,}" + (f" ({v / of:.0%})" if of else ""), va="center", fontsize=8)
        ax.set_xlim(0, max(values or [1]) * 1.25)
    else:
        fig, ax = _new((max(3.5, 0.45 * n + 1.5), 3))
        ax.bar(labels, values, color=BAR)
        ax.set_ylabel(xlabel)
        for x, v in zip(labels, values, strict=True):
            ax.text(x, v, f"{v:,}", ha="center", va="bottom", fontsize=8)
    ax.set_title(title, loc="left", fontsize=10)
    fig.tight_layout()
    return fig


def synthesis(project: Project) -> Iterator[tuple[str, Figure]]:
    """Sources by year, then one chart per charted field ([synthesis] figures, default the
    fields summarized value by value)."""
    from lit_review import synthesis as sy
    ys = sy.years(project)
    if ys:
        yield "sources-by-year", bars([y for y, _ in ys], [k for _, k in ys], "Included sources by year of publication",
                                      "Sources", horizontal=False)
    names = project.config.synthesis.figures
    for s in sy.summaries(project):
        if not s.counts or (names and s.field not in names):
            continue
        labels = [v for v, _ in s.counts] + (["not reported"] if s.final > s.reported else [])
        values = [k for _, k in s.counts] + ([s.final - s.reported] if s.final > s.reported else [])
        note = " (a source may have several)" if s.type == "list" else ""
        pending = f"; {s.awaiting} awaiting" if s.awaiting else ""
        yield f"field-{s.field}", bars(labels, values, f"{s.field}{note}", f"Sources (of {s.final:,}{pending})",
                                       of=s.final)


def appraisal(project: Project) -> Iterator[tuple[str, Figure]]:
    """The traffic-light plot (study x domain) and the summary plot (share per judgement)."""
    from lit_review import preparation as prep
    from lit_review.stages.appraisal import AppraisalStage, tool
    st = AppraisalStage()
    if st.ready(project) is not None:
        return
    ds, tab = tool(project), st.table(project)
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    cols = [d.name for d in ds] + ["overall"]

    def colour(d, v):
        if v is None:
            return "#bdbdbd"
        js = d.judgements if d else next(x.judgements for x in ds if v in x.judgements)
        i = js.index(v)
        return JUDGEMENT[round(i / (len(js) - 1) * 2)] if len(js) > 1 else JUDGEMENT[0]
    fig, ax = _new((0.75 * len(cols) + 2.5, 0.28 * len(tab) + 1.2))
    for r, (pid, row) in enumerate(tab.items()):
        for c, name in enumerate(cols):
            d = next((x for x in ds if x.name == name), None)
            ax.scatter(c, -r, s=140, color=colour(d, row[name]), edgecolor="black", linewidth=0.4)
    ax.xaxis.tick_top()
    ax.set_xticks(range(len(cols)), [textwrap.fill(c, 12) for c in cols], fontsize=8)
    ax.set_yticks([-r for r in range(len(tab))], [_study(papers[p]) for p in tab])
    ax.set_xlim(-0.6, len(cols) - 0.4)
    ax.spines[["left", "bottom"]].set_visible(False)
    ax.tick_params(length=0)
    ax.set_ylim(-len(tab) + 0.5, 0.5)
    handles = [matplotlib.lines.Line2D([], [], marker="o", ls="", color=c, markeredgecolor="black", markersize=8,
                                       label=j) for c, j in zip(JUDGEMENT, ds[0].judgements, strict=False)]
    ax.legend(handles=handles, loc="upper center", bbox_to_anchor=(0.5, 0), ncol=4, frameon=False, fontsize=8)
    fig.tight_layout()
    yield "appraisal-traffic-light", fig

    fig, ax = _new((6.5, 0.4 * len(ds) + 1.3))
    for i, d in enumerate(ds[::-1]):
        left = 0.0
        for j, v in enumerate(d.judgements):
            share = sum(r[d.name] == v for r in tab.values()) / len(tab)
            ax.barh(i, share, left=left, color=JUDGEMENT[round(j / (len(d.judgements) - 1) * 2)],
                    label=v if i == 0 else None)
            left += share
        ax.barh(i, 1 - left, left=left, color="#bdbdbd", label="awaiting" if i == 0 else None)
    ax.set_yticks(range(len(ds)), [textwrap.shorten(d.name, 40, placeholder="…") for d in ds[::-1]])
    ax.set_xlim(0, 1)
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=4, frameon=False, fontsize=8)
    ax.set_title("Critical appraisal: share of studies per judgement", loc="left", fontsize=10)
    fig.tight_layout()
    yield "appraisal-summary", fig


def meta_analysis(project: Project) -> Iterator[tuple[str, Figure]]:
    """Per outcome: the forest plot (studies, weights, fixed and random effects) and, from 10
    studies, the funnel plot."""
    from lit_review import meta
    from lit_review import preparation as prep
    from lit_review.stages.effects import CertaintyStage, analyses
    if CertaintyStage().ready(project) is not None:
        return
    papers = {p.paper_id: p for p in prep.papers(project.data)}
    for a in analyses(project):
        o, p, es = a.outcome, a.pooled, a.effects
        if p is None:
            continue
        b = lambda x, m=o.measure: meta.back(m, x)
        rows = [(_study(papers[e.study]) if e.study in papers else e.study, e.y, e.y - meta.Z95 * e.v ** 0.5, e.y + meta.Z95 * e.v ** 0.5, w)
                for e, w in zip(es, p.weights, strict=True)]
        fig, ax = _new((7.5, 0.28 * len(rows) + 1.8))
        for i, (_, y, lo, hi, w) in enumerate(rows):
            ax.plot([b(lo), b(hi)], [-i, -i], color="black", lw=0.8)
            ax.scatter([b(y)], [-i], marker="s", s=12 + w * 3, color=BAR)
        for k, (label, (e, lo, hi)) in enumerate((("Fixed effect", p.fixed), ("Random effects (DL)", p.random))):
            yy = -len(rows) - 0.6 - k
            ax.fill([b(lo), b(e), b(hi), b(e)], [yy, yy + 0.3, yy, yy - 0.3], color="black" if k else "#757575")
        labels = [s[:28] for s, *_ in rows] + ["Fixed effect", "Random effects (DL)"]
        ax.set_yticks([-i for i in range(len(rows))] + [-len(rows) - 0.6, -len(rows) - 1.6], labels)
        ax.axvline(b(0), color="black", ls="--", lw=0.6)
        if o.measure in meta.RATIO:
            _ratio_axis(ax)
        right = [f"{b(y):.2f} [{b(lo):.2f}, {b(hi):.2f}]  {w:.1f}%" for _, y, lo, hi, w in rows]
        right += [f"{b(x[0]):.2f} [{b(x[1]):.2f}, {b(x[2]):.2f}]" for x in (p.fixed, p.random)]
        for t, yy in zip(right, [-i for i in range(len(rows))] + [-len(rows) - 0.6, -len(rows) - 1.6], strict=True):
            ax.annotate(t, (1.02, yy), xycoords=("axes fraction", "data"), va="center", fontsize=7.5)
        ax.set_xlabel(f"{o.measure} (95% CI)")
        ax.set_title(f"{o.name}: I² = {p.i2:.0%}, τ² = {p.tau2:.3f}, p(Q) = {p.p_q:.2g}", loc="left", fontsize=10)
        ax.spines[["left"]].set_visible(False)
        ax.tick_params(axis="y", length=0)
        fig.tight_layout()
        fig.subplots_adjust(right=0.7)
        yield f"forest-{o.name}", fig
        if len(es) >= 10:
            fig, ax = _new((4.5, 4))
            ses = [e.v ** 0.5 for e in es]
            ax.scatter([b(e.y) for e in es], ses, s=14, color=BAR)
            top = max(ses)
            ax.plot([b(p.fixed[0] - meta.Z95 * top), b(p.fixed[0]), b(p.fixed[0] + meta.Z95 * top)], [top, 0, top],
                    color="black", lw=0.6, ls="--")
            ax.axvline(b(p.fixed[0]), color="black", lw=0.6)
            ax.invert_yaxis()
            if o.measure in meta.RATIO:
                _ratio_axis(ax)
            ax.set_xlabel(o.measure)
            ax.set_ylabel("Standard error")
            egg = f"; Egger p = {a.egger[1]:.2g}" if a.egger else ""
            ax.set_title(f"{o.name}: funnel plot{egg}", loc="left", fontsize=10)
            fig.tight_layout()
            yield f"funnel-{o.name}", fig


def all_figures(project: Project) -> Iterator[tuple[str, Figure]]:
    yield "prisma-flow", prisma(project)
    yield from synthesis(project)
    yield from appraisal(project)
    yield from meta_analysis(project)


def save(project: Project, folder: Path) -> list[Path]:
    """Every figure in every format into folder; returns the files written."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for name, fig in all_figures(project):
        for fmt in FORMATS:
            path = folder / f"{name}.{fmt}"
            fig.savefig(path, dpi=DPI, bbox_inches="tight", metadata={"Date": None} if fmt == "pdf" else None)
            out.append(path)
    return out


def inline_svg(fig: Figure) -> str:
    """The figure as inline SVG for an HTML report (on a white card, readable in dark mode)."""
    buf = io.StringIO()
    fig.savefig(buf, format="svg", bbox_inches="tight")
    svg = buf.getvalue()
    return '<div style="background:#fff;padding:6px;border-radius:6px;overflow-x:auto">' + svg[svg.index("<svg"):] + "</div>"
