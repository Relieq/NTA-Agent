"""Hold a policy the player just chose while it would cost pawns in a battle already coming.

The game fixes each pawn's policy buffs when its army enters the battle, so a policy chosen
while armies march changes a battle that was forecast without it (live 2026-12-23: 1042, +20%
damage to monsters, chosen 4 minutes before a battle forecast clean -> a pawn died; the engine
gives 0 deaths without the policy and 1 with it).

On a choice, the attacks ALREADY on their last leg are forecast with and without the policy.
Those it makes worse are waited for, until their armies are in the battle; the list is fixed at
that moment, so later attacks never prolong the wait. They are forecast with the policies that
will be in force when they arrive (``state_for``), and armies stopping on the way are checked
again before their last leg (``still_good``). Policies without a part in taking cells are sent
at once, with no forecast.
"""
from __future__ import annotations

import copy
import json
import time
from pathlib import Path

from nta_agent.execution.predictors.sim_input import _BATTLE_POLICY_TYPES, _policy_rows
from nta_agent.fileswap import swap_in

# 1043 / 1047 only change damage to buildings: no part in taking a cell from monsters
_BUILDING_TYPES = frozenset({54, 57})
LATE_S = 120.0       # a march still listed this long after it was due no longer holds anything
W = 600


def matters(pid: int) -> bool:
    """Does this policy change a battle for a cell?"""
    row = _policy_rows().get(int(pid)) or {}
    kind = int(row.get("type", 0) or 0)
    return kind in _BATTLE_POLICY_TYPES and kind not in _BUILDING_TYPES


def _slots(state) -> dict:
    return ((getattr(state, "raw", None) or {}).get("player") or {}).get("policySlots") or {}


def _ids(state) -> tuple:
    """The adopted policies that matter in battle (one entry per slot: they stack)."""
    got = [int(s.get("id") or 0) for s in _slots(state).values() if isinstance(s, dict)]
    return tuple(sorted(p for p in got if p > 0 and matters(p)))


def _with(state, ids):
    """``state`` as if exactly the battle policies ``ids`` were adopted."""
    out = copy.copy(state)
    raw = getattr(state, "raw", None) or {}
    out.raw = {**raw, "player": {**(raw.get("player") or {}),
                                 "policySlots": {str(i): {"id": p} for i, p in enumerate(ids)}}}
    return out


