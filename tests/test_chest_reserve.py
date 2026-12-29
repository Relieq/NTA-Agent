"""Out of stamina the best rich cells wait for the next refill (user 2026-12-29)."""
from types import SimpleNamespace

from nta_agent.data.config import GameConfig
from nta_agent.execution.chest_reserve import keep_for_refill
from nta_agent.execution.heuristics import OccupyCell
from nta_agent.execution.occupy_planner import Candidate
from nta_agent.execution.predictors.battle import BattlePredictor
from nta_agent.state.schema import GameState

W = 600
MAIN = 100 * W + 100
LV5, LV3, LV1 = 305, 303, 301


def _c(i, lv=3, need=1, value=0, beatable=True):
    return {"index": i, "lv": lv, "need": need, "value": value or lv * 100, "dist": i,
            "beatable": beatable}


def test_the_richest_are_kept_up_to_one_refill_and_the_rest_stay_free():
    cells = [_c(i) for i in range(60)] + [_c(100 + i, 5, 3) for i in range(10)] + [_c(200, 1)]
    kept, info = keep_for_refill(cells, 0)
    assert {100 + i for i in range(10)} <= kept and 200 not in kept
    assert info["need"] == 50 and info["cells"] == 30 and info["free"] == 40


def test_a_richer_cell_found_later_takes_the_place_of_the_poorest_kept_ones():
    cells = [_c(i) for i in range(50)]                       # 50 stamina already set aside
    before, _ = keep_for_refill(cells, 0)
    after, info = keep_for_refill([*cells, _c(900, 5, 3)], 0)
    assert after - before == {900} and len(before - after) == 3 and info["need"] == 50


def test_cells_the_stamina_still_pays_for_are_not_kept():
    kept, _ = keep_for_refill([_c(1), _c(2, 5, 3)], 1)
    assert kept == {2}
    assert keep_for_refill([_c(1), _c(2, 5, 3)], 40)[0] == set()


def test_cells_we_cannot_take_do_not_use_up_the_refill():
    cells = [_c(i, 5, 3, beatable=False) for i in range(20)] + [_c(100 + i) for i in range(50)]
    kept, info = keep_for_refill(cells, 0)
    assert len(kept) == 70 and info["need"] == 50


def _rule(stamina, free=False):
    st = GameState(source="api")
    st.main_city_index, st.resources.stamina, st.unlimited_stamina = MAIN, stamina, free
    prof = SimpleNamespace(occupy={"expansion": "octopus", "max_loss": 0},
                           army={"group": [], "presets": {}, "active": ""})
    r = OccupyCell(profile=prof, config=GameConfig.load())
    r._main = MAIN
    return r, st


def _cand(idx, land):
    return Candidate(index=idx, defenders=[{"id": 1}], hp=(3, 3), land_id=land, owned_neighbors=1)


CANDS = [_cand(MAIN + 4, LV1), _cand(MAIN + 5, LV3), _cand(MAIN + 6, LV5)]


def test_the_rule_keeps_rich_cells_only_without_stamina():
    r, st = _rule(0)
    events = []
    r.on_event = lambda k, d: events.append(k)
    r._stamina = r._stamina_left(st, [])
    assert r._keep_rich(CANDS, st) == {MAIN + 5, MAIN + 6}
    r._keep_rich(CANDS, st)
    assert events == ["rich_kept"]                          # said once, not every sweep
    assert r.cell_verdicts[MAIN + 6]["why"] == "save"
    r._stamina = 50
    assert r._keep_rich(CANDS, st) == set() and r.chest_saving["cells"] == 0


def test_a_free_match_never_keeps_cells():
    r, st = _rule(0, free=True)
    r._stamina = r._stamina_left(st, [])
    assert r._keep_rich(CANDS, st) == set() and r.chest_saving is None
    assert r._chest_pays(CANDS[2], r._config())


def test_marches_under_way_already_spend_their_stamina():
    r, st = _rule(4)
    assert r._stamina_left(st, [CANDS[2]]) == 1             # a lv5 cell costs 3
    assert r._stamina_left(st, [CANDS[2], CANDS[2]]) == 0


