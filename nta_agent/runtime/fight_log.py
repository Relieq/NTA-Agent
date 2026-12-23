"""Cells the agent attacked lately, read from its event log (only what was added since the
last look)."""
from __future__ import annotations

import json
import time
from pathlib import Path

KEEP_S = 3 * 86400.0


class RecentFights:
    def __init__(self, *paths, clock=time.time):
        self.paths = [Path(p) for p in paths]   # oldest first
        self._clock = clock
        self._at: dict[Path, int] = {}
        self._rows: list[tuple[float, int]] = []

    def cells(self) -> list[int]:
        """One entry per attack of the last 3 days in THIS match."""
        for p in self.paths:
            try:
                size = p.stat().st_size
                start = self._at.get(p, 0)
                if size < start:            # rotated: a new file under the same name
                    start = 0
                if size == start:
                    continue
                with p.open("rb") as f:
                    f.seek(start)
                    data = f.read(size - start)
            except OSError:
                continue
            end = data.rfind(b"\n") + 1     # a line still being written waits
            self._at[p] = start + end
            for line in data[:end].splitlines():
                if b'"new_game_reset"' in line:
                    self._rows.clear()
                if b'"target"' not in line or b'"order"' not in line:
                    continue
                try:
                    e = json.loads(line)
                    self._rows.append((float(e["ts"]), int(e["detail"]["target"])))
                except (ValueError, KeyError, TypeError):
                    continue
        since = self._clock() - KEEP_S
        self._rows = [r for r in set(self._rows) if r[0] >= since]
        return [c for _, c in self._rows]
