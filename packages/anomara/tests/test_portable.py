"""`veyltrace_anomara.portable` (#256): close to the C library, exact on special values, and the
opt-in path of the detectors leaves the default path alone."""

from __future__ import annotations

import math

import numpy as np
import pytest

from veyltrace_anomara import portable
from veyltrace_anomara.bocpd import run_length_posterior
from veyltrace_anomara.settings import BocpdConfig


def _ulps(a: object, b: object) -> int:
    x, y = np.asarray(a, np.float64), np.asarray(b, np.float64)
    return int(np.max(np.abs(x.view(np.int64) - y.view(np.int64))))


def test_exp_log_log1p_are_within_two_ulps_of_the_c_library() -> None:
    x = np.concatenate((np.linspace(-745.0, 709.0, 200_001), np.linspace(-3.0, 3.0, 100_001)))
    assert _ulps(portable.exp(x), np.exp(x)) <= 1
    y = np.concatenate((np.logspace(-300, 300, 200_001), np.linspace(0.5, 2.0, 100_001), [5e-324, 1.0]))
    assert _ulps(portable.log(y), np.log(y)) <= 1
    z = np.concatenate(
        (np.logspace(-20, 10, 100_001), -np.logspace(-20, -0.001, 50_001), np.linspace(0, 5, 50_001))
    )
    assert _ulps(portable.log1p(z), np.log1p(z)) <= 2
    a, b = np.linspace(-50.0, 0.0, 50_001), np.linspace(0.0, -50.0, 50_001) * 0.7
    assert np.allclose(portable.logaddexp(a, b), np.logaddexp(a, b), rtol=1e-14, atol=1e-15)


def test_special_values() -> None:
    with np.errstate(all="ignore"):
        e = portable.exp([np.inf, -np.inf, 0.0, 800.0, -800.0, np.nan])
        assert e[:5].tolist() == [math.inf, 0.0, 1.0, math.inf, 0.0] and math.isnan(e[5])
        lg = portable.log([0.0, np.inf, 1.0, -1.0, np.nan])
        assert lg[:3].tolist() == [-math.inf, math.inf, 0.0] and math.isnan(lg[3]) and math.isnan(lg[4])
        l1 = portable.log1p([0.0, -1.0, np.inf, 1e-300])
        assert l1.tolist() == [0.0, -math.inf, math.inf, 1e-300]
        assert math.copysign(1.0, float(portable.log1p([-0.0])[0])) == -1.0
        assert portable.logaddexp([-np.inf, -np.inf, 0.0], [-np.inf, 1.0, -np.inf]).tolist() == [
            -math.inf,
            1.0,
            0.0,
        ]
    assert portable.scalar_log(1.0) == 0.0 and portable.scalar_log1p(0.0) == 0.0


def test_lgamma_half_step_against_closed_forms_and_the_c_library() -> None:
    # Γ(1)/Γ(½) = 1/√π and Γ(3/2)/Γ(1) = √π/2
    assert portable.lgamma_half_step(0.5) == pytest.approx(-0.5 * math.log(math.pi), abs=1e-15)
    assert portable.lgamma_half_step(1.0) == pytest.approx(0.5 * math.log(math.pi) - math.log(2.0), abs=1e-15)
    for k in range(60):  # the arguments BOCPD's table uses with alpha0 = 1
        a = 1.0 + 0.5 * k
        assert portable.lgamma_half_step(a) == pytest.approx(math.lgamma(a + 0.5) - math.lgamma(a), abs=2e-14)
    with pytest.raises(ValueError, match="finite a > 0"):
        portable.lgamma_half_step(0.0)


def _series() -> tuple[np.ndarray, np.ndarray]:
    steps = np.arange(120, dtype=np.float64)
    y = np.stack([np.sin(steps / 7.0) + (steps > 80) * 4.0, np.cos(steps / 5.0) * 0.3, np.zeros(120)])
    observed = np.ones_like(y, dtype=bool)
    observed[1, 40:44] = False
    return np.where(observed, y, 0.0), observed


def test_portable_posterior_is_repeatable_and_close_to_the_default() -> None:
    y, observed = _series()
    cfg = BocpdConfig(
        lam=100.0, r_max=200, short_run=2, threshold=0.5, mu0=0.0, kappa0=1.0, alpha0=1.0, beta0=1.0
    )
    cp1, rhat1, _ = run_length_posterior(y, observed, cfg, portable=True)
    cp2, rhat2, _ = run_length_posterior(y, observed, cfg, portable=True)
    assert cp1.tobytes() == cp2.tobytes() and rhat1.tobytes() == rhat2.tobytes()
    cp0, rhat0, _ = run_length_posterior(y, observed, cfg)
    assert np.allclose(cp1, cp0, rtol=1e-9, atol=1e-12) and np.array_equal(rhat1, rhat0)
    assert float(cp1[0, 81]) > 0.5  # the step at 81 is still found
