"""What the server said about the cells around our land, so a sweep asks each one once.

A sweep probed ~360 frontier cells one by one (~20 s) although a cell's guardians never
change outside a battle (measured 2026-12-23: 192 cells over 12 h, 0 changes; the server
only renews their uids now and then, in the same order, which does not change a forecast).

Kept in memory ONLY: nothing on disk can outlive a match, a game update or a crash. An
answer is forgotten when
- it is old (guardians 6 h, "nothing to fight here" 1 h, a refused cell 10 min),
- the cell left the frontier (someone took it),
- the player or the main city differs (another match / account),
- the check made right before an attack disagrees with it.
A cell with a battle, an owner, a player's army or wounded guardians is never remembered.
"""
from __future__ import annotations

import json
import time

GUARDED_S = 6 * 3600.0
BARE_S = 3600.0
REFUSED_S = 600.0
# volatile or irrelevant for "are these the same guardians?"
_IGNORED = ("uid", "armyUid", "treasures")


def _pawns(area: dict) -> list[dict]:
    return [p for a in (area.get("armys") or []) for p in (a.get("pawns") or [])]


def _hurt(pawn: dict) -> bool:
    hp = pawn.get("hp")
    if isinstance(hp, dict):
        hp = [hp.get(0, hp.get("0")), hp.get(1, hp.get("1"))]
    return bool(isinstance(hp, (list, tuple)) and len(hp) > 1 and hp[0] != hp[1])


def calm(area: dict) -> bool:
    """Nobody owns, holds or fights over the cell."""
    if area.get("owner") or area.get("cityId") or area.get("battle"):
        return False
    if any(a.get("owner") for a in area.get("armys") or []):
        return False
    return not any(p.get("isFight") or _hurt(p) for p in _pawns(area))


def signature(area: dict) -> str:
    """Equal for the same guardians in the same places. Their uids only count by ORDER:
    the battle breaks ties with it, the numbers themselves do not matter."""
    pawns = _pawns(area)
    order = {u: k for k, u in enumerate(sorted({str(p.get("uid")) for p in pawns},
                                               key=lambda u: (len(u), u)))}
    rows = [[order[str(p.get("uid"))], {k: v for k, v in p.items() if k not in _IGNORED}]
            for p in pawns]
    return json.dumps([bool(calm(area)), rows, area.get("hp")], sort_keys=True, default=str)


class CellMemory:
    def __init__(self, clock=time.time) -> None:
        self._clock = clock
        self._cells: dict[int, tuple[float, dict]] = {}   # cell -> (forget at, area)
        self._match: object = None
        self.used: set[int] = set()                       # answered from memory this sweep

    def __len__(self) -> int:
        return len(self._cells)

    def clear(self) -> None:
        self._cells.clear()

    def start_sweep(self, match) -> None:
        """``match`` identifies the player + main city: another one starts from nothing."""
        if match != self._match:
            self.clear()
            self._match = match
        self.used = set()

    def keep_only(self, frontier) -> None:
        keep = {int(c) for c in frontier}
        self._cells = {c: v for c, v in self._cells.items() if c in keep}

    def drop(self, cell: int) -> None:
        self._cells.pop(int(cell), None)

    def read(self, cell: int, ask) -> dict:
        """The remembered answer, else ``ask(cell)`` (remembered when it is safe to)."""
        cell = int(cell)
        now = self._clock()
        hit = self._cells.get(cell)
        if hit is not None and now < hit[0]:
            self.used.add(cell)
            return hit[1]
        self.drop(cell)
        try:
            area = ask(cell) or {}
        except Exception as e:
            if "ecode." in str(e):        # the server's answer, not a lost connection
                self._cells[cell] = (now + REFUSED_S, {})
            raise
        if area and calm(area):
            self._cells[cell] = (now + (GUARDED_S if _pawns(area) else BARE_S), area)
        return area

    def still_true(self, cell: int, ask) -> bool:
        """Ask again about a cell answered from memory, right before attacking it. On any
        difference the memory of it goes; when the guardians themselves differ with no
        battle to explain it, everything goes (the world changed under us)."""
        cell = int(cell)
        if cell not in self.used:
            return True                   # asked during this very sweep
        old = self._cells.get(cell)
        try:
            area = ask(cell) or {}
        except Exception:
            self.drop(cell)
            return False
        if old is not None and signature(old[1]) == signature(area):
            return True
        if area and calm(area):
            self.clear()
        else:
            self.drop(cell)
        return False
