"""_expansion_select simulates head by head (preset key without the loss) and stops at
the first head with a winner: the pick must equal the old 'simulate everything' one."""
from __future__ import annotations

import random
from types import SimpleNamespace

import pytest

from nta_agent.execution.advisor import Plan, best_plan
from nta_agent.execution.expansion import sort_key
from nta_agent.execution.heuristics import OccupyCell


class Cfg:
    def __init__(self, values):
        self.values = values

    def table(self, name):
        return {lid: {"lv": 1} for lid in self.values}


def _old_pick(rule, cands, plans_for, predict, mode, values, max_loss):
    scored = []
    for c in cands:
        plan = best_plan([c], plans_for, predict, distance=rule._plan_dist)
        if plan is None or not plan.prediction.win or plan.prediction.loss_percent > max_loss:
            continue
        key = sort_key(mode, owned_neighbors=c.owned_neighbors, land_value=values[c.land_id],
                       loss_percent=plan.prediction.loss_percent)
        if mode in ("octopus", "hybrid"):
            key = (1,) + key
        scored.append((key, rule._plan_dist(plan), plan))
    scored.sort(key=lambda t: (t[0], t[1]))
    return scored[0][2] if scored else None


@pytest.mark.parametrize("mode", ["spiral", "octopus", "hybrid"])
@pytest.mark.parametrize("seed", range(40))
def test_same_pick_as_simulating_everything(mode, seed, monkeypatch):
    rnd = random.Random(seed)
    values = {lid: rnd.choice([0, 10, 20, 40]) for lid in range(1, 6)}
    import nta_agent.execution.expansion as exp
    monkeypatch.setattr(exp, "land_value", lambda cfg, lid: values[lid])
    cands = [SimpleNamespace(index=1000 + k, land_id=rnd.randint(1, 5),
                             owned_neighbors=rnd.randint(1, 3)) for k in range(25)]
    verdict = {}
    for c in cands:
        for lab in ("a", "b"):
            verdict[(c.index, lab)] = SimpleNamespace(win=rnd.random() < 0.4,
                                                      loss_percent=rnd.choice([0, 0, 5, 30]))
    sims = []

    def plans_for(i):
        return [Plan(armies=[{"uid": lab, "index": i + d}], target=i, label=lab, prediction=None)
                for lab, d in (("a", 3), ("b", rnd_d[i]))]

    rnd_d = {c.index: rnd.randint(0, 6) for c in cands}

    def predict(plan):
        sims.append(plan.target)
        return verdict[(plan.target, plan.label)]

    prof = SimpleNamespace(occupy={"expansion": mode, "max_loss": 10},
                           army={"group": [], "presets": {}, "active": ""})
    rule = OccupyCell(profile=prof)
    rule._config = lambda: Cfg(values)
    rule._chest_pays = lambda c, cfg: False
    rule._plan_dist = lambda plan: abs(plan.armies[0]["index"] - plan.target)
    old = _old_pick(rule, cands, plans_for, predict, mode, values, 10)
    n_old = len(sims)
    sims.clear()
    new = rule._expansion_select(cands, plans_for, predict, mode)
    assert (old and (old.target, old.label)) == (new and (new.target, new.label))
    assert len(sims) <= n_old
    # nearest first, with the armies standing on fixed cells: same pick again
    spots = {"a": 1003, "b": 1019}
    fixed = lambda i: [Plan(armies=[{"uid": u, "index": at}], target=i, label=u, prediction=None)
                       for u, at in spots.items()]
    old = _old_pick(rule, cands, fixed, predict, mode, values, 10)
    sims.clear()
    new = rule._expansion_select(cands, fixed, predict, mode, starts=set(spots.values()))
    assert (old and (old.target, old.label)) == (new and (new.target, new.label))


def test_poor_cells_are_not_simulated_once_a_rich_one_wins(monkeypatch):
    import nta_agent.execution.expansion as exp
    monkeypatch.setattr(exp, "land_value", lambda cfg, lid: {1: 40, 2: 0}[lid])
    rich = SimpleNamespace(index=1, land_id=1, owned_neighbors=1)
    poor = [SimpleNamespace(index=10 + k, land_id=2, owned_neighbors=1) for k in range(30)]
    sims = []

    def plans_for(i):
        return [Plan(armies=[{"uid": "A", "index": i}], target=i, label="x", prediction=None)]

    def predict(plan):
        sims.append(plan.target)
        return SimpleNamespace(win=True, loss_percent=0)

    prof = SimpleNamespace(occupy={"expansion": "octopus", "max_loss": 0},
                           army={"group": [], "presets": {}, "active": ""})
    rule = OccupyCell(profile=prof)
    rule._config = lambda: Cfg({1: 0, 2: 0})
    rule._chest_pays = lambda c, cfg: False
    rule._plan_dist = lambda plan: 0
    assert rule._expansion_select(poor + [rich], plans_for, predict, "octopus").target == 1
    assert sims == [1]


