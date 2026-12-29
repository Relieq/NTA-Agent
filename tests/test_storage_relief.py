"""Storage grows as a last resort: chests go to waste and nothing else can use the resources
(user 2026-12-29: give this the lowest priority there is)."""
from types import SimpleNamespace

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
