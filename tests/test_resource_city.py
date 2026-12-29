"""Farms / sawmills / quarries ordered on the map, and cancelling constructions."""
import json
from types import SimpleNamespace

import pytest

from nta_agent.data.config import GameConfig
from nta_agent.execution import resource_city as rc
from nta_agent.execution.caps import policy_effect
from nta_agent.execution.heuristics import BuildOrder, ResourceBuild
from nta_agent.runtime import city_queue, fort_queue
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.state.schema import Building, GameState

pytestmark = pytest.mark.skipif(not (GameConfig().config_dir / "city.json").exists(),
                                reason="config tables not extracted")
CFG = GameConfig.load() if (GameConfig().config_dir / "city.json").exists() else None


def _state(res=9999, cap=20000, **lv):
    """``lv``: main / granary / warehouse / barracks levels."""
    st = GameState(source="api")
    ids = {"main": 2001, "granary": 2002, "warehouse": 2003, "barracks": 2004}
    st.builds = [Building(id=ids[k], lv=v, uid=k, index=7) for k, v in lv.items()]
    st.resources.timber = st.resources.stone = res
    st.warehouse_cap = st.granary_cap = cap
    st.build_queue, st.build_queue_slots, st.main_city_index = [], 2, 7
    return st


class Acts:
    def __init__(self, fail=None):
        self.calls, self.fail, self.queue = [], fail, []

    def _do(self, *call):
        if self.fail:
            raise RuntimeError(self.fail)
        self.calls.append(call)

    def create_city(self, index, bid):
        self._do("city", index, bid)

    def upgrade_build(self, index, uid=""):
        self._do("up", uid)

    def add_build(self, index, bid):
        self._do("add", bid)

    def cancel_build(self, index, uid):
        self._do("cancel", index, uid)

    def cancel_create_city(self, index):
        self._do("cancel_city", index)

    def build_queue(self):
        return self.queue


def test_which_building_a_land_takes_and_what_it_adds():
    assert rc.for_land(CFG, 3, 2) == 2201 and rc.for_land(CFG, 4, 5) == 2202
    assert rc.for_land(CFG, 5, 1) == 0 and rc.for_land(CFG, 1, 3) == 0   # level 1 / no resource
    # the building's yield replaces the land's own (engine getPlayerCellOutput)
    assert rc.gain(CFG, 2202, {"type": 4, "lv": 2, "timber": 4}) == 35 - 4
    assert rc.missing(CFG, 2201, _state(main=5, granary=2).builds) == {2002: 3}
    assert rc.kinds(CFG, 2)["2203"]["cap"] == 7


def test_policy_raises_the_cap():
    st = _state(main=5)
    st.raw = {"player": {"policySlots": {"1": {"id": 1024}, "2": {"id": 1024}, "3": {"id": 0}}}}
    assert policy_effect(st, CFG, 31) == 3
    assert policy_effect(_state(main=5), CFG, 31) == 0


def _rule(rows, forts=(), **kw):
    events, removed = [], []
    r = ResourceBuild(config=CFG, pending_source=lambda: rows, forts_source=lambda: list(forts),
                      remove_fn=removed.append, on_event=lambda k, d: events.append((k, d)), **kw)
    return r, removed, events


FARM = {"index": 50, "id": 2201}


def test_builds_only_when_levels_and_resources_are_there():
    r, removed, events = _rule([FARM])
    act = Acts()
    assert not r.applies(_state(main=5, granary=2), act)
    assert not r.applies(_state(main=5, granary=3, res=649), act)
    assert r.applies(_state(main=5, granary=3), act)
    r.act(act)
    assert act.calls == [("city", 50, 2201)] and removed == [50] and events[0][0] == "city_building"


def test_a_ready_one_does_not_wait_behind_a_blocked_one_and_forts_go_first():
    rows = [{"index": 51, "id": 2202}, FARM]        # the sawmill asks for a warehouse level 3
    st = _state(main=5, granary=3)
    r, _, _ = _rule(rows)
    act = Acts()
    assert r.applies(st, act)
    r.act(act)
    assert act.calls == [("city", 50, 2201)]
    assert not _rule(rows, forts=[9])[0].applies(st, act)


@pytest.mark.parametrize("error, gone, raises", [
    ("ecode.500012", False, False), ("ecode.500033", False, False), ("ecode.500043", True, False),
    ("ecode.500041", True, False), ("timed out", False, True)])
def test_refusals(error, gone, raises):
    r, removed, _ = _rule([FARM])
    act = Acts(fail=error)
    assert r.applies(_state(main=5, granary=3), act)
    if raises:
        with pytest.raises(RuntimeError):
            r.act(act)
    else:
        r.act(act)
    assert bool(removed) is gone


def _order(cities, held=(), forts=(), **kw):
    return BuildOrder(sequence=[2004], config=CFG, cities_source=lambda: cities,
                      held_source=lambda: set(held), pending_forts_source=lambda: list(forts), **kw)


def _step(rule, st):
    act = Acts()
    if rule.applies(st, act):
        rule.act(act)
    return act.calls


def test_the_storage_an_order_asks_for_is_raised_first():
    st = _state(main=6, granary=2, warehouse=3, barracks=3)
    assert _step(_order([FARM]), st) == [("up", "granary")]
    assert _step(_order([]), st) == [("up", "barracks")]            # nothing ordered: as usual
    st = _state(main=2, granary=2, warehouse=2, barracks=1)         # held back by the main hall
    assert _step(_order([FARM]), st) == [("up", "main")]


def test_construction_waits_while_an_order_only_lacks_resources():
    st = _state(main=6, granary=3, warehouse=3, barracks=3, res=640)
    rule = _order([FARM])
    assert _step(rule, st) == [] and rule._stage == "city"


