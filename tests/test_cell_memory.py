"""CellMemory: when an answer may be reused, and every reason to forget it."""
import copy

import pytest

from nta_agent.execution import territory
from nta_agent.execution.cell_memory import CellMemory, calm, signature
from nta_agent.execution.heuristics import OccupyCell
from nta_agent.execution.predictors.battle import BattlePredictor
from nta_agent.state.schema import GameState


def _area(*pawns, **kw):
    ps = [{"uid": str(1797000000000001 + k), "id": i, "lv": 2, "point": {"x": 4, "y": k}}
          for k, i in enumerate(pawns)]
    return {"owner": "", "hp": [3, 3], "armys": [{"uid": "n", "pawns": ps}] if ps else [], **kw}


class Server:
    def __init__(self, **cells):
        self.cells = {int(k[1:]): v for k, v in cells.items()}
        self.asked = []

    def __call__(self, i):
        self.asked.append(i)
        v = self.cells[i]
        if isinstance(v, Exception):
            raise v
        return copy.deepcopy(v)


def _mem():
    t = {"now": 1000.0}
    m = CellMemory(clock=lambda: t["now"])
    m.start_sweep("me")
    return m, t


def _ago(m, t, hours):
    t["now"] += hours * 3600
    m.start_sweep("me")


def test_guardians_are_asked_once_until_they_are_old():
    m, t = _mem()
    srv = Server(c1=_area(4110))
    m.read(1, srv)
    _ago(m, t, 5)
    assert m.read(1, srv)["armys"] and srv.asked == [1]
    _ago(m, t, 2)
    m.read(1, srv)
    assert srv.asked == [1, 1]


def test_an_empty_cell_is_remembered_for_a_shorter_time():
    m, t = _mem()
    srv = Server(c1=_area())
    m.read(1, srv)
    _ago(m, t, 0.5)
    m.read(1, srv)
    assert srv.asked == [1]
    _ago(m, t, 0.6)
    m.read(1, srv)
    assert srv.asked == [1, 1]


@pytest.mark.parametrize("area", [
    _area(4110, owner="someone"), _area(4110, cityId=1001), _area(4110, battle={"camp": 1}),
    {"hp": [3, 3], "armys": [{"owner": "p", "pawns": [{"id": 3305}]}]},
    {"hp": [3, 3], "armys": [{"pawns": [{"id": 4110, "isFight": True}]}]},
    {"hp": [3, 3], "armys": [{"pawns": [{"id": 4110, "hp": {0: 5, 1: 10}}]}]}, {}])
def test_a_cell_that_is_owned_fought_over_or_unknown_is_not_remembered(area):
    m, _t = _mem()
    m.read(1, Server(c1=area))
    assert len(m) == 0


def test_a_refusal_is_remembered_briefly_a_lost_connection_never():
    m, t = _mem()
    srv = Server(c1=RuntimeError("game/HD_GetAreaInfo: ecode.500000"), c2=TimeoutError("timed out"))
    for c in (1, 2):
        with pytest.raises((RuntimeError, TimeoutError)):
            m.read(c, srv)
    assert m.read(1, srv) == {} and len(m) == 1
    _ago(m, t, 0.2)
    with pytest.raises(RuntimeError):
        m.read(1, srv)


def test_another_match_or_account_starts_from_nothing():
    m, _t = _mem()
    m.read(1, Server(c1=_area(4110)))
    m.start_sweep("me")
    assert len(m) == 1
    m.start_sweep("me, new city")
    assert len(m) == 0


def test_a_cell_that_left_the_frontier_is_forgotten():
    m, _t = _mem()
    srv = Server(c1=_area(4110), c2=_area(4110))
    m.read(1, srv)
    m.read(2, srv)
    m.keep_only({2})
    assert set(m._cells) == {2}


