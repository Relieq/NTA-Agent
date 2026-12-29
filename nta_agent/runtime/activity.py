"""What the agent is doing right now, for the dashboard: per-army activity, marches with
their transfer stops, the rally (group strike) and why each border cell was left alone.

Everything here is already known to the running agent; this module only gathers it into
``activity.json`` once a tick. It sends no request and decides nothing.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

VERDICT_TTL_S = 6 * 3600   # an older forecast says nothing about today's armies
RALLY_NEAR = 2      # an idle member this close to the rally cell has arrived


def _xy(i: int, mw: int) -> list[int]:
    return [int(i) % mw, int(i) // mw]


def _dist(a: int, b: int, mw: int) -> int:
    return abs(a % mw - b % mw) + abs(a // mw - b // mw)


def my_marches(state, router=None, *, mw: int = 600) -> dict[str, dict]:
    """{army uid: march}: from the server's march list, joined with the router's plan.

    ``path``: where this leg started, the stop it heads to, the stops after it, the
    destination. ``later_s`` is an estimate of the legs after this one: our formula, scaled
    by how the server's time for THIS leg compares with it."""
    me = str(getattr(getattr(state, "user", None), "uid", "") or "")
    routes = {str(u): r for r in getattr(router, "routes", None) or [] for u in r.uids}
    terrain = router._terrain() if router is not None else None
    out: dict[str, dict] = {}
    for m in (getattr(state, "world_marches", None) or {}).values():
        uid = str(m.get("armyUid") or "")
        if not me or not uid or str(m.get("owner", "")) != me:
            continue
        start, target = int(m.get("startIndex", 0) or 0), int(m.get("targetIndex", 0) or 0)
        need = float(m.get("needTime", 0) or 0) / 1000.0
        ends = float(m.get("_rx", 0) or 0) + float(m.get("surplusTime", 0) or 0) / 1000.0
        cells, later, attack = [start, target], 0.0, None
        r = routes.get(uid)
        if r is not None and r.stops and int(r.stops[0]) == target:
            cells += [int(c) for c in r.stops[1:]] + [int(r.dest)]
            attack = bool(r.attack)
            if terrain is not None:
                base = terrain.leg_s(start, target, move=True)
                scale = need / base if base > 0 and need > 0 else 1.0
                last = len(cells) - 2
                later = scale * sum(
                    terrain.leg_s(cells[k], cells[k + 1], move=not (k == last and attack))
                    for k in range(1, len(cells) - 1))
        out[uid] = {"path": [_xy(c, mw) for c in cells], "need_s": round(need, 1),
                    "ends_at": round(ends, 1), "later_s": round(later, 1),
                    "dest": cells[-1], "attack": attack}
    return out


def leveling_ends(state) -> dict[str, float]:
    """{army uid: when its last queued pawn finishes leveling} (0 = unknown)."""
    player = (getattr(state, "raw", None) or {}).get("player") or {}
    at = player.get("_pawnLevelingQueuesAt")
    out: dict[str, float] = {}
    ends: dict[int, float] = {}
    for it in player.get("pawnLevelingQueues") or []:
        if not (isinstance(it, dict) and it.get("auid")):
            continue
        end = 0.0
        if at is not None:       # one pawn at a time per city, in queue order
            city = int(it.get("index", 0) or 0)
            first = city not in ends
            ms = (it.get("surplusTime") if first else it.get("needTime")) or it.get("needTime") or 0
            end = ends[city] = (float(at) if first else ends[city]) + int(ms) / 1000.0
        out[str(it["auid"])] = max(out.get(str(it["auid"]), 0.0), end)
    return out


def _doing(a: dict, march, rally, level_end, trip, now, mw) -> dict:
    uid, at, st = str(a.get("uid")), int(a.get("index", 0) or 0), int(a.get("state", 0) or 0)
    in_rally = rally is not None and uid in rally["uids"]
    if st == 2:
        return {"kind": "fight"}
    if march is not None and march["ends_at"] > now - 5:
        out = {"kind": "march", "left_s": round(max(0.0, march["ends_at"] - now)
                                                + march["later_s"], 1),
               "to": _xy(march["dest"], mw), "stops": len(march["path"]) - 2}
        if in_rally:
            out["why"] = "rally"
        elif trip and str(trip.get("uid")) == uid:
            out["why"] = "level_trip"
        elif march["attack"]:
            out["why"] = "attack"
        return out
    if level_end is not None and (level_end == 0 or level_end > now):
        return {"kind": "level", "left_s": round(level_end - now, 1) if level_end else None,
                **({"pawns": int(trip.get("k", 0) or 0)}
                   if trip and str(trip.get("uid")) == uid else {})}
    if st:
        return {"kind": "busy", "state": a.get("state_label") or str(st)}
    if in_rally and _dist(at, rally["cell"], mw) <= RALLY_NEAR:
        return {"kind": "wait_rally"}
    return {"kind": "idle"}


def build_activity(state, armies, *, router=None, occupy=None, trip=None,
                   now: float | None = None, busy: dict | None = None) -> dict:
    """``busy``: the long work the agent is in the middle of ({what, since}), else None."""
    now = time.time() if now is None else now
    mw = int(getattr(state, "map_width", 0) or 0) or 600
    marches = my_marches(state, router, mw=mw)
    levels = leveling_ends(state)
    rally = None
    target = getattr(occupy, "_group_target", None)
    if target:
        rally = {"cell": int(target[0]), "at": float(target[1]),
                 "uids": {str(u) for u in getattr(occupy, "_group_lock", None) or ()}}
    rows = {}
    for a in armies or []:
        uid = str(a.get("uid"))
        rows[uid] = _doing(a, marches.get(uid), rally, levels.get(uid), trip, now, mw)
    out = {"updated_at": now, "armies": rows,
           "marches": {u: m for u, m in marches.items() if m["ends_at"] > now - 5},
           "rally": None, "cells": {}, "pick": None, "busy": busy}
    if rally:
        members = []
        for a in armies or []:
            uid = str(a.get("uid"))
            if uid in rally["uids"]:
                d = rows[uid]
                # the attack has begun: they stand on the cell itself, fighting
                hits = d["kind"] == "fight" and int(a.get("index", 0) or 0) == rally["cell"]
                members.append({"uid": uid, "name": a.get("name") or uid,
                                "arrived": hits or d["kind"] == "wait_rally",
                                "fighting": hits, "busy": d["kind"] == "fight" and not hits,
                                "left_s": d.get("left_s")})
        out["rally"] = {"cell": rally["cell"], "xy": _xy(rally["cell"], mw),
                        "since": rally["at"], "members": members,
                        "fighting": any(m["fighting"] for m in members)}
    for cell, v in (getattr(occupy, "cell_verdicts", None) or {}).items():
        if now - v["at"] > VERDICT_TTL_S:
            continue
        out["cells"][str(cell)] = {k: v[k] for k in ("why", "loss", "at", "monster", "until") if k in v}
    for cell, (until, _who) in (getattr(occupy, "_group_skip", None) or {}).items():
        if until > now:          # the whole group can't take it cleanly either
            row = out["cells"].setdefault(str(int(cell)), {"why": "lose", "at": now})
            row["group_until"] = round(until, 1)
    pick = getattr(occupy, "last_pick", None)
    if pick:
        out["pick"] = {"cell": int(pick[0]), "xy": _xy(int(pick[0]), mw), "at": float(pick[1])}
    return out


def write_activity(path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    for attempt in range(5):     # Windows: the dashboard may have it open for reading
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.05 * (attempt + 1))
