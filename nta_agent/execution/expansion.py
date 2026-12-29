"""Territory-expansion presets: bias which winnable cell to occupy next.

Patterns (the one-cell-wide "spiral" was dropped, user 2026-12-29):
- **octopus (bạch tuộc):** reach toward / grab resource-rich (lv5) land fast to
  lock it from the enemy (you can only occupy adjacent cells).
- **hybrid:** value first, then low exposure.

Pure ranking over already-discovered candidates; the caller still enforces
winnability/budget. `owned_neighbors` = how many 4-neighbours are already owned;
`land_value` = a richness proxy (sum of the cell's resource yield).
"""
from __future__ import annotations

MODES = ("octopus", "hybrid")

_NEIGHBORS = ((-1, 0), (1, 0), (0, -1), (0, 1))


def owned_neighbors(index: int, owned: set[int], map_width: int) -> int:
    x, y = index % map_width, index // map_width
    return sum(1 for nx, ny in _NEIGHBORS if (y + ny) * map_width + (x + nx) in owned)


def land_resource(config, land_id: int) -> str:
    """The resource a land gives most of ("" for level 1, which gives a little of each)."""
    row = config.table("land").get(int(land_id)) or {}
    give = {k: int(row.get(k, 0) or 0) for k in ("cereal", "timber", "stone")}
    top = max(give, key=give.get)
    return top if list(give.values()).count(give[top]) == 1 else ""


def land_value(config, land_id: int) -> int:
    """Resource richness of a land type (sum of its yield); higher = richer (lv5)."""
    from nta_agent.execution.occupy_planner import land_yield
    try:
        return sum(land_yield(config, land_id).values())
    except Exception:
        return 0


def sort_key(mode: str, *, owned_neighbors: int, land_value: int,
             loss_percent: float) -> tuple:
    """Ranking key for a winnable candidate — lower is preferred."""
    if mode == "octopus":
        return (-land_value, loss_percent)
    if mode == "hybrid":
        return (-land_value, owned_neighbors, loss_percent)
    return (loss_percent,)  # unknown mode -> safest win
