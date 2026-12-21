"""A leveling trip: ONE farm army goes home and levels a batch of its own pawns.

User 2026-12-21. Group strikes kept the farm group busy for hours, so the in-place
leveling (an army must stand idle at the city) never ran. Leveling uses exp books
(PawnLving): the city runs ONE pawn at a time and an army with a pawn in the queue
can't move. So:

- one army at a time goes home (the one with the most under-target pawns: the longest
  useful stay) and levels as many of them as the books allow, only when that takes at
  least ``ratio`` x the march home — never a long walk to level one pawn. No cap on the
  stay: one level 5->6 alone takes 27-61 min (user 2026-12-21);
- while it is away the others carry on: the group strike runs with the armies at hand,
  free gathering and solo attacks as always;
- when its pawns are done the trip ends and the army rejoins.

State lives on disk so a restart keeps the trip.
"""
from __future__ import annotations

import json
import time as _time
from dataclasses import dataclass
from pathlib import Path

from nta_agent.execution.buffer_plan import level_step


def _under(army, target_lv) -> list:
    return sorted([p for p in (army.get("pawns") or [])
                   if int(p.get("lv", 0) or 0) < target_lv],
                  key=lambda p: int(p.get("lv", 0) or 0))


def batch(army, target_lv, rows, books, max_session_s) -> tuple[list, float]:
    """The pawns (lowest level first, one level each) this army would level in one
    stay, and the stay's seconds: as many as the books and ``max_session_s`` allow."""
    picked, secs, left = [], 0.0, int(books or 0)
    for p in _under(army, target_lv):
        step = level_step(rows, int(p.get("id", 0) or 0), int(p.get("lv", 0) or 0))
        if step is None or not step["time_s"]:
            continue
        if step["books"] > left or (max_session_s is not None
                                    and secs + step["time_s"] > max_session_s):
            break
        picked.append(p)
        secs += step["time_s"]
        left -= step["books"]
    return picked, secs


@dataclass
class LevelTrip:
    path: object = None            # json file (None = memory only, tests)
    ratio: float = 3.0             # the stay must be >= ratio x the march home
    max_session_s: object = None   # optional cap on a stay (None = the books decide)
    slack_s: float = 1800.0        # a trip older than march + stay + this ends anyway
    clock: object = None
    _state: object = None
    _loaded: bool = False

    def _now(self) -> float:
        return (self.clock or _time.time)()

    # ---- state ------------------------------------------------------------ #
    def active(self) -> dict | None:
        if not self._loaded:
            self._loaded = True
            if self.path is not None:
                try:
                    v = json.loads(Path(self.path).read_text(encoding="utf-8"))
                    self._state = v if isinstance(v, dict) and v.get("uid") else None
                except Exception:
                    self._state = None
        return self._state

    def _save(self) -> None:
        if self.path is None:
            return
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self._state, f)
        except Exception:
            pass

    def uids(self) -> set:
        t = self.active()
        return {str(t["uid"])} if t else set()

    def start(self, uid, k: int, travel_s: float, session_s: float) -> dict:
        self._loaded = True
        self._state = {"uid": str(uid), "k": int(k), "travel_s": float(travel_s),
                       "session_s": float(session_s), "started": self._now(), "queued": {}}
        self._save()
        return self._state

    def note_queued(self, pawn_uid, lv) -> None:
        t = self.active()
        if t is not None:
            t["queued"][str(pawn_uid)] = int(lv)
            self._save()

    def finish(self) -> None:
        self._loaded = True
        self._state = None
        self._save()

    def expired(self) -> bool:
        t = self.active()
        if t is None:
            return False
        return self._now() - t["started"] > 2 * t["travel_s"] + t["session_s"] + self.slack_s

    # ---- choosing --------------------------------------------------------- #
    def propose(self, members, target_lv, rows, books, travel_s):
        """(army, pawns, stay_s, march_s) for the best army to send home, or None.
        ``travel_s(army)`` = seconds of its march home."""
        best = None
        for a in members:
            if int(a.get("state", 0) or 0) != 0:
                continue
            pawns, secs = batch(a, target_lv, rows, books, self.max_session_s)
            if not pawns:
                continue
            try:
                march = float(travel_s(a))
            except Exception:
                march = float("inf")         # no route home known: don't send it
            if secs < self.ratio * march:
                continue                     # not worth the walk
            key = (len(pawns), secs)
            if best is None or key > best[0]:
                best = (key, (a, pawns, secs, march))
        return best[1] if best else None



def leveling_target(profile) -> tuple[int, set]:
    """(target level, army uids) of the direct leveling group; (0, set()) when leveling
    is off or no direct group is set."""
    cfg = getattr(profile, "leveling", None) or {}
    if not cfg.get("enabled"):
        return 0, set()
    from nta_agent.execution.profile import leveling_groups
    direct = next((g for g in leveling_groups(profile) if g["mode"] == "direct"), None)
    if direct is None:
        return 0, set()
    target = int(direct.get("target_lv") or cfg.get("target_lv", 0) or 0)
    return target, {str(u) for u in direct["armies"]}


def march_home_s(actions, army, main: int) -> float:
    """Seconds of ``army``'s march to the main city along the router's best route."""
    from nta_agent.execution.routing import DEFAULT_SPEED, plan
    start = int(army.get("index", 0) or 0)
    if start == int(main):
        return 0.0
    speed = int(army.get("march_speed", 0) or 0) or DEFAULT_SPEED
    router = getattr(actions, "router", None)
    terrain = router._terrain() if router is not None else None
    if terrain is not None and terrain.main:
        return float(plan(start, int(main), terrain, attack=False, speed=speed)[1])
    dist = abs(start % 600 - int(main) % 600) + abs(start // 600 - int(main) // 600)
    return dist * 3600.0 / speed
