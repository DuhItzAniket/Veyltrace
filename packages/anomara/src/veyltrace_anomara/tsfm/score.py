"""The `tsfm` score: persistent residual z of the incident against a quantile forecast (03-anomara §3.9).

`score = max_t z̃_t` with `z_t = (x_t − q50_t) / max((q90_t − q10_t) / 2.563, s_floor)` over the
observed incident buckets of the grid series, where `s_floor = max(ε, η·|median_B|)` (the §3.2
floor terms without MAD/IQR) and z̃ is §3.2's persistence (`robust_z.persist_steps`). Threshold,
onset and direction as robust_z (`robust_z.threshold`); `score_norm = log1p(score)`.
"""

from __future__ import annotations

import math

import numpy as np

from veyltrace_anomara.robust import Direction, Score, persistent_z
from veyltrace_anomara.series import FloatArray, IntArray, Window, covered_buckets, grid, in_window
from veyltrace_anomara.settings import RobustZConfig
from veyltrace_anomara.tsfm.plugin import QUANTILE_LEVELS, Forecaster

__all__ = ["GAUSS_10_90_WIDTH", "tsfm_score"]

#: Width of a Gaussian 10–90% interval in sigma units, 2·Φ⁻¹(0.9) (03-anomara §3.9; a constant, not a
#: tuned threshold).
GAUSS_10_90_WIDTH = 2.563


def _checked(q: FloatArray, horizon: int) -> FloatArray:
    out = np.asarray(q, dtype=np.float64)
    if out.shape != (len(QUANTILE_LEVELS), horizon) or not np.isfinite(out).all():
        msg = f"tsfm forecaster must return finite (3, {horizon}) quantiles, got shape {out.shape}"
        raise ValueError(msg)
    return out


def tsfm_score(
    t: IntArray,
    x: FloatArray,
    baseline: Window,
    incident: Window,
    step: int,
    epsilon: float,
    cfg: RobustZConfig,
    forecaster: Forecaster,
    max_context: int,
) -> Score:
    """Score one series with the loaded model; flat when §3.2 would be (short baseline, no incident)."""
    b_points = in_window(t, baseline)
    g = grid(t, x, step, (baseline[0], incident[1]))
    in_b = g.within(baseline)
    in_i = g.within(incident)
    short = covered_buckets(t[b_points], step) < cfg.min_baseline_steps
    if short or not in_b.any() or not (in_i & g.observed).any():
        return Score.flat(cfg.threshold)
    last_b = int(np.flatnonzero(in_b)[-1])
    # Context: the baseline buckets up to the last one (at most max_context); the forecast covers
    # every bucket after it, so a gap between the windows is forecast too and then skipped.
    context = g.values[max(0, last_b + 1 - max_context) : last_b + 1].copy()
    horizon = g.starts.size - last_b - 1
    q = _checked(forecaster.quantiles(context, horizon), horizon)
    future = slice(last_b + 1, g.starts.size)
    keep = (in_i & g.observed)[future]
    q10, q50, q90 = (row[keep] for row in q)
    xi = g.values[future][keep]
    ti = g.starts[future][keep]
    med = float(np.median(x[b_points]))
    floor = max(epsilon, cfg.eta * abs(med))
    scale = np.maximum((q90 - q10) / GAUSS_10_90_WIDTH, floor)
    if floor <= 0.0 and not (scale > 0.0).all():  # only with ε = η = 0 (validation forbids ε = 0)
        return Score.flat(cfg.threshold)
    z = (xi - q50) / scale
    zt = persistent_z(ti, z, step, cfg.persist_steps)
    k = int(np.argmax(zt))  # first index of the max: earliest time on ties
    score = float(zt[k])
    if score == 0.0:
        return Score.flat(cfg.threshold)
    direction: Direction = "up" if z[k] > 0 else "down"
    hits = np.flatnonzero(zt >= cfg.threshold)
    onset = int(ti[hits[0]]) if hits.size else None
    return Score(score, math.log1p(score), direction, onset, cfg.threshold)
