# Console test fixtures

Gateway responses captured verbatim (Python `urllib`) from a local gateway (`uv run python -m veyltrace_gateway --port 8107`, with a temporary config dir) on top of commit `8ca41984`, after runs of the `synth` cases. Served to the views by the fetch stub in `src/test/gateway.tsx`; not formatted by Prettier, so they stay byte-identical to the API output.

| Folder | Run | AI | Verdict status |
|---|---|---|---|
| `synth-confirmed/` | `30900e236dd01848` (case `067c1ba0c360`) | off | `CONFIRMED` |
| `synth-inconclusive/` | `2d511414f8fd9d70` (case `0ad66f75c9ac`) | off | `INCONCLUSIVE` |
| `synth-no-fault/` | `6b03f0a625e826b4` (case `3263e227fcbe`) | off | `NO_FAULT` |
| `synth-ai-record/` | `a41680d661a8bac0` (case `59e0d31bcc42`, synth-01) | record, `fake` provider | `CONFIRMED` |

Each folder holds `GET /runs/{run_id}` (`status.json`), `/verdict`, `/card`, `/alert`, `/graph`, `/onsets`, `/changes`, `/receipt`, `/run-manifest` and `/config-lock`. `synth-confirmed/` and `synth-ai-record/` also hold `evidence.json` (`/evidence?limit=1000`, every atom) and the series the timeline asks for (`series-<service>-<signal>.json`, `/series?service=&signal=`); `synth-confirmed/case.json` is `GET /cases/synth/067c1ba0c360`. `cases-synth.json` and `runs-synth.json` are the case-list routes; `datasets.json` and `health.json` are kept from the earlier capture (the local data root lists more datasets than `synth`); `health.json`'s `version` was set to `1.0.0` by hand when the gateway took the release version (#679).

**`synth-ai-record/` is not model output.** It is a real pipeline run in AI mode `record`, but the LLM was the project's scripted `FakeProvider` (`veyltrace_llm.fake`, the test provider of 08 §7): its one `relentra.brief` reply proposes `checkout` (cpu) with three claims and `recommend` (config) with two, and each rationale says it is a scripted fixture reply. Everything after that reply is the engines' own output: FaultLoom's claim_check atoms (25, one per claim and claim-pass candidate), Causentra's decision (`P0caab5d2` accepted, `Pfba1a91d` rejected `claim_false`), the template card after one failed narration call, the agent trace with its hash chain, and the receipt. `proposals.json`, `agent-trace.json` and `replay.json` are only in this folder; `replay.json` is `GET /runs/{run_id}/replay` after `POST` (exit 0, `ok`, 12 checks). It was captured before the replay report gained `verdict_hash`, `card_hash`, `agent_trace_head` and `card_diff` (s1-gateway, #679); those four were added afterwards from this folder's `receipt.json` (`expected` and `actual` both the receipt's hash, since every check passed and exit 0 means each hash reproduced) and `card_diff` null (equal card hashes), so the file matches the current `ReplayReport` shape. No real model run exists on the capture machine, so the AI-on fixture is this scripted one.

Regenerate by re-running the cases (the AI-on run with a script that swaps `veyltrace_llm.client.provider_for` for a scripted `FakeProvider` and calls `run_case(..., "record")`) and repeating the requests; run ids change when config or code change, so recapture every folder together.
