"""The land our territory can still grow into, and the rich cells in it.

One flood from our land over takeable cells (a few hundred cells, under 1 ms) answers two
questions: which rich cells lie ahead (where a fort is worth a slot, ``fort_value``) and how
many steps each border cell is from one (which of two equal cells to take). Both use only
what the map gives. Where the agent has been fighting is NOT evidence: forts and marches
decide that, so counting it would send every new fort to the side that already has one
(user 2026-12-23). Pure: no I/O.
"""
from __future__ import annotations

from dataclasses import dataclass, field

MAP_WIDTH = 600
LAYERS = 6        # how far ahead: the land some hours of expansion can reach
RICH_LV = 3


@dataclass(frozen=True)
class Outlook:
    rich: dict = field(default_factory=dict)     # {cell: (level, yield)}
    steps: dict = field(default_factory=dict)    # {cell ahead: steps to the nearest rich one}


def _around(c: int):
    x = c % MAP_WIDTH
    if x:
        yield c - 1
    if x < MAP_WIDTH - 1:
        yield c + 1
    yield c - MAP_WIDTH
    yield c + MAP_WIDTH


def look_ahead(owned, blocked, world, *, layers: int = LAYERS) -> Outlook:
    """``blocked``: cells of other players. ``world``: a WorldMap on the right map."""
    seen = {int(c) for c in owned}
    front, ahead = list(seen), set()
    blocked = {int(c) for c in blocked}
    for _ in range(layers):
        grown = []
        for c in front:
            for n in _around(c):
                if n not in seen and n not in blocked and world.passable(n):
                    seen.add(n)
                    grown.append(n)
        ahead.update(grown)
        front = grown
    rich = {}
    for c in ahead:
        row = world.land(c)
        lv = int(row.get("lv", 0) or 0)
        if lv >= RICH_LV:
            rich[c] = (lv, sum(float(row.get(k, 0) or 0) for k in ("cereal", "timber", "stone")))
    steps = dict.fromkeys(rich, 0)
    front, n_steps = list(rich), 0
    while front:
        n_steps += 1
        grown = []
        for c in front:
            for n in _around(c):
                if n in ahead and n not in steps:
                    steps[n] = n_steps
                    grown.append(n)
        front = grown
    return Outlook(rich, steps)