def _line_rule(monkeypatch, value):
    import nta_agent.execution.expansion as exp
    monkeypatch.setattr(exp, "land_value", lambda cfg, lid: value[lid])
    prof = SimpleNamespace(occupy={"expansion": "octopus", "max_loss": 0},
                           army={"group": [], "presets": {}, "active": ""})
    rule = OccupyCell(profile=prof)
    rule._config = lambda: Cfg(value)
    rule._chest_pays = lambda c, cfg: False
    rule._plan_dist = lambda plan: abs(plan.armies[0]["index"] - plan.target)
    return rule


def _one_army(at):
    return lambda i: [Plan(armies=[{"uid": "A", "index": at}], target=i, label="x", prediction=None)]


def test_equally_rich_cells_are_tried_nearest_first(monkeypatch):
    rule = _line_rule(monkeypatch, {1: 3})
    cands = [SimpleNamespace(index=100 + k, land_id=1, owned_neighbors=1) for k in range(60, 0, -1)]
    sims = []

    def predict(plan):
        sims.append(plan.target)
        return SimpleNamespace(win=plan.target >= 103, loss_percent=0)
    assert rule._expansion_select(cands, _one_army(100), predict, "octopus", starts={100}).target == 103
    assert sims == [101, 102, 103]


def test_a_richer_cell_further_away_still_comes_first(monkeypatch):
    rule = _line_rule(monkeypatch, {1: 3, 4: 10})
    near = [SimpleNamespace(index=101 + k, land_id=1, owned_neighbors=1) for k in range(10)]
    far = SimpleNamespace(index=190, land_id=4, owned_neighbors=1)
    sims = []

    def predict(plan):
        sims.append(plan.target)
        return SimpleNamespace(win=True, loss_percent=0)
    assert rule._expansion_select([*near, far], _one_army(100), predict, "octopus",
                                  starts={100}).target == 190
    assert sims == [190]


def _clean(sims, bad=()):
    def predict(plan):
        sims.append(plan.target)
        return SimpleNamespace(win=plan.target not in bad, loss_percent=0)
    return predict


def _cells(*idx):
    return [SimpleNamespace(index=k, land_id=1, owned_neighbors=1) for k in idx]


def test_of_equal_cells_the_one_on_the_way_to_rich_land(monkeypatch):
    rule = _line_rule(monkeypatch, {1: 3})
    rule.rich_steps = lambda: {101: 5, 103: 1, 150: 0}
    sims = []
    pick = rule._expansion_select(_cells(101, 103, 150), _one_army(100), _clean(sims), "octopus",
                                  starts={100})
    assert pick.target == 103 and sims == [101, 103]        # 150 is over 5 minutes further
    assert rule._toward == {"steps": 1, "nearest_steps": 5, "nearest": 101, "forecasts": 1}


def test_the_way_to_rich_land_never_costs_a_loss_or_many_forecasts(monkeypatch):
    rule = _line_rule(monkeypatch, {1: 3})
    others = list(range(80, 100)) + [102, 103, 104]
    rule._plan_dist = lambda plan: 0 if plan.target == 101 else 1
    rule.rich_steps = lambda: {101: 5, **{c: 1 for c in others}}
    sims = []
    pick = rule._expansion_select(_cells(101, *others), _one_army(100), _clean(sims, bad=others),
                                  "octopus")
    # without starts every cell is tried anyway: their verdicts are reused, none is asked twice
    assert pick.target == 101 and len(sims) == len(others) + 1
    sims.clear()
    rule._plan_dist = lambda plan: abs(plan.armies[0]["index"] - plan.target) / 10
    pick = rule._expansion_select(_cells(101, *others), _one_army(101), _clean(sims, bad=others),
                                  "octopus", starts={101})
    assert pick.target == 101 and len(sims) == 1 + 8


def test_no_map_or_spiral_keeps_the_nearest(monkeypatch):
    rule = _line_rule(monkeypatch, {1: 3})
    for mode, steps in (("octopus", {}), ("spiral", {101: 5, 103: 1})):
        rule.rich_steps = lambda steps=steps: steps
        assert rule._expansion_select(_cells(101, 103), _one_army(100), _clean([]), mode,
                                      starts={100}).target == 101
