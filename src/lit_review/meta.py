"""Meta-analysis (PRISMA 2020 items 12-14, 20): each study's effect and its variance from the
charted data, inverse-variance pooling (fixed effect, and random effects by DerSimonian and
Laird), heterogeneity (Q, tau², I²), and Egger's regression test for small-study effects. Ratio
measures (OR, RR, HR) are pooled on the log scale and reported back on the ratio scale.

Data per study, by measure:
- OR, RR, RD: events_int, total_int, events_ctl, total_ctl (0.5 added to every cell of a
  study with a zero cell, for OR and RR);
- MD, SMD: mean_int, sd_int, n_int, mean_ctl, sd_ctl, n_ctl (SMD: Hedges' g);
- HR, ratio: estimate, ci_low, ci_high (a ratio and its 95% CI);
- difference: estimate, ci_low, ci_high (a difference and its 95% CI).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

Z95 = 1.959963984540054
COLUMNS = {
    "OR": ("events_int", "total_int", "events_ctl", "total_ctl"),
    "RR": ("events_int", "total_int", "events_ctl", "total_ctl"),
    "RD": ("events_int", "total_int", "events_ctl", "total_ctl"),
    "MD": ("mean_int", "sd_int", "n_int", "mean_ctl", "sd_ctl", "n_ctl"),
    "SMD": ("mean_int", "sd_int", "n_int", "mean_ctl", "sd_ctl", "n_ctl"),
    "HR": ("estimate", "ci_low", "ci_high"),
    "ratio": ("estimate", "ci_low", "ci_high"),
    "difference": ("estimate", "ci_low", "ci_high"),
}
RATIO = {"OR", "RR", "HR", "ratio"}


@dataclass
class Effect:
    study: str
    y: float  # effect on the analysis scale (log for ratios)
    v: float  # its variance
    n: int | None = None  # participants, when the data give them


@dataclass
class Pooled:
    k: int
    fixed: tuple[float, float, float]  # estimate, low, high (analysis scale)
    random: tuple[float, float, float]
    p_random: float
    q: float
    p_q: float
    tau2: float
    i2: float
    weights: list[float]  # random-effects weights, %, in the order of the effects


def effect(measure: str, d: dict[str, float], study: str = "") -> Effect:
    """A study's effect from its data (the columns of the measure); ValueError if impossible."""
    if measure in ("OR", "RR", "RD"):
        a, n1, c, n2 = d["events_int"], d["total_int"], d["events_ctl"], d["total_ctl"]
        if not (0 <= a <= n1 and 0 <= c <= n2 and n1 > 0 and n2 > 0):
            raise ValueError("events must be between 0 and the group total")
        n = int(n1 + n2)
        if measure == "RD":
            p1, p2 = a / n1, c / n2
            v = p1 * (1 - p1) / n1 + p2 * (1 - p2) / n2
            return Effect(study, p1 - p2, v if v > 0 else 1 / (4 * n), n)
        if a in (0, n1) and c in (0, n2):
            raise ValueError("no events (or only events) in both groups: no ratio")
        if 0 in (a, c, n1 - a, n2 - c):
            a, c, n1, n2 = a + 0.5, c + 0.5, n1 + 1, n2 + 1
        b, dd = n1 - a, n2 - c
        if measure == "OR":
            return Effect(study, math.log(a * dd / (b * c)), 1 / a + 1 / b + 1 / c + 1 / dd, n)
        return Effect(study, math.log((a / n1) / (c / n2)), 1 / a - 1 / n1 + 1 / c - 1 / n2, n)
    if measure in ("MD", "SMD"):
        m1, s1, n1, m2, s2, n2 = (d[k] for k in COLUMNS[measure])
        if min(s1, s2) <= 0 or min(n1, n2) < 2:
            raise ValueError("SDs must be positive and each group needs at least 2 participants")
        if measure == "MD":
            return Effect(study, m1 - m2, s1 ** 2 / n1 + s2 ** 2 / n2, int(n1 + n2))
        sp = math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / (n1 + n2 - 2))
        g = (1 - 3 / (4 * (n1 + n2) - 9)) * (m1 - m2) / sp
        return Effect(study, g, (n1 + n2) / (n1 * n2) + g ** 2 / (2 * (n1 + n2)), int(n1 + n2))
    est, lo, hi = d["estimate"], d["ci_low"], d["ci_high"]
    if not lo <= est <= hi or lo == hi:
        raise ValueError("the estimate must lie in its confidence interval")
    if measure in RATIO:
        if lo <= 0:
            raise ValueError("a ratio and its CI must be positive")
        return Effect(study, math.log(est), ((math.log(hi) - math.log(lo)) / (2 * Z95)) ** 2)
    return Effect(study, est, ((hi - lo) / (2 * Z95)) ** 2)


