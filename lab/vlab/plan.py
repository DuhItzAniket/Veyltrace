"""Plan files ``lab/plans/<plan>.yaml`` (05 §8.1): profile, dataset, seed and ordered entries.

An entry is one catalog fault (``fault``, ``target``, ``severity``, optional ``variant``), an F14
control, or an F15 multi-fault case with two ``roots``. Any entry may add a decoy change
(``decoy``, 05 §7) and, at 10 users, an F16 load spike (``noise``, 05 §6). ``decoy: true`` and
``noise: true`` are drawn here from the plan seed and the entry's index, so the same plan always
runs the same changes at the same offsets, and the plan file says exactly what a campaign does.
"""

from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from vlab.faults import MULTI_FAULT, MULTI_ROOT_FAULTS, NO_FAULT, OB_SERVICES, get_fault

#: Phase lengths in seconds (05 §8.1). A plan may shorten them for smoke runs; the values used are
#: recorded in every capture's orchestrator.json.
DEFAULT_DURATIONS_S = {"warmup": 180, "baseline": 600, "fault": 600, "recovery": 120}
PLAN_KEYS = frozenset({"profile", "dataset", "seed", "durations_s", "entries"})
ENTRY_KEYS = frozenset({"fault", "target", "severity", "variant", "users", "roots", "decoy", "noise"})
ROOT_KEYS = frozenset({"fault", "target", "severity", "offset_s"})
#: Load profiles (05 §3.2: the bundled Locust default of 10 users, and 30).
USERS = (10, 30)
#: 05 §7 decoy window, relative to t_inject: uniform in [-10 min, +2 min] (a priori), clipped to
#: the plan's baseline and fault phases.
DECOY_BEFORE_S = 600
DECOY_AFTER_S = 120
#: APP_REVISION values a decoy sets (a priori: any small number looks like a revision counter).
DECOY_REVISIONS = (1, 999)
#: F16 (05 §6): a 2-minute spike to 30 users, made by scaling the 10-user load generator to 3
#: replicas, so it runs only on 10-user entries. It falls in the baseline phase and ends at least
#: NOISE_GAP_S before t_inject, so it never overlaps the fault onset (a priori).
NOISE_S = 120
NOISE_USERS = 30
NOISE_GAP_S = 60


@dataclass(frozen=True)
class Root:
    """One injected fault; ``offset_s`` after t_inject (0 for the first root)."""

    fault: str
    target: str
    severity: str
    variant: str = ""
    offset_s: int = 0


@dataclass(frozen=True)
class Decoy:
    """A benign `kubectl set env deploy/<target> APP_REVISION=<revision>` at t_inject + offset_s."""

    target: str
    offset_s: int
    revision: int


@dataclass(frozen=True)
class Noise:
    """F16: the load generator at ``replicas`` x its users from t_inject + offset_s, for duration_s."""

    offset_s: int
    duration_s: int
    replicas: int


@dataclass(frozen=True)
class Entry:
    fault: str
    target: str
    severity: str
    users: int = 10
    variant: str = ""
    #: The faults to inject, in order (empty for F14; two for F15; else the entry's own fault).
    roots: tuple[Root, ...] = ()
    decoy: Decoy | None = None
    noise: Noise | None = None


@dataclass(frozen=True)
class Plan:
    profile: str
    dataset: str
    seed: int
    durations_s: dict[str, int]
    entries: tuple[Entry, ...]


def _users(raw: Mapping[str, Any], i: int) -> int:
    users = raw.get("users", USERS[0])
    if users not in USERS or isinstance(users, bool):
        raise ValueError(f"entry {i}: users must be one of {list(USERS)}")
    return int(users)


