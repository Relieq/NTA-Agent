"""Storage grows as a last resort: chests go to waste and nothing else can use the resources
(user 2026-12-29: give this the lowest priority there is)."""
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from nta_agent.data.config import BuildUpgrade
from nta_agent.execution.heuristics import BuildOrder
from nta_agent.execution.storage_relief import (
    chest_income,
    leveling_spend,
    planned_spend,
    relief_upgrade,
)
from nta_agent.state.schema import Building, GameState

HALL, GRANARY, WAREHOUSE, SMITHY = 2001, 2002, 2003, 2008


class Cfg:
    """Smithy steps cost ``smithy`` timber+stone and take an hour; storage steps cost 300."""

    def __init__(self, smithy=1000):
        self.smithy = smithy

    def build_upgrade(self, bid, lv):
        if lv > 10 or bid not in (GRANARY, WAREHOUSE, SMITHY):
            return None
        n = self.smithy if bid == SMITHY else 300
        return BuildUpgrade(build_id=bid, level=lv, cost={"timber": n, "stone": n}, time=3600,
                            effects=[], prep_cond="")

    def build_base(self, _bid):
        return {}

    def max_count(self, _bid):
        return 1

    def in_city_build_ids(self, _rt=None):
        return [HALL, GRANARY, WAREHOUSE, SMITHY]

    def table(self, name):
        return {"landAttr": {2001: {"need_stamina": 1, "treasures_count": "3,4",
                                    "treasures_lv": "100,0,0"}},
                "treasure": {301: {"lv": 1, "count": "1,2", "weight": "500,500,500",
                                   "rewards": "1,0,60,120|2,0,60,120|3,0,60,120"}}}.get(name, {})


def _state(cereal=1000, timber=1000, stone=1000, stamina=50, smithy_lv=10):
    st = GameState(source="api")
    st.main_city_index, st.build_queue_slots = 5, 2
    st.granary_cap = st.warehouse_cap = 1000
    st.production = {"cereal": 200, "timber": 200, "stone": 200}
    r = st.resources
    r.cereal, r.timber, r.stone, r.stamina = cereal, timber, stone, stamina
    st.builds = [Building(5, HALL, 10, uid="h"), Building(5, GRANARY, 3, uid="g"),
                 Building(5, WAREHOUSE, 3, uid="w"), Building(5, SMITHY, smithy_lv, uid="s")]
    return st


ORDER = [HALL, SMITHY, GRANARY, WAREHOUSE]


def _bid(st, cfg=None, **kw):
    got = relief_upgrade(st, cfg or Cfg(), ORDER, **kw)
    return got and got[0].build_id


def test_the_storage_of_the_full_resource_is_raised():
    assert _bid(_state(timber=700, stone=700)) == GRANARY
    assert _bid(_state(cereal=100)) == WAREHOUSE


def test_nothing_without_stamina_or_with_room_left():
    assert _bid(_state(stamina=5)) is None
    assert _bid(_state(cereal=800, timber=800, stone=800)) is None


def test_planned_buildings_that_use_the_resources_come_first():
    # six one-hour smithy steps of 1000 are ahead: timber and stone will be spent
    st = _state(cereal=100, smithy_lv=2)
    assert planned_spend(st, Cfg(), ORDER)["timber"] == 6000
    assert _bid(st) is None
    assert _bid(st, Cfg(smithy=10)) == WAREHOUSE                    # they hardly use anything


def test_the_granary_does_not_take_wood_a_planned_building_needs():
    assert _bid(_state(timber=700, stone=700, smithy_lv=2)) is None


def test_cereal_the_soldiers_will_use_is_not_lost():
    st = _state(timber=700, stone=700)
    assert _bid(st, cereal_spend=lambda: 5000) is None
    assert _bid(st, cereal_spend=lambda: float("inf")) is None


def test_leveling_spend_stops_at_the_books():
    army = [{"pawns": [{"id": 1, "lv": 1}, {"id": 1, "lv": 2}, {"id": 1, "lv": 3}]}]

    def cost(p):
        return {"books": 2, "cereal": 100 * p["lv"]}
    assert leveling_spend(army, 3, 99, cost) == 100 + 200 + 200
    assert leveling_spend(army, 3, 2, cost) == 100


def test_chest_income_follows_the_stamina_but_not_past_what_fits_the_window():
    a, b, c = (chest_income(Cfg(), s)["timber"] for s in (2, 12, 100))
    assert 0 < a < b == c


# ---- the rule ------------------------------------------------------------------------------
def _rule(cfg, full=True, skip=(GRANARY, WAREHOUSE), events=None):
    t = [1000.0]
    prof = SimpleNamespace(build={"order": [HALL, SMITHY], "skip": list(skip)}, leveling={})
    rule = BuildOrder(config=cfg, profile=prof, bags_full_source=lambda: full,
                      clock=lambda: t[0],
                      on_event=lambda k, d: events.append((k, d)) if events is not None else None)
    return rule, t


