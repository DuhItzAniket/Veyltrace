# v1.0.0 ships the full product: the v1.1 cuts are built, a redesigned console and native apps are added, and results stay frozen

- **Status:** Accepted
- **Date:** 2026-11-29
- **Author:** Aniket Kumar (AK), drafted by the lead's agent
- **Deciders:** the lead
- **Consulted:** none; both other lane owners are in exams, and their lanes' work in #679 is done by the lead's agent with honest authorship
- **Issue / CCR:** #679
- **Supersedes:** in part, [20261123-cl-explain-scope-cuts](20261123-cl-explain-scope-cuts.md) (X-12, and X-11 tooling), [20261121-ak-r16-cut-list](20261121-ak-r16-cut-list.md) items 3 and 6 (code only), and the console, watcher and SSE cuts recorded in [20261125-cl-retrospective-post-month-plan](20261125-cl-retrospective-post-month-plan.md) §2 · **Superseded by:** none

## Context

The research results are frozen at tag `results-v1` (R-17). Every paper number comes from `bench/results/` produced at the `results-code-v1*` tags ([REPRODUCE.md](../../REPRODUCE.md) §2). The 1 Dec date forced several cuts: the MCP server, the alert watcher, the live view, the graph and timeline charts, the receipt view, Relentra's investigate mode, the lab beyond the live demo, and the VeylLab release tooling. On 29 Nov the lead decided not to tie v1.0.0 to 1 Dec. The release is held until the product those cuts describe is built, together with:

- a console people want to use;
- desktop apps that run the engine locally;
- phone apps that connect to a user's own server.

`replay` re-runs a receipt under its own locked config and never reads `config/` ([10 §3.9](../engines/10-causivra.md)), so new config keys do not break replay of recorded runs. Engine code that runs during replay must keep its default behaviour.

## Decision drivers

- No frozen number may change, and the determinism gate must stay green.
- Each built feature replaces its "cut to v1.1" text everywhere (specs, READMEs, paper) with what is built. Nothing claims more than the code does.
- A phone cannot run the engine (no Android or iOS wheels for pyarrow or duckdb), so the phone app is a client.
- The gateway gets a single-user token: no accounts, which [02 §11](../02-architecture.md) keeps out of scope.

## Considered options

1. **Ship v1.0.0 on 1 Dec as audited; everything else is v1.1.**
2. **Hold v1.0.0, build the cuts, the console and the apps; keep results frozen** (chosen).
3. **Hold v1.0.0 and also fix the result-changing bugs and re-run the benchmark.** These are #571, #514, #245, #256, #576 and #540, plus the VeylLab and investigate experiments.

## Decision

We choose **option 2**. Option 3 would invalidate the frozen results, the paper and the RQ6 replays for fixes the paper already reports as limits.

What changes, by stream (#679):

- **Gateway** ([06](../06-gateway-and-console.md)):
  - serves `console/dist` on the same origin;
  - a single-user bearer token, required for any non-loopback bind, paired by QR;
  - a Host allowlist, optional TLS, an LLM health probe and replay divergence detail;
  - `--fixtures` mode;
  - the live series and events routes, the alert watcher and protobuf OTLP;
  - the MCP server (X-12).
- **Causivra:**
  - `replay --full`;
  - narrative-only mismatch detail;
  - optional receipt signing, off by default.
- **Relentra:** investigate mode, off by default (brief stays the default). The investigate experiments are not run.
- **Observe:**
  - the `veyllab` adapter;
  - the Anomara TSFM plugin (lazy, off by default);
  - a cross-machine drift check (#256 item 3);
  - the #514 counts script.
- **Lab:**
  - the remaining faults and decoys;
  - the OTel Demo profile;
  - `lab/release.py`, the datasheet and Croissant metadata;
  - kind on the second laptop and a live smoke run (done 29 Nov, [05 §14.1](../05-fault-lab-and-dataset.md)): F01, F03, F04 and an F16 spike ran live; F09 cannot inject on Docker Desktop's WSL2 kernel (no legacy ebtables); `plans/v1-catalog.yaml` has not run live.

  Publishing the VeylLab dataset is a later decision of the lead.
- **Console:**
  - a design system (white and green palette, dark mode, responsive, WCAG AA);
  - run view sections a–i;
  - the live view;
  - a connection screen for a remote gateway.
- **Apps** (`apps/veyltrace`, Tauri 2, Rust):
  - desktop on Windows, macOS and Linux runs a bundled CPython sidecar of the gateway;
  - Android and iOS are clients.

  Windows, Linux and Android are built locally. macOS and iOS are to be built on GitHub macOS runners, unsigned; the workflow exists but has not run, so those builds are not made or tested yet.

Still out of v1.0.0 (open issues or later work, unchanged in the paper): F09 on this laptop's kernel, a live run of `plans/v1-catalog.yaml`, the macOS and iOS builds, the `otel` faults (F10), #571, #514 (fix), #245, #256 (fix), #576 (fix), #540, #448/#450 (changes every config hash), the VeylLab and investigate experiments, Mondrian conformal, the FSE'26 adapter, and the v1.2 AI arms.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| 1 | Keeps the 1 Dec date | Ships a thin console, and the archive (DOI) records the cut product | The lead prefers a complete v1.0.0 over the date |
| 3 | Fixes known limits | Changes paper numbers, breaks RQ6 replay comparisons, needs days of compute and a re-review of every number | Results are frozen by design (R-17) |

## Consequences

- **Positive:** the archived v1.0.0 is the product the paper's design sections describe. Users get installable apps and a phone view.
- **Negative / costs:**
  - The release slips past 1 Dec.
  - New code is reviewed by agents and the lead only, because the other lane owners are in exams.
  - Installers are unsigned, so macOS Gatekeeper and Windows SmartScreen warn on first start.
- **Follow-ups:**
  - Docs and paper sync (#679, S9).
  - `.github/lanes.yml` gains `apps/`.
  - Reopen #49 and #51, closed "completed" but cut, and close them again once built.

## Confirmation

The determinism gate and the full test suite pass on the integration branch. `scripts/paper_generated.py --check` resolves every `\resnum`, and the RQ tables regenerate unchanged (`veyltrace bench tables --check`). Each installer starts, shows a verdict for a synth case, and the Android app pairs with a LAN gateway on a real phone.

## Evidence

- Lead's decision in the session of 2026-11-29, recorded in #679.
- `docs/engines/10-causivra.md` §3.9: replay uses the locked config.
- The scope map behind #679: every cut and its spec section, checked against `origin/main` b3a36855.
