"""The page shell and small helpers every report uses. Reports are single files with inline CSS
(and inline SVG for the flow diagram), so they can be mailed or opened offline."""
from __future__ import annotations

import math
from datetime import UTC, datetime
from html import escape

from lit_review.core.agreement import Agreement

CSS = """
:root { --bg:#ffffff; --fg:#1f2328; --muted:#5f6670; --line:#d0d4d9; --soft:#f4f5f7; --accent:#2f5d9e;
        --ok:#1f7a3f; --bad:#b3261e; --warn:#8a5a00; --box:#ffffff; }
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) { --bg:#16181c; --fg:#e6e8eb; --muted:#9aa1ab; --line:#3a3f47; --soft:#1f2227;
        --accent:#8fb4ee; --ok:#6cc58a; --bad:#f08a80; --warn:#e0b45c; --box:#1c1f24; }
}
:root[data-theme="dark"] { --bg:#16181c; --fg:#e6e8eb; --muted:#9aa1ab; --line:#3a3f47; --soft:#1f2227;
        --accent:#8fb4ee; --ok:#6cc58a; --bad:#f08a80; --warn:#e0b45c; --box:#1c1f24; }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:15px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 980px; margin: 0 auto; padding: 24px 16px 64px; }
header.top { border-bottom:1px solid var(--line); padding-bottom:12px; margin-bottom:20px; }
header.top .project { color:var(--muted); font-size:13px; }
nav { font-size:13px; margin-top:8px; display:flex; flex-wrap:wrap; gap:4px 14px; }
nav a { color:var(--accent); text-decoration:none; } nav a:hover { text-decoration:underline; }
nav a.here { color:var(--fg); font-weight:600; }
h1 { font-size:24px; margin:4px 0 0; } h2 { font-size:18px; margin:28px 0 8px; } h3 { font-size:15px; margin:18px 0 6px; }
p.note, .muted { color:var(--muted); }
.table-wrap { overflow-x:auto; }
table { border-collapse:collapse; width:100%; margin:8px 0 4px; font-size:14px; }
thead th { border-top:1.5px solid var(--fg); border-bottom:1px solid var(--fg); text-align:left; font-weight:600; padding:6px 8px; }
tbody td { padding:5px 8px; vertical-align:top; }
tbody tr:last-child td { border-bottom:1.5px solid var(--fg); }
td.num, th.num { text-align:right; font-variant-numeric: tabular-nums; white-space:nowrap; }
.ok { color:var(--ok); font-weight:600; } .bad { color:var(--bad); font-weight:600; } .warn { color:var(--warn); font-weight:600; }
.methods { background:var(--soft); border-left:3px solid var(--accent); padding:10px 14px; margin:10px 0; }
.kpis { display:grid; grid-template-columns:repeat(auto-fit, minmax(150px, 1fr)); gap:10px; margin:12px 0; }
.kpi { background:var(--soft); padding:10px 12px; border-radius:6px; }
.kpi .v { font-size:22px; font-weight:600; font-variant-numeric: tabular-nums; } .kpi .l { font-size:12px; color:var(--muted); }
pre { background:var(--soft); padding:10px 12px; overflow-x:auto; font-size:13px; white-space:pre-wrap; }
details { border:1px solid var(--line); border-radius:6px; margin:8px 0; }
summary { cursor:pointer; padding:8px 12px; }
details[open] summary { border-bottom:1px solid var(--line); }
details pre { margin:0; max-height:70vh; overflow-y:auto; }
svg { color:var(--fg); }
svg text { fill:var(--fg); font-family: system-ui, -apple-system, "Segoe UI", sans-serif; }
svg .box { fill:var(--box); stroke:var(--fg); stroke-width:1.2; }
svg .phase { fill:var(--soft); stroke:var(--line); }
svg .arrow { stroke:var(--fg); stroke-width:1.2; fill:none; marker-end:url(#arrowhead); }
svg .pending { fill:var(--muted); font-style:italic; }
footer { margin-top:40px; color:var(--muted); font-size:12px; border-top:1px solid var(--line); padding-top:8px; }
"""

PAGES = [("status.html", "Status"), ("prisma.html", "PRISMA flow"), ("protocol.html", "Protocol"),
         ("identification.html", "Identification"), ("abstract-calibration.html", "Abstract calibration"),
         ("abstract-validation.html", "Abstract validation"), ("abstract-screening.html", "Abstract screening"),
         ("retrieval.html", "Retrieval"), ("fulltext-calibration.html", "Full-text calibration"),
         ("fulltext-validation.html", "Full-text validation"), ("fulltext-screening.html", "Full-text screening"),
         ("extraction.html", "Extraction"), ("appraisal.html", "Appraisal"), ("synthesis.html", "Results"),
         ("meta-analysis.html", "Meta-analysis")]


def esc(x) -> str:
    return escape(str(x))


def n(x) -> str:
    return f"{x:,}"


def pct(x: float | None) -> str:
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.0%}"


def num(x: float | None, digits: int = 2) -> str:
    return "—" if x is None or (isinstance(x, float) and math.isnan(x)) else f"{x:.{digits}f}"


def kappa(a: Agreement) -> str:
    if math.isnan(a.kappa):
        return "undefined (100% agreement)"
    return f"{a.kappa:.2f} ({a.kappa_low:.2f}–{a.kappa_high:.2f})"


def table(headers: list[str], rows: list[list], numeric: set[int] = frozenset()) -> str:
    """A table; cells are escaped unless they are Raw."""
    def cell(i: int, v, tag: str) -> str:
        cls = ' class="num"' if i in numeric else ""
        return f"<{tag}{cls}>{v.html if isinstance(v, Raw) else esc(v)}</{tag}>"
    head = "".join(cell(i, h, "th") for i, h in enumerate(headers))
    body = "".join("<tr>" + "".join(cell(i, v, "td") for i, v in enumerate(r)) + "</tr>" for r in rows)
    if not rows:
        body = f'<tr><td colspan="{len(headers)}" class="muted">none</td></tr>'
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


class Raw:
    """HTML that is already safe (built from escaped parts)."""

    def __init__(self, html: str):
        self.html = html


def verdict(passed: bool | None, text: str = "") -> Raw:
    if passed is None:
        return Raw(f'<span class="warn">{esc(text or "pending")}</span>')
    return Raw(f'<span class="{"ok" if passed else "bad"}">{esc(text or ("passed" if passed else "not passed"))}</span>')


def kpis(items: list[tuple[str, str]]) -> str:
    return '<div class="kpis">' + "".join(f'<div class="kpi"><div class="v">{esc(v)}</div><div class="l">{esc(label)}</div></div>'
                                          for label, v in items) + "</div>"


def methods(text: str, section: str = "Methods") -> str:
    return f'<h2>For the {section} section</h2><div class="methods">{esc(text)}</div>' \
           '<p class="note">Generated from the data; check it before use.</p>'


def page(project_name: str, file: str, title: str, body: str, present: set[str]) -> str:
    links = " ".join(f'<a href="{f}"{" class=here" if f == file else ""}>{esc(t)}</a>'
                     for f, t in PAGES if f in present)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title><style>{CSS}</style></head>
<body><main>
<header class="top"><div class="project">{esc(project_name)} · LitReview report</div><h1>{esc(title)}</h1><nav>{links}</nav></header>
{body}
<footer>Generated {stamp} by <code>litreview report</code> from the project data; regenerate after any change.</footer>
</main></body></html>
"""