def test_renewed_uids_in_the_same_order_are_the_same_guardians_reordered_ones_are_not():
    a, b, c = _area(1, 2, 3), _area(1, 2, 3), _area(1, 2, 3)
    for k, p in enumerate(b["armys"][0]["pawns"]):
        p["uid"] = str(1799000000000001 + k)
    for k, p in enumerate(c["armys"][0]["pawns"]):
        p["uid"] = str(1799000000000009 - k)
    assert signature(a) == signature(b) != signature(c)
    assert calm(a)


def _seen(before, after):
    m, _t = _mem()
    srv = Server(c1=before, c2=_area(7))
    m.read(1, srv)
    m.read(2, srv)
    m.start_sweep("me")
    m.read(1, srv)
    srv.cells[1] = after
    return m, m.still_true(1, srv)


def test_the_check_before_an_attack():
    m, ok = _seen(_area(4110), _area(4110))
    assert ok and len(m) == 2
    m, ok = _seen(_area(4110), _area(4110, battle={"camp": 1}))
    assert not ok and set(m._cells) == {2}          # a battle: only that cell
    m, ok = _seen(_area(4110), _area(4111))
    assert not ok and len(m) == 0                   # other guardians: the world changed
    m, ok = _seen(_area(4110), RuntimeError("lost"))
    assert not ok and set(m._cells) == {2}


def test_no_second_question_for_a_cell_asked_in_this_sweep():
    m, _t = _mem()
    srv = Server(c1=_area(4110))
    m.read(1, srv)
    assert m.still_true(1, srv) and srv.asked == [1]


# ---- through the rule ---------------------------------------------------- #
CITY = 100 * 600 + 100
CELL = CITY + 5


class Acts:
    def __init__(self):
        self.asked, self.sent = [], []
        self.areas = {CELL: {"owner": "", "hp": [3, 3], "armys": [{"pawns": [
            {"uid": "1", "id": 4110, "hp": [50, 50]}]}]}, CELL + 1: {"hp": [1, 1]}}
        self.army = {"uid": "A", "index": CITY, "pawns": [{"uid": "p", "hp": 900}], "state": 0}

    def get_area(self, i, **kw):
        self.asked.append(i)
        return {"data": copy.deepcopy(self.areas[i])}

    def get_player_armys(self):
        return [self.army]

    def select_armies(self, i, type_=0):
        return [self.army]

    def occupy_cell(self, target, armies, **kw):
        self.sent.append(target)


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setattr(territory, "scan_map", lambda *a, **k: {"frontier": {CELL, CELL + 1}, "owned": {CITY}})
    st = GameState(source="api")
    st.user.uid, st.main_city_index = "me", CITY
    return st, Acts(), OccupyCell(predictor=BattlePredictor(), use_sim=False)


def _sweep(st, acts, rule):
    acts.asked.clear()
    rule._cooldown = 0
    return rule.applies(st, acts)


def test_the_second_sweep_only_asks_about_the_cell_it_attacks(world):
    st, acts, rule = world
    assert _sweep(st, acts, rule) and sorted(acts.asked) == [CELL, CELL + 1]
    assert _sweep(st, acts, rule) and acts.asked == [CELL]
    rule.act(acts)
    assert acts.sent == [CELL]


def test_nobody_is_sent_on_an_outdated_memory(world):
    st, acts, rule = world
    ev = []
    rule.on_event = lambda k, d=None: ev.append(k)
    _sweep(st, acts, rule)
    rule._pending = None
    acts.areas[CELL]["armys"][0]["pawns"] = [{"uid": "9", "id": 4110, "hp": [9999, 9999]}]
    assert _sweep(st, acts, rule) is False and rule._pending is None and "cell_changed" in ev
    assert rule._cooldown == 0
    assert _sweep(st, acts, rule) is False          # fresh answer: that fight is lost


def test_a_cell_one_of_our_armies_stands_on_is_always_asked(world):
    st, acts, rule = world
    _sweep(st, acts, rule)
    acts.army = {**acts.army, "index": CELL + 1}
    _sweep(st, acts, rule)
    assert CELL + 1 in acts.asked
