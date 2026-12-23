"""Where is the next Cứ Điểm worth its slot? Travel time saved, by the march router's rules.

The hub location problem (p-hub median): moves between the main city and forts run at x3,
so a new fort shortens every trip that can go through it. For each cell of the border the
trip is city -> cell -> city; a candidate is worth the minutes it takes off those trips,
weighted by how often the player has been fighting around there. Candidates are picked
greedily, each one counted as built before the next is judged, so two picks never serve the
same cells and a cell close to a fort drops out by itself (no spacing rule needed).

Replaces "every owned cell outside the 6-cell zone" (user 2026-12-23: useless advice), whose
ranking also took 11-30 s per scan against 5,800 enemy cells. Pure: no I/O.
"""
from __future__ import annotations

from heapq import heappop, heappush

from nta_agent.execution.routing import (
    DEFAULT_SPEED,
    MAP_WIDTH,
    RING,
    STOP_COST_S,
    Terrain,
    _stop_graph,
)

LIMIT = 5            # suggestions shown at once
MIN_SAVE_MIN = 0.5   # minutes off the average trip for a site to be worth a slot
ENEMY_CLEAR = 4      # no suggestion closer than this to an enemy cell
NEAR_FIGHT = 4       # a past attack this close to a border cell counts for it
HELPED_MIN = 1.0     # a border cell is "helped" from this many minutes per trip


def _reach(terrain: Terrain, speed: int) -> dict[int, float]:
    """{stop: seconds from the main city until an army can leave it again}."""
    nodes, legs = _stop_graph(terrain, speed)
    best = {terrain.main: 0.0}
    heap, done = [(0.0, terrain.main)], set()
    while heap:
        secs, a = heappop(heap)
        if a in done:
            continue
        done.add(a)
        for b, leg in legs[a].items():
            new = secs + leg + STOP_COST_S
            if new < best.get(b, float("inf")):
                best[b] = new
                heappush(heap, (new, b))
    return {n: best[n] for n in nodes if n in best}


def _one_way(terrain: Terrain, cells, speed: int):
    """({cell: seconds from the city}, reach). The way home takes as long as the way out:
    neither end leg touches two hubs, so attack or move makes no difference."""
    reach = _reach(terrain, speed)
    return {c: min(r + terrain.leg_s(n, c, move=False, speed=speed)
                   for n, r in reach.items()) for c in cells}, reach


def _near_enemy(cell: int, enemy: set, clear: int) -> bool:
    x, y = cell % MAP_WIDTH, cell // MAP_WIDTH
    return any((y + dy) * MAP_WIDTH + x + dx in enemy
               for dx in range(1 - clear, clear)
               for dy in range(abs(dx) + 1 - clear, clear - abs(dx)))


def weights(border, fights) -> dict[int, int]:
    """1 per border cell + 1 per recent attack within ``NEAR_FIGHT`` cells of it."""
    pts = [(int(f) % MAP_WIDTH, int(f) // MAP_WIDTH) for f in fights or ()]
    return {c: 1 + sum(1 for x, y in pts if abs(c % MAP_WIDTH - x) + abs(c // MAP_WIDTH - y) <= NEAR_FIGHT)
            for c in border}


def advise(main: int, owned, forts, border, *, sites=None, fights=(), enemy=(),
           slots: int = LIMIT, limit: int = LIMIT, min_save: float = MIN_SAVE_MIN,
           speed: int = DEFAULT_SPEED) -> dict:
    """``{"trip_min", "sites": [...], "gain": {cell: minutes}}``.

    ``forts``: built, being built and queued (their help is already counted). ``sites``:
    the cells a fort may be built on (default: every owned one). ``gain``: minutes off the
    average round trip for EVERY such cell if it were the next fort, for the player who
    picks another one. A site: ``index, x, y, save`` (minutes off the average trip),
    ``helped`` ([x, y] cells), ``each`` (minutes off a trip to those), ``trip_after``,
    ``reason``."""
    owned = {int(c) for c in owned}
    border = [int(c) for c in border]
    enemy = {int(e) for e in enemy or ()}
    planned = [int(f) for f in forts or ()]
    out: dict = {"trip_min": None, "sites": [], "gain": {}}
    if not main or not border:
        return out
    w = weights(border, fights)
    total = sum(w.values())
    step = 3600.0 / max(1, speed)
    terrain = Terrain(int(main), planned, owned)
    pool = [int(c) for c in (owned if sites is None else sites)
            if terrain.ring(int(c)) > RING and int(c) not in terrain.forts]
    now, reach = _one_way(terrain, border, speed)

    def mean(t):       # round trip, minutes
        return sum(w[c] * t[c] for c in border) * 2 / 60 / total

    def gains(cells):
        rows = [(c % MAP_WIDTH, c // MAP_WIDTH, now[c], w[c]) for c in border]
        trial = {}
        for h in cells:
            # the best way to the new fort: x3 from a hub, plain from the zone's edge
            at = min(r + terrain.dist(n, h) * step / (3.0 if terrain.is_hub(n) else 1.0)
                     for n, r in reach.items()) + STOP_COST_S
            hx, hy = h % MAP_WIDTH, h // MAP_WIDTH
            won = 0.0
            for x, y, t, k in rows:
                d = t - at - (abs(x - hx) + abs(y - hy)) * step
                if d > 0:
                    won += k * d
            trial[h] = won * 2 / 60 / total
        return trial

    out["trip_min"] = round(mean(now), 1)
    first = gains(pool)
    out["gain"] = {c: round(g, 2) for c, g in first.items()}
    safe = [c for c in pool if not _near_enemy(c, enemy, ENEMY_CLEAR)]
    trial = {c: first[c] for c in safe}
    while trial and len(out["sites"]) < min(limit, slots):
        best = max(trial, key=lambda c: (trial[c], -c))
        if trial[best] < min_save:
            break
        planned.append(best)
        terrain = Terrain(int(main), planned, owned)
        then, reach = _one_way(terrain, border, speed)
        saved = {c: (now[c] - then[c]) * 2 / 60 for c in border}
        helped = [c for c in border if saved[c] >= HELPED_MIN]
        each = sum(saved[c] for c in helped) / len(helped) if helped else 0.0
        save = mean(now) - mean(then)
        now = then
        x, y = best % MAP_WIDTH, best // MAP_WIDTH
        out["sites"].append({
            "index": best, "x": x, "y": y, "save": round(save, 2), "each": round(each, 1),
            "helped": [[c % MAP_WIDTH, c // MAP_WIDTH] for c in helped],
            "trip_after": round(mean(now), 1),
            "reason": f"bớt khoảng {each:.0f} phút mỗi chuyến đi và về tới {len(helped)} ô biên"})
        trial = gains([c for c in safe if c not in planned])
    return out
