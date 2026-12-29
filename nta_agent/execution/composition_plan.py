"""Pure reconciliation planner for the army-composition strike group.

Given a composition target (e.g. 1 army of rìu khiên 3206 + 4 armies of IMP 3305),
the current armies, and which armies are off-limits (farm group / busy), decide the
NEXT batch of actions to move toward the target. Called each tick by the executor
rule (increment 2b), which applies the actions to live state and persists the
strike-army assignment.

Actions (ops):
- ``rally``       {uids:[...], to:cityIndex}         — bring scattered armies to the city
- ``move_pawn``   {from:uid, pawn:uid, to:uid}       — HD_ChangePawnArmy (co-located only)
- ``recruit``     {pawn_id, army:uid|None, count}    — HD_DrillPawn the deficit
- ``dismiss_pawn``{army:uid, pawn:uid}               — HD_DisMissPawn a low-level leftover

Engine constraints honored (verified, HD_ChangePawnArmy 31343): pawn moves need both
armies in the SAME cell; an emptied army auto-removes; new armies come from recruiting.
This module is PURE (no engine/API) so it is fully unit-tested.

NOTE (increment 2a): purging non-target pawns out of a strike army (move to a donor
or dismiss lowest-level) is deferred to the next increment with its own tests — this
version handles assign / rally / pull-target / recruit / done, which is the core.
"""
from __future__ import annotations

from nta_agent.execution.army_composer import _is_hero, assess_composition, count_owned


def _count(army: dict, pawn_id: int) -> int:
    return sum(1 for p in (army.get("pawns") or [])
              if int(p.get("id", 0) or 0) == pawn_id and not _is_hero(p))


def _training(army: dict, pawn_id: int) -> int:
    """Recruits of this type still in training for the army (``drillPawns`` = type ids)."""
    return sum(1 for x in (army.get("drillPawns") or []) if str(x) == str(pawn_id))


def _slots(target: list[dict]) -> list[tuple[int, int]]:
    """Expand target into per-army (pawn_id, size) slots."""
    out: list[tuple[int, int]] = []
    for t in target:
        pid, na, sz = int(t["pawn_id"]), int(t.get("armies", 1) or 1), int(t.get("size", 9) or 9)
        out.extend([(pid, sz)] * na)
    return out


def _assign(target: list[dict], armies: list[dict], reserved: set,
            strike_uids: list, coming) -> list[dict]:
    """Map strike armies to (pawn_id, size) slots by type affinity (stable).

    Candidates are ALL non-reserved armies, busy or not (live 2026-09-25: after a
    restart only idle ones were considered, the finished group was out farming, and a
    mixed army got picked). Persisted ``strike_uids`` keep priority for their slots;
    any slot they can't fill goes to the best remaining army by type affinity. A slot
    with no available army gets ``uid=None`` (the executor recruits a fresh army).
    ``coming(uid, pawn_id)``: pawns on their way into an army (training, being revived).
    """
    persisted = set(strike_uids or [])
    pool = [a for a in armies if a["uid"] not in reserved or a["uid"] in persisted]
    used: set = set()
    assign: list[dict] = []
    # A reserved army that already MEETS a slot fills it as-is (nothing is moved out of it,
    # it is not rallied): live 2026-12-11 the only full Song Thương army sat in the
    # formation group, and 'thêm 1 đội' (= 2 in total) asked for two NEW armies.
    # Only for a slot nothing else can fill (it would otherwise be a NEW army).
    for pid, sz in _slots(target):
        # an army holding NONE of the slot's type is never converted (live 2026-12-11: a
        # 9 Đao Khiên army was picked for a Song Thương slot and 8 of its pawns were about
        # to be dismissed) — such a slot is a new army, recruited fresh (uid None)
        cands = sorted((a for a in pool if a["uid"] not in used
                        and _count(a, pid) + coming(a["uid"], pid) > 0),
                       key=lambda a, pid=pid: (
                           not (a["uid"] in persisted and _count(a, pid) > 0),
                           -_count(a, pid) - coming(a["uid"], pid), str(a["uid"])))
        if cands:
            a = cands[0]
            used.add(a["uid"])
            assign.append({"uid": a["uid"], "pawn_id": pid, "size": sz})
        else:
            assign.append({"uid": None, "pawn_id": pid, "size": sz})
    for row in assign:
        if row["uid"] is None:
            full = sorted((a for a in armies if a["uid"] in reserved and a["uid"] not in used
                           and _count(a, row["pawn_id"]) + coming(a["uid"], row["pawn_id"])
                           >= row["size"]),
                          key=lambda a: str(a["uid"]))
            if full:
                row["uid"] = full[0]["uid"]
                used.add(row["uid"])
    return assign


