# The lab fault catalog is completed in code, without a cluster, and checked live later

- **Status:** Proposed
- **Date:** 2026-11-29
- **Author:** Aniket Kumar (ak)
- **Deciders:** the lead
- **Consulted:** none (the Explain lane owner is unavailable; cross-lane edits are approved for #679)
- **Issue / CCR:** #679 (no contract change: `extra_roots_json` and `decoy_changes_json` already exist in [03 §13.1](../03-contracts.md#131-answer_key--key-case_id))
- **Supersedes:** none · **Superseded by:** none

## Context

[05 §6](../05-fault-lab-and-dataset.md#6-fault-catalog) lists F01–F16, but `lab/vlab/faults.py` built only F01, F02, F04–F08, F11 (CPU cut), F13 (network delay) and F14. F03, F09, F12, F15, F16, the F11 and F13 variants, decoy changes ([05 §7](../05-fault-lab-and-dataset.md#7-change-events)) and two protocol steps ([05 §8.1](../05-fault-lab-and-dataset.md#81-phases): the SLI baseline check and the periodic namespace recreate) were open. v1.0.0 must ship the complete lab code. No kind cluster runs on this laptop at v1.0 (Docker Desktop was not running, kind and Helm are not installed; L-01), so nothing new can be verified live before the tag. Benchmark results are frozen at `results-v1` and use no lab capture beyond the demo ones, so lab changes cannot move a published number.

Facts that shape the choices:

- Chaos Mesh HTTPChaos has no request percentage, so the 05 §6 levels "10% / 50% abort" cannot be expressed; it is not expected to work on OB's gRPC services (05 §15 OQ-6).
- OB application services mount no volume. Only `redis-cart` has one: the emptyDir `redis-data` at `/data` in the vendored manifest.
- `kubectl set env` on the load generator is a rolling restart, which interrupts the generated load and appears as a change of `loadgenerator`.
- The X-11 nights were dealt from a seeded grid. If that grid changes, nights still to be dealt from the same seed stop being disjoint from the nights already run.

## Decision drivers

- Every new code path is testable without a cluster, and a dry run shows every command.
- Nothing invents behaviour that was never observed: anything unverified is marked "to verify at the first live run".
- Existing plans, the X-11 grid and every existing fault's injection stay byte-for-byte the same.
- Names stay neutral (05 §11): no fault, variant or tool name in image tags, env names or packaged files.

## Decision

1. **F09** is HTTPChaos `abort` on the frontend's HTTP port 8080, `target: Request`. L1 is the cart routes (`/cart*`) and L2 is every route (`*`). The levels are redefined as route coverage because the tool has no percentage. The gRPC services are not targets. `fault_class = error`, `mode = network`. The `paymentFailure`-style flag variants stay with the `otel` profile.
2. **F03** is IOChaos `latency` (100 ms / 500 ms, `percent: 100`, all methods) on `redis-cart`'s `/data` volume, container `redis`. `indicator = diskio`.
3. **F11 `target-port`** uses `kubectl patch service <svc> --type=json`: targetPort + 1 (one level, L1), restored from the vendored manifest. A Service patch makes no `k8s_objects` record, so this variant has no change event (documented, not hidden).
4. **F12** uses two one-line image variants of the vendored `productcatalogservice` image under `lab/ob/variants/`: `latency` (sets `EXTRA_LATENCY`, 200 ms / 1 s) and `empty-catalog` (an empty product catalog, one level). The campaign builds them with `docker build`, loads them with `kind load docker-image` under `veyllab/productcatalogservice:r-<hash8>`, deploys them with `kubectl set image` (a real `deploy` change) and reverts to the vendored name@digest. No source build: Dockerfile layers over the pinned digest, so nothing needs the OB source tree.
5. **F13 `stress`** is StressChaos cpu with F01's levels on the `redis` container.
6. **F15** is a plan entry with two `roots` (F01, F04 or F05, L1 by default, on different services). The second starts `offset_s` after the first; the full grid uses 60 s, a priori. The key is the first root (`fault_label = F15`), and the second goes to `extra_roots_json`. Validation is the 05 §8.2 rule from the first root's `t_inject`, unchanged.
7. **F16** (`noise: true`, 10-user entries only) scales the load generator from 1 to 3 replicas (30 users) for 120 s, inside the baseline and ending at least 60 s before `t_inject`. Scaling keeps the running generator's traffic, which `set env` would interrupt. The two `scale` records (03 §1 `event_kind`) it makes on `loadgenerator` are kept, as real benign noise; the packager labels a replica-only change `scale`, so the answer key and `events.jsonl` agree. They are listed in `decoy_changes_json` with `is_true = false`.
8. **Decoys** (`decoy: true` or `{target, offset_s}`): `kubectl set env deploy/<non-root> APP_REVISION=<n>` at an offset drawn uniformly in [−10 min, +2 min] around `t_inject`, clipped to the plan's phases. It is drawn in `vlab.plan` from the plan seed and the entry index, so a plan file fully determines its changes. The variable is removed after export. `decoy_changes_json` lists every planted change, and the root's own change (F11 CPU cut `config`, F12 `deploy`) with `is_true = true` in every F11/F12 case, with or without decoys, as synth and RCAEval-C do, so all F11/F12 keys have one shape. The image re-tag decoy of 05 §7 is not built: it needs a second image per service and adds nothing over a rolling restart.
9. **Baseline check**: 30 probes 1 s apart of the entry URL. Pass if at most 1% fail and p95 ≤ 1.5 × the reference p95 (05 §8.1, a priori). The reference is measured per load profile at campaign setup, after a reset and a warm-up. The probe is client-side, because the spool belongs to the capture.
10. **Namespace recreate**: every 10th case of a campaign deletes the app namespace (`--wait`) and re-applies the overlay instead of the rolling restart.
11. **Grids**: `make_plan --grid x11` (the default) is frozen, with a regression test on its hash. `--grid full` adds every new fault and variant, 20 F15 cases, ≈ 10% noise and p_decoy = 0.5.
12. **F10** stays with the `otel` profile (cut, 05 §4). `vlab.flags` fixes how such a case will be labelled: `exception` if the target service recorded an exception span event or log record, else `error`. It also hashes flag keys for change records. No flag-to-exception mapping is assumed.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| Defer F09 until the `otel` flags exist | matches 05's flag variants | F09 absent from the `ob` catalog for a release | the profile is cut; HTTPChaos on the frontend is buildable now |
| F09 via HTTPChaos `replace` code 500 on responses | the request still reaches the app | the app's server span says OK, so no SLI the lab measures moves | abort at least removes the spans of failed requests |
| F12 from patched OB source | a true code change | needs the OB source tree and Go/.NET builds per variant; the patches cannot be checked without it | one-line image layers over the pinned digest do the same job |
| F16 via `set env USERS=30` | 05 §6 wording | rolling restart: a load gap and a second restart at the end | scaling keeps the existing traffic |
| Change the default grid | one grid | breaks disjointness of nights dealt from existing seeds | a named `full` grid |
| Baseline p95 from spool spans | same signal as 05 §8.2 | the spool is emptied at capture start, and reading it mid-flush is fragile | client probes are robust and measured the same way as the reference |

## Consequences

- **Positive:** every 05 §6 fault except F10 has code, tests and a dry run; `lab/plans/v1-catalog.yaml` runs each new entry once.
- **Negative / costs:** nothing new is verified live. To verify at the first live run:
  - IOChaos on a non-root, read-only-rootfs redis;
  - HTTPChaos inside kind;
  - that the productcatalogservice image honours `EXTRA_LATENCY` and reads its catalog from its working directory;
  - whether the service logs its `EXTRA_LATENCY` setting at start-up. That line would be a tell the packager must drop.

  F03 may rarely move the SLI: redis writes to `/data` only when it snapshots. F09 L1 removes only part of the spans, so it may fail 05 §8.2.
- **Follow-ups:**
  - Run `lab/plans/v1-catalog.yaml` once on a laptop with L-01 done.
  - Record the acceptance rate per fault.
  - Add Services to the Collector's `k8s_objects` watch if F11 `target-port` should produce a change record.

## Confirmation

These tests cover the decisions:

- `lab/tests/test_catalog_completion.py` (manifests, variants, tags against the deny-list, plans, grids, the frozen X-11 grid hash);
- `lab/tests/test_campaign_protocol.py` (SLI check, the 10th-case recreate, an F15 + decoy + noise case end to end on a fake cluster, the v1-catalog dry run);
- `lab/tests/test_flags_and_probe.py`.

Revisit after the first live run of the v1-catalog plan.

**Live check, 2026-11-29** ([05 §14.1](../05-fault-lab-and-dataset.md#141-live-validation-note-2026-11-29-ob-catalog-completion)):

- IOChaos on the read-only-rootfs redis did not inject. The overlay now sets `readOnlyRootFilesystem: false` on redis-cart in every case; with that, F03 injected (no SLI impact at L2).
- HTTPChaos inside kind on Docker Desktop does not inject: the WSL2 kernel 6.18.58.1 has no legacy ebtables, which HTTPChaos needs. F09 stays in the catalog for kernels that have it.
- The campaign now confirms `AllInjected` and times out stuck chaos deletes (05 §14.1).

## Evidence

- [05 §6–§8](../05-fault-lab-and-dataset.md), [03 §13.1](../03-contracts.md#131-answer_key--key-case_id), the vendored manifest `lab/ob/upstream/kubernetes-manifests.yaml` (redis `/data` mount, Service ports).
- Chaos Mesh 2.8.7 CRD fields (`IOChaos.volumePath/delay/percent`, `HTTPChaos.target/port/path/abort`) are from the project's documentation as recalled. *Unverified* against the installed CRDs until the first live run.
