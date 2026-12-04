"""Elementary functions that give the same bits on every machine (#256).

Why: `exp`, `log`, `log1p` and `lgamma` come from the platform's C library (through `math` and
through numpy, which calls it for float64), and C libraries round the last digit differently
(Windows UCRT, glibc, Apple libm). BOCPD feeds such results back into itself for every grid step,
so one unit in the last place grows to tens. The functions here use only `+ − × ÷`, `frexp` and
`ldexp`, which IEEE 754 defines exactly, in a fixed order, so every machine computes the same
doubles. They are not correctly rounded (error about one unit in the last place, as fdlibm, whose
`e_exp.c` and `e_log.c` kernels these follow), and they are slower than the native ones, so they
are the opt-in path: the default stays the C library.

numpy evaluates each elementwise operation on its own, so no fused multiply-add can change a result.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt

__all__ = ["exp", "lgamma_half_step", "log", "log1p", "logaddexp", "scalar_log", "scalar_log1p"]

FloatArray = npt.NDArray[np.float64]

# fdlibm constants (e_exp.c, e_log.c): ln 2 split so that k·LN2_HI is exact for |k| < 2048.
_LN2_HI, _LN2_LO, _INV_LN2 = 6.93147180369123816490e-01, 1.90821492927058770002e-10, 1.44269504088896338700e00
_P = (1.66666666666666019037e-01, -2.77777777770155933842e-03, 6.61375632143793436117e-05,
      -1.65339022054652515390e-06, 4.13813679705723846039e-08)  # fmt: skip
_LG = (6.666666666666735130e-01, 3.999999999940941908e-01, 2.857142874366239149e-01, 2.222219843214978396e-01,
       1.818357216161805012e-01, 1.531383769920937332e-01, 1.479819860511658591e-01)  # fmt: skip
_EXP_MAX, _EXP_MIN = 709.782712893384, -745.1332191019411  # exp overflows above, is 0 below
_SQRT_HALF = 0.7071067811865476
_HALF_STEP = (1.0 / 8.0, 1.0 / 192.0, 1.0 / 640.0, 17.0 / 14336.0)  # series of ln Γ(z + ½) − ln Γ(z)
_HALF_STEP_SHIFT = 40.0  # the series is used at or above this argument


def exp(x: npt.ArrayLike) -> FloatArray:
    """e**x elementwise: x = k·ln2 + r with |r| ≤ ln2/2, a degree-5 kernel in r², then ldexp."""
    a = np.asarray(x, dtype=np.float64)
    safe = np.clip(np.where(np.isnan(a), 0.0, a), _EXP_MIN - 1.0, _EXP_MAX + 1.0)
    k = np.trunc(_INV_LN2 * safe + np.copysign(0.5, safe))
    hi = safe - k * _LN2_HI
    lo = k * _LN2_LO
    r = hi - lo
    t = r * r
    c = r - t * (_P[0] + t * (_P[1] + t * (_P[2] + t * (_P[3] + t * _P[4]))))
    y = 1.0 - ((lo - (r * c) / (2.0 - c)) - hi)
    with np.errstate(over="ignore", under="ignore"):  # the clipped ends are replaced below
        out: FloatArray = np.ldexp(y, k.astype(np.int64))
    out = np.where(a > _EXP_MAX, np.inf, np.where(a < _EXP_MIN, 0.0, out))
    return np.where(np.isnan(a), np.nan, out)


def log(x: npt.ArrayLike) -> FloatArray:
    """Natural logarithm elementwise: x = 2**k·(1 + f) with √½ ≤ 1 + f < √2, then fdlibm's kernel.
    log(0) = −inf, log(x < 0) = nan, log(inf) = inf."""
    a = np.asarray(x, dtype=np.float64)
    ok = (a > 0.0) & np.isfinite(a)
    m, e = np.frexp(np.where(ok, a, 1.0))  # m in [0.5, 1), exact
    low = m < _SQRT_HALF
    m = np.where(low, m * 2.0, m)
    k = (e - low.astype(e.dtype)).astype(np.float64)
    f = m - 1.0
    s = f / (2.0 + f)
    z = s * s
    w = z * z
    t1 = w * (_LG[1] + w * (_LG[3] + w * _LG[5]))
    t2 = z * (_LG[0] + w * (_LG[2] + w * (_LG[4] + w * _LG[6])))
    hfsq = 0.5 * f * f
    out: FloatArray = k * _LN2_HI - ((hfsq - (s * (hfsq + (t2 + t1)) + k * _LN2_LO)) - f)
    out = np.where(a == 0.0, -np.inf, np.where(a == np.inf, np.inf, out))
    return np.where((a < 0.0) | np.isnan(a), np.nan, out)


def log1p(x: npt.ArrayLike) -> FloatArray:
    """log(1 + x) elementwise, accurate near 0: log(u)·x/(u − 1) with u = 1 + x as rounded (Kahan)."""
    a = np.asarray(x, dtype=np.float64)
    u = 1.0 + a
    d = u - 1.0
    with np.errstate(divide="ignore", invalid="ignore"):
        out: FloatArray = np.where(d == 0.0, a, log(u) * a / np.where(d == 0.0, 1.0, d))
    return np.where(a == np.inf, np.inf, out)


def logaddexp(a: npt.ArrayLike, b: npt.ArrayLike) -> FloatArray:
    """log(e**a + e**b) elementwise: max + log1p(exp(−|a − b|)); −inf is the neutral element."""
    x, y = np.asarray(a, dtype=np.float64), np.asarray(b, dtype=np.float64)
    top, bottom = np.maximum(x, y), np.minimum(x, y)
    gap = np.where(np.isneginf(bottom), -np.inf, bottom - np.where(np.isneginf(top), 0.0, top))
    return np.where(np.isneginf(top), -np.inf, top + log1p(exp(gap)))


def scalar_log(x: float) -> float:
    """`log` of one float."""
    return float(log(np.asarray([x]))[0])


def scalar_log1p(x: float) -> float:
    """`log1p` of one float."""
    return float(log1p(np.asarray([x]))[0])


def lgamma_half_step(a: float) -> float:
    """ln Γ(a + ½) − ln Γ(a) for a > 0, the only form BOCPD's Student-t needs.

    Computed as a difference from the start, so nothing large cancels: the argument is moved up to
    `_HALF_STEP_SHIFT` with ln Γ(a + 3/2) − ln Γ(a + 1) = [ln Γ(a + ½) − ln Γ(a)] + ln(1 + 1/(2a)),
    and there the asymptotic series ½ ln z − 1/(8z) + 1/(192z³) − 1/(640z⁵) + 17/(14336z⁷) is used
    (its next term is below 1e-17 at the shift)."""
    if not a > 0.0 or math.isinf(a):
        raise ValueError(f"lgamma_half_step needs a finite a > 0, got {a!r}")
    back = 0.0
    while a < _HALF_STEP_SHIFT:
        back += scalar_log1p(0.5 / a)
        a += 1.0
    w = 1.0 / (a * a)
    c = _HALF_STEP
    series = (c[0] - w * (c[1] - w * (c[2] - w * c[3]))) / a
    return (0.5 * scalar_log(a) - series) - back
