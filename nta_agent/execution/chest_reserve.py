"""Keep rich cells for the day stamina comes back (pure, no I/O).

A cell gives its chests only once, to whoever has the stamina at the moment it falls. Taken
without stamina a rich cell is just land, so the best of them wait for the next refill
(user 2026-12-29): enough to use up what will be on hand then. Rich cells beyond that, and
all poor ones, stay free to take: the territory keeps growing.

Once stamina is back the rich cells come first. While they can use up all of it, the poor
ones (a third of the loot per stamina) wait too, at most ``HOLD_S`` a day: the armies that
can take the rich ones may be busy for long, and the territory must not stand still.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

REFILL = 50      # stamina given back each day
RICH_LV = 3      # land level that counts as rich (same line as the group strike)


HOLD_S = 6 * 3600.0   # poor cells wait at most this long a day
DAY_S = 24 * 3600.0
GAP_S = 900.0         # a longer silence between two looks (agent stopped) does not count


def rich_need(cells, stamina: int) -> int:
    """Stamina the rich cells we can take and pay for right now would use."""
    return sum(c["need"] for c in cells
               if c["lv"] >= RICH_LV and c["beatable"] and 0 < c["need"] <= stamina)


class PoorHold:
    """How long the poor cells have waited today; on disk, a restart does not begin again."""

    def __init__(self, path=None):
        self.path = path
        self._s = None            # {"start", "used", "last"}; last = 0: not waiting just now

    def _load(self) -> dict:
        try:
            d = json.loads(Path(self.path).read_text(encoding="utf-8"))
            return {k: float(d[k]) for k in ("start", "used", "last")}
        except (OSError, ValueError, TypeError, KeyError):
            return {"start": 0.0, "used": 0.0, "last": 0.0}

    def ask(self, wanted: bool, now: float) -> float:
        """Seconds the poor cells may still wait today, 0 = they are free."""
        old = self._s if self._s is not None else self._load()
        s = dict(old)
        if s["last"] and 0 <= now - s["last"] <= GAP_S:
            s["used"] += now - s["last"]
        s["last"] = 0.0
        if wanted:
            if not 0 <= now - s["start"] < DAY_S:
                s = {"start": now, "used": 0.0, "last": 0.0}
            if s["used"] < HOLD_S:
                s["last"] = now
        self._s = s
        if s != old and self.path:
            try:
                Path(self.path).write_text(json.dumps(s), encoding="utf-8")
            except OSError:
                pass
        return HOLD_S - s["used"] if s["last"] else 0.0


def keep_for_refill(cells, stamina: int, refill: int = REFILL) -> tuple[set, dict]:
    """``(cells to leave alone, summary)``. ``cells``: dicts ``index, lv, need`` (stamina),
    ``value`` (richness), ``dist`` (to the city), ``beatable`` (False: the last forecasts
    said we can't take it — left alone too, but it does not use up the budget)."""
    short = [c for c in cells if c["lv"] >= RICH_LV and c["need"] > max(0, stamina)]
    short.sort(key=lambda c: (-c["value"], -c["lv"], c["dist"], c["index"]))
    budget, used, kept, free = max(0, stamina) + refill, 0, set(), 0
    for c in short:
        if used + c["need"] > budget and c["beatable"]:
            free += 1
            continue
        kept.add(c["index"])
        if c["beatable"]:
            used += c["need"]
    mine = [c for c in short if c["index"] in kept]
    return kept, {"stamina": max(0, stamina), "refill": refill, "cells": len(kept),
                  "need": used, "free": free,
                  "kinds": _kinds(c for c in mine if c["beatable"]),
                  "hard_kinds": _kinds(c for c in mine if not c["beatable"])}


def _kinds(cells) -> list[dict]:
    """How many cells of each resource and level, for the dashboard."""
    n = Counter((c.get("res") or "", int(c["lv"])) for c in cells)
    order = {"cereal": 0, "timber": 1, "stone": 2}
    return [{"res": r, "lv": lv, "n": k}
            for (r, lv), k in sorted(n.items(), key=lambda x: (order.get(x[0][0], 9), -x[0][1]))]
