# Two AI arms cut for the LLM budget are run after v1.0 and reported as an addition

- **Status:** Proposed
- **Date:** 2026-12-29
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead
- **Consulted:** none (Reason lane: bench results, register, docs and paper text)
- **Issue / CCR:** #700 (part of #699)
- **Supersedes:** none; it applies the "v1.2" clause of [20261121-ak-r16-cut-list](20261121-ak-r16-cut-list.md) (addendum of 25 Nov) to two of its experiments · **Superseded by:** none

## Context

On 25 November the lead cut every AI arm that needed new model runs, only for the LLM budget. That addendum says a cut arm can run later from its pre-registered YAML at `results-code-v1`, reported as a post-v1.0 addition. A Colab GPU became available on 28 December.

## Decision drivers

- The frozen code, YAMLs, seeds and model must not change.
- `results-v1` and v1.0.0 must stay as published.
- A reader must see that these results came later, and on another machine.

## Considered options

1. **Run at `results-code-v1` and commit as an addition.** What the cut list foresaw.
2. **Wait for `results-v2`.** The engines will then differ from v1.0, so the arms could not be compared with the committed RQ2 result on RE2.
3. **Leave them cut.**

## Decision

We choose **option 1** for `re3-oracle-rq2-v1` and `nezha-oracle-brief-v1`. Both are exploratory: the confirmatory RQ2 family is RE2 only (04 §2). Their entries leave `bench/results/not_run.yaml`. Every other cut stays "not run".

| | |
|---|---|
| Code | `9e553e1c` (`results-code-v1`), clean checkout, `bench run --table` |
| Model | `qwen3.5:9b`, GGUF `02d45dc1…`, Ollama 0.40.16, fully on the GPU |
| Host | Google Colab: Tesla T4, 2 vCPU Intel Xeon 2.00 GHz, Linux, `OPENBLAS_CORETYPE=Haswell` |
| When | 28 December 18:07 UTC to 29 December 04:20 UTC, one session |

**Known before the runs:** the RE2 RQ2 result (`veyltrace:brief` within ±0.03 AC@1 of `veyltrace:off` on every system) and the AI-off results on RE3 and Nezha. The two arms were chosen for size, not for an expected outcome.

**Discarded attempts, never scored:** a first Colab session on 28 December recorded 239 RE3 runs while the model server was half installed. The three we opened held no model answer, and the rest were saved too fast to hold one, so the session was stopped and none is used. Short trial runs on a few RE3 and Nezha cases that tested the notebook were discarded too. From then on the notebook checked for a real model answer before the first case.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Wait for `results-v2` | one new result set | mixes an engine change with the new datasets | answers another question |
| Leave them cut | no work | RQ2 stays limited to RE2 although the runs now cost little | the reason for the cut is gone |

## Consequences

- **Positive:** RQ2 covers three benchmarks. The `veyltrace:off` rows rank every case exactly as the committed v1 rows do (90 of 90 on RE3, 101 of 101 on Nezha), from another CPU and operating system.
- **Negative / costs:**
  - Cost columns (`wall_ms`, `peak_rss_mb`) of these two experiments are from Colab, not the recording host. Do not compare them with other experiments; RQ5 does not use them.
  - A T4 answers faster than the recording host, so fewer calls can hit the 240 s limit. None did here; the 39 incomplete answers (of 558 runs) reached the output token limit.
  - Nezha: 5 cases are rejected at ingest, as in `nezha-oracle-rq1-v1` (#514). In 3 more the verdict is `NO_FAULT`, the model is never asked, and bench marks the AI rows `rejected` (#701). All count as misses in both arms.
- **Follow-ups:** #701. The recordings stay private, like those of 04 §12 (28 November).

## Confirmation

`veyltrace bench tables --check` reports 0 differ, `bench/tests/test_not_run_register.py` pins the shorter register, and in the regenerated tables only rows of these two experiments change.

## Evidence

- `bench/results/re3-oracle-rq2-v1/` and `bench/results/nezha-oracle-brief-v1/` (`manifest.json` names the commit).
- [20261121-ak-r16-cut-list](20261121-ak-r16-cut-list.md), addendum of 25 November; [04 §12](../04-evaluation-protocol.md).
