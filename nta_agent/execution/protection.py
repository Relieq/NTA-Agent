"""Cells the server will not let us take yet because they are protected.

Same test as the game client (``checkAttackByProtect``): in the first season, land within
``RADIUS`` steps of the main city of another player who chose the protected start can't be
attacked while that city is still under protection. The players and their cities come with
the entry reply; which cities are protected, and for how long, is one small request
(``HD_GetAvoidWarDist``), made only when such a city is near a cell we could attack.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

RADIUS = 6             # engine getProtectOwner: Manhattan distance to the main city
PROTECTED_START = 2    # player farmType
REFUSED = ("500134", "500035")   # in protection / the area avoids war


@dataclass
class Protection:
    ask_every_s: float = 120.0     # how old the list of protected cities may get
    refused_s: float = 1800.0      # a cell refused although we saw no protection
    clock: Callable[[], float] = time.time
    _ends: dict = field(default_factory=dict)      # city cell -> protected until
    _asked_at: float = 0.0
    _refused: dict = field(default_factory=dict)   # cell -> leave it alone until

    def refuse(self, cell: int) -> None:
        self._refused[int(cell)] = self.clock() + self.refused_s

    def until(self, cells, state, actions, map_width: int = 600) -> dict[int, float]:
        """``cell -> protected until`` for those of ``cells`` we can't attack now."""
        now = self.clock()
        self._refused = {c: t for c, t in self._refused.items() if t > now}
        cells = {int(c) for c in cells}
        out = {c: self._refused[c] for c in cells if c in self._refused}
        near = {}                                  # cell -> cities it is close to
        for city in self._cities(state):
            for c in cells:
                if (abs(c % map_width - city % map_width)
                        + abs(c // map_width - city // map_width)) <= RADIUS:
                    near.setdefault(c, []).append(city)
        if near:
            self._refresh(actions, now)
            for c, cities in near.items():
                end = max(self._ends.get(i, 0.0) for i in cities)
                if end > now:
                    out[c] = max(end, out.get(c, 0.0))
        return out

    @staticmethod
    def _cities(state) -> list[int]:
        """Main cities of the other players who may be under protection."""
        world = (getattr(state, "raw", None) or {}).get("world") or {}
        if int((world.get("season") or {}).get("type", 0) or 0) != 0:
            return []                              # it ends with the first season
        me = str(getattr(getattr(state, "user", None), "uid", "") or "")
        return [int(p["mainCityIndex"]) for p in world.get("players") or []
                if isinstance(p, dict) and int(p.get("mainCityIndex") or 0) > 0
                and str(p.get("uid")) != me
                and int(p.get("farmType") or 0) == PROTECTED_START
                and not p.get("isGiveupGame") and not p.get("isSettled")]

    def _refresh(self, actions, now: float) -> None:
        if self._asked_at and now - self._asked_at < self.ask_every_s:
            return
        self._asked_at = now
        try:
            left = actions.get_protected_areas()
        except Exception:                          # keep what we knew, ask again later
            return
        self._ends = {int(i): now + ms / 1000.0 for i, ms in left.items() if ms > 0}
