from types import SimpleNamespace

import pytest

from nta_agent.execution.heuristics import ReviveInjured
from nta_agent.state.schema import GameState, User

MAIN = 100 * 600 + 100


def _state(injured, cereal=1000):
    st = GameState(source="api")
    st.user = User(uid="me")
    st.main_city_index = MAIN
    st.resources.cereal = cereal
    st.raw = {"player": {"mainCityIndex": MAIN, "injuryPawns": injured}}
    return st


class FakeActions:
    def __init__(self, armies, fail=False):
        self._armies = armies
        self.fail = fail
        self.cured = []

    def main_city_index(self):
        return MAIN

    def get_player_armys(self):
        return self._armies

    def cure_injury_pawn(self, index, army_uid, army_name, pawn_uid):
        if self.fail:
            raise RuntimeError("game/HD_CureInjuryPawn: ecode.500019")
        self.cured.append((index, army_uid, army_name, pawn_uid))
        return {}


def test_revives_into_home_army_with_room():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "Đội 1", "index": MAIN, "pawns": [{}] * 3}])
    rule = ReviveInjured(origin_source=lambda uid: "A")      # the pawn died in army A
    assert rule.applies(st, acts) is True
    rule.act(acts)
    assert acts.cured == [(MAIN, "A", "Đội 1", "d1")]


def test_without_a_known_origin_the_pawn_goes_to_the_rescue_army_not_a_spare():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": [{}] * 3}])
    rule = ReviveInjured()
    rule.applies(st, acts)
    rule.act(acts)
    assert acts.cured == [(MAIN, "", "Cứu Hộ", "d1")]


def test_a_busy_origin_army_falls_back_to_the_rescue_army_in_the_same_tick():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "Đội 1", "index": MAIN, "pawns": [{}] * 3}])
    real = acts.cure_injury_pawn

    def busy_first(index, army_uid, army_name, pawn_uid):
        if army_uid == "A":
            raise RuntimeError("game/HD_CureInjuryPawn: ecode.500011")   # leveling: 'army not found'
        return real(index, army_uid, army_name, pawn_uid)
    acts.cure_injury_pawn = busy_first
    rule = ReviveInjured(origin_source=lambda uid: "A")
    rule.applies(st, acts)
    rule.act(acts)
    assert acts.cured == [(MAIN, "", "Cứu Hộ", "d1")]


def test_creates_new_army_when_all_full():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": [{}] * 9}])
    rule = ReviveInjured()
    rule.applies(st, acts)
    rule.act(acts)
    assert acts.cured == [(MAIN, "", "Cứu Hộ", "d1")]


def test_skips_when_no_injured():
    st = _state([])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": []}])
    assert ReviveInjured().applies(st, acts) is False


def test_skips_below_resource_floor():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}], cereal=50)
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": []}])
    assert ReviveInjured(min_cereal=200).applies(st, acts) is False


def test_disabled_via_profile():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": []}])

    prof = SimpleNamespace(revive={"enabled": False})
    assert ReviveInjured(profile=prof).applies(st, acts) is False


def test_ecode_sets_cooldown_and_reraises():
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": []}], fail=True)
    rule = ReviveInjured()
    rule.applies(st, acts)
    with pytest.raises(RuntimeError):
        rule.act(acts)
    assert rule._cooldown == rule.fail_cooldown
    # next tick is gated by cooldown
    assert rule.applies(st, acts) is False