def plan_composition_step(target, armies, city_index, strike_uids, reserved_uids,
                          unlocked_ids, army_cap, pawn_cap: int = 9,
                          returning: dict | None = None, homeless: dict | None = None):
    """Return {assign, actions, done, blocked, report, awaiting} — the next step toward target.

    ``returning`` ({army uid: {pawn id: n}}) and ``homeless`` ({pawn id: n}, their army is
    gone) are pawns being revived (``rescue.coming_back``). Their slots are taken: recruiting
    into them left the revived pawns without a place (user 2026-12-29). ``awaiting`` = how
    many of them the strike armies still wait for."""
    returning, homeless = returning or {}, dict(homeless or {})
    in_training = {a["uid"]: a for a in armies}

    def back(uid, pid) -> int:
        return int((returning.get(str(uid)) or {}).get(pid, 0))

    def coming(uid, pid) -> int:
        return back(uid, pid) + _training(in_training.get(uid) or {}, pid)

    def expected(uid) -> int:   # slots of the army that are spoken for
        return (sum((returning.get(str(uid)) or {}).values())
                + len((in_training.get(uid) or {}).get("drillPawns") or []))
    # Feasibility is judged over the USABLE pool (reserved/farm pawns are never pulled),
    # so a request isn't called feasible just because the farm holds the pawns.
    usable_armies = [a for a in armies if a["uid"] not in set(reserved_uids)]
    # pawns on their way back are owned: no locked type is "short" because one is dead
    ghosts = [{"id": pid, "uid": f"back{i}"} for i, pid in enumerate(
        pid for u, box in list(returning.items()) + [("", homeless)]
        if u not in {str(r) for r in reserved_uids} for pid, n in box.items() for _ in range(n))]
    report = assess_composition(target, usable_armies + ([{"pawns": ghosts}] if ghosts else []),
                                unlocked_ids, army_cap)
    assign = _assign(target, armies, set(reserved_uids), list(strike_uids or []), coming)
    if not report.feasible:
        return {"assign": [a for a in assign if a["uid"]], "actions": [],
                "done": False, "blocked": True, "report": report, "awaiting": 0}

    by_uid = {a["uid"]: a for a in armies}
    # Already complete (every slot has an army holding >= size of its type): done,
    # wherever those armies are — don't rally a finished group back from the map.
    if all(a["uid"] and _count(by_uid[a["uid"]], a["pawn_id"]) >= a["size"] for a in assign):
        return {"assign": assign, "actions": [], "done": True, "blocked": False,
                "report": report, "awaiting": 0}
    awaiting = sum(min(back(a["uid"], a["pawn_id"]),
                       max(0, a["size"] - _count(by_uid[a["uid"]], a["pawn_id"])))
                   for a in assign if a["uid"])
    strike_set = {a["uid"] for a in assign if a["uid"]}
    # donors = the pool: not a strike army, not reserved, has pawns, and no dead pawn of its
    # own coming back (its roster and its free slot stay as they are).
    donors = [a for a in armies
              if a["uid"] not in strike_set and a["uid"] not in set(reserved_uids)
              and not returning.get(str(a["uid"]))]

    # 1) RALLY: strike armies + donors that hold a needed target type must be at the city.
    needed_types = {int(t["pawn_id"]) for t in target}
    scatter: list[str] = []
    for a in assign:
        # a strike army that is already complete needs nothing at the city: leave it be
        if (a["uid"] and by_uid[a["uid"]].get("index") != city_index
                and _count(by_uid[a["uid"]], a["pawn_id"])
                + coming(a["uid"], a["pawn_id"]) < a["size"]):
            scatter.append(a["uid"])
    for d in donors:
        if d.get("index") != city_index and any(_count(d, pid) for pid in needed_types):
            scatter.append(d["uid"])
    if scatter:
        return {"assign": [a for a in assign if a["uid"]],
                "actions": [{"op": "rally", "uids": scatter, "to": city_index}],
                "done": False, "blocked": False, "report": report, "awaiting": awaiting}

    # 2) co-located: purge non-target from strike armies, pull target from the pool,
    #    then recruit the remainder. Everything uses only co-located, non-reserved donors.
    actions: list[dict] = []
    co_donors = [d for d in donors if d.get("index") == city_index]
    donor_room = {d["uid"]: max(0, pawn_cap - len(d.get("pawns") or [])) for d in co_donors}
    donor_pool: dict[int, list[tuple[str, str]]] = {}  # pid -> [(donor_uid, pawn_uid)]
    for d in co_donors:
        for p in (d.get("pawns") or []):
            pid = int(p.get("id", 0) or 0)
            if pid in needed_types and not _is_hero(p):
                donor_pool.setdefault(pid, []).append((d["uid"], p.get("uid")))
    # Take pawns out of MIXED armies first and leave pure ones for last (user rule
    # 2026-09-25: it broke up a full 9-IMP army while mixed IMP+Đao Khiên armies kept
    # their IMP). The pool is popped from the END, so sort purest donors to the front.
    donor_by_uid = {d["uid"]: d for d in co_donors}

    def _purity(entry, pid):
        d = donor_by_uid[entry[0]]
        n = len(d.get("pawns") or []) or 1
        return (_count(d, pid) / n, _count(d, pid))
    for pid, pool in donor_pool.items():
        pool.sort(key=lambda e, pid=pid: _purity(e, pid), reverse=True)

    # 2a) PURGE non-target pawns out of each strike army (end state = pure target type).
    #     Prefer MOVING to a co-located donor with room (preserve the unit), starting
    #     with the highest-level pawns; DISMISS the rest lowest-level first (user: dismiss
    #     low-level lính). Never empty a strike army that has no target pawns yet.
    dismissals: list[tuple[int, dict]] = []
    # room left in each strike army for ITS OWN type: a leftover pawn of that type goes
    # there before it is dismissed (2026-10-01: a 294-cereal Đao Khiên was dismissed while
    # its own strike army was 2 short)
    need_room = {}
    for b in assign:
        if b["uid"]:
            have_b = _count(by_uid[b["uid"]], b["pawn_id"]) + coming(b["uid"], b["pawn_id"])
            need_room[b["uid"]] = min(b["size"] - have_b,
                                      pawn_cap - len(by_uid[b["uid"]].get("pawns") or [])
                                      - expected(b["uid"]))
    for a in assign:
        if not a["uid"]:
            continue
        army = by_uid[a["uid"]]
        pid = a["pawn_id"]
        have = _count(army, pid)
        pawns = army.get("pawns") or []
        non_target = [p for p in pawns
                      if int(p.get("id", 0) or 0) != pid and not _is_hero(p)]
        non_target.sort(key=lambda p: -int(p.get("lv", 0) or 0))  # high-lv first (to preserve)
        total = len(pawns)
        for p in non_target:
            if have == 0 and total <= 1:
                break  # keep >=1 so an unfilled strike army's uid survives
            ptype = int(p.get("id", 0) or 0)
            own = next((b["uid"] for b in assign
                        if b["uid"] and b["uid"] != a["uid"] and b["pawn_id"] == ptype
                        and need_room.get(b["uid"], 0) > 0), None)
            dest = own or next((u for u, room in donor_room.items() if room > 0), None)
            if own:
                need_room[own] -= 1
            if dest:
                actions.append({"op": "move_pawn", "from": a["uid"],
                                "pawn": p.get("uid"), "to": dest})
                if dest in donor_room:
                    donor_room[dest] -= 1
            else:
                dismissals.append((int(p.get("lv", 0) or 0),
                                   {"op": "dismiss_pawn", "army": a["uid"], "pawn": p.get("uid")}))
            total -= 1
    dismissals.sort(key=lambda x: x[0])          # dismiss lowest-level first
    actions.extend(d for _, d in dismissals)

    # 2b) PULL target-type pawns from the pool into short strike armies.
    for a in assign:
        if not a["uid"]:
            continue
        pid, sz = a["pawn_id"], a["size"]
        need = sz - _count(by_uid[a["uid"]], pid) - coming(a["uid"], pid)
        while need > 0 and donor_pool.get(pid):
            src_uid, pawn_uid = donor_pool[pid].pop()
            actions.append({"op": "move_pawn", "from": src_uid, "pawn": pawn_uid, "to": a["uid"]})
            need -= 1

    # 2c) RECRUIT the remaining deficit — counted over the USABLE (non-reserved) pool
    #     only, since reserved (farm) pawns are never pulled into the strike group.
    usable = [a for a in armies if a["uid"] not in set(reserved_uids)]
    # the strike armies themselves count even when they sit in the farm group (#83:
    # "cần chiêu mộ thêm 9" was shown while the strike army already held 5)
    _seen = {a["uid"] for a in usable}
    usable += [by_uid[a["uid"]] for a in assign if a["uid"] and a["uid"] not in _seen]
    for pid in sorted(needed_types):
        want = sum(a["size"] for a in assign if a["pawn_id"] == pid)
        on_the_way = sum(coming(a["uid"], pid) for a in assign
                         if a["pawn_id"] == pid and a["uid"])
        deficit = max(0, want - count_owned(usable, pid) - on_the_way - homeless.get(pid, 0))
        if not deficit and homeless.get(pid) and any(
                a["pawn_id"] == pid and not a["uid"] for a in assign):
            deficit = 1   # their army was wiped out: one recruit founds the new one for them
        if deficit > 0:
            # target a strike army of this type that still has ROOM — NOT just the
            # first one (which may already be full: recruiting into a full army loops
            # on ecode.500019 and the other short armies never get filled).
            shorts = [a["uid"] for a in assign if a["pawn_id"] == pid and a["uid"]
                      and _count(by_uid[a["uid"]], pid) + coming(a["uid"], pid) < a["size"]
                      and len(by_uid[a["uid"]].get("pawns") or []) + expected(a["uid"])
                      < pawn_cap]
            actions.append({"op": "recruit", "pawn_id": pid,
                            "army": shorts[0] if shorts else None, "count": deficit})

    done = not actions and all(
        a["uid"] and _count(by_uid[a["uid"]], a["pawn_id"]) >= a["size"] for a in assign)
    return {"assign": [a for a in assign if a["uid"]], "actions": actions,
            "done": done, "blocked": False, "report": report,
            "awaiting": awaiting + sum(homeless.get(pid, 0) for pid in needed_types)}
