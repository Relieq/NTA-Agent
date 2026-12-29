"""The forge panel's "what will happen" sentence must agree with the real rule."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from nta_agent.execution.forge import next_recast

JS = Path(__file__).parents[1] / "nta_agent/dashboard/static/forgeplan.js"
BASE = {6103: {"id": 6103, "exclusive_pawn": "3103", "forge_cost": "9,0,12"}}
EFF = {t: {"id": t, "value": "10,20", "odds": ""} for t in (36, 48, 17)}


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
@pytest.mark.parametrize("mins, lock, kind, rule", [
    ({"36.value": 16}, 0, "met", None),                            # one wish, already in
    ({"36.value": 16, "17.value": 12}, 0, "lock", "lock"),         # keep 36, roll the other
    ({"36.value": 16, "17.value": 12}, 36, "keep", "recast"),
    ({"36.value": 16, "17.value": 12}, 48, "blocked", None),       # locked on an unwanted line
    ({"36.value": 18, "17.value": 12}, 0, "roll", "recast"),
])
def test_plan_matches_the_recast_rule(tmp_path, mins, lock, kind, rule):
    lines = [(36, 16), (48, 11)]
    equip = {"uid": "6103_10", "lockEffect": lock,
             "attrs": [{"attr": [2, t, v, 0]} for t, v in lines]}
    d = next_recast([equip], BASE.get, EFF.get,
                    {"6103_10": {"budget": 120, "fixator_budget": 2, "mins": mins}},
                    {"iron": 999, "fixator": 9}, pools={6103: [36, 48, 17]})
    assert (d.kind if d else None) == rule
    row = {"exclusive": True, "lock_effect": lock, "iron_cost": 12,
           "fixator_per_recast": 1 if lock else 0,
           "effects": [{"type": t, "value": v, "odds": 0, "text": f"L{t}"} for t, v in lines]}
    draft = {"wish": sorted({int(k.split(".")[0]) for k in mins}), "mins": mins,
             "budget": 120, "fixator_budget": 2}
    mod = tmp_path / "forgeplan.mjs"
    mod.write_text(JS.read_text(encoding="utf-8"), encoding="utf-8")
    run = tmp_path / "run.mjs"
    run.write_text(f"import {{forgePlan}} from './forgeplan.mjs';"
                   f"console.log(JSON.stringify(forgePlan({json.dumps(row)},{json.dumps(draft)})))",
                   encoding="utf-8")
    out = json.loads(subprocess.run(["node", str(run)], capture_output=True, check=True).stdout)
    assert out["kind"] == kind
    if kind in ("lock", "keep"):
        assert "L36" in out["text"] and out["times"] == 2           # fixators run out first
