# nezha-collection-start: where Nezha's log and trace collection starts (#514)

Output of `uv run python -m veyltrace_stats.nezha_collection --regenerate --workers 3`
(`bench/stats/veyltrace_stats/nezha_collection.py`, commit `7bc264e1`, clean tree), on the
recording host, 29 Nov 2026. It counts, per case, what #514 finding 1 describes: Signalyth
zero-fills count series from the start of the data, Nezha's logs and traces start about 1.5 min
before each fault while its metrics cover the whole slice, so the start of log and trace collection
scores as an anomaly. The lead decided on #514 to report `nezha-oracle-rq1-v1` with this limit, and
that its numbers come only from a committed source: this folder.

Runs: the `veyltrace:off` run of each of the 101 cases of the committed `nezha-oracle-rq1-v1`
manifest (oracle protocol, AI off). The experiment's run directories were no longer on disk, so
the script ran steps infralume to anomara again from `${VEYLTRACE_DATA}` with the experiment's own
overrides; every case read the same raw files as the frozen run (its `case_manifest.inputs` hash
equals the manifest's `inputs_sha256`), and the engines are frozen at `results-v1`. The config
those steps read is checked too: `--regenerate` now first resolves `config/` as committed at the
manifest's `code.commit` (it hashes to the manifest's `veyltrace:off` `config_sha256` for both
datasets) and stops with exit 1 unless the `core`, `infralume`, `signalyth`, `anomara` and
`causalith` sections of the current `config/` hash the same. The recorded rows were written before
this check existed; it passes on the v1.0.0 work tree, whose config differs from the frozen one only in
sections these steps do not read (`causivra`, `relentra`) and in a commented-out block of
`anomara.yaml`, which changes no key. Outcomes match
`per_case.csv`: 96 `ok`, 5 `rejected` (`empty_window`, #514 finding 2). This is not bench output:
no experiment YAML, no `summary.json`.

| File | Content |
|---|---|
| `nezha-oracle-rq1-v1.csv` | one row per case; columns in the script's docstring (`robust_z` rows above threshold per source and signal, `silence` rows, the onset method, where each source starts and the first log onset, in seconds relative to `t_alert`) |
| `nezha-oracle-rq1-v1.json` | per-dataset totals and medians, and the commit that produced the rows |

Per dataset, over the cases that ran (from the `.json`):

| | cases run | `tmpl:*` log series | `log_rate` | trace `rps` | metric series | cases with no metric anomaly | `t_onset` = `t_alert` | cases with a `silence` row |
|---|---|---|---|---|---|---|---|---|
| nezha-ob | 55 of 56 | 2,275 | 539 | 449 | 30 | 51 | 47 | 4 |
| nezha-tt | 41 of 45 | 1,554 | 590 | 377 | 227 | 33 | 16 | 21 |

Median per case: 53 (OB) and 59 (TT) anomalous log series, 8 and 11 trace series, 0 metric series.