def _int(value: Any, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{what} must be an integer")
    return value


def _roots(raw: Mapping[str, Any], i: int, durations: Mapping[str, int]) -> tuple[Root, ...]:
    """The two roots of an F15 entry: MULTI_ROOT_FAULTS on different services, the first at
    t_inject and the second ``offset_s`` later, both until the end of the fault window."""
    if set(raw) & {"target", "severity", "variant"}:
        raise ValueError(f"entry {i}: {MULTI_FAULT} takes `roots`, not target, severity or variant")
    items = raw.get("roots")
    if not isinstance(items, list) or len(items) != 2:
        raise ValueError(f"entry {i}: {MULTI_FAULT} needs exactly two roots")
    roots: list[Root] = []
    for j, item in enumerate(items):
        where = f"entry {i} root {j}"
        if not isinstance(item, dict) or set(item) - ROOT_KEYS:
            raise ValueError(f"{where}: keys must be a subset of {sorted(ROOT_KEYS)}")
        root = Root(str(item.get("fault")), str(item.get("target")), str(item.get("severity", "L1")),
                    offset_s=_int(item.get("offset_s", 0), f"{where}: offset_s"))  # fmt: skip
        if root.fault not in MULTI_ROOT_FAULTS:
            raise ValueError(f"{where}: a {MULTI_FAULT} root is one of {list(MULTI_ROOT_FAULTS)}")
        try:
            get_fault(root.fault, root.target, root.severity)
        except ValueError as exc:
            raise ValueError(f"{where}: {exc}") from None
        roots.append(root)
    first, second = roots
    if first.offset_s != 0:
        raise ValueError(f"entry {i}: the first root starts at t_inject (offset_s 0)")
    if not 0 <= second.offset_s < durations["fault"]:
        raise ValueError(f"entry {i}: the second root must start inside the fault window")
    if first.target == second.target:
        raise ValueError(f"entry {i}: the two roots must be on different services")
    return first, second


def _decoy(
    raw: Any, i: int, seed: int, roots: tuple[Root, ...], durations: Mapping[str, int]
) -> Decoy | None:
    if raw is None or raw is False:
        return None
    rng = random.Random(f"{seed}/{i}/decoy")  # lab code: seeded randomness is reproducible
    lo, hi = -min(DECOY_BEFORE_S, durations["baseline"]), min(DECOY_AFTER_S, durations["fault"])
    others = sorted(set(OB_SERVICES) - {r.target for r in roots})
    target, offset = rng.choice(others), rng.randint(lo, hi)
    revision = rng.randint(*DECOY_REVISIONS)
    if isinstance(raw, dict):  # explicit decoy: {target, offset_s}
        if set(raw) - {"target", "offset_s"}:
            raise ValueError(f"entry {i}: decoy keys must be a subset of ['offset_s', 'target']")
        target = str(raw.get("target", target))
        offset = _int(raw.get("offset_s", offset), f"entry {i}: decoy offset_s")
    elif raw is not True:
        raise ValueError(f"entry {i}: decoy must be true, false or {{target, offset_s}}")
    if target not in others:
        raise ValueError(f"entry {i}: a decoy target is a non-root OB service, not {target!r}")
    if not lo <= offset <= hi:
        raise ValueError(f"entry {i}: decoy offset_s must be in [{lo}, {hi}]")
    return Decoy(target, offset, revision)


def _noise(raw: Any, i: int, seed: int, users: int, durations: Mapping[str, int]) -> Noise | None:
    if raw is None or raw is False:
        return None
    if raw is not True:
        raise ValueError(f"entry {i}: noise must be true or false")
    if users != USERS[0]:
        raise ValueError(f"entry {i}: noise (a spike to {NOISE_USERS} users) needs users {USERS[0]}")
    lo, hi = -durations["baseline"], -(NOISE_S + NOISE_GAP_S)
    if lo > hi:
        raise ValueError(f"entry {i}: noise needs a baseline of at least {NOISE_S + NOISE_GAP_S} s")
    offset = random.Random(f"{seed}/{i}/noise").randint(lo, hi)
    return Noise(offset, NOISE_S, NOISE_USERS // users)


def _entry(raw: Mapping[str, Any], i: int, seed: int, durations: Mapping[str, int]) -> Entry:
    users = _users(raw, i)
    fault = raw.get("fault")
    if fault == NO_FAULT:
        if set(raw) & {"target", "severity", "variant", "roots"}:
            raise ValueError(f"entry {i}: {NO_FAULT} (no fault) takes no target, severity, variant or roots")
        target, severity, variant, roots = "", "", "", ()
    elif fault == MULTI_FAULT:
        roots = _roots(raw, i, durations)
        target, severity, variant = roots[0].target, roots[0].severity, ""
    else:
        if "roots" in raw:
            raise ValueError(f"entry {i}: only {MULTI_FAULT} takes roots")
        target, severity = str(raw.get("target")), str(raw.get("severity", "L1"))
        try:
            found = get_fault(str(fault), target, severity, str(raw.get("variant", "")))
        except ValueError as exc:
            raise ValueError(f"entry {i}: {exc}") from None
        variant = found.variant
        roots = (Root(found.fault_id, target, severity, variant),)
    return Entry(str(fault), target, severity, users, variant, roots,
                 _decoy(raw.get("decoy"), i, seed, roots, durations),
                 _noise(raw.get("noise"), i, seed, users, durations))  # fmt: skip


def parse(data: Any) -> Plan:
    """Validate a loaded plan; raise ValueError naming the first problem."""
    if not isinstance(data, dict):
        raise ValueError("plan must be a mapping")
    if unknown := set(data) - PLAN_KEYS:
        raise ValueError(f"unknown plan keys {sorted(unknown)}")
    if data.get("profile") != "ob":
        raise ValueError("only profile 'ob' is supported (the otel profile has no fault catalog yet, 05 §4)")
    seed = data.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("seed must be an integer")
    durations = dict(DEFAULT_DURATIONS_S)
    override = data.get("durations_s") or {}
    if set(override) - set(durations) or not all(isinstance(v, int) and v > 0 for v in override.values()):
        raise ValueError(f"durations_s keys must be {sorted(durations)} with positive integer seconds")
    durations.update(override)
    entries: list[Entry] = []
    for i, raw in enumerate(data.get("entries") or []):
        if not isinstance(raw, dict) or set(raw) - ENTRY_KEYS:
            raise ValueError(f"entry {i}: keys must be a subset of {sorted(ENTRY_KEYS)}")
        entries.append(_entry(raw, i, seed, durations))
    if not entries:
        raise ValueError("plan has no entries")
    return Plan("ob", str(data.get("dataset", "veyllab-ob")), seed, durations, tuple(entries))


def load(path: Path) -> Plan:
    with path.open(encoding="utf-8") as fh:
        return parse(yaml.safe_load(fh))
