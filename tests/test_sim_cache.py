"""Exact-input forecast memory: same input -> same result without a new battle."""
import json
import sys
import textwrap

import pytest

from nta_agent.execution.predictors import sim_bridge
from nta_agent.execution.predictors.sim_bridge import SimBridge, SimUnavailable

COUNTING = textwrap.dedent(
    """
    import json, sys
    n = 0
    for line in sys.stdin:
        msg = json.loads(line)
        p = msg.get("params") or {}
        n += 1
        if p.get("boom"):
            out = {"id": msg["id"], "error": {"message": "boom"}}
        else:
            out = {"id": msg["id"], "result": {"isWin": True, "n": n, "survivors": {"pawns": [{"hp": 1}]},
                                               "timedOut": bool(p.get("slow"))}}
        sys.stdout.write(json.dumps(out) + "\\n")
        sys.stdout.flush()
    """
)


@pytest.fixture
def bridge(tmp_path):
    f = tmp_path / "s.py"
    f.write_text(COUNTING, encoding="utf-8")
    b = SimBridge(node=sys.executable, server_js=str(f), timeout=10)
    yield b
    b.close()


def _inp(**kw):
    return {"targetCellIndex": 5, "armies": [{"uid": "a", "index": 1, "pawns": [{"uid": "p", "hp": [9, 10]}]}], **kw}


def test_the_same_input_is_fought_once(bridge):
    a, b = bridge.forecast(_inp()), bridge.forecast(json.loads(json.dumps(_inp())))
    assert a["n"] == b["n"] == 1 and b["cached"] is True and "cached" not in a


@pytest.mark.parametrize("change", ["hp", "origin", "target", "order_of_pawns", "guardians"])
def test_any_change_is_a_new_battle(bridge, change):
    x, y = _inp(), _inp()
    for d in (x, y):
        d["armies"][0]["pawns"].append({"uid": "q", "hp": [10, 10]})
    if change == "hp":
        y["armies"][0]["pawns"][0]["hp"] = [8, 10]
    elif change == "origin":
        y["armies"][0]["index"] = 2
    elif change == "target":
        y["targetCellIndex"] = 6
    elif change == "order_of_pawns":
        y["armies"][0]["pawns"].reverse()
    else:
        y["enemyArmyConf"] = {"armys": [{"pawns": [{"id": 4110}]}]}
    assert bridge.forecast(x)["n"] == 1 and bridge.forecast(y)["n"] == 2


def test_a_caller_changing_the_result_does_not_change_the_memory(bridge):
    bridge.forecast(_inp())
    bridge.forecast(_inp())["survivors"]["pawns"][0]["hp"] = 99
    assert bridge.forecast(_inp())["survivors"]["pawns"][0]["hp"] == 1


def test_failures_and_unfinished_battles_are_not_remembered(bridge):
    for _ in range(2):
        with pytest.raises(SimUnavailable):
            bridge.forecast(_inp(boom=1))
    assert bridge.forecast(_inp(slow=1))["n"] == 3
    assert bridge.forecast(_inp(slow=1))["n"] == 4


def test_a_new_sidecar_forgets(bridge):
    bridge.forecast(_inp())
    bridge.close()                       # e.g. the game data was updated
    assert "cached" not in bridge.forecast(_inp())


def test_the_memory_is_bounded_and_expires(bridge, monkeypatch):
    monkeypatch.setattr(sim_bridge, "CACHE_MAX", 2)
    for t in (1, 2, 3):
        bridge.forecast(_inp(targetCellIndex=t))
    assert len(bridge._cache) == 2 and "cached" not in bridge.forecast(_inp(targetCellIndex=1))
    monkeypatch.setattr(sim_bridge, "CACHE_TTL_S", -1)
    assert "cached" not in bridge.forecast(_inp(targetCellIndex=1))