def pool(effects: list[Effect]) -> Pooled:
    """Inverse-variance fixed-effect and DerSimonian-Laird random-effects pooling."""
    k = len(effects)
    if k < 2:
        raise ValueError("pooling needs at least two studies")
    w = [1 / e.v for e in effects]
    sw = sum(w)
    fe = sum(wi * e.y for wi, e in zip(w, effects, strict=True)) / sw
    q = sum(wi * (e.y - fe) ** 2 for wi, e in zip(w, effects, strict=True))
    c = sw - sum(wi ** 2 for wi in w) / sw
    tau2 = max(0.0, (q - (k - 1)) / c) if c > 0 else 0.0
    wr = [1 / (e.v + tau2) for e in effects]
    swr = sum(wr)
    re = sum(wi * e.y for wi, e in zip(wr, effects, strict=True)) / swr
    se_f, se_r = math.sqrt(1 / sw), math.sqrt(1 / swr)
    return Pooled(k=k, fixed=(fe, fe - Z95 * se_f, fe + Z95 * se_f), random=(re, re - Z95 * se_r, re + Z95 * se_r),
                  p_random=2 * (1 - norm_cdf(abs(re / se_r))), q=q, p_q=chi2_sf(q, k - 1), tau2=tau2,
                  i2=max(0.0, (q - (k - 1)) / q) if q > 0 else 0.0, weights=[100 * x / swr for x in wr])


def egger(effects: list[Effect]) -> tuple[float, float] | None:
    """Egger's test: (intercept, two-sided p) of the regression of y/se on 1/se; None for
    fewer than 10 studies (too few for the test, Cochrane Handbook 13.3.5.4)."""
    k = len(effects)
    if k < 10:
        return None
    xs = [1 / math.sqrt(e.v) for e in effects]
    ys = [e.y / math.sqrt(e.v) for e in effects]
    mx, my = sum(xs) / k, sum(ys) / k
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    b0 = my - slope * mx
    s2 = sum((y - b0 - slope * x) ** 2 for x, y in zip(xs, ys, strict=True)) / (k - 2)
    se = math.sqrt(s2 * (1 / k + mx ** 2 / sxx))
    return b0, 2 * t_sf(abs(b0 / se), k - 2)


def back(measure: str, x: float) -> float:
    """An analysis-scale value on the reporting scale."""
    return math.exp(x) if measure in RATIO else x


# --- distributions (no SciPy needed) ---------------------------------------------------------


def norm_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _gammainc_upper(a: float, x: float) -> float:
    """Regularized upper incomplete gamma Q(a, x) (Numerical Recipes 6.2)."""
    if x <= 0:
        return 1.0
    if x < a + 1:
        s = term = 1 / a
        n = a
        for _ in range(500):
            n += 1
            term *= x / n
            s += term
            if abs(term) < abs(s) * 1e-15:
                break
        return 1 - s * math.exp(-x + a * math.log(x) - math.lgamma(a))
    b, c, d = x + 1 - a, 1e300, 1 / (x + 1 - a)
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def chi2_sf(x: float, df: int) -> float:
    return _gammainc_upper(df / 2, x / 2)


def _betacf(a: float, b: float, x: float) -> float:
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (1e-300 if abs(d) < 1e-300 else d)
    h = d
    for m in range(1, 500):
        m2 = 2 * m
        for aa in (m * (b - m) * x / ((qam + m2) * (a + m2)), -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))):
            d = 1 + aa * d
            d = 1 / (1e-300 if abs(d) < 1e-300 else d)
            c = 1 + aa / c
            c = 1e-300 if abs(c) < 1e-300 else c
            h *= d * c
        if abs(d * c - 1) < 1e-15:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    """Regularized incomplete beta I_x(a, b) (Numerical Recipes 6.4)."""
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    bt = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1 - bt * _betacf(b, a, 1 - x) / b


def t_sf(t: float, df: int) -> float:
    """P(T > t) for t >= 0."""
    return 0.5 * _betainc(df / 2, 0.5, df / (df + t * t))
