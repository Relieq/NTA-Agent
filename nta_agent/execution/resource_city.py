"""Farm / sawmill / quarry on our own land (``city`` table rows that need a land type). Pure.

The game's rules (city picker + CreateCity): the cell is ours and empty, its land is the
building's type and at least level 2, the row's ``bt_cond`` holds, and there are at most
``bt_count`` + policy effect 31 of each. The building's yield REPLACES the land's own.
"""
from __future__ import annotations

from nta_agent.data.config import parse_cost
from nta_agent.execution.build_planner import _PREP_NEED_BUILDING, parse_prep_cond

RESOURCE_CITIES = (2201, 2202, 2203)
KINDS = ("cereal", "timber", "stone")


def _row(config, build_id: int) -> dict:
    return config.table("city").get(int(build_id)) or {}


def for_land(config, land_type: int, land_lv: int) -> int:
    """The resource building this land takes; 0 = none."""
    if int(land_lv or 0) < 2:
        return 0
    return next((b for b in RESOURCE_CITIES
                 if int(_row(config, b).get("need_land") or 0) == int(land_type or 0)), 0)


def gain(config, build_id: int, land: dict) -> int:
    """Extra resources per hour over what the bare land already yields."""
    key = int(build_id) * 1000 + int(land.get("type") or 0) * 100 + int(land.get("lv") or 0)
    row = config.table("cityResAttr").get(key) or {}
    return sum(int(row.get(k) or 0) - int(land.get(k) or 0) for k in KINDS)


def missing(config, build_id: int, builds) -> dict[int, int]:
    """{building id: level} the building still asks for."""
    have: dict[int, int] = {}
    for b in builds or []:
        have[int(b.id)] = max(int(b.lv), have.get(int(b.id), 0))
    return {p: lv for t, p, lv in parse_prep_cond(_row(config, build_id).get("bt_cond", ""))
            if t == _PREP_NEED_BUILDING and have.get(p, 0) < lv}


def kinds(config, extra: int = 0) -> dict[str, dict]:
    """Per building: cap, cost and the levels it asks for (for the dashboard)."""
    out = {}
    for b in RESOURCE_CITIES:
        r = _row(config, b)
        if r:
            out[str(b)] = {
                "cap": int(r.get("bt_count") or 0) + int(extra or 0),
                "cost": parse_cost(r.get("bt_cost", "")), "time": int(r.get("bt_time") or 0),
                "cond": [[p, lv] for t, p, lv in parse_prep_cond(r.get("bt_cond", ""))
                         if t == _PREP_NEED_BUILDING]}
    return out
