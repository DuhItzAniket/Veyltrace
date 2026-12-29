# The lab judges latency per page, by the share of slow requests

- **Status:** Proposed
- **Date:** 2026-12-29
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead (cross-lane: `lab/` belongs to Explain; approved for #699, comment 7444095915)
- **Consulted:** none
- **Issue / CCR:** #704 (part of #699)
- **Supersedes:** the p95 SLI and its 1 ms floor in [20261110-cl-lab-validation](20261110-cl-lab-validation.md); the rest of that ADR stands · **Superseded by:** none

## Context

05 §8.2 keeps a fault case only if users were affected, and a no-fault control only if they were not. The latency SLI was the p95 of all frontend requests in 30 s buckets. The first run of the v1.0 catalog (29 Dec, the lead's PC, 9 captures, 10 users) showed that this SLI breaches on healthy traffic:

- `GET /` takes 35–180 ms in 45% of its healthy requests; every other page in under 1%. Together 4.6% of 16,331 healthy requests are slow, next to the 5% that a p95 cuts off.
- The bucket p95 therefore flips between about 12 ms and 50–100 ms, while the MAD stays small. In a placebo test (a fake `t_inject` in the healthy baseline, 36 overlapping windows of the 9 captures) the rule breached in 24 windows.
- The §8.1 baseline check timed only `GET /` and skipped two healthy cases.

## Decision drivers

- No false "impact": the rule decides which labels enter the dataset.
- A reader must be able to understand and recompute it.
- Chosen on healthy data, not on which faults it keeps.

## Considered options

1. **Share of requests slower than their own page's normal.**
2. Keep the pooled p95 and ask for more: the median of the window over the threshold, or 1.5 × the baseline maximum.
3. A mix-adjusted mean latency per page.
4. The mean rank of each request within its page's baseline.

## Decision

We choose **option 1**. A request is slow above `max(1.5 × p95, p95 + 10 ms)` of its page's baseline. The ratio is the one §8.1 already uses; 10 ms is an a priori margin for pages that answer in about 1 ms. The bucket SLI is the share of slow requests, with a MAD floor of 1 percentage point, so with k = 5 a breach means at least 5% of requests slow in two adjacent buckets. The error-rate SLI, the buckets, the 5-minute window and the run of two do not change. Health probes are not user requests and are left out.

`sli_impact_json.rule` is now `05-8.2/page-slo`. The baseline check times a product page.

## Alternatives considered

Placebo breaches on the 36 healthy windows:

| Option | Healthy windows breached | Why not chosen |
|---|---|---|
| Old rule | 24 | the problem |
| 2 | 7 | still jitter |
| 3, floor 10% / 5% | 0 / 4 | depends on the floor; one stray slow request moves a mean |
| 4 | 0 | hard to read; small shifts nobody notices become significant |
| **1**, margin 0, 5, 10, 20 or 50 ms | **0** | highest healthy share in any bucket: 4.6% |

The healthy windows overlap and come from one PC and one afternoon, so this is a design check, not an error rate. The confirmation below uses new recordings.

## Consequences

- **Positive:** of the 9 captures, F03 L1 on `redis-cart`, F11 `target-port` on `cartservice` and F01 L1 on `checkoutservice` are no longer validated; their windows look like their baselines, or touch only the few checkout requests. F01, F12 (both variants), F13 and F15 stay validated, and the control stays clean.
- **Negative / costs:** a fault that only affects a rare page is not validated, although the few users of that page notice it. Validated counts from before this ADR (8 on 22 Nov, 3 on 29 Nov) must be judged again; raw captures can be, with `lab/validate.py`.
- **Follow-ups:** cases on `checkoutservice` at L1 stay below the threshold (3 of 3 so far), because checkouts are about 4% of the traffic; watch this in the acceptance table. Report the acceptance rate per fault under this rule. The dataset has not been released, so no published label changes.

## Confirmation

Placebo test on 8 new recordings made after the rule was fixed (29 Dec evening, 10 and 30 users, one no-fault control): **0 of 32** overlapping healthy windows breached, the highest healthy slow share in a bucket was 4.1%, and the control was clean. The new baseline check gave references of 26 ms (10 users) and 33 ms (30 users) and skipped no case. All 8 cases were captured; 5 are validated.

`lab/tests/test_validate.py` holds the regression: traffic with a page that is slow by nature does not breach, and the same page breaches when it gets slower than its own normal.

## Evidence

- Captures of 29 Dec 2026 on the lead's PC (not committed; `lab/AGENTS.md`).
- [05 §8.1–§8.2](../05-fault-lab-and-dataset.md#82-validation-rule).
