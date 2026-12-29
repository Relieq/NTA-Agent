"""Raise a storage building only when resources would really go to waste (pure, no I/O).

User 2026-12-29: storage full, the fighting armies' chest bags full, stamina left — then
raise the granary / warehouse if what the next hours consume does not make up for what they
bring in, but give this the lowest priority there is. So it is asked last (no other building
can be started) and every guess leans towards NOT building: spending is estimated high (all
planned buildings, one after another, whether affordable yet or not), income low (few and
modest cells), and what is saved must exceed what the upgrade costs.
"""
from __future__ import annotations

from nta_agent.execution.build_planner import (
    GRANARY_BUILD,
    MAIN_HALL_ID,
    WAREHOUSE_BUILD,
    BuildAction,
    _affordable,
    _cap_for,
    _prep_ok,
)

HOURS = 6.0            # how far ahead income and spending are compared
FULL = 0.95            # share of the cap that counts as full
MIN_STAMINA = 10       # below this few chests are still to come
CELLS_PER_HOUR = 2.0   # cells the armies take, at most
CELL_ATTR = 2001       # landAttr row standing for "a cell": level 2, 3-4 chests
BASIC = ("cereal", "timber", "stone")
_CTYPE = {1: "cereal", 2: "timber", 3: "stone"}


def planned_spend(state, config, order, skip=(), hours: float = HOURS) -> dict:
    """Resources the build order uses up in ``hours``: the queue builds one at a time, so
    steps are taken in order until their build times fill the window. Storage is left out."""
    out = dict.fromkeys(BASIC, 0)
    skip = set(skip or ()) | {GRANARY_BUILD, WAREHOUSE_BUILD}
    have = [[b.id, b.lv] for b in state.builds]
    left = hours * 3600.0
    while left > 0:
        lv = {}
        for i, n in have:
            lv[i] = max(n, lv.get(i, 0))
        step = None
        for bid in order:
            if bid in skip:
                continue
            rows = [r for r in have if r[0] == bid] or [[bid, 0]]
            for row in rows:
                target = row[1] + 1
                if bid != MAIN_HALL_ID and target > lv.get(MAIN_HALL_ID, 0):
                    continue
                up = config.build_upgrade(bid, target)
                if up is None or not _prep_ok(up.prep_cond, lv):
                    continue
                if target == 1 and not _prep_ok(
                        (config.build_base(bid) or {}).get("prep_cond", ""), lv):
                    continue
                step = (row, up)
                break
            if step:
                break
        if step is None:
            break
        row, up = step
        if row not in have:
            have.append(row)
        row[1] += 1
        for k, n in up.cost.items():
            if k in out:
                out[k] += n
        left -= max(up.time, 60)
    return out


def chest_income(config, stamina: int, hours: float = HOURS) -> dict:
    """Basic resources the chests of the next hours hold, on average."""
    out = dict.fromkeys(BASIC, 0.0)
    cell = config.table("landAttr").get(CELL_ATTR) or {}
    need = max(1, int(cell.get("need_stamina") or 1))
    cells = min(int(stamina or 0) // need, int(hours * CELLS_PER_HOUR))
    counts = [int(x or 0) for x in str(cell.get("treasures_count") or "0,0").split(",")]
    chests = cells * sum(counts) / len(counts)
    tiers = [float(w or 0) / 100 for w in str(cell.get("treasures_lv") or "").split(",")]
    for lv, share in enumerate(tiers, 1):
        row = next((r for r in config.table("treasure").values() if r.get("lv") == lv), None)
        if not row or not share:
            continue
        weights = [float(w) for w in str(row["weight"]).split(",")]
        picks = [float(x) for x in str(row["count"]).split(",")]
        for part, w in zip(str(row["rewards"]).split("|"), weights, strict=False):
            kind, _, lo, hi = (int(x) for x in part.split(","))
            if kind in _CTYPE:
                out[_CTYPE[kind]] += (chests * share * sum(picks) / len(picks)
                                      * w / sum(weights) * (lo + hi) / 2)
    return out


def leveling_spend(armies, target_lv: int, books: int, step_cost) -> int:
    """Cereal the soldiers still under ``target_lv`` take, as far as the books go.
    ``step_cost(pawn)`` -> ``{"cereal", "books"}`` for the pawn's next level."""
    steps = []
    for a in armies or []:
        for p in a.get("pawns") or []:
            for lv in range(int(p.get("lv") or 1), int(target_lv or 0)):
                c = step_cost({**p, "lv": lv})
                if c:
                    steps.append((int(c.get("books") or 0), int(c.get("cereal") or 0)))
    total = 0
    for need, cereal in sorted(steps):
        if need > books:
            break
        books -= need
        total += cereal
    return total


def relief_upgrade(state, config, order, skip=(), blocked=(), *, cereal_spend=lambda: 0,
                   hours: float = HOURS):
    """``(BuildAction, {"resource", "lost"})`` for the storage worth raising now, or None.
    ``cereal_spend``: called only if the granary is in question."""
    r = state.resources
    if int(r.stamina or 0) < MIN_STAMINA:
        return None
    full = [k for k in BASIC
            if _cap_for(state, k) and getattr(r, k) >= FULL * _cap_for(state, k)]
    if not full:
        return None
    spend = planned_spend(state, config, order, skip, hours)
    chests = chest_income(config, r.stamina, hours)
    after = {k: getattr(r, k) + int((state.production or {}).get(k, 0) or 0) * hours + chests[k]
             - spend[k] for k in BASIC}
    if "cereal" in full:
        after["cereal"] -= cereal_spend()
    level_by_id = {}
    for b in state.builds:
        level_by_id[b.id] = max(b.lv, level_by_id.get(b.id, 0))
    queued = {str(q.get("uid", "")) for q in state.build_queue}
    lost = sorted(((after[k] - _cap_for(state, k), k) for k in full), reverse=True)
    for loss, k in lost:
        bid = GRANARY_BUILD if k == "cereal" else WAREHOUSE_BUILD
        for b in sorted((b for b in state.builds if b.id == bid), key=lambda b: b.lv):
            if b.uid in queued or (b.uid, b.lv + 1) in blocked:
                break      # one is already on its way up
            up = config.build_upgrade(bid, b.lv + 1)
            if (up is None or b.lv + 1 > level_by_id.get(MAIN_HALL_ID, 0)
                    or not _prep_ok(up.prep_cond, level_by_id) or not _affordable(up.cost, state)):
                continue
            if loss < sum(up.cost.values()):
                continue   # it would cost more than it saves
            if any(after[c] < n for c, n in up.cost.items() if c in after):
                continue   # a planned building needs those resources
            return (BuildAction(kind="upgrade", build_id=bid, up=up, build=b),
                    {"resource": k, "lost": int(loss)})
    return None
