import json

from nta_agent.execution.counterfactual import (
    best_counterfactual_order,
    detect_aoe,
    summarize_record,
)
from nta_agent.execution.ledger import FailureLedger
from nta_agent.execution.predictors.sim_bridge import SimUnavailable


class FakeBridge:
    def __init__(self, replay=None, cf=None, fail=False):
        self._replay, self._cf, self._fail = replay, cf, fail

    def replay(self, record):
        if self._fail:
            raise SimUnavailable("x")
        return self._replay

    def counterfactual(self, record, orders):
        if self._fail:
            raise SimUnavailable("x")
        return self._cf


def test_detect_aoe_true_when_one_attacker_hits_many_same_frame():
    hits = [{"by": "q1", "target": "a", "frame": 10},
            {"by": "q1", "target": "b", "frame": 10}]
    assert detect_aoe(hits) is True


def test_detect_aoe_false_for_single_target():
    assert detect_aoe([{"by": "q1", "target": "a", "frame": 10},
                       {"by": "q1", "target": "a", "frame": 12}]) is False


def test_summarize_record_adds_aoe_flag():
    br = FakeBridge(replay={"summary": {"self_dead": 1}, "enemy_ids": [4116],
                            "hits": [{"by": "q1", "target": "a", "frame": 1},
                                     {"by": "q1", "target": "b", "frame": 1}]})
    out = summarize_record(br, {"any": "record"})
    assert out["aoe"] is True
    assert out["enemy_ids"] == [4116]


def _cf(auto, tank, dps, **kw):
    by = {k: {"self_dead": v, "is_win": True} for k, v in
          (("auto", auto), ("tank_first", tank), ("dps_first", dps))}
    for k, v in kw.items():
        by[k].update(v)
    return FakeBridge(cf={"by_order": by})


def test_an_order_that_saves_troops_is_named():
    assert best_counterfactual_order(_cf(1, 0, 1), {}, 1) == {
        "best_order": "tank_first", "self_dead": 0, "real_dead": 1}


def test_no_better_order_is_no_advice():
    # ties used to go to tank_first, which then "proved" the tank_first lesson
    assert best_counterfactual_order(_cf(1, 1, 1), {}, 1)["best_order"] == "auto"
    assert best_counterfactual_order(_cf(1, 28, 30), {}, 1)["best_order"] == "auto"


def test_a_sim_that_misses_the_real_losses_is_not_trusted():
    assert best_counterfactual_order(_cf(9, 5, 6), {}, 2) is None      # live 2026-12-21


def test_failed_or_lost_orders_never_win():
    b = _cf(2, -1, 0, dps_first={"is_win": False})
    assert best_counterfactual_order(b, {}, 2)["best_order"] == "auto"


def test_counterfactual_none_on_sim_unavailable():
    assert best_counterfactual_order(FakeBridge(fail=True), {}, 1) is None
    assert summarize_record(FakeBridge(fail=True), {}) is None


def test_best_counterfactual_none_on_empty():
    assert best_counterfactual_order(FakeBridge(cf={"by_order": {}}), {}, 1) is None


def test_the_old_wrong_numbers_are_dropped_from_the_ledger(tmp_path):
    p = tmp_path / "f.json"
    good = {"best_order": "auto", "self_dead": 1, "real_dead": 1}
    p.write_text(json.dumps([
        {"id": "1", "ts": 1, "kind": "battle_loss",
         "context": {"self_dead": 1, "counterfactual": {"best_order": "dps_first", "self_dead": 28}}},
        {"id": "2", "ts": 2, "kind": "battle_loss", "context": {"self_dead": 1, "counterfactual": good}},
        {"id": "3", "ts": 3, "kind": "res_depletion", "context": {"resource": "iron"}}]), encoding="utf-8")
    assert [e.context for e in FailureLedger(p).all()] == [
        {"self_dead": 1}, {"self_dead": 1, "counterfactual": good}, {"resource": "iron"}]
