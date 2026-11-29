"""Optional TSFM residual scorer `tsfm` (03-anomara §3.9; O-10): lazy, off by default.

Why a plugin: zero-shot time-series foundation models only tie classical detectors on TSB-AD-U
(novel_building_blocks §Q1), so the scorer exists for one ablation arm and must cost nothing when it
is off. Nothing here imports `torch` or a model package at import time: a model module under this
package (registered in the `veyltrace.tsfm_models` entry-point group) imports them inside its
`load()`, which `load_model` calls only when `tsfm.enabled` is true. The default config has no
`tsfm` section, so default runs never reach it and their outputs are unchanged.
"""

from __future__ import annotations

from veyltrace_anomara.tsfm.plugin import (
    MODELS_PACKAGE,
    QUANTILE_LEVELS,
    Forecaster,
    TsfmModel,
    load_model,
    weights_digest,
)
from veyltrace_anomara.tsfm.score import GAUSS_10_90_WIDTH, tsfm_score

__all__ = [
    "GAUSS_10_90_WIDTH",
    "MODELS_PACKAGE",
    "QUANTILE_LEVELS",
    "Forecaster",
    "TsfmModel",
    "load_model",
    "tsfm_score",
    "weights_digest",
]
