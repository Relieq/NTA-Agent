"""A policy chosen while armies march waits for the battles it would make worse."""
from types import SimpleNamespace

import pytest

from nta_agent.execution.predictors import sim_input
from nta_agent.execution.routing import Router, Terrain, plan
from nta_agent.runtime import policy_hold as ph
from nta_agent.state.schema import GameState

ROWS = {1042: {"type": 53, "value": "20,30,50"}, 1044: {"type": 55, "value": "1,2,3"},
        1001: {"type": 12, "value": "100"}, 1043: {"type": 54, "value": "30"}}
MAIN, HERE, CELL, OTHER = 60100, 60103, 60110, 60112


class Sim:
    """1042 costs a pawn on CELL; every other battle is clean."""

    def __init__(self):
        self.calls = 0

    def predict_armies(self, state, armies, *, target_index, **kw):
        self.calls += 1
        ids = [s["id"] for s in state.raw["player"]["policySlots"].values()]
        dead = 1042 in ids and target_index == CELL
        return SimpleNamespace(win=True, pawn_survival=[{"camp": 2, "alive": not dead}])


class Acts:
    def __init__(self):
        self._state = GameState(source="api")
        self._state.user.uid = "me"
        self._state.raw = {"player": {"policySlots": {"1": {"lv": 1, "id": 1044},
                                                      "3": {"lv": 3, "id": 0}}}}
        self.marches, self.sent = [], []
        self.router = Router(lambda: Terrain(main=MAIN, forts=frozenset(),
                                             owned=frozenset({HERE})))

    def march(self, uid, dest, secs, owner="me"):
        self.marches.append({"armyUid": uid, "owner": owner, "startIndex": HERE,
                             "targetIndex": dest, "surplusTime": secs * 1000})

    def get_marches(self):
        return {"list": self.marches}

    def get_player_armys(self, raw=False):
        return [{"uid": u, "index": HERE, "state": 1, "pawns": [{"uid": u}]} for u in "ABC"]

    def get_area(self, index):
        return {"data": {"hp": [1, 1], "armys": [{"owner": "", "pawns": [{"uid": "m", "id": 4109}]}]}}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr(sim_input, "_policy_rows", lambda: ROWS)
    monkeypatch.setattr(ph, "_policy_rows", lambda: ROWS)
    acts, now, events = Acts(), [1000.0], []
    hold = ph.PolicyHold(acts, tmp_path / "p.json", lambda k, d: events.append((k, d)),
                         clock=lambda: now[0], sim=Sim())
    return SimpleNamespace(acts=acts, now=now, events=events, hold=hold, path=tmp_path / "p.json",
                           send=lambda lv, pid: acts.sent.append((lv, pid)))


@pytest.mark.parametrize("pid", [1001, 1043])
def test_a_policy_with_no_part_in_taking_cells_is_never_checked(world, pid):
    world.acts.march("A", CELL, 60)
    assert world.hold.choose(3, pid) is True and world.hold._sim.calls == 0


def test_nobody_on_the_way_or_no_extra_death_sends_at_once(world):
    assert world.hold.choose(3, 1042) is True
    world.acts.march("A", OTHER, 60)          # that battle stays clean
    world.acts.march("B", HERE, 60)           # a move to our own cell
    world.acts.march("X", CELL, 60, owner="someone")
    assert world.hold.choose(3, 1042) is True and not world.hold.holds


def test_held_until_the_armies_enter_and_later_attacks_do_not_prolong_it(world):
    w = world
    w.acts.march("A", CELL, 240)
    assert w.hold.choose(3, 1042) is False
    assert w.events[-1][0] == "policy_hold" and w.events[-1][1]["wait_s"] == 240
    assert w.hold.view(3) == {"ceri_id": 1042, "until": 1240.0, "cells": [(CELL % 600, CELL // 600)]}
    w.acts.march("C", CELL, 900)              # sent afterwards
    w.now[0] += 100
    w.hold.tick(w.send)
    assert w.acts.sent == []
    w.acts.marches = w.acts.marches[1:]       # A is in the battle, C still marches
    w.hold.tick(w.send)
    w.hold.tick(w.send)
    assert w.acts.sent == [(3, 1042)] and not w.hold.holds


def test_a_march_that_never_ends_does_not_hold_for_ever(world):
    world.acts.march("A", CELL, 240)
    world.hold.choose(3, 1042)
    world.now[0] += 240 + ph.LATE_S + 1
    world.hold.tick(world.send)
    assert world.acts.sent == [(3, 1042)]


def test_survives_a_restart_and_a_new_choice_or_game_replaces_it(world):
    w = world
    w.acts.march("A", CELL, 240)
    w.hold.choose(3, 1042)
    again = ph.PolicyHold(w.acts, w.path, clock=lambda: w.now[0], sim=Sim())
    assert again.view(3)["ceri_id"] == 1042
    assert again.choose(3, 1001) is True and not again.holds
    w.hold.reset_for_new_game()
    assert not w.hold.holds and not w.path.exists()


def test_a_policy_chosen_in_the_game_drops_the_held_one(world):
    world.acts.march("A", CELL, 240)
    world.hold.choose(3, 1042)
    world.acts._state.raw["player"]["policySlots"]["3"]["id"] = 1001
    world.acts.marches = []
    world.hold.tick(world.send)
    assert world.acts.sent == [] and not world.hold.holds


def test_new_battles_are_forecast_with_the_policy_in_force_when_they_start(world):
    w = world
    w.acts.march("A", CELL, 240)
    w.hold.choose(3, 1042)
    assert w.hold.ids_at(w.acts._state, 1200.0) == (1044,)
    assert w.hold.ids_at(w.acts._state, 1300.0) == (1042, 1044)
    army = [{"uid": "B", "index": HERE}]
    w.acts.router.eta = lambda a, t: 100.0
    assert w.hold.state_for(w.acts._state, army, OTHER) is w.acts._state
    w.acts.router.eta = lambda a, t: 400.0
    seen = w.hold.state_for(w.acts._state, army, OTHER)
    assert {s["id"] for s in seen.raw["player"]["policySlots"].values()} == {1042, 1044}
    assert w.acts._state.raw["player"]["policySlots"]["3"]["id"] == 0       # the real one untouched


@pytest.mark.parametrize("dest,goes", [(CELL, False), (OTHER, True)])
def test_the_last_leg_is_checked_again_when_the_policy_changed_on_the_way(world, dest, goes):
    """A route with stops: chosen while the army is at a stop, so nothing to wait for."""
    own = frozenset(60000 + x + 600 * y for x in range(94, 108) for y in range(-6, 8))
    terrain = Terrain(main=MAIN, forts=frozenset(), owned=own)
    legs, dropped = [], []
    r = Router(lambda: terrain, on_event=lambda k, d: dropped.append(d) if k == "route_dropped" else None)
    r.policy, world.acts.router = world.hold, r
    world.acts.move_cell_army = lambda m, c, **k: legs.append(("move", c)) or {}
    world.acts.occupy_cell = lambda c, m, **k: legs.append(("occupy", c)) or {}
    start = 60085
    stops, _ = plan(start, dest, terrain, attack=True)
    assert stops
    r.send(world.acts, [{"uid": "A", "index": start}], dest, attack=True)
    world.acts._state.raw["player"]["policySlots"]["3"]["id"] = 1042
    for s in stops:
        r.tick(world.acts, [{"uid": "A", "index": s, "state": 0, "pawns": [{"uid": "p"}]}])
    assert (("occupy", dest) in legs) is goes
    assert [d["why"] for d in dropped] == ([] if goes else ["policy"]) and r.routes == []