def _sweep(stamina, free=False):
    from tests.test_occupy_rule import FakeActions
    st = GameState(source="api")
    st.user.uid, st.main_city_index, st.unlimited_stamina = "me", MAIN, free
    st.resources.stamina = stamina

    def cell(owner="", pawns=(), city=0, land=0):
        return {"owner": owner, "cityId": city, "landId": land, "hp": [3, 3],
                "armys": [{"pawns": [{"hp": h} for h in pawns]}] if pawns else []}
    act = FakeActions(
        areas={MAIN: cell("me", city=1001), MAIN - 1: cell(pawns=[50], land=LV5),
               MAIN - W: cell(pawns=[50], land=LV1)},
        armies=[{"index": MAIN, "uid": "A", "pawns": [{"hp": 500}, {"hp": 500}]}])
    prof = SimpleNamespace(occupy={"expansion": "octopus", "max_loss": 100},
                           army={"group": [], "presets": {}, "active": ""})
    r = OccupyCell(radius=1, predictor=BattlePredictor(), profile=prof, config=GameConfig.load())
    assert r.applies(st, act)
    r.act(act)
    return act.calls[0][1]


def test_a_whole_sweep_takes_the_poor_cell_without_stamina_and_the_rich_one_with_it():
    assert _sweep(0) == MAIN - W
    assert _sweep(10) == MAIN - 1
    assert _sweep(0, free=True) == MAIN - 1


def test_entering_a_match_tells_a_free_one_by_its_server_id():
    from nta_agent.io.api.session import GameSession
    for sid, free in ((100_012, True), (200_045, False), (1_100_003, False)):
        s = GameSession.__new__(GameSession)
        s.state, s._distinct_id, s._in_game = GameState(source="api"), "", True
        s.state.room_type = 2
        s._ask = lambda route, body: {"rst": {"player": {}}}
        s.enter_game(sid=sid, version="x")
        assert s.state.unlimited_stamina is free
        assert s.state.room_type == 2                       # a reconnect keeps the match type


# ---- with stamina back the rich cells come first (user 2026-12-29) ---- #
def test_poor_cells_wait_while_the_rich_can_use_all_the_stamina():
    r, st = _rule(4)
    events = []
    r.on_event = lambda k, d: events.append(k)
    for stamina, held in ((4, {MAIN + 4}), (3, {MAIN + 4}), (5, set())):
        r._stamina = stamina                               # lv3 costs 1, lv5 costs 3
        assert r._keep_rich(CANDS, st) == held, stamina
    assert events == ["poor_wait"]
    assert r.cell_verdicts[MAIN + 4]["why"] == "rich_first"


def test_poor_cells_are_free_when_the_stamina_is_of_no_use_to_the_rich():
    r, st = _rule(2)
    r._stamina = 2
    assert r._keep_rich([CANDS[0], CANDS[2]], st) == {MAIN + 6}     # 2 cannot pay a lv5
    r._stamina = 0
    assert MAIN + 4 not in r._keep_rich(CANDS, st)
    import time
    r._stamina = 4
    r._can = {MAIN + 5: (False, time.time()), MAIN + 6: (False, time.time())}
    assert r._keep_rich(CANDS, st) == set()                          # we cannot take them


def test_poor_cells_wait_six_hours_a_day_at_most_also_over_a_restart(tmp_path):
    from nta_agent.execution.chest_reserve import HOLD_S, PoorHold
    path = tmp_path / "poor_hold.json"
    h, t = PoorHold(path), 1_000_000.0
    assert h.ask(True, t) == HOLD_S
    for _ in range(18):                                    # 3 h
        t += 600
        left = h.ask(True, t)
    assert left == 3 * 3600
    t += 600
    h.ask(False, t)
    t += 7200                                              # free in between: not counted
    h = PoorHold(path)
    assert h.ask(True, t) == 3 * 3600 - 600
    while h.ask(True, t):
        t += 600
    assert h.ask(True, t + 600) == 0
    assert h.ask(True, 1_000_000.0 + 86400) == HOLD_S      # the next day


def test_spiral_takes_the_richest_first_when_stamina_is_short():
    from nta_agent.execution.advisor import Plan
    r, st = _rule(3)
    r.profile.occupy["expansion"] = "spiral"
    cells = [_cand(MAIN + 5, LV3), _cand(MAIN + 6, LV5)]
    cells[1].owned_neighbors = 3                           # spiral alone likes it less
    good = SimpleNamespace(win=True, loss_percent=0.0)

    def pick():
        return r._expansion_select(
            cells, lambda i: [Plan(armies=[{"uid": "A", "index": MAIN}], target=i, label="",
                                   prediction=None)], lambda p: good, "spiral").target
    r._stamina = 50
    r._keep_rich(cells, st)
    assert pick() == MAIN + 5
    r._stamina = 3
    r._keep_rich(cells, st)
    assert pick() == MAIN + 6
