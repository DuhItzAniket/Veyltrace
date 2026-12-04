# bench/stats (`veyltrace_stats`)

The statistics of [04 §8](../../docs/04-evaluation-protocol.md) (task O-14, **Observe lane**): `cluster.cluster_bootstrap`, `cluster.stratified_cluster_bootstrap` (pooled rows: clusters resampled within each system), `cluster.sign_flip_test`, `exact.mcnemar_exact`, `exact.holm`, `exact.clopper_pearson` (exact binomial interval for proportions without clusters: H2b, H2c, replay rates).
Shipped in the `veyltrace_bench` wheel (`stats/veyltrace_stats` in `bench/pyproject.toml`), as `decoys/` is.

`nezha_collection` (#514, lead decision "report with the limit"): per-case counts of the Nezha collection-start effect (anomalous log, trace and metric series, `t_onset` falling back to `t_alert`, `silence` rows, where each source starts) for the `veyltrace:off` runs of `nezha-oracle-rq1-v1`. It reads the experiment's run directories (`--runs-root`) or, with `--regenerate`, runs steps infralume to anomara again from `${VEYLTRACE_DATA}` (each case must match the manifest's `inputs_sha256`), and writes `bench/results/nezha-collection-start/nezha-oracle-rq1-v1.csv` plus a `.json` summary. Without the data it says so and exits 3.

```bash
uv run python -m veyltrace_stats.nezha_collection --regenerate --workers 4
```