def test_caps_per_tick():
    st = _state([{"uid": "d1", "id": 3101, "lv": 2}, {"uid": "d2", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": [{}]}])
    rule = ReviveInjured(max_per_tick=1)
    rule.applies(st, acts)
    rule.act(acts)
    assert len(acts.cured) == 1 and acts.cured[0][3] == "d1"  # highest lv first


def test_500054_army_cap_backs_off_quietly():
    """When all city armies are full and the army cap is reached, revive can't
    create a new army (500054) — back off quietly (longer), don't re-raise/spam."""
    st = _state([{"uid": "d1", "id": 3101, "lv": 1}])

    class CapActions(FakeActions):
        def cure_injury_pawn(self, index, army_uid, army_name, pawn_uid):
            raise RuntimeError("game/HD_CureInjuryPawn: ecode.500054")

    acts = CapActions([{"uid": "A", "name": "D1", "index": MAIN, "pawns": [{}] * 9}])
    rule = ReviveInjured()
    assert rule.applies(st, acts) is True
    rule.act(acts)                       # must NOT raise
    assert rule._cooldown == rule.full_cooldown


def test_a_pawn_the_server_says_is_gone_is_set_aside_and_the_next_one_revived():
    # 500017 'pawn does not exist' for the best pick blocked every other revive
    st = _state([{"uid": "ghost", "id": 3101, "lv": 3}, {"uid": "d2", "id": 3101, "lv": 1}])
    acts = FakeActions([{"uid": "A", "name": "Cứu Hộ", "index": MAIN, "pawns": [{}] * 3}])
    real = acts.cure_injury_pawn

    def gone(index, army_uid, army_name, pawn_uid):
        if pawn_uid == "ghost":
            raise RuntimeError("game/HD_CureInjuryPawn: ecode.500017")
        return real(index, army_uid, army_name, pawn_uid)
    acts.cure_injury_pawn = gone
    ev = []
    rule = ReviveInjured(on_event=lambda k, d: ev.append((k, d)))
    rule.applies(st, acts)
    rule.act(acts)                                   # no exception, says which pawn
    assert ev[0][0] == "revive_skip" and ev[0][1]["pawn"] == "ghost"
    assert rule.applies(st, acts) is True
    rule.act(acts)
    assert [c[3] for c in acts.cured] == ["d2"]


# --- reviving comes first for cereal (user 2026-12-22) ---------------------------------

COSTS = {3101: 274}


def test_revive_cereal_is_half_of_recruit_plus_level_ups_at_the_match_price():
    from nta_agent.execution.injury import revive_cereal
    # engine updateCureCost: getPawnCost(id, u) for u < lv, halved; 274 x (1+2+4+6) / 2
    assert revive_cereal({"id": 3101, "lv": 4}, COSTS) == 1781
    assert revive_cereal({"id": 3101, "lv": 3}, COSTS) == 959
    assert revive_cereal({"id": 3999, "lv": 2}, COSTS, table_cereal=100) == 150


def test_the_next_revive_price_is_known_and_waited_for():
    rule = ReviveInjured(cost_source=lambda: COSTS)
    st = _state([{"uid": "x", "id": 3101, "lv": 4}], cereal=1000)
    assert rule.applies(st, FakeActions([])) is False      # 1781 needed, 1000 on hand
    assert rule.cereal_need == 1781
    st = _state([{"uid": "x", "id": 3101, "lv": 4}], cereal=1800)
    assert rule.applies(st, FakeActions([])) is True


def test_no_injured_no_hold():
    rule = ReviveInjured(cost_source=lambda: COSTS)
    rule.applies(_state([], cereal=5000), FakeActions([]))
    assert rule.cereal_need == 0


def test_the_composer_waits_while_a_revive_holds_the_cereal():
    from nta_agent.execution.heuristics import ArmyComposer
    comp = ArmyComposer(cereal_hold_source=lambda: 1781)
    comp.pawn_cost_source = lambda: {3305: 323}
    comp._cfg = lambda: None
    st = SimpleNamespace(resources=SimpleNamespace(cereal=2000), production={"cereal": 500})
    plan = {"actions": [{"op": "recruit", "pawn_id": 3305}]}
    wait = comp._waiting_for_resources(st, plan)
    assert wait and wait["have"] == 219 and wait["need"] == 323


def test_leveling_keeps_the_revive_cereal():
    from nta_agent.execution.heuristics import Leveling
    lv = Leveling(cereal_hold_source=lambda: 1781)
    st = SimpleNamespace(resources=SimpleNamespace(cereal=2000))
    assert lv._cereal(st) == 219
