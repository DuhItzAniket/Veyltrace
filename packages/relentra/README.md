# veyltrace-relentra

Engine 8 of Veyltrace: a local-LLM investigator that reads the hypothesis slate and evidence cards and **proposes** extra candidates and predicate checks. It never decides; FaultLoom re-evaluates every check for every candidate and Causentra sets the verdict.

- Spec: [docs/engines/08-relentra.md](../../docs/engines/08-relentra.md)
- Mode: `brief` (`brief.py`, the default and the only built mode): one constrained call against a per-case JSON schema, at most one repair call, then salvage of the valid claims, with structural budgets.
- Output: `proposals.json`, `agent_trace.jsonl` (hash chain), cassette entries for replay
- Default model: Qwen3.5-9B Q4_K_M (Qwen3.5-4B fallback), GGUF SHA-256 pinned in `config/llm.yaml`
- Not in this release: `investigate` mode (the tool-loop ablation arm), cut as item 3 of [07 §1.1](../../docs/07-roadmap.md#11-cut-list-if-a-milestone-slips-by--1-day); with `mode = investigate` the stub (`stub.py`) writes `status = skipped` outputs and calls no model (08 §3.3).
- The agent-only baseline is not part of this package: bench scores the proposals of a `brief` run as a ranking without the verifier (`bench/src/veyltrace_bench/agent_only.py`, 08 §3.9).

```sh
uv run veyltrace diagnose --dataset synth --case synth-01 --ai record   # needs a local model
uv run veyltrace diagnose --dataset synth --case synth-01 --ai replay   # from the cassette
uv run python scripts/check.py --package relentra
```

With `--ai off` this engine is skipped and writes nothing.
With AI on, `api.run` calls `brief` mode when `relentra.enabled` is true, `mode = brief` and the slate has candidates; otherwise `stub.py` writes `proposals.json` with `status = skipped`, `model = null` and a zero budget, and an empty `agent_trace.jsonl`, and the step's notes say why.
A provider error or an unusable reply gives `status = failed` with no proposals, and the run goes on as with AI off on the same evidence.
