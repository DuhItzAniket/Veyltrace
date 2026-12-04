"""Reproduction for #256: which operations make Anomara's scores differ between machines.

Not a test (pytest collects `test_*.py` only). Run it from the repository root:

    VEYLTRACE_DATA=<scratch dir> uv run python packages/anomara/tests/repro_256.py

It runs `synth-01` through the pipeline several times on this machine and compares
`anomalies.parquet` with the committed golden (`packages/anomara/fixtures/synth-01`):

- as the code is (this machine's libm behind `math.*` and numpy's `exp`, `log`, `log1p`, `logaddexp`);
- with every such call in `bocpd.py`, `robust.py` and `silence.py` replaced by a correctly rounded
  one (computed with `decimal` at 50 digits, then rounded to the nearest double);
- with one function at a time replaced, to see which of them matter.

While the replaced functions run, it also counts the elements on which this machine's own result
is not the correctly rounded double. Slow by design (about a minute per variant)."""

from __future__ import annotations

import collections
import decimal
import hashlib
import math
import platform
import struct
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow.parquet as pq

CTX = decimal.Context(prec=50)
MISS: collections.Counter[str] = collections.Counter()
SEEN: collections.Counter[str] = collections.Counter()


def _cr(fn: str, x: float, y: float = 0.0) -> float:
    """The correctly rounded double of fn(x) (or fn(x, y)); special values as IEEE gives them."""
    if math.isnan(x) or math.isnan(y):
        return math.nan
    d = decimal.Decimal
    if fn == "exp":
        return 0.0 if x == -math.inf else math.inf if x == math.inf else float(CTX.exp(d(x)))
    if fn == "log":
        return -math.inf if x == 0.0 else math.inf if x == math.inf else float(CTX.ln(d(x)))
    if fn == "log1p":
        return x if x == 0.0 or x == math.inf else float(CTX.ln(CTX.add(d(1), d(x))))
    if fn == "logaddexp":
        if x == -math.inf:
            return y
        if y == -math.inf:
            return x
        hi, lo = max(x, y), min(x, y)
        return float(CTX.add(d(hi), CTX.ln(CTX.add(d(1), CTX.exp(CTX.subtract(d(lo), d(hi)))))))
    raise ValueError(fn)


def _wrap(fn: str, native: Any, replace: bool) -> Any:
    """A numpy-or-scalar function that counts where `native` is not correctly rounded and returns
    the correctly rounded result when `replace` is set, else the native one."""
    vec = np.frompyfunc(lambda *a: _cr(fn, *a), 2 if fn == "logaddexp" else 1, 1)

    def call(*args: Any) -> Any:
        mine = native(*args)
        exact = vec(*args)
        exact = float(exact) if np.ndim(exact) == 0 else np.asarray(exact, dtype=np.float64)
        a, b = np.atleast_1d(np.asarray(mine, np.float64)), np.atleast_1d(np.asarray(exact, np.float64))
        SEEN[fn] += a.size
        MISS[fn] += int(np.sum(a.view(np.int64) != b.view(np.int64)) - np.sum(np.isnan(a) & np.isnan(b)))
        return exact if replace else mine

    return call


class _Proxy:
    """A module stand-in: the named functions are replaced, everything else is the real module."""

    def __init__(self, real: Any, swaps: dict[str, Any]) -> None:
        self._real, self._swaps = real, swaps

    def __getattr__(self, name: str) -> Any:
        return self._swaps[name] if name in self._swaps else getattr(self._real, name)


def run(replace: frozenset[str], runs_root: Path) -> list[dict[str, Any]]:
    """`anomalies` rows of synth-01 with the functions in `replace` correctly rounded."""
    from veyltrace_anomara import bocpd, robust, silence
    from veyltrace_core.pipeline import run_case

    MISS.clear()
    SEEN.clear()
    np_swaps = {f: _wrap(f, getattr(np, f), f in replace) for f in ("exp", "log", "log1p", "logaddexp")}
    math_swaps = {"log1p": _wrap("log1p", math.log1p, "log1p" in replace)}
    saved = [(m, m.np if hasattr(m, "np") else None, m.math) for m in (bocpd, robust, silence)]
    try:
        bocpd.np = _Proxy(np, np_swaps)  # type: ignore[attr-defined]
        for m in (bocpd, robust, silence):
            m.math = _Proxy(math, math_swaps)  # type: ignore[attr-defined]
        summary = run_case("synth", "synth-01", "off", runs_root=runs_root)
    finally:
        for m, real_np, real_math in saved:
            if real_np is not None:
                m.np = real_np  # type: ignore[attr-defined]
            m.math = real_math  # type: ignore[attr-defined]
    assert summary.outcome == "ok", summary
    return pq.read_table(summary.run_dir / "anomalies.parquet").to_pylist()


def _bits(v: float) -> int:
    return struct.unpack("<q", struct.pack("<d", v))[0]


def diff(rows: list[dict[str, Any]], golden: dict[tuple[str, str], dict[str, Any]]) -> dict[str, int]:
    out: collections.Counter[str] = collections.Counter()
    for r in rows:
        g = golden[(r["series_id"], r["detector"])]
        bad = [f for f in ("score", "score_norm") if _bits(r[f]) != _bits(g[f])]
        if bad or any(r[f] != g[f] for f in ("onset_ns", "direction", "above_threshold")):
            out["rows"] += 1
        for f in bad:
            out[f"{r['detector']}.{f}"] += 1
    return dict(sorted(out.items()))


def digest(rows: list[dict[str, Any]]) -> str:
    """SHA-256 over (series_id, detector, score bits, score_norm bits), sorted: a machine can
    compare this without comparing Parquet bytes."""
    h = hashlib.sha256()
    for r in sorted(rows, key=lambda r: (r["series_id"], r["detector"])):
        h.update(f"{r['series_id']}|{r['detector']}|{_bits(r['score'])}|{_bits(r['score_norm'])}\n".encode())
    return h.hexdigest()


def main() -> int:
    from veyltrace_core import cli

    cli.main(["data", "fetch", "synth"])
    fixture = Path(__file__).resolve().parents[1] / "fixtures" / "synth-01" / "anomalies.parquet"
    golden = {(r["series_id"], r["detector"]): r for r in pq.read_table(fixture).to_pylist()}
    print(f"machine: {platform.platform()}, numpy {np.__version__}, python {platform.python_version()}")
    print(f"golden rows: {len(golden)}, digest {digest(list(golden.values()))}")
    variants = [
        ("as the code is", frozenset[str]()),
        ("all four correctly rounded", frozenset({"exp", "log", "log1p", "logaddexp"})),
    ]
    variants += [
        (f"only {f} correctly rounded", frozenset({f})) for f in ("exp", "log", "log1p", "logaddexp")
    ]
    only = set(sys.argv[1:])
    with tempfile.TemporaryDirectory(prefix="veyltrace-256-") as tmp:
        for i, (name, replace) in enumerate(variants):
            if only and str(i) not in only:
                continue
            rows = run(replace, Path(tmp) / f"v{i}")
            print(f"\n[{i}] {name}: digest {digest(rows)}")
            print(f"    differs from the golden: {diff(rows, golden) or 'nothing'}")
            print("    this machine's result is not the correctly rounded double on: "
                  + ", ".join(f"{f} {MISS[f]} of {SEEN[f]}" for f in sorted(SEEN)))  # fmt: skip
    return 0


if __name__ == "__main__":
    sys.exit(main())
