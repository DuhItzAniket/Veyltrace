"""Collection grids for overnight campaigns (05 §6 "Targets", §8.3; X-11).

A grid is every (fault, target) pair repeated ``reps`` times plus about 10% no-fault controls,
shuffled once from the seed and dealt round-robin to laptops, then cut into nights. The same seed
gives the same plan on every laptop, so the laptops never run the same case twice.

Two grids exist. ``x11`` is the grid the X-11 nights were dealt from and stays exactly as it was,
so nights still to run from an existing seed remain disjoint from those already run. ``full``
(v1.1 collection) adds every later catalog fault and variant, up to 20 F15 multi-fault cases, an
F16 load spike on ≈ 10% of the 10-user cases and a decoy change on each case with probability 0.5.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from itertools import combinations
from typing import Any

from vlab.faults import CATALOG, FAULTS, MULTI_FAULT, MULTI_ROOT_FAULTS, NO_FAULT, Fault

#: Default targets: five OB services on the main request paths (05 §6 "5 target services", a priori).
DEFAULT_SERVICES = ("cartservice", "checkoutservice", "currencyservice", "frontend", "productcatalogservice")
REPS = 3  # 05 §6: 3 repetitions
#: Severity per repetition (a priori). F02 and F07 always use L2: at L1 neither moved a user-facing
#: SLI on the 2026-11-09 live run, so 05 §8.2 rejected them (ADR 20261110-cl-lab-validation).
SEVERITY_BY_REP = ("L1", "L2", "L1")
ALWAYS_L2 = frozenset({"F02", "F07"})
#: Load profile per repetition: the third runs at 30 users (05 §3.2 profiles, a priori).
USERS_BY_REP = (10, 10, 30)
NO_FAULT_FRAC = 0.10  # 05 §6: ≈ 10% no-fault cases
#: ≈ 24 cases per 10-hour night at ≈ 25 min each (05 §8.3).
PER_NIGHT = 24
#: The X-11 grid's faults (default variants), as dealt from 16 Nov on.
X11_FAULTS = ("F01", "F02", "F04", "F05", "F06", "F07", "F08", "F11", "F13")
GRIDS = ("x11", "full")
#: `full` only (05 §6 "Targets", from the notes, a priori): up to 20 multi-fault cases, ≈ 10% of
#: cases with benign noise, a decoy with probability p_decoy = 0.5 (05 §7).
MULTI_CASES = 20
MULTI_OFFSET_S = 60  # the second root starts 1 min after the first, so the two onsets differ
NOISE_FRAC = 0.10
P_DECOY = 0.5


def _targets(fault: Fault, services: Sequence[str]) -> tuple[str, ...]:
    """The grid's services that the fault may target, or all its targets (e.g. the datastore)."""
    return tuple(s for s in services if s in fault.targets) or fault.targets


def _singles(faults: Sequence[Fault], services: Sequence[str], reps: int) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for fault in faults:
        for target in _targets(fault, services):
            for rep in range(reps):
                severity = (
                    "L2" if fault.fault_id in ALWAYS_L2 else SEVERITY_BY_REP[rep % len(SEVERITY_BY_REP)]
                )
                entry: dict[str, Any] = {
                    "fault": fault.fault_id,
                    "target": target,
                    "severity": severity if severity in fault.levels else "L1",
                    "users": USERS_BY_REP[rep % len(USERS_BY_REP)],
                }
                if fault is not CATALOG[fault.fault_id]:  # plans name only non-default variants
                    entry["variant"] = fault.variant
                entries.append(entry)
    return entries


def _multi(services: Sequence[str], rng: random.Random) -> list[dict[str, Any]]:
    """MULTI_CASES F15 entries: two of MULTI_ROOT_FAULTS at L1 on two different services."""
    pairs = [(a, b) for a, b in combinations([(f, s) for f in MULTI_ROOT_FAULTS for s in services], 2)
             if a[1] != b[1]]  # fmt: skip
    chosen = rng.sample(pairs, min(MULTI_CASES, len(pairs)))
    return [{"fault": MULTI_FAULT, "roots": [{"fault": fa, "target": sa},
                                             {"fault": fb, "target": sb, "offset_s": MULTI_OFFSET_S}]}
            for (fa, sa), (fb, sb) in chosen]  # fmt: skip


def grid(
    seed: int, services: Sequence[str] = DEFAULT_SERVICES, reps: int = REPS, *, name: str = "x11"
) -> list[dict[str, Any]]:
    """Every entry of the campaign grid ``name``, shuffled from ``seed``."""
    if name not in GRIDS:
        raise ValueError(f"grid must be one of {list(GRIDS)}")
    if name == "x11":
        faults = [CATALOG[f] for f in X11_FAULTS]
    else:
        faults = sorted(FAULTS, key=lambda f: (f.fault_id, f.variant))
    entries = _singles(faults, services, reps)
    rng = random.Random(seed)  # lab code: seeded randomness is fine and reproducible
    if name == "full":
        entries += _multi(services, rng)
    controls = math.ceil(len(entries) * NO_FAULT_FRAC)
    entries += [{"fault": NO_FAULT, "users": USERS_BY_REP[i % len(USERS_BY_REP)]} for i in range(controls)]
    if name == "full":
        quiet = [e for e in entries if e.get("users", 10) == USERS_BY_REP[0]]
        for e in rng.sample(quiet, math.ceil(len(entries) * NOISE_FRAC)):
            e["noise"] = True
        for e in entries:
            if rng.random() < P_DECOY:
                e["decoy"] = True
    rng.shuffle(entries)
    return entries


def share(entries: Sequence[dict[str, Any]], *, laptops: int, laptop: int) -> list[dict[str, Any]]:
    """Laptop ``laptop`` (1-based) of ``laptops``: every laptops-th entry, so shares differ by ≤ 1."""
    if not 1 <= laptop <= laptops:
        raise ValueError(f"laptop must be in 1..{laptops}")
    return list(entries[laptop - 1 :: laptops])


def night(
    entries: Sequence[dict[str, Any]], *, night: int, per_night: int = PER_NIGHT
) -> list[dict[str, Any]]:
    """Night ``night`` (1-based) of a laptop's share."""
    if night < 1:
        raise ValueError("night is 1-based")
    return list(entries[(night - 1) * per_night : night * per_night])


def plan_document(
    entries: Sequence[dict[str, Any]], *, seed: int, dataset: str = "veyllab-ob"
) -> dict[str, Any]:
    return {"profile": "ob", "dataset": dataset, "seed": seed, "entries": list(entries)}
