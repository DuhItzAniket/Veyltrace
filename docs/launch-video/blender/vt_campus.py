"""The Veyltrace campus: ten stations in three districts (Observe, Reason, Explain), one route.

The route follows the real pipeline order 1-10 (docs/02-architecture.md), so it crosses from Reason
into Explain for Relentra (8), back into Reason for the verifier Causentra (9), and ends in Explain
at Causivra (10). Every station carries a plaque with its engine name and lane.
"""

from __future__ import annotations

import math

import vt_stations as st
from vt_assets import packets
from vt_lib import PAL, mat_emit, mat_plastic, pipe

# engine, lane, position, plaque offset (from the station origin)
STATIONS = [
    ("Infralume", "Observe", (-17.0, 0.0), (0.0, -3.9)),
    ("Signalyth", "Observe", (-12.8, -2.0), (0.0, -2.2)),
    ("Anomara", "Observe", (-9.2, 1.8), (0.0, -2.2)),
    ("Causync", "Observe", (-5.8, -2.4), (0.0, -1.6)),
    ("Causalith", "Observe", (-2.4, 2.2), (0.0, -2.6)),
    ("FaultLoom", "Reason", (1.6, -2.0), (0.0, -1.3)),
    ("Causatrix", "Reason", (4.6, 3.4), (0.0, -2.9)),
    ("Relentra", "Explain", (12.4, -1.6), (0.0, -2.1)),
    ("Causentra", "Reason", (7.8, 7.0), (2.2, -6.0)),
    ("Causivra", "Explain", (16.0, 4.6), (0.0, -2.8)),
]
DISTRICTS = {"Observe": (-10.0, 18.0), "Reason": (4.6, 9.0), "Explain": (14.2, 7.6)}  # centre x, width


OVERVIEW_CAM = (-0.5, -31.0, 17.5)


def build_campus(
    f0: int = 1,
    f1: int = 240,
    face: tuple[float, float, float] = OVERVIEW_CAM,
    letters: bool = True,
    letter_size: float = 2.3,
    faces: dict[str, tuple[float, float, float]] | None = None,
) -> dict[str, object]:
    """Build the campus; plaques turn to ``face`` (or, per station, to ``faces[name]``)."""
    out: dict[str, object] = {}
    pos = {name: (x, y) for name, _lane, (x, y), _p in STATIONS}
    # each district is named by big standing letters
    for lane, (cx, _w) in DISTRICTS.items() if letters else ():
        st.lane_letters(lane, (cx, -7.4, 0.0), size=letter_size, face=face, lean=math.radians(28))
    x, y = pos["Infralume"]
    out["Infralume"] = st.intake_dock((x, y, 0))
    x, y = pos["Signalyth"]
    for i, (dx, dy, lit) in enumerate([(-1.0, 0.0, 6), (0.0, 0.8, 4), (1.0, -0.1, 5)]):
        st.signal_tower(f"tower{i}", (x + dx, y + dy, 0), h=2.0 + 0.3 * (i % 2), lit=lit)
    x, y = pos["Anomara"]
    out["Anomara"] = st.radar_dish((x, y, 0), yaw=math.radians(-20))
    x, y = pos["Causync"]
    out["Causync"] = st.clock_tower((x, y, 0))
    x, y = pos["Causalith"]
    g = st.bridge_graph((x, y, 0))
    g["root"].scale = (0.8, 0.8, 0.8)
    out["Causalith"] = g
    x, y = pos["FaultLoom"]
    out["FaultLoom"] = st.loom((x, y, 0))
    x, y = pos["Causatrix"]
    out["Causatrix"] = st.ranking_podium((x, y, 0))
    x, y = pos["Relentra"]
    lab = st.detective_lab((x, y, 0))
    lab["root"].scale = (0.8, 0.8, 0.8)
    out["Relentra"] = lab
    x, y = pos["Causentra"]
    gate = st.courthouse_gate((x, y, 0), spacing=1.0)
    gate.root.scale = (0.6, 0.6, 0.6)
    gate.verdict.hide_render = True  # undecided until shot 7: the campus never shows a verdict early
    out["Causentra"] = gate
    x, y = pos["Causivra"]
    v = st.receipt_vault((x, y, 0))
    v.root.scale = (0.6, 0.6, 0.6)
    out["Causivra"] = v
    for name, lane, (x, y), (px, py) in STATIONS:
        st.plaque(name, lane, (x + px, y + py, 0.0), scale=1.0, face=(faces or {}).get(name, face))
    # the route: the pipeline order, a green line on the page with packets riding it
    route = [(-19.5, -0.6), *[(x, y - 1.0) for _n, _l, (x, y), _p in STATIONS], (18.5, 3.0)]
    pts = [(rx, ry, 0.08) for rx, ry in route]
    line = pipe("route", pts, 0.05, mat_plastic("route", PAL["green"], 0.4))
    out["route"] = line
    packets(
        line,
        8,
        f0,
        f1,
        PAL["green"],
        size=0.11,
        name="route_pk",
        travel=180,
        mat=mat_emit("route_pk", PAL["green"], 1.8),
    )
    return out


def station_pos(name: str) -> tuple[float, float]:
    for n, _lane, p, _o in STATIONS:
        if n == name:
            return p
    raise KeyError(name)
