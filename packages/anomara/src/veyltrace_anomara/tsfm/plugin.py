"""The TSFM model seam: the `Forecaster` protocol, model modules and pinned offline weights.

Why pinned weights: the scorer must be replayable, so the run reads weights only from a local path
under the data root (`tsfm.weights_path`, a relative POSIX path resolved like every path key) whose
digest is in the locked config (03-anomara §3.9); there is no hub access and no download.
A model `tsfm.model = "a-b-c"` lives in the module `veyltrace_anomara.tsfm.a_b_c` as `MODEL`, the
same name it has in the `veyltrace.tsfm_models` entry-point group of this package's pyproject.toml
(the pattern of Causatrix's rankers: engines never import importlib.metadata).
"""

from __future__ import annotations

import hashlib
import importlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from veyltrace_anomara.series import FloatArray
from veyltrace_anomara.settings import TSFM_MODEL_NAME, TsfmConfig
from veyltrace_core.config import data_path
from veyltrace_core.errors import ConfigError

__all__ = ["MODELS_PACKAGE", "QUANTILE_LEVELS", "Forecaster", "TsfmModel", "load_model", "weights_digest"]

#: Package holding one module per model (03-anomara §3.9).
MODELS_PACKAGE = "veyltrace_anomara.tsfm"
#: The forecast quantiles the score uses, in row order of `Forecaster.quantiles` (03-anomara §3.9).
QUANTILE_LEVELS = (0.1, 0.5, 0.9)
_CHUNK = 1 << 20


class Forecaster(Protocol):
    """A loaded model: quantile forecasts of one grid series."""

    def quantiles(self, context: FloatArray, horizon: int) -> FloatArray:
        """Forecast `horizon` grid steps after `context` (NaN = unobserved bucket).

        Returns a (3, horizon) float64 array: the q10, q50 and q90 rows of `QUANTILE_LEVELS`.
        """
        ...


@dataclass(frozen=True)
class TsfmModel:
    """One registered model: its `tsfm.model` name and a loader from the local weights path."""

    name: str
    load: Callable[[Path], Forecaster]


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def weights_digest(path: Path) -> str:
    """`tsfm.weights_sha256` of a weights file or folder.

    A file: the SHA-256 of its bytes. A folder: the SHA-256 of one line `<relative posix path>\\0
    <file sha256>\\n` per regular file under it, in code-point order of the paths, so the digest
    does not depend on directory listing order. Print it with
    `uv run python -m veyltrace_anomara.tsfm.digest <path>`.
    """
    if path.is_file():
        return _file_sha256(path)
    if not path.is_dir():
        msg = f"tsfm weights path {str(path)!r} is neither a file nor a folder"
        raise ConfigError(msg)
    files = sorted((p.relative_to(path).as_posix(), p) for p in path.rglob("*") if p.is_file())
    digest = hashlib.sha256()
    for rel, file in files:
        digest.update(f"{rel}\0{_file_sha256(file)}\n".encode())
    return digest.hexdigest()


def _model(name: str) -> TsfmModel:
    """The `MODEL` of `veyltrace_anomara.tsfm.<name with _ for ->`; ConfigError if there is none."""
    if not TSFM_MODEL_NAME.match(name):
        msg = f"tsfm.model {name!r} is not a lower-case model name"
        raise ConfigError(msg)
    module_name = f"{MODELS_PACKAGE}.{name.replace('-', '_')}"
    try:
        # A computed name, so the AST isolation scan cannot follow it; TSFM_MODEL_NAME limits it to a
        # module under veyltrace_anomara.tsfm, which the scan covers as part of this package.
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        if exc.name != module_name:
            raise
        msg = f"tsfm.model names {name!r}, but no such model module is installed ({module_name})"
        raise ConfigError(msg) from exc
    model: object = getattr(module, "MODEL", None)
    if not isinstance(model, TsfmModel) or model.name != name:
        msg = f"{module_name}.MODEL must be a TsfmModel named {name!r}"
        raise ConfigError(msg)
    return model


def load_model(cfg: TsfmConfig) -> Forecaster:
    """Check the pinned weights and load the configured model (only when `tsfm.enabled`)."""
    if not cfg.enabled or cfg.weights_path is None or cfg.weights_sha256 is None:
        msg = "load_model needs tsfm.enabled with weights_path and weights_sha256"
        raise ConfigError(msg)
    model = _model(cfg.model)
    path = data_path(cfg.weights_path)
    if not path.exists():
        msg = f"tsfm.weights_path {cfg.weights_path!r} ({path}) does not exist (weights are never downloaded)"
        raise ConfigError(msg)
    found = weights_digest(path)
    if found != cfg.weights_sha256:
        msg = f"tsfm.weights_sha256 is {cfg.weights_sha256}, but {cfg.weights_path!r} hashes to {found}"
        raise ConfigError(msg)
    return model.load(path)
