"""Land near a city under protection is never attacked (the game's checkAttackByProtect)."""
from types import SimpleNamespace

import pytest

from nta_agent.execution.actions import Actions
from nta_agent.execution.heuristics import OccupyCell
from nta_agent.execution.predictors.battle import BattlePredictor
from nta_agent.execution.protection import Protection
from nta_agent.state.schema import GameState

W = 600
CITY = 200 * W + 300


def _state(season=0, **player):
    st = GameState(source="api")
    st.user.uid = "me"
    st.raw = {"world": {"season": {"type": season}, "players": [
        {"uid": "me", "mainCityIndex": 5, "farmType": 2},
        {"uid": "p", "mainCityIndex": CITY, "farmType": 2, **player}]}}
    return st


class _Acts:
    def __init__(self, left):
        self.left, self.asked = left, 0

    def get_protected_areas(self):
        self.asked += 1
        if isinstance(self.left, Exception):
            raise self.left
        return self.left


def test_only_land_within_six_steps_of_the_protected_city():
    p, a = Protection(clock=lambda: 1000.0), _Acts({CITY: 60_000})
    near, edge, far = CITY + 6, CITY + 3 + 3 * W, CITY + 4 + 3 * W
    assert p.until([near, edge, far], _state(), a) == {near: 1060.0, edge: 1060.0}


@pytest.mark.parametrize("state", [
    _state(season=1), _state(farmType=1), _state(isGiveupGame=True), _state(isSettled=True),
    _state(uid="me"), GameState(source="api")])
def test_nobody_protected_there_means_no_request_either(state):
    a = _Acts({CITY: 60_000})
    assert Protection().until([CITY + 1], state, a) == {} and a.asked == 0


def test_the_cell_is_free_once_the_protection_is_over_and_the_list_is_not_asked_every_time():
    now = [1000.0]
    p, a = Protection(clock=lambda: now[0]), _Acts({CITY: 60_000})
    assert p.until([CITY + 1], _state(), a)
    now[0] += 61
    assert p.until([CITY + 1], _state(), a) == {} and a.asked == 1
    now[0] += 120
    p.until([CITY + 1], _state(), a)
    assert a.asked == 2


def test_a_failed_request_keeps_what_was_known():
    now = [1000.0]
    p, a = Protection(clock=lambda: now[0]), _Acts({CITY: 600_000})
    p.until([CITY + 1], _state(), a)
    a.left, now[0] = OSError("down"), 1200.0
    assert p.until([CITY + 1], _state(), a) == {CITY + 1: 1600.0}


def test_reads_both_lists_of_the_reply():
    asked = []
    s = SimpleNamespace(request=lambda r, p: asked.append(r) or {
        "avoidWarAreas": {1: 10}, "avoidWarAreas2": {2: 20}})
    assert Actions(s).get_protected_areas() == {1: 10, 2: 20}
    assert asked == ["game/HD_GetAvoidWarDist"]


class _Game(_Acts):
    """My city with one weak cell next to it, near the other player's city."""
    home, cell = CITY + 8, CITY + 7

    def __init__(self, left, refuse=None):
        super().__init__(left)
        self.sent, self.refuse = [], refuse

    def get_area(self, i, no_record=True):
        if i == self.home:
            return {"data": {"owner": "me", "cityId": 1001, "hp": [1, 1], "armys": []}}
        if i == self.cell:
            return {"data": {"owner": "", "cityId": 0, "hp": [1, 1], "landId": 0,
                             "armys": [{"pawns": [{"id": 1, "hp": [50, 50]}]}]}}
        return {"data": {}}

    def select_armies(self, i, type_=0):
        return [{"index": self.home, "uid": "A", "pawns": [{"hp": 500}, {"hp": 500}], "state": None}]

    def occupy_cell(self, target, armies, **kw):
        self.sent.append(target)
        if self.refuse:
            raise RuntimeError("game/HD_OccupyCell: ecode." + self.refuse)
        return {}


def _turn(rule, st, game):
    rule._cooldown = 0
    if rule.applies(st, game):
        rule.act(game)


def test_no_attack_is_sent_at_a_protected_cell():
    st = _state()
    st.main_city_index = _Game.home
    rule = OccupyCell(radius=1, predictor=BattlePredictor())
    st.raw["world"]["players"][1]["mainCityIndex"] = CITY + 2      # five steps from the cell
    game = _Game({CITY + 2: 60_000})
    _turn(rule, st, game)
    assert game.sent == [] and rule.cell_verdicts[game.cell]["why"] == "protected"
    free = _Game({})
    _turn(OccupyCell(radius=1, predictor=BattlePredictor()), st, free)
    assert free.sent == [free.cell]


def test_an_unforeseen_refusal_is_not_repeated():
    st = GameState(source="api")
    st.user.uid, st.main_city_index = "me", _Game.home
    events = []
    rule = OccupyCell(radius=1, predictor=BattlePredictor())
    rule.on_event = lambda k, d=None: events.append(k)
    game = _Game({}, refuse="500134")
    _turn(rule, st, game)
    _turn(rule, st, game)
    assert game.sent == [game.cell] and "occupy_protected" in events and "occupy_error" not in events
