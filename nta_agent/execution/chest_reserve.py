"""Keep rich cells for the day stamina comes back (pure, no I/O).

A cell gives its chests only once, to whoever has the stamina at the moment it falls. Taken
without stamina a rich cell is just land, so the best of them wait for the next refill
(user 2026-12-29): enough to use up what will be on hand then. Rich cells beyond that, and
all poor ones, stay free to take: the territory keeps growing.
"""
from __future__ import annotations

REFILL = 50      # stamina given back each day
RICH_LV = 3      # land level that counts as rich (same line as the group strike)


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
    return kept, {"stamina": max(0, stamina), "refill": refill, "cells": len(kept),
                  "need": used, "free": free}
