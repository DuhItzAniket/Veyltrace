# Annapurna S (`as`)

> Lane: Observe · GitHub: `@anu-082006` · Last updated: 2026-12-04

This laptop is the **Observe development machine**. It is the only macOS arm64 machine on the team, which matters for golden fixtures (see "macOS arm64 notes"). It runs no R-16 experiment and no local LLM.

## Closing note (2026-12-04)

Annapurna left the project on 4 Dec 2026. From that day every Observe item belongs to the lead (Aniket, `@DuhItzAniket`). The index of the handover is [#689](https://github.com/DuhItzAniket/Veyltrace/issues/689); each open issue carries a comment titled "Handover to the lead" with the state, the recommended option, the files, the proving test and the frozen-results risk.

### What the Observe lane built

These pieces were built in the Observe lane. Part of the engine code was written by the lead while covering the lane (for example #85, #165, #181 and #184); `git log` gives the authorship of each file.

| Piece | Where | Tasks |
|---|---|---|
| Infralume (ingest, leakage scrubbing, cache) | `packages/infralume` | O-01, O-09 |
| Adapters and fetchers: `rcaeval` (RE1–RE3, Hugging Face and Zenodo layouts), `nezha`, `otlp_live`, the OTLP → canonical converter | `packages/infralume/.../adapters`, `fetch`, `otlp.py` | O-01, O-07, O-08 |
| Signalyth (metric, trace and log series, edges, critical path, Drain3 templates) | `packages/signalyth` | O-02, O-03 |
| Anomara (`robust_z`, `nsigma`, `bocpd`, `silence`, onsets, `detect_alert`) | `packages/anomara` | O-04 |
| Causync (clock offsets, tolerance, change timeline, proximity, peer contrast) | `packages/causync` | O-06 |
| Causalith (graph, entry rule, k-best paths, the restricted CI test) | `packages/causalith` | O-05 |
| RCAEval-C decoy generator and its 18 grid configs | `bench/decoys/`, `bench/experiments/rcaevalc-*` | O-13 |
| Statistics: cluster and stratified cluster bootstrap, sign-flip test, exact McNemar, Holm, Clopper–Pearson | `bench/stats/` | O-14 |
| Performance script and the committed runs | `scripts/observe/perf_check.py`, `bench/results/perf-o11/` | O-11 |
| Engine specs 01–05 and the paper's Observe sections (§3.1, §5.4, §5.5) | `docs/engines/0[1-5]-*.md`, `paper/sections/observe-*` | O-12 |

Cut from this lane's v1.0 work: the Anomara TSFM plugin (O-10) and the `veyllab` adapter ([ADR 20261124-as-observe-cuts-v1-1](../adr/20261124-as-observe-cuts-v1-1.md)). The lead later built both for v1.0.0 (#679, commits `0863a2dd` and `427b3631`); the TSFM plugin is off by default and not evaluated. The FSE'26 TrainTicket adapter stays cut ([ADR 20261121-ak-r16-cut-list](../adr/20261121-ak-r16-cut-list.md), 07 §1.1 cut item 2).

### Open items and their owner

All six are assigned to `@DuhItzAniket` as of 4 Dec 2026.

| Issue | What | State on 4 Dec | Open PR |
|---|---|---|---|
| #256 | Anomara scores differ in the last digits across machines | cause found: the platform C library's `exp`, `log`, `log1p`, `lgamma`; an opt-in portable path exists, off by default, not wired to a config key | #688 (draft) |
| #448 | Nezha slice half window and clip rule as config keys | the keys are optional and absent from `config/infralume.yaml`, so the frozen config lock is untouched | #450 |
| #571 | `detect_alert` cannot alert when traced entry services are sparse (all of RE2-TT, all of Nezha) | diagnosed, not fixed | none |
| #514 | On Nezha, anomalies mark where log and trace collection starts | diagnosed, stated as a limit in the paper, not fixed | none |
| #245 | Effective step coarsens near-constant series | measured on cpu-fault cases only, not fixed; needs a ceiling key next to `grid.min_metric_step_s`, not that key | none |
| #540 | RE2-TT is 3 to 5 times over the 30 s budget on the slowest laptop | measured and profiled, no code | none |

All rows marked *to fill* further down were never filled and will not be.

### macOS arm64: what the lead needs to know

- **This was the only macOS arm64 machine on the team, and the only one that reproduced #256.** After today nobody can reproduce it by hand. The evidence is on the branch of draft PR #688 (`observe/256-exact-order`, kept even if the draft is closed), not yet on `main`: `packages/anomara/tests/repro_256.py` (the diagnosis), and `tests/integration/test_observe_anomara_portable.py`, which holds the SHA-256 of `synth-01`'s scores on the portable path as this Mac computed them.
- **Linux and Windows agree with that digest**: CI on #688 (Linux x64) and the lead's laptop (Windows x64), both on 4 Dec.
- **On the default path the machines still differ**: 94 of 408 `anomalies` rows on `synth-01`, almost all `bocpd`. Goldens must not be regenerated on an arm64 Mac while the default path is in use.
- `uv run veyltrace bench tables --check` exits 0 here on `main` (119 files); `scripts/check.py --determinism` passes here.
- Python 3.12.16 here against 3.12.13 on the recording host; no test has depended on it.

### Data on this laptop

Nothing here exists only on this laptop, and nothing needs to be copied before it leaves.

| What | Size | How to get it again |
|---|---|---|
| Nezha, all 101 cases (`~/veyltrace-data/nezha`) | 3.1 GB | `uv run veyltrace data fetch nezha` (pinned commit `d8140101`, every file verified) |
| RE2, the three development cases only (`~/veyltrace-data/rcaeval`) | 38 MB | `uv run veyltrace data fetch rcaeval --suite re2-ob --cases 1` (and `re2-ss`, `re2-tt`) |
| Infralume's conversion cache and the private indexes | 39 MB | rebuilt on first use |
| Session scratch: the bug-bash run directories behind #514 and two scratch data roots | under 1 GB | temporary files; #514's handover comment says how to reproduce the counts |

The full RE2 and RE3 downloads were never on this machine (disk). No data, cache or run directory was ever committed from it. The one file on `main` that this machine produced is `bench/results/perf-o11/m4-arm64.csv`; the digest named above is on the #688 branch.

## Laptop

| Item | Value |
|---|---|
| Model | Apple MacBook Air (`Mac16,12`) |
| CPU | Apple M4, 10 cores (4 performance and 6 efficiency) |
| RAM | 16 GB |
| GPU / VRAM | integrated (Apple M4, unified memory); no discrete GPU |
| Free disk | 8.5 GB of 228 GB (2026-11-24, with RE2 dev cases 3 of 270 and all of Nezha fetched) |
| macOS | `sw_vers`: macOS 15.5, build 24F74 (the template's Windows, WSL and `.wslconfig` rows do not apply) |
| Docker Desktop | `docker --version`: Docker version 29.3.1, build c2be9cc; `docker info` memory not captured |
| `sch_netem` loads in WSL | not applicable (no lab collection on this laptop) |

Disk is the limit on this machine: 8.5 GB free. A full RE2 fetch (3.44 GB on Hugging Face, plus the conversion cache) fits only just, so this laptop works on the three RE2 development cases and Nezha, and full-RE2 measurements come from the other laptops.

## Toolchain versions

Captured 2026-11-24.

| Tool | Command | Output |
|---|---|---|
| Git | `git --version` | git version 2.39.5 (Apple Git-154) (`core.autocrlf` is `input`) |
| GitHub CLI | `gh --version` | gh version 2.103.2 (2026-10-23) |
| uv | `uv --version` | uv 0.13.8 (Homebrew 2026-11-12 aarch64-apple-darwin) |
| Python | `uv run --no-project --python 3.12 python --version` | Python 3.12.16 |
| Node | `node --version` | v26.5.0 |
| pnpm | `pnpm --version` | not installed (no console work on this laptop) |
| kind | `kind version` | not installed (no lab on this laptop) |
| kubectl | `kubectl version --client` | Client Version: v1.35.3 |
| Helm | `helm version --short` | not installed |
| Ollama | `ollama --version` | not installed |
| llama.cpp | `llama-cli --version` | not installed |

## macOS arm64 notes

- **Golden fixtures are not regenerated here (#256).** Anomara's `bocpd` and `robust_z` scores differ in the last digits between this machine and the one that produced the committed goldens (on `synth-01`, 62 of 284 `anomalies` rows on 24 Nov; 94 of 408 on 4 Dec, after the fixture grew). The golden comparison is tolerant, so every gate passes here; but `--update-golden` on this laptop would write those differences into the fixtures. PRs from this lane that need new goldens ask the lead to regenerate them (#450 planned to, then made its keys optional and needed none).
- **Python differs in the patch version** from the recording host (3.12.16 here, 3.12.13 there). No test has depended on it.
- **Gates run with `VEYLTRACE_DATA` unset**, so `real_data` tests skip; real-data checks use a scratch data root.
- **Pipeline speed and memory on this machine** (AI off, one case per RE2 system, warm conversion cache; from #36, 23 Nov, `main` at `9e553e1c`, measured with `scripts/observe/perf_check.py`): RE2-OB 9.2 s and 1,001 MiB peak RSS, RE2-SS 5.4 s and 395 MiB, RE2-TT 18.0 s and 1,740 MiB. One case per system is not a p95.

## Local LLM benchmark

**Not run: no local LLM on this laptop.** Ollama and llama.cpp are not installed, and the Observe lane's engines never call a model (AGENTS.md §4, Never 3). The AI arms are recorded on the recording host ([ak.md](ak.md)).

**Proposed default model for this laptop:** none.

## AI coding agent

| Item | Value |
|---|---|
| Tool | Claude Code (Claude desktop app, Code tab) |
| Version and model | *to fill* |
| Plan and limits | *to fill* |
| Load check passed ([09 §3](../09-ai-agent-playbook.md#3-per-tool-setup)) | yes (`CLAUDE.md` → `AGENTS.md` loaded in every session) |
| Skills load from `.agents/skills` or `.claude/skills` | yes (`.claude/skills`: start-issue, open-pr, contract-change-request, determinism-check) |
| Personal MCP servers | *to fill* |

## Availability

| Item | Value |
|---|---|
| Time zone | IST (UTC+5:30) |
| Usual working hours | *to fill* |
| Focused hours per week (*estimate*) | *to fill* |
| Unavailable dates (31 Oct – 1 Dec) | *to fill* |
| Laptop free for overnight runs | no: 8.5 GB free disk and 3 of 270 RE2 cases; not used for R-16 |