class PolicyHold:
    def __init__(self, actions, path, on_event=None, *, clock=None, sim=None):
        self.actions = actions
        self.path = Path(path)
        self._on_event = on_event or (lambda *a: None)
        self._clock = clock or time.time
        self._sim = sim
        # {lv: {"ceri_id", "waits": [{"uids", "dest", "due"}]}}; on file: outlives a restart
        self.holds: dict[str, dict] = self._load()

    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.holds), encoding="utf-8")
        swap_in(tmp, self.path)

    def drop(self, lv) -> None:
        if self.holds.pop(str(int(lv)), None) is not None:
            self._save()

    def reset_for_new_game(self) -> None:
        self.holds = {}
        self.path.unlink(missing_ok=True)

    def view(self, lv) -> dict | None:
        """For the dashboard: what is held at this level, until when, for which cells."""
        h = self.holds.get(str(int(lv)))
        if h is None:
            return None
        return {"ceri_id": h["ceri_id"], "until": self._until(h),
                "cells": sorted({(w["dest"] % W, w["dest"] // W) for w in h["waits"]})}

    @staticmethod
    def _until(h) -> float:
        return max((w["due"] for w in h["waits"]), default=0.0)

    # ---- which policies a battle will see ------------------------------------ #
    def ids_at(self, state, when: float) -> tuple:
        """Battle policies in force at ``when``: the adopted ones + held ones sent by then."""
        held = [int(h["ceri_id"]) for h in self.holds.values() if self._until(h) < when]
        return tuple(sorted(_ids(state) + tuple(held)))

    def state_for(self, state, armies, target: int):
        """``state`` with the policies in force when ``armies`` would reach ``target``."""
        router = getattr(self.actions, "router", None)
        if not self.holds or router is None:
            return state
        when = self._clock() + max((router.eta(a, target) for a in armies), default=0.0)
        ids = self.ids_at(state, when)
        return state if ids == _ids(state) else _with(state, ids)

    def mark(self, when: float) -> tuple:
        """The router notes this when a route starts..."""
        return self.ids_at(getattr(self.actions, "_state", None), when)

    def still_good(self, armies, dest: int, mark: tuple, when: float) -> bool:
        """...and asks before the last leg: False when policies changed since and the battle
        now loses more pawns than it would have."""
        now = self.mark(when)
        return now == tuple(mark) or not self._worse(armies, dest, tuple(mark), now)

    # ---- forecasts ------------------------------------------------------------ #
    def _worse(self, armies, dest: int, old: tuple, new: tuple) -> bool:
        """Would the battle lose more pawns (or be lost) with ``new`` than with ``old``?
        Unknown (no simulator, no guardians left) counts as no."""
        try:
            a, b = self._result(armies, dest, old), self._result(armies, dest, new)
        except Exception:
            return False
        if a is None or b is None:
            return False
        return (a[0] and not b[0]) or b[1] > a[1]

    def _result(self, armies, dest: int, ids: tuple):
        from nta_agent.execution.occupy_planner import _hostile_pawns
        from nta_agent.runtime.dig_service import dist_to_block
        state = getattr(self.actions, "_state", None)
        if self._sim is None:
            from nta_agent.execution.predictors.sim_predictor import SimBattlePredictor
            self._sim = SimBattlePredictor()
        area = (self.actions.get_area(int(dest)) or {}).get("data", {}) or {}
        pawns = _hostile_pawns(area, str(state.user.uid))
        if not pawns:
            return None
        hp = area.get("hp") or [0, 0]
        conf = {"armys": [{"index": int(dest), "uid": "npc", "owner": "", "state": 2,
                           "pawns": pawns}], "hp": [hp[0], hp[-1]]}
        pred = self._sim.predict_armies(
            _with(state, ids), armies, target_index=int(dest), land_id=0,
            distance=dist_to_block(int(dest), int(state.main_city_index or 0)),
            enemy_army_conf=conf)
        dead = sum(1 for s in pred.pawn_survival or []
                   if s.get("camp") == 2 and not s.get("alive", True))
        return bool(pred.win), dead

    # ---- choosing and sending --------------------------------------------------- #
    def _marches(self) -> list[dict]:
        me = str(self.actions._state.user.uid)
        return [m for m in (self.actions.get_marches() or {}).get("list") or []
                if str(m.get("owner", "")) == me]

    def _attacks(self) -> list[dict]:
        """Our armies on the way into a battle: marches to a cell that is not ours."""
        router = getattr(self.actions, "router", None)
        terrain = router._terrain() if router is not None else None
        if terrain is None:
            return []
        by_dest: dict[int, list] = {}
        for m in self._marches():
            dest = int(m.get("targetIndex", -1))
            if dest >= 0 and dest not in terrain.owned and not terrain.is_hub(dest):
                by_dest.setdefault(dest, []).append(m)
        if not by_dest:
            return []
        armies = {str(a.get("uid")): a for a in self.actions.get_player_armys(raw=True)}
        out = []
        for dest, ms in by_dest.items():
            order = [str(u) for u in router.orders.get(dest, [])]
            ms.sort(key=lambda m, o=order: o.index(str(m.get("armyUid")))
                    if str(m.get("armyUid")) in o else len(o))
            grp = [{**armies[str(m["armyUid"])], "index": int(m.get("startIndex", 0) or 0)}
                   for m in ms if str(m.get("armyUid")) in armies]
            left = max(int(m.get("surplusTime", 0) or 0) for m in ms) / 1000.0
            if grp:
                out.append({"dest": dest, "due": self._clock() + left, "armies": grp})
        return out

    def choose(self, lv: int, pid: int) -> bool:
        """The player chose policy ``pid``: True = send it now, False = held."""
        self.drop(lv)                       # a new choice replaces the one waiting
        if not matters(pid):
            return True
        now = _ids(self.actions._state)
        then = tuple(sorted((*now, int(pid))))
        try:
            attacks = self._attacks()
        except Exception:                   # cannot tell: as before, send it
            return True
        waits = [{"uids": [str(a["uid"]) for a in k["armies"]], "dest": k["dest"],
                  "due": k["due"]}
                 for k in attacks if self._worse(k["armies"], k["dest"], now, then)]
        if not waits:
            return True
        self.holds[str(int(lv))] = {"ceri_id": int(pid), "waits": waits}
        self._save()
        self._on_event("policy_hold", {
            "lv": int(lv), "ceri_id": int(pid),
            "wait_s": round(max(w["due"] for w in waits) - self._clock()),
            "cells_xy": [[w["dest"] % W, w["dest"] // W] for w in waits]})
        return False

    def tick(self, send) -> None:
        """Send (``send(lv, pid)``) each held choice whose armies are all in battle."""
        if not self.holds:
            return
        taken = {int(s.get("lv", 0) or 0) for s in _slots(self.actions._state).values()
                 if isinstance(s, dict) and int(s.get("id") or 0) > 0}
        for lv in [k for k in self.holds if int(k) in taken]:
            self.drop(lv)                   # chosen in the game meanwhile
        if not self.holds:
            return
        going = {(str(m.get("armyUid")), int(m.get("targetIndex", -1))) for m in self._marches()}
        now = self._clock()
        for lv, h in list(self.holds.items()):
            if any(now < w["due"] + LATE_S and any((u, w["dest"]) in going for u in w["uids"])
                   for w in h["waits"]):
                continue
            self.drop(lv)
            try:
                send(int(lv), int(h["ceri_id"]))
                self._on_event("policy_sent", {"lv": int(lv), "ceri_id": int(h["ceri_id"])})
            except Exception as e:
                self._on_event("decision_error", {"action": "select", "track": "policy",
                                                  "lv": int(lv), "ceri_id": h["ceri_id"],
                                                  "error": str(e)[:200]})
