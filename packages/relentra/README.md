# veyltrace-relentra

Engine 8 of Veyltrace: a local-LLM investigator that reads the hypothesis slate and evidence cards and **proposes** extra candidates and predicate checks. It never decides; FaultLoom re-evaluates every check for every candidate and Causentra sets the verdict.

- Spec: [docs/engines/08-relentra.md](../../docs/engines/08-relentra.md)
- Modes: `brief` (default, one call plus at most one repair), `investigate` (pick → probe → emit tool loop, ablation arm; `relentra.mode: investigate`), agent-only baseline (bench only, scored from brief proposals)
- Output: `proposals.json`, `agent_trace.jsonl` (hash chain), cassette entries for replay
- Default model: Qwen3.5-9B Q4_K_M (Qwen3.5-4B fallback), GGUF SHA-256 pinned in `config/llm.yaml`

```sh
uv run veyltrace diagnose --dataset synth --case synth-01 --ai record   # needs a local model
uv run veyltrace diagnose --dataset synth --case synth-01 --ai replay   # from the cassette
uv run veyltrace diagnose --dataset synth --case synth-01 --ai record --set relentra.mode=investigate
uv run python scripts/check.py --package relentra
```

With `--ai off` this engine is skipped and writes nothing.

**Status (v1.0.0).** `brief` mode is built and produced the recorded runs of the frozen results (`results-v1`). `investigate` mode was built after `results-code-v1` (#679): a code-owned state machine (`investigate.py`, per-turn schemas in `turns.py`) over seven read-only tools (`tools.py`: `compare_windows`, `neighbors`, `timeline`, `top_templates`, `trace_paths`, `evidence`; `sql.py`: one SELECT over the run's own artifacts in a locked in-memory DuckDB), with turn, token, recorded-time and context budgets (`config/relentra.yaml` `investigate.*`, a subtree that enters `config.lock.json` only when `mode = investigate`, so default runs keep the config hash of the frozen results). It is tested only with FakeProvider cassettes; its experiments (`re2-oracle-investigate-v1`, `re2-oracle-rq3-investigate-v1`) are not run, so no reported number comes from it. With AI on and Relentra disabled or an empty slate, Relentra writes `status = skipped`, `model = null`, a zero budget and an empty `agent_trace.jsonl`.
A provider error or an unusable reply gives `status = failed` with no proposals, and the run goes on as with AI off on the same evidence.
