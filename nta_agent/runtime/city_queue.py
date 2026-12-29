"""What the player ordered about buildings, kept in two small files shared by the dashboard
and the agent process:

- ``pending_buildings.json``: farms / sawmills / quarries waiting to be built, as
  ``[{"index", "id"}]`` in the order asked (forts keep their own ``fort_queue``);
- ``held_builds.json``: building ids whose construction the player cancelled. The agent
  leaves them alone until the player lets them go again, or it would redo the very upgrade.
"""
from __future__ import annotations

import json
from pathlib import Path

from nta_agent.fileswap import swap_in


def _read(path) -> list:
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return rows if isinstance(rows, list) else []


def _save(path, rows: list) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    swap_in(tmp, p)


def load(path) -> list[dict]:
    out = []
    for r in _read(path):
        try:
            out.append({"index": int(r["index"]), "id": int(r["id"])})
        except (TypeError, KeyError, ValueError):
            continue
    return out


def add(path, index: int, build_id: int) -> None:
    rows = [r for r in load(path) if r["index"] != int(index)]
    _save(path, [*rows, {"index": int(index), "id": int(build_id)}])


def remove(path, index: int) -> bool:
    rows = load(path)
    keep = [r for r in rows if r["index"] != int(index)]
    if len(keep) == len(rows):
        return False
    _save(path, keep)
    return True


def held(path) -> set[int]:
    return {int(i) for i in _read(path) if isinstance(i, int)}


def hold(path, build_id: int) -> None:
    _save(path, sorted(held(path) | {int(build_id)}))


def release(path, build_id: int) -> None:
    _save(path, sorted(held(path) - {int(build_id)}))
