"""Pure readers for the operational-spine seam files (state.json, events.jsonl)."""
from __future__ import annotations

import json
from pathlib import Path


def read_state(path: Path) -> dict:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return {"ok": False}
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return {"ok": False}
    if not isinstance(data, dict):
        return {"ok": False}
    return {"ok": True, **data}


def read_json_array(path: Path) -> list:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    return data if isinstance(data, list) else []


TAIL_MAX = 8 * 1024 * 1024   # how far back a filtered read may go


def _lines_from_end(f, limit: int):
    """Lines of an open binary file, last first, reading 128 KB at a time and at most
    about ``limit`` bytes. The event log grows to tens of MB; reading all of it on every
    poll made the whole dashboard slow (seconds per request at 25 MB)."""
    pos = f.seek(0, 2)
    stop = max(0, pos - limit)
    rest = b""
    while pos > stop:
        step = min(128 * 1024, pos)
        pos -= step
        f.seek(pos)
        parts = (f.read(step) + rest).split(b"\n")
        rest = parts[0]                      # maybe cut in half: completed by the next block
        yield from reversed(parts[1:])
    if pos == 0:
        yield rest


def tail_events(path: Path, n: int = 50, skip=(), only: str = "") -> list[dict]:
    """The last ``n`` events, oldest first. ``skip``: kinds to leave out (routine lines
    such as ``tick``), so ``n`` counts only the ones asked for. ``only``: one kind to keep."""
    skip = set(skip or ())
    want = only.encode()     # a cheap test before parsing the line
    out: list[dict] = []
    if n <= 0:
        return out
    try:
        with open(path, "rb") as f:
            for line in _lines_from_end(f, TAIL_MAX):
                if not line.strip() or (want and want not in line):
                    continue
                try:
                    obj = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(obj, dict) and obj.get("kind") not in skip \
                        and (not only or obj.get("kind") == only):
                    out.append(obj)
                    if len(out) >= n:
                        break
    except OSError:
        return []
    return out[::-1]