def test_the_rule_raises_storage_only_when_nothing_else_can_be_built_and_bags_are_full():
    events = []
    calls = []
    act = SimpleNamespace(upgrade_build=lambda i, uid="": calls.append(uid),
                          get_player_armys=list)
    st = _state(timber=700, stone=700)
    rule, t = _rule(Cfg(), events=events)
    assert rule.applies(st, act)
    rule.act(act)
    assert calls == ["g"] and events[0][0] == "storage_relief"
    t[0] += 3600
    assert not rule.applies(st, act)                                 # once in six hours

    assert not _rule(Cfg(), full=False)[0].applies(st, act)          # chests still find room
    busy, _ = _rule(Cfg(smithy=10))
    assert busy.applies(_state(smithy_lv=2), act)
    busy.act(act)
    assert calls == ["g", "s"]                                       # any other building first


def test_a_waiting_revive_or_recruit_keeps_the_granary_as_it_is():
    rule, _ = _rule(Cfg())
    rule.cereal_wanted_source = lambda: 300
    assert not rule.applies(_state(timber=700, stone=700),
                            SimpleNamespace(get_player_armys=list))


# ---- storage never follows the ordinary build order (user 2026-12-29) ----------------------
def test_an_existing_storage_is_not_built_up_like_any_other_building():
    act = SimpleNamespace(get_player_armys=list)
    rule, _ = _rule(Cfg(), full=False, skip=())
    assert not rule.applies(_state(), act)                # affordable, but nothing goes to waste
    st = _state()
    st.builds = [b for b in st.builds if b.id != GRANARY]
    assert rule.applies(st, act) and rule._pending.build_id == GRANARY   # the first one is built


def test_a_soldier_job_dearer_than_the_granary_holds_raises_it():
    rule, _ = _rule(Cfg(), full=False)
    rule.cereal_wanted_source = lambda: 1200              # cap 1000: it could never be saved
    events = []
    rule.on_event = lambda k, d: events.append(d)
    act = SimpleNamespace(upgrade_build=lambda i, uid="": None, get_player_armys=list)
    assert rule.applies(_state(cereal=500, timber=500, stone=500), act)
    rule.act(act)
    assert events == [{"build_id": GRANARY, "level": 4, "resource": "cereal", "need": 1200}]


def test_the_status_says_what_holds_it_back():
    act = SimpleNamespace(get_player_armys=list)
    rule, t = _rule(Cfg(smithy=10))
    assert rule.applies(_state(smithy_lv=2), act)
    st = rule.storage_status
    assert st["stage"] == f"build:{SMITHY}" and st["bags_full"] is True
    assert [w["build_id"] for w in st["stores"]] == [GRANARY, WAREHOUSE]
    json.dumps(st, allow_nan=False)                       # the browser must be able to read it
    rule.cereal_wanted_source = lambda: 300
    t[0] += 61
    rule.applies(_state(), act)
    json.dumps(rule.storage_status, allow_nan=False)
    assert rule.storage_status["stores"][0]["soldiers_wait"] is True


def test_a_free_match_has_stamina_without_end():
    st = _state(timber=700, stone=700, stamina=0)
    assert _bid(st) is None
    st.unlimited_stamina = True
    assert _bid(st) == GRANARY


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_the_panel_shows_the_rules_own_verdict(tmp_path):
    act = SimpleNamespace(upgrade_build=lambda i, uid="": None, get_player_armys=list)
    ready, _ = _rule(Cfg())
    assert ready.applies(_state(timber=700, stone=700), act)
    held, _ = _rule(Cfg(), full=False)
    held.applies(_state(timber=700, stone=700), act)
    src = Path(__file__).parents[1] / "nta_agent/dashboard/static/storageview.js"
    (tmp_path / "v.mjs").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "run.mjs").write_text(
        "import {storageView} from './v.mjs';const h={nm:i=>'#'+i,num:String,dur:String};"
        f"console.log(JSON.stringify({json.dumps([ready.storage_status, held.storage_status])}"
        ".map(s=>storageView(s,1000,h))))", encoding="utf-8")
    out = subprocess.run(["node", str(tmp_path / "run.mjs")], capture_output=True, check=True)
    a, b = json.loads(out.stdout.decode("utf-8"))
    assert a["head"] == "Đủ điều kiện nâng #2002 cấp 3"
    assert b["head"] == "Chưa cần nâng kho"
    assert [c["ok"] for c in b["stores"][0]["checks"]].count(False) == 1   # only the bags
