"""Agreement between two raters on the same papers: % agreement, Cohen's kappa with a 95% CI,
PABAK, the confusion table, and sensitivity / specificity when the second rater is the
reference. Built on litkit.evaluation.metrics."""
from __future__ import annotations

import math
from collections import Counter

from litkit.evaluation.metrics import aligned, cohen_kappa
from pydantic import BaseModel


class Agreement(BaseModel):
    n: int
    agreement: float  # observed proportion of papers with the same label
    kappa: float  # NaN when undefined: both raters gave every paper the same label (100% agreement)
    kappa_low: float
    kappa_high: float
    pabak: float
    table: dict[str, int]  # "a_label|b_label" -> count
    sensitivity: float | None = None  # b is the reference; None without a positive label
    specificity: float | None = None
    disagreements: list[str] = []  # paper ids


def agreement(a: dict[str, str], b: dict[str, str], positive: str | None = "include",
              negative: str = "exclude") -> Agreement:
    """a, b: paper_id -> label; only papers both rated count. b is the reference for
    sensitivity (share of b's positives a did not label negative) and specificity (share of b's
    negatives a labelled negative)."""
    keys, la, lb = aligned(a, b)
    n = len(keys)
    if n == 0:
        raise ValueError("no paper rated by both")
    po = sum(x == y for x, y in zip(la, lb, strict=True)) / n
    kappa = cohen_kappa(la, lb)
    pe = sum(la.count(c) * lb.count(c) for c in set(la) | set(lb)) / n**2
    # large-sample standard error of kappa (Cohen 1960): sqrt(po(1 - po) / (n (1 - pe)^2))
    se = math.sqrt(po * (1 - po) / (n * (1 - pe) ** 2)) if pe < 1 else math.nan
    k = max(len(set(la) | set(lb)), 2)
    out = Agreement(n=n, agreement=po, kappa=kappa, kappa_low=max(-1.0, kappa - 1.96 * se),
                    kappa_high=min(1.0, kappa + 1.96 * se), pabak=(k * po - 1) / (k - 1),
                    table=dict(Counter(f"{x}|{y}" for x, y in zip(la, lb, strict=True))),
                    disagreements=[p for p, x, y in zip(keys, la, lb, strict=True) if x != y])
    if positive is not None:
        pos = [x for x, y in zip(la, lb, strict=True) if y == positive]
        neg = [x for x, y in zip(la, lb, strict=True) if y == negative]
        out.sensitivity = sum(x != negative for x in pos) / len(pos) if pos else math.nan
        out.specificity = sum(x == negative for x in neg) / len(neg) if neg else math.nan
    return out


def kappa_text(a: Agreement) -> str:
    if math.isnan(a.kappa):
        return "κ undefined (100% agreement, one label)"
    return f"κ {a.kappa:.2f} ({a.kappa_low:.2f}–{a.kappa_high:.2f})"


def passes(a: Agreement, kappa_threshold: float, agreement_threshold: float = 0.0,
           min_sensitivity: float = 0.0) -> list[str]:
    """Why the agreement fails the thresholds; empty when it passes. An undefined kappa (both
    raters gave every paper the same label, so agreement is 100%) counts as passing the kappa
    threshold; reports show it as undefined, not as 1.0 (team decision, 2026-11-20)."""
    why = []
    if not math.isnan(a.kappa) and a.kappa < kappa_threshold:
        why.append(f"κ {a.kappa:.2f} < {kappa_threshold:.2f}")
    if a.agreement < agreement_threshold:
        why.append(f"agreement {a.agreement:.0%} < {agreement_threshold:.0%}")
    if min_sensitivity and (a.sensitivity is None or math.isnan(a.sensitivity) or a.sensitivity < min_sensitivity):
        why.append(f"sensitivity {a.sensitivity:.2f} < {min_sensitivity:.2f}")
    return why
