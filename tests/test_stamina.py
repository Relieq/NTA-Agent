"""The stamina stays right between two logins: the daily refill and the cells that fall."""
from datetime import datetime, timedelta, timezone

from nta_agent.data.config import GameConfig
from nta_agent.execution.heuristics import OccupyCell
from nta_agent.execution.occupy_planner import Candidate
from nta_agent.state import stamina
from nta_agent.state.schema import GameState
from nta_agent.state.store import apply_notify

MAIN = 300 * 600 + 300
SERVER = timezone(timedelta(hours=8))


def _at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=SERVER).timestamp()


def _state(have=0, free=False):
    st = GameState(source="api")
    st.main_city_index, st.resources.stamina, st.unlimited_stamina = MAIN, have, free
    return st


def test_fifty_come_back_at_six_server_time_once():
    st = _state(3)
    assert stamina.refill(st, _at(29, 23)) == 0            # the first look only sets the base
    assert stamina.refill(st, _at(30, 5, 59)) == 0
    assert stamina.refill(st, _at(30, 6, 1)) == 50 and st.resources.stamina == 53
    assert stamina.refill(st, _at(30, 6, 2)) == 0


def test_every_missed_day_counts_and_a_free_match_never():
    st, free = _state(), _state(free=True)
    for s in (st, free):
        stamina.refill(s, _at(27, 12))
        stamina.refill(s, _at(30, 7))
    assert st.resources.stamina == 150 and free.resources.stamina == 0


def test_a_number_the_server_pushed_is_not_added_to(monkeypatch):
    st = _state()
    stamina.refill(st, _at(30, 5))
    monkeypatch.setattr("nta_agent.state.store.time.time", lambda: _at(30, 6, 1))
    apply_notify(st, {"list": [{"type": 41, "data_41": {"flags": [16], "stamina": 50}}]})
    assert stamina.refill(st, _at(30, 6, 2)) == 0 and st.resources.stamina == 50


def test_a_push_about_something_else_is_not_the_stamina():
    st = _state()
    apply_notify(st, {"list": [{"type": 1, "data_1": {"flags": [8], "iron": 4, "stamina": 0}}]})
    assert not getattr(st, "_stamina_pushed", False)


def test_a_fallen_cell_costs_its_stamina_once():
    st, s = _state(10), stamina.Spending()
    assert s.look(st, {1}, {7}, {7: 3}) == 0
    assert s.look(st, {1, 7}, set(), {}) == 3 and st.resources.stamina == 7
    assert s.look(st, {1, 7}, set(), {}) == 0


def test_a_lost_or_unpaid_cell_costs_nothing():
    st, s = _state(2), stamina.Spending()
    s.look(st, {1}, {7, 8}, {7: 3, 8: 1})
    assert s.look(st, {1, 7}, set(), {}) == 0              # 3 needed, 2 there: no chest
    assert s.look(st, {1, 7, 8}, set(), {}) == 0           # 8 was given up before


def test_a_new_login_already_counts_what_fell_before_it():
    old, new, s = _state(10), _state(7), stamina.Spending()
    s.look(old, {1}, {7, 8}, {7: 3, 8: 2})
    assert s.look(new, {1, 7}, {8}, {}) == 0
    assert s.look(new, {1, 7, 8}, set(), {}) == 2 and new.resources.stamina == 5


def test_spending_is_left_to_a_server_that_pushes_it():
    st, s = _state(10), stamina.Spending()
    s.look(st, {1}, {7}, {7: 3})
    stamina.pushed(st, 1.0)
    assert s.look(st, {1, 7}, set(), {}) == 0


def test_an_unknown_map_forgets_nothing():
    st, s = _state(10), stamina.Spending()
    s.look(st, {1}, {7}, {7: 3})
    s.look(st, None, set(), {})
    assert s.look(st, {1, 7}, set(), {}) == 3


def test_the_rule_knows_what_a_cell_costs():
    rule, st = OccupyCell(config=GameConfig.load()), _state(10)
    rule._main = MAIN
    cand = Candidate(index=MAIN + 6, defenders=[{"id": 1}], hp=(3, 3), land_id=9)   # level 5
    assert rule._stamina_needs([cand]) == {MAIN + 6: 3} and rule._stamina_left(st, [cand]) == 7
