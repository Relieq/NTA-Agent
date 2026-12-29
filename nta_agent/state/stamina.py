"""Keep the stamina right between two logins (pure, no I/O).

The login reply gives the true number, but later changes went unseen: on
2026-12-30 it still believed 0 an hour and a half after the daily refill, while the cells it
took were already dropping chests. So the two changes are applied here: +50 each day at 06:00
server time, and the cost of each cell of ours that falls. A number the server does push
always wins, and once it has pushed one we leave the spending to it.
"""
from __future__ import annotations

REFILL = 50                     # ui.stamina_desc_1: +50 every day at 06:00
RESET_UTC_S = 22 * 3600         # 06:00 at the server (UTC+8)
DAY_S = 86400


def _day(t: float) -> int:
    return int((t - RESET_UTC_S) // DAY_S)


def refill(state, now: float) -> int:
    """Add the refills due since the stamina was last known; returns what was added."""
    at = getattr(state, "_stamina_at", None)
    state._stamina_at = now
    if at is None or state.unlimited_stamina or not state.main_city_index:
        return 0
    add = REFILL * max(0, _day(now) - _day(at))
    if add:
        state.resources.stamina += add
        state._stamina_why = "refill"
    return add


def pushed(state, now: float) -> None:
    """The server told us the number: nothing older than ``now`` is due any more."""
    state._stamina_at = now
    state._stamina_why = "server"
    state._stamina_pushed = True


class Spending:
    """The cells our armies are out to take; each one that falls costs its stamina once."""

    def __init__(self):
        self.out: dict[int, int] = {}       # cell -> stamina it needs
        self._state = None                  # the login these belong to

    def look(self, state, owned, taken, coming: dict[int, int]) -> int:
        """``owned``: our cells now (None = unknown), ``taken``: cells our armies are heading
        to or fighting on, ``coming``: those of them that are still wild, with their cost."""
        fresh = state is not self._state    # a new login: its number already counts the fallen
        self._state = state
        spent = 0
        if owned is not None:
            for cell, need in list(self.out.items()):
                if cell in owned:
                    del self.out[cell]
                    have = state.resources.stamina
                    # without enough of it the game takes nothing and gives no chest
                    if not (fresh or state.unlimited_stamina
                            or getattr(state, "_stamina_pushed", False)) and 0 < need <= have:
                        state.resources.stamina = have - need
                        state._stamina_why = "spent"
                        spent += need
                elif cell not in taken:
                    del self.out[cell]      # lost, or called back
        self.out.update(coming)
        return spent
