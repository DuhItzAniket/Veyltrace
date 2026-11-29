"""Chronos-Bolt-tiny (Apache-2.0, 9M parameters; novel_building_blocks §Q1) as `tsfm.model`.

Needs the optional extra: `uv sync --all-packages --extra tsfm` (or `pip install
veyltrace-anomara[tsfm]`). `torch` and `chronos` (which imports `transformers`) are imported only
inside `_load`, which runs only when `tsfm.enabled` is true (AGENTS §4.3 exemption, 02 §9). They are
imported through importlib and typed as Any because the extra is not installed in CI, so pyright has
no stubs for them; this module is the only place they are named. CPU only, one thread,
deterministic algorithms, weights from the local folder only (03-anomara §3.9). The thread count and
the deterministic-algorithms flag are process-wide torch state, so they are set only for the length
of one forecast and restored afterwards (the engine runs in the pipeline's process).
"""

from __future__ import annotations

import importlib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import numpy as np

from veyltrace_anomara.series import FloatArray
from veyltrace_anomara.tsfm.plugin import QUANTILE_LEVELS, Forecaster, TsfmModel

__all__ = ["MODEL"]


#: torch threads during a forecast (03-anomara §3.9: one thread, so sums run in one fixed order).
THREADS = 1


@contextmanager
def _pinned(torch: Any) -> Generator[None]:
    """One thread and deterministic algorithms for the block, then the caller's settings again."""
    threads = torch.get_num_threads()
    deterministic = torch.are_deterministic_algorithms_enabled()
    warn_only = torch.is_deterministic_algorithms_warn_only_enabled()
    torch.set_num_threads(THREADS)
    torch.use_deterministic_algorithms(True)
    try:
        with torch.no_grad():
            yield
    finally:
        torch.use_deterministic_algorithms(deterministic, warn_only=warn_only)
        torch.set_num_threads(threads)


class _ChronosBolt:
    """A loaded Chronos-Bolt pipeline answering `Forecaster.quantiles`."""

    def __init__(self, torch: Any, pipeline: Any) -> None:
        self._torch = torch
        self._pipeline = pipeline

    def quantiles(self, context: FloatArray, horizon: int) -> FloatArray:
        torch = self._torch
        series = torch.tensor(np.asarray(context, dtype=np.float32))  # NaN = missing, as Chronos reads it
        with _pinned(torch):
            q, _mean = self._pipeline.predict_quantiles(
                series, prediction_length=horizon, quantile_levels=list(QUANTILE_LEVELS)
            )
        levels = len(QUANTILE_LEVELS)
        if tuple(q.shape) != (1, horizon, levels):  # chronos's documented (batch, horizon, levels)
            msg = f"predict_quantiles returned shape {tuple(q.shape)}, expected (1, {horizon}, {levels})"
            raise ValueError(msg)
        return np.asarray(q[0].to(torch.float64).numpy(), dtype=np.float64).T.copy()


def _load(path: Path) -> Forecaster:
    torch: Any = importlib.import_module("torch")
    chronos: Any = importlib.import_module("chronos")
    # `dtype`, not the `torch_dtype` that transformers 5 deprecates; chronos maps it either way.
    pipeline = chronos.BaseChronosPipeline.from_pretrained(
        str(path), device_map="cpu", dtype=torch.float32, local_files_only=True
    )
    return _ChronosBolt(torch, pipeline)


MODEL = TsfmModel(name="chronos-bolt-tiny", load=_load)
