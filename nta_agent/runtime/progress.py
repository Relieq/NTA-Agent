"""The dashboard's files kept fresh while the agent is in the middle of long work.

Choosing a cell can take minutes of battle forecasts, and everything the dashboard shows is
written once per tick, so it stood still for as long (user 2026-12-23: "2 phút trước").
``Progress`` is called between the steps of that work (each forecast, each cell read) and
writes at most every ``every_s``. It decides nothing; only the player's own chat goes out.
"""
from __future__ import annotations

import time

EVERY_S = 5.0


class Progress:
    def __init__(self, write, *, every_s: float = EVERY_S, clock=time.time):
        self._write = write            # write(busy_since)
        self.every_s = every_s
        self._clock = clock
        self._began = self._last = clock()
        self._writing = False

    def tick_done(self) -> None:
        """The tick's own writes just happened."""
        self._began = self._last = self._clock()

    def __call__(self) -> None:
        now = self._clock()
        if self._writing or now - self._last < self.every_s:
            return
        self._writing = True
        try:
            self._write(self._began)
        except Exception:      # a view must never cost the agent its work
            pass
        finally:
            self._writing = False
            self._last = self._clock()
