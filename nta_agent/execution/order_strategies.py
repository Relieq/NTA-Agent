"""Candidate selection-orders for the occupy planner (1-tile vs avoid).

The sim's turn order follows selection order (first-selected army seeds the
battle; later armies join as reinforcement waves). We evaluate a few
tactically-meaningful orderings rather than all N! permutations.
"""
from __future__ import annotations

# Armies one cell takes (engine DEFAULT_MAX_ARMY_COUNT; a city cell's city.max_army). The
# server refuses an occupy that sends more with ecode.500081 "armies are enough to go".
MAX_ARMIES_PER_CELL = 5


def is_archer_army(army: dict) -> bool:
    """True if a majority of the army's pawns are archers (PawnType 3, id 33xx)."""
    pawns = army.get("pawns") or []
    if not pawns:
        return False
    archers = sum(1 for p in pawns if 3300 <= int(p.get("id", 0)) < 3400)
    return archers * 2 > len(pawns)


def candidate_orders(group: list[dict], order: str = "auto",
                     max_armies: int = MAX_ARMIES_PER_CELL) -> list[tuple[str, list[dict]]]:
    """A few candidate (label, ordered-armies) plans for a group of armies.

    ``order`` is the brain's tactic policy (``occupy.policy.order``):
    - ``"auto"`` (default): offer BOTH archers-first and tanks-first and let the
      planner pick the lowest-loss ordering.
    - ``"tank_first"``: force melee/non-archer armies to lead (frame-0 front line
      absorbs the opening exchange).
    - ``"dps_first"``: force archers to lead (the 1-tile max-damage tactic).
    Single-army plans are always offered too (a lone army that wins uses fewer
    troops); a forced order never suppresses them. A multi-army order keeps its first
    ``max_armies`` armies (the lead and the next ones) — the cell takes no more.
    """
    if not group:
        return []
    archers = [a for a in group if is_archer_army(a)]
    others = [a for a in group if not is_archer_army(a)]
    out: list[tuple[str, list[dict]]] = []
    if order == "tank_first":
        out.append(("tanks-first", others + archers))
    elif order == "dps_first":
        out.append(("archers-first", archers + others))
    elif archers and others:  # auto: evaluate both, planner picks by loss
        out.append(("archers-first", archers + others))
        out.append(("tanks-first", others + archers))
    else:
        out.append(("as-selected", list(group)))
    cap = max(1, int(max_armies))
    out = [(label, ordered[:cap]) for label, ordered in out]
    for a in group:
        out.append((f"single:{a.get('uid')}", [a]))
    return out


def _alike(army: dict) -> str:
    """Armies with this in common fight the same: which of them goes first changes nothing."""
    own = ("uid", "index", "point", "armyUid", "treasures")
    return repr([sorted((k, repr(v)) for k, v in p.items() if k not in own)
                 for p in army.get("pawns") or []])


def lineup_orders(group: list[dict], order: str = "auto", limit: int = 12,
                  max_armies: int = MAX_ARMIES_PER_CELL) -> list[tuple[str, list[dict]]]:
    """More orders for the WHOLE group: ``candidate_orders`` keeps armies of one kind in the
    order they came in, here they trade places too. Live 2026-12-29: two shield armies the
    wrong way round (the one with the hero last) made a clean lv5 cell cost 11%, and the
    gathered group walked away. Melee armies trade first: they take the hits."""
    from itertools import permutations, product
    if not 1 < len(group) <= max_armies:
        return []
    archers = [a for a in group if is_archer_army(a)]
    others = [a for a in group if not is_archer_army(a)]
    fronts = {"tank_first": ["tanks-first"], "dps_first": ["archers-first"]}.get(
        order, ["archers-first", "tanks-first"])
    if not archers or not others:
        fronts = fronts[:1]
    seen = {tuple(_alike(a) for a in o) for _l, o in candidate_orders(group, order, max_armies)}
    out: list[tuple[str, list[dict]]] = []
    for arch, oth in product(permutations(archers), permutations(others)):
        for label in fronts:
            o = [*arch, *oth] if label == "archers-first" else [*oth, *arch]
            key = tuple(_alike(a) for a in o)
            if key not in seen:
                seen.add(key)
                out.append((label, o))
    return out[:limit]


def colocated_orders(group: list[dict], order: str = "auto",
                     max_armies: int = MAX_ARMIES_PER_CELL) -> list[tuple[str, list[dict]]]:
    """Candidate orders that never mix armies from different cells.

    The sim models the engine's real arrival schedule: the lead army fights at
    frame 0 and every other army joins as a reinforcement wave at frame
    max(1, floor((marchTime_i - marchTime_0)/frameMs)). But we don't feed real
    per-army marchTimes (all 0), so the sim assumes the same-origin schedule
    (waves one frame apart). That's accurate only for armies that DO share an
    origin+distance — i.e. a same-index group, which departs and arrives on that
    schedule. Truly scattered armies (different distances) would arrive on a
    different schedule the sim can't see, so multi-army orders are formed only
    WITHIN a same-index group; every army also gets a single-army order (a lone
    army fights alone regardless, so its origin is harmless).
    """
    from collections import defaultdict
    by_index: dict[int, list[dict]] = defaultdict(list)
    for a in group:
        by_index[int(a.get("index", 0) or 0)].append(a)
    out: list[tuple[str, list[dict]]] = []
    seen: set[tuple[str, ...]] = set()
    for idx in sorted(by_index):
        for label, ordered in candidate_orders(by_index[idx], order, max_armies):
            key = tuple(str(a.get("uid")) for a in ordered)
            if key in seen:
                continue
            seen.add(key)
            out.append((label, ordered))
    return out
