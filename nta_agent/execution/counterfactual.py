"""Ground failures in the engine: summarize a lost battle + test alternate orders.

Hands call these on a real battle record (Cách A — the brain never runs the sim).
Every function is best-effort: if the sidecar is unavailable it returns ``None`` so
the loss is still recorded, just without engine-grounded enrichment.
"""
from __future__ import annotations

from nta_agent.execution.predictors.sim_bridge import SimUnavailable

_ORDERS = ["auto", "tank_first", "dps_first"]    # "auto" = the order really fought in


def summarize_record(bridge, record) -> dict | None:
    """Replay a record → {summary, hits, enemy_ids, self_ids, aoe}. None if no sim."""
    try:
        out = bridge.replay(record)
    except SimUnavailable:
        return None
    if not isinstance(out, dict):
        return None
    out["aoe"] = detect_aoe(out.get("hits") or [])
    return out


def detect_aoe(hits) -> bool:
    """True if any single attacker hit more than one target on the same frame."""
    seen: dict = {}
    for h in hits or []:
        key = (h.get("by"), h.get("frame"))
        seen.setdefault(key, set()).add(h.get("target"))
    return any(len(targets) > 1 for targets in seen.values())


def best_counterfactual_order(bridge, record, real_dead: int) -> dict | None:
    """Which army order loses the fewest troops: ``{"best_order", "self_dead", "real_dead"}``.

    "auto" (the order really fought in) wins ties: another order is named only when it
    would have saved somebody. None when the sim is unavailable or when "auto" does not
    lose exactly ``real_dead`` troops, i.e. the sim does not reproduce this battle."""
    try:
        out = bridge.counterfactual(record, _ORDERS)
    except SimUnavailable:
        return None
    by = (out or {}).get("by_order") or {}
    if int((by.get("auto") or {}).get("self_dead", -1)) != int(real_dead):
        return None
    best_order, best = "auto", int(real_dead)
    for order in _ORDERS[1:]:
        r = by.get(order) or {}
        dead = int(r.get("self_dead", -1))
        if r.get("is_win") and 0 <= dead < best:
            best_order, best = order, dead
    return {"best_order": best_order, "self_dead": best, "real_dead": int(real_dead)}
