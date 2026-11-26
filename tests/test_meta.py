"""lit_review.meta against published reference values."""
import math

import pytest

from lit_review import meta

# BCG vaccine trials (Colditz et al. 1994; metafor's dat.bcg): tpos, tneg, cpos, cneg
BCG = [(4, 119, 11, 128), (6, 300, 29, 274), (3, 228, 11, 209), (62, 13536, 248, 12619), (33, 5036, 47, 5761),
       (180, 1361, 372, 1079), (8, 2537, 10, 619), (505, 87886, 499, 87892), (29, 7470, 45, 7232),
       (17, 1699, 65, 1600), (186, 50448, 141, 27197), (5, 2493, 3, 2338), (27, 16886, 29, 17825)]


def bcg(measure="RR"):
    return [meta.effect(measure, {"events_int": a, "total_int": a + b, "events_ctl": c, "total_ctl": c + d}, str(i))
            for i, (a, b, c, d) in enumerate(BCG)]


def test_bcg_random_effects_matches_metafor():
    # metafor: rma(measure="RR", ..., method="DL"): -0.7141 [-1.0644, -0.3638], tau² 0.3088, I² 92.12%, Q 152.23
    p = meta.pool(bcg())
    assert p.random == pytest.approx((-0.7141, -1.0644, -0.3638), abs=1e-4)
    assert (p.tau2, p.i2, p.q) == pytest.approx((0.3088, 0.9212, 152.233), abs=1e-3)
    assert p.fixed[0] == pytest.approx(-0.4303, abs=1e-4)
    assert sum(p.weights) == pytest.approx(100)
    assert meta.back("RR", p.random[0]) == pytest.approx(0.4896, abs=1e-4)


def test_effects_by_measure():
    smd = meta.effect("SMD", {"mean_int": 12, "sd_int": 2, "n_int": 20, "mean_ctl": 10, "sd_ctl": 2, "n_ctl": 20})
    assert smd.y == pytest.approx(0.9801, abs=1e-4)  # Hedges' g: d = 1, J = 1 - 3/151
    ratio = meta.effect("HR", {"estimate": 0.8, "ci_low": 0.64, "ci_high": 1.0})
    assert ratio.y == pytest.approx(math.log(0.8)) and ratio.v ** 0.5 == pytest.approx(0.1139, abs=1e-4)  # (ln 1 - ln 0.64) / 3.92
    zero = meta.effect("OR", {"events_int": 0, "total_int": 10, "events_ctl": 3, "total_ctl": 10})
    assert zero.y == pytest.approx(math.log((0.5 * 7.5) / (10.5 * 3.5)))  # 0.5 added to every cell
    with pytest.raises(ValueError):
        meta.effect("RR", {"events_int": 0, "total_int": 10, "events_ctl": 0, "total_ctl": 10})
    with pytest.raises(ValueError):
        meta.effect("ratio", {"estimate": 2, "ci_low": 2.5, "ci_high": 3})


def test_egger_and_distributions():
    assert meta.egger(bcg()[:9]) is None  # fewer than 10 studies
    b0, p = meta.egger(bcg())
    assert -10 < b0 < 10 and 0 < p < 1
    assert meta.chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-6)
    assert meta.t_sf(2.228139, 10) == pytest.approx(0.025, abs=1e-6)
