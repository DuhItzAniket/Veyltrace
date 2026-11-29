"""Chronos-Bolt-tiny (Apache-2.0, 9M parameters; novel_building_blocks §Q1) as `tsfm.model`.

Needs the optional extra: `uv sync --all-packages --extra tsfm` (or `pip install
veyltrace-anomara[tsfm]`). `torch` and `chronos` (which imports `transformers`) are imported only
inside `_load`, which runs only when `tsfm.enabled` is true (AGENTS §4.3 exemption, 02 §9). They are
imported through importlib and typed as Any because the extra is not installed in CI, so pyright has
no stubs for them; this module is the only place they are named. CPU only, one thread,
deterministic algorithms, weights from the local folder only (03-anomara §3.9).
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import numpy as np

from veyltrace_anomara.series import FloatArray
from veyltrace_anomara.tsfm.plugin import QUANTILE_LEVELS, Forecaster, TsfmModel

__all__ = ["MODEL"]


class _ChronosBolt:
    """A loaded Chronos-Bolt pipeline answering `Forecaster.quantiles`."""

    def __init__(self, torch: Any, pipeline: Any) -> None:
        self._torch = torch
        self._pipeline = pipeline

    def quantiles(self, context: FloatArray, horizon: int) -> FloatArray:
        torch = self._torch
        series = torch.tensor(np.asarray(context, dtype=np.float32))  # NaN = missing, as Chronos reads it
        with torch.no_grad():
            q, _mean = self._pipeline.predict_quantiles(
                series, prediction_length=horizon, quantile_levels=list(QUANTILE_LEVELS)
            )
        # [batch = 1, horizon, levels] -> (levels, horizon)
        return np.asarray(q[0].to(torch.float64).numpy(), dtype=np.float64).T.copy()


def _load(path: Path) -> Forecaster:
    torch: Any = importlib.import_module("torch")
    chronos: Any = importlib.import_module("chronos")
    torch.set_num_threads(1)
    torch.use_deterministic_algorithms(True)
    pipeline = chronos.BaseChronosPipeline.from_pretrained(
        str(path), device_map="cpu", torch_dtype=torch.float32, local_files_only=True
    )
    return _ChronosBolt(torch, pipeline)


MODEL = TsfmModel(name="chronos-bolt-tiny", load=_load)
