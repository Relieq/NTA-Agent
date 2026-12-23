"""Where is the next Cứ Điểm worth its slot? Where it opens a direction with rich land.

A fort takes 33 minutes to build, and by then the cells right around an old fort are taken:
a back-test on 3 days of marches promised 160 minutes a day for sites picked by past trips
and delivered 44 (user 2026-12-23). So a site is judged by what lies ahead of it: the rich
cells the territory can still grow into (``outlook``), each worth its yield times how much
nearer it gets. Distances count squared, so land far from every fort comes first, and a
direction that got its fort loses its claim to another. Pure: no I/O.
"""
from __future__ import annotations

from math import atan2, degrees

MAP_WIDTH = 600
LIMIT = 3         # suggestions at once, one per direction
SPACING = 12      # from the main city and every fort, built or on its way
ENEMY_CLEAR = 4   # no suggestion closer than this to an enemy cell
MIN_RICH = 3      # rich cells a site must bring nearer
_SIDES = ("Đông", "Đông Bắc", "Bắc", "Tây Bắc", "Tây", "Tây Nam", "Nam", "Đông Nam")


def _dist(a: int, b: int) -> int:
    return abs(a % MAP_WIDTH - b % MAP_WIDTH) + abs(a // MAP_WIDTH - b // MAP_WIDTH)


def side(main: int, cell: int) -> str:
    """Compass direction from the middle of the 2x2 main city (y grows northwards)."""
    dx = cell % MAP_WIDTH - main % MAP_WIDTH - 0.5
    dy = cell // MAP_WIDTH - main // MAP_WIDTH - 0.5
    return _SIDES[int((degrees(atan2(dy, dx)) + 22.5) % 360 // 45)]


def _near_enemy(cell: int, enemy: set) -> bool:
    x, y, r = cell % MAP_WIDTH, cell // MAP_WIDTH, ENEMY_CLEAR
    return any((y + dy) * MAP_WIDTH + x + dx in enemy
               for dx in range(1 - r, r) for dy in range(abs(dx) + 1 - r, r - abs(dx)))


def advise(main: int, sites, forts, rich: dict, *, enemy=(), slots: int = LIMIT) -> dict:
    """``{"sites": [...], "serves": {cell: rich cells it would bring nearer}}``.

    ``sites``: cells a fort may stand on. ``forts``: built, being built and queued.
    ``rich``: {cell: (level, yield)}. ``serves`` covers every site, for the player who
    picks another one. A suggestion: ``index, x, y, side, rich`` ([x, y] cells), ``levels``
    ({level: count}), ``nearer`` (cells, on average), ``gap`` (to the nearest city/fort)
    and ``reason``."""
    sites = [int(c) for c in sites]
    if not main:
        return {"sites": [], "serves": {}}
    hubs = [main, main + 1, main + MAP_WIDTH, main + MAP_WIDTH + 1] + [int(f) for f in forts or ()]
    enemy = {int(e) for e in enemy or ()}
    now = {c: min(_dist(c, h) for h in hubs) for c in rich}

    def served(h):
        return [c for c in rich if _dist(c, h) < now[c]]

    def score(h):
        return sum(rich[c][1] * (now[c] ** 2 - _dist(c, h) ** 2) for c in served(h))

    out: dict = {"sites": [], "serves": {c: len(served(c)) for c in sites}}
    pool = [c for c in sites if out["serves"][c] >= MIN_RICH and not _near_enemy(c, enemy)]
    used: set[str] = set()
    while len(out["sites"]) < min(LIMIT, slots):
        pool = [c for c in pool if side(main, c) not in used
                and min(_dist(c, h) for h in hubs) >= SPACING and len(served(c)) >= MIN_RICH]
        if not pool:
            break
        best = max(pool, key=lambda c: (score(c), -c))
        cells, where = served(best), side(main, best)
        nearer = round(sum(now[c] - _dist(c, best) for c in cells) / len(cells), 1)
        levels: dict[str, int] = {}
        for c in sorted(cells, key=lambda c: rich[c][0]):
            levels[str(rich[c][0])] = levels.get(str(rich[c][0]), 0) + 1
        out["sites"].append({
            "index": best, "x": best % MAP_WIDTH, "y": best // MAP_WIDTH, "side": where,
            "rich": sorted([c % MAP_WIDTH, c // MAP_WIDTH] for c in cells), "levels": levels,
            "nearer": nearer, "gap": min(_dist(best, h) for h in hubs),
            "reason": f"hướng {where}, đưa {len(cells)} ô giàu gần hơn khoảng {nearer:g} ô"
                      .replace(".", ",")})
        used.add(where)
        hubs.append(best)
        now = {c: min(d, _dist(c, best)) for c, d in now.items()}
    return out
