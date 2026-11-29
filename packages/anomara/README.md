# veyltrace-anomara (`veyltrace_anomara`)

Engine 3 of Veyltrace v2 (Observe lane). Anomara says, for every series, how far the incident window deviates from the baseline, in which direction and from when, and flags services that went silent.

- **Detectors**: `robust_z` (median with a scale floor of MAD, IQR/1.349, a per-family epsilon and 2% of |median|; persistent max; `log1p` compression), `nsigma` (RCAEval-comparable), `bocpd` (Bayesian online change-point onset), `silence`; the optional `tsfm` plugin (O-10, 03-anomara §3.9): a Chronos-Bolt-tiny residual scorer, off by default, behind the `tsfm` extra.
- **Onsets**: per-service internal and external onsets; incident onset `t_onset` = second-earliest external onset, clamped to `[t_alert − 60 s, t_alert + 300 s]`.
- **`detect_alert(telemetry)`**: first sustained entry-service SLO breach, used by core's alert step for the detected-alert protocol.

Spec: [docs/engines/03-anomara.md](../../docs/engines/03-anomara.md). Rules for agents: [AGENTS.md](AGENTS.md).

| | |
|---|---|
| Reads | `case_manifest`, `alert`, `signal_cube.{series,edges}`; `detect_alert`: `telemetry.{spans,metrics}` |
| Writes | `anomalies.parquet`, `onsets.json` |
| Config | `config/anomara.yaml` (and `causalith.entry.*` for the shared entry rule) |

## Modules

| Module | What | Spec |
|---|---|---|
| `series` | per-series arrays (`split_series`), effective step `g`, epoch-aligned grid series | 03-anomara §3.1 |
| `robust` | `robust_z` (scale floor, persistence) and `nsigma` | §3.2–3.3 |
| `bocpd` | BOCPD run-length posterior, stacked per grid, onset `t − r̂·g` | §3.4 |
| `silence` | zero-silence and absence-silence | §3.5 |
| `onsets` | onset of record, per-service onsets and `silent`, `t_onset` | §3.6–3.7 |
| `settings` | typed, validated view of `config/anomara.yaml` | §4 |
| `api` | `run(ctx)`: one `anomalies` row per series and detector, `onsets.json` | §2, §6 |
| `tsfm` | optional plugin: `Forecaster` protocol, model resolution, pinned-weights digest, the `tsfm` score; `chronos_bolt_tiny` imports torch only in `load()` | §3.9 |

Signalyth (O-02) fills `signal_cube` on synth as on every dataset, so `run` writes one `anomalies` row per series and detector, and `t_onset` is the second-earliest external onset, else the only one, clamped to `onset.clamp_s` around `t_alert`; it falls back to `t_alert` (`method = t_alert_fallback`) only when no service has an external onset. The hand-made golden case `fixtures/handmade/anomara-run/` pins the detectors and onsets on a small synth-shaped system; refresh it after review with `VEYLTRACE_UPDATE_HANDMADE=1 uv run pytest packages/anomara/tests/test_handmade.py`.

```bash
uv run python scripts/check.py --package anomara
uv run veyltrace diagnose --dataset synth --case synth-01 --ai off
```

## Optional TSFM plugin

Off by default: `config/anomara.yaml` has no `tsfm` section, so default installs never import torch and default outputs are unchanged. To run the ablation:

1. `uv sync --all-packages --extra tsfm` adds `chronos-forecasting` and `torch` (CI never installs them).
2. Put the Chronos-Bolt-tiny weights folder under `VEYLTRACE_DATA`, for example `tsfm/chronos-bolt-tiny/`. The engine downloads nothing.
3. `uv run python -m veyltrace_anomara.tsfm.digest "$VEYLTRACE_DATA/tsfm/chronos-bolt-tiny"` prints `weights_sha256`.
4. Copy `config/`, uncomment the `tsfm` block at the end of `anomara.yaml` with that digest, and set `VEYLTRACE_CONFIG_DIR` to the copy.

Each series then gets a `tsfm` row in `anomalies`; onsets are unchanged. `tests/test_tsfm.py` uses a fake model. Its real-model two-run test runs only with the extra installed and `VEYLTRACE_TSFM_WEIGHTS=tsfm/chronos-bolt-tiny`.