@pytest.mark.parametrize("cities, forts", [([FARM], []), ([], [9])])
def test_a_price_above_the_warehouse_raises_it_instead_of_waiting_forever(cities, forts):
    st = _state(main=6, granary=3, warehouse=3, barracks=3, res=600, cap=600)
    assert _step(_order(cities, forts=forts), st) == [("up", "warehouse")]


def test_a_cancelled_building_is_left_alone():
    st = _state(main=6, granary=2, warehouse=3, barracks=3)
    assert _step(_order([], held=[2004]), st) == []
    assert _step(_order([FARM], held=[2002]), st) == [("up", "barracks")]
    # nor as the storage a dear upgrade needs
    st = _state(main=12, granary=5, warehouse=5, barracks=11, res=1500, cap=1500)
    assert _step(_order([]), st) == [("up", "warehouse")]
    assert _step(_order([], held=[2003]), st) == []


def _svc(tmp_path, act):
    from nta_agent.runtime.decision_service import DecisionService
    cfg = RuntimeConfig(distinct_id="x", log_dir=tmp_path)
    return cfg, DecisionService(act, CFG, cfg)


def test_cancelling_holds_the_building_first_and_only_that_step(tmp_path):
    act = Acts()
    act.queue = [{"uid": "b", "lv": 10, "id": 2004}]
    cfg, svc = _svc(tmp_path, act)
    cmd = {"action": "cancel_build", "uid": "b", "lv": 10, "build_id": 2004, "index": 7}
    svc._execute(cmd)
    assert act.calls == [("cancel", 7, "b")] and city_queue.held(cfg.held_builds_path) == {2004}
    city_queue.release(cfg.held_builds_path, 2004)
    with pytest.raises(ValueError):
        svc._execute({**cmd, "lv": 9})                 # already finished, level 10 runs now
    act.fail = "ecode.500000"
    with pytest.raises(RuntimeError):
        svc._execute(cmd)
    assert city_queue.held(cfg.held_builds_path) == set()   # not cancelled: not held


def test_dashboard_orders_and_cancels(tmp_path):
    from nta_agent.dashboard import server as s
    cfg = RuntimeConfig(distinct_id="x", log_dir=tmp_path)
    a, b, c = 600 * 5 + 1, 600 * 5 + 2, 600 * 5 + 3
    cfg.forts_path.write_text(json.dumps({
        "res_sites": [[1, 5, 2201, 31], [2, 5, 2201, 31]], "res_count": {"2201": 4},
        "res_kinds": {"2201": {"cap": 5}}, "res_building": [{"index": c, "id": 2202}]}),
        encoding="utf-8")
    assert not s.order_city(cfg, 7)["ok"]                       # not a cell for it
    assert s.order_city(cfg, a)["ok"] and s.order_city(cfg, a)["ok"]
    assert not s.order_city(cfg, b)["ok"]                       # the queued one fills the cap
    assert city_queue.load(cfg.pending_cities_path) == [{"index": a, "id": 2201}]
    assert s.cancel_city(cfg, a) == {"ok": True, "sent": False}   # only waiting: just dropped
    fort_queue.add(cfg.pending_forts_path, 9)
    assert s.cancel_city(cfg, 9)["ok"] and fort_queue.load(cfg.pending_forts_path) == []
    assert s.cancel_city(cfg, c)["sent"] is True and not s.cancel_city(cfg, 123)["ok"]
    assert json.loads(cfg.commands_path.read_text(encoding="utf-8"))["action"] == "cancel_city"
    cfg.snapshot_path.write_text(json.dumps({"main_city_index": 7, "build_queue": [
        {"uid": "m", "id": 2001, "lv": 16, "index": 7}, {"uid": "n", "id": 2016, "lv": 1}]}),
        encoding="utf-8")
    refund = s.read_build_queue(cfg)["refund"]
    assert refund["n"] == {} and refund["m"] == CFG.build_upgrade(2001, 15).cost
    assert s.cancel_build(cfg, "m", 16)["ok"] and not s.cancel_build(cfg, "m", 15)["ok"]


def test_scan_reports_the_cells_and_what_stands(tmp_path):
    from nta_agent.runtime.fort_service import FortService
    main, farm, quarry, free = 60100, 60110, 60111, 60112
    world = SimpleNamespace(
        match_ratio=lambda owned: 1.0, detect=lambda owned: "m", passable=lambda i: True,
        lv=lambda i: 3, land=lambda i: {"occupy": 1, "type": 5, "lv": 3, "stone": 7})
    st = GameState(source="api")
    st.user = SimpleNamespace(uid="u")
    st.main_city_index = main
    st.raw = {"player": {"landCount": 4}}
    acts = SimpleNamespace(get_bt_city_queues=lambda: [{"index": quarry, "id": 2203,
                                                        "surplusTime": 5000, "needTime": 9000}])
    cfg = RuntimeConfig(distinct_id="x", log_dir=tmp_path)
    svc = FortService(cfg, acts, world=lambda: world, max_count_fn=lambda b: 20, scan=lambda *a, **k: {
        "owned": {main, farm, quarry, free}, "cities": {main: 1, farm: 3}})
    svc.tick(st)
    d = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert d["res_sites"] == [[free % 600, free // 600, 2203, 33]]
    assert d["res_count"] == {"2201": 1, "2202": 0, "2203": 1}
    assert d["fort_count"] == 0 and d["building"] == [] and d["res_building"][0]["surplus_s"] == 5
    svc.rescan()
    cfg.forts_path.unlink()
    svc.tick(st)
    assert cfg.forts_path.exists()          # same land, but told to look again
