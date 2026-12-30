"""Group strike: a rich land only the WHOLE farm group can take is taken the dig way
(user 2026-12-21: the agent never gathered the group; the player drew digs by hand)."""
from types import SimpleNamespace

from nta_agent.execution.advisor import Plan
from nta_agent.execution.heuristics import OccupyCell

W = 600
RICH = 100 * W + 105
EASY = 100 * W + 90
GROUP = ("g1", "g2", "g3")


def _army(uid, at, state=0):
    return {"uid": uid, "name": uid, "index": at, "state": state,
            "pawns": [{"uid": f"{uid}-p", "id": 3305, "hp": {0: 100, 1: 100}}]}


class Acts:
    def __init__(self, armies):
        self.armies = armies

    def get_player_armys(self):
        return self.armies


def _rule(events):
    prof = SimpleNamespace(occupy={"max_loss": 0, "expansion": "octopus"},
                           army={"group": list(GROUP), "presets": {}, "active": ""})
    r = OccupyCell(profile=prof, on_event=lambda k, d=None: events.append((k, d)))
    r._land_lv = lambda c: 5 if c.index == RICH else 1
    return r


def _cands():
    return [SimpleNamespace(index=EASY, land_id=1), SimpleNamespace(index=RICH, land_id=9)]


def _plans_for(armies):
    """Co-located armies only: every army alone, plus all armies standing on one cell."""
    def pf(i):
        out = [Plan(armies=[a], target=i, label=a["uid"], prediction=None) for a in armies]
        spots = {a["index"] for a in armies}
        if len(armies) > 1 and len(spots) == 1:
            out.append(Plan(armies=list(armies), target=i, label="all", prediction=None))
        return out
    return pf


def _predict(plan):
    # an easy cell falls to one army; the rich one only to three together
    need = 3 if plan.target == RICH else 1
    return SimpleNamespace(win=len(plan.armies) >= need, loss_percent=0.0, pawn_survival=[])


STATE = SimpleNamespace(raw={}, main_city_index=0)


def test_a_scattered_group_is_gathered_next_to_the_rich_cell():
    ev = []
    r = _rule(ev)
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", RICH - 3)]
    r._dig_stage = lambda cell, members, *_: RICH - 1
    out = r._group_strike(_cands(), _plans_for(armies), _predict, Acts(armies), STATE, set())
    assert out == "gather"
    assert [k for k, _ in ev][:2] == ["group_strike", "dig_gather"]
    away, stage, cell = r._rally
    assert stage == RICH - 1 and cell == RICH and {a["uid"] for a in away} == {"g2", "g3"}


def test_the_assembled_group_attacks_together():
    # (unlocked, a group already standing together is plain expansion's: octopus takes the
    # richest winnable cell first) — once gathered for its target, it attacks with all
    import time
    ev = []
    r = _rule(ev)
    r._group_target = (RICH, time.time())
    armies = [_army(u, RICH - 1) for u in GROUP]
    out = r._group_strike(_cands(), _plans_for(armies), _predict, Acts(armies), STATE, set())
    assert isinstance(out, Plan) and out.target == RICH
    assert {a["uid"] for a in out.armies} == set(GROUP)


def test_a_busy_member_means_the_group_waits_for_it():
    ev = []
    r = _rule(ev)
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 1), _army("g3", EASY, state=1)]
    idle = armies[:2]
    out = r._group_strike(_cands(), _plans_for(idle), _predict, Acts(armies), STATE, set())
    assert out == "wait" and r._group_target[0] == RICH


def test_no_lock_when_part_of_the_group_can_take_it_or_the_whole_group_cannot():
    ev = []
    r = _rule(ev)
    armies = [_army(u, RICH - 1) for u in GROUP]
    easy_everywhere = lambda plan: SimpleNamespace(win=True, loss_percent=0.0)
    assert r._group_strike(_cands(), _plans_for(armies), easy_everywhere,
                           Acts(armies), STATE, set()) is None
    never = lambda plan: SimpleNamespace(win=False, loss_percent=100.0)
    assert r._group_strike(_cands(), _plans_for(armies), never, Acts(armies), STATE, set()) is None
    assert r._group_target is None and not [k for k, _ in ev if k == "group_strike"]


def test_a_taken_target_is_released_and_a_stale_one_is_given_up():
    ev = []
    r = _rule(ev)
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 1), _army("g3", EASY, state=1)]
    r._group_target = (RICH, 0.0)            # locked long ago, never attacked
    out = r._group_strike(_cands(), _plans_for(armies[:2]), _predict, Acts(armies), STATE, set())
    assert ("group_strike_drop" in [k for k, _ in ev]) and r._group_skip.get(RICH)
    assert out is None                        # cooled down: not picked again at once
    ev.clear()
    r2 = _rule(ev)
    r2._group_target = (RICH, 1e18)
    r2._group_strike([SimpleNamespace(index=EASY, land_id=1)], _plans_for(armies), _predict,
                     Acts(armies), STATE, set())
    assert ev[0][0] == "group_strike_done"


def test_a_cell_not_even_the_whole_group_takes_is_set_aside_for_the_next_ones():
    ev = []
    r = _rule(ev)
    r.group_strike_top = 1
    rich2 = RICH + 2
    r._land_lv = lambda c: {RICH: 5, rich2: 3}.get(c.index, 1)
    cands = _cands() + [SimpleNamespace(index=rich2, land_id=7)]
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", RICH - 3)]

    def pred(plan):        # the lv5 land is too strong even for all three; the lv3 one is not
        need = 9 if plan.target == RICH else (3 if plan.target == rich2 else 1)
        return SimpleNamespace(win=len(plan.armies) >= need, loss_percent=0.0, pawn_survival=[])
    r._dig_stage = lambda cell, members, *_: cell - 1
    assert r._group_strike(cands, _plans_for(armies), pred, Acts(armies), STATE, set()) is None
    assert r._group_strike(cands, _plans_for(armies), pred, Acts(armies), STATE, set()) == "gather"
    assert r._group_target[0] == rich2


def test_the_whole_group_is_judged_with_the_order_the_attack_will_use():
    ev = []
    r = _rule(ev)
    seen = []
    r._recall_order = lambda cand, default: seen.append(default) or "tank_first"
    armies = [_army(u, RICH - 1) for u in GROUP]
    import nta_agent.execution.order_strategies as os_
    orig = os_.colocated_orders
    got = []
    os_.colocated_orders = lambda grp, order="auto", **k: got.append(order) or orig(grp, order, **k)
    try:
        r._whole_group_wins(SimpleNamespace(index=RICH, land_id=9), armies, _predict, 0)
    finally:
        os_.colocated_orders = orig
    assert got == ["tank_first"]


def test_the_gathering_cell_leaves_room_for_the_whole_group():
    # a cell holds 5 armies: a stage other armies already fill is skipped, and one the
    # server just refused (500081) is not tried again at once
    ev = []
    r = _rule(ev)
    west, east = RICH - 1, RICH + 1
    r.territory_source = lambda: ({west, east}, [])
    members = [_army(u, RICH - 3) for u in GROUP]
    strangers = [_army(f"x{k}", west) for k in range(3)]
    assert r._dig_stage(RICH, members, members + strangers) == east
    r._stage_block[east] = 1e18
    assert r._dig_stage(RICH, members, members) == west


def test_the_group_strike_lock_survives_a_restart(tmp_path):
    f = tmp_path / "group_strike.json"
    r = _rule([])
    r.group_state_path = f
    r._group_target = (RICH, 123.0)
    again = _rule([])
    again.group_state_path = f
    assert again._group_target == (RICH, 123.0)
    again._group_target = None
    third = _rule([])
    third.group_state_path = f
    assert third._group_target is None


class _Trip:
    def __init__(self, active=None, prop=None):
        self._active, self.prop, self.started = active, prop, None

    def active(self):
        return self._active

    def uids(self):
        return {self._active["uid"]} if self._active else set()

    def propose(self, members, target, rows, books, travel_s, cereal=None, queue_s=0.0):
        self.seen = [a["uid"] for a in members]
        return self.prop

    def start(self, uid, k, march, stay):
        self.started = (uid, k)
        self._active = {"uid": uid}


class TripActs(Acts):
    moves: list

    def main_city_index(self):
        return 7

    def move_cell_army(self, armies, target, **kw):
        self.moves = [([a["uid"] for a in armies], target)]


def _lv_rule(ev, trip):
    r = _rule(ev)
    r.profile.leveling = {"enabled": True, "target_lv": 4}
    r.level_trip = trip
    r.config = False
    return r


def test_the_others_strike_while_one_army_is_home_leveling():
    # user 2026-12-21: no pause — the armies at hand lock what they can take together
    ev = []
    r = _lv_rule(ev, _Trip(active={"uid": "g3"}))
    r._dig_stage = lambda cell, members, *_: RICH - 1
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", 7)]

    def two_win(plan):
        return SimpleNamespace(win=len(plan.armies) >= (2 if plan.target == RICH else 1),
                               loss_percent=0.0, pawn_survival=[])
    out = r._group_strike(_cands(), _plans_for(armies), two_win, TripActs(armies),
                          SimpleNamespace(raw={}, main_city_index=7,
                                          resources=SimpleNamespace(exp_book=9, cereal=5000)), {"g3"})
    locks = [d for k, d in ev if k == "group_strike"]
    assert locks and locks[0]["armies"] == ["g1", "g2"]
    assert out == "gather" and [a["uid"] for a in r._rally[0]] == ["g2"]   # not g3


def test_a_cell_only_the_full_group_takes_waits_for_the_army_on_its_trip():
    ev = []
    r = _lv_rule(ev, _Trip(active={"uid": "g3"}))
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", 7)]
    out = r._group_strike(_cands(), _plans_for(armies), _predict, TripActs(armies),
                          SimpleNamespace(raw={}, main_city_index=7,
                                          resources=SimpleNamespace(exp_book=9, cereal=5000)), {"g3"})
    assert out is None and r._group_target is None


def test_between_strikes_one_army_goes_home_to_level():
    ev = []
    armies = [_army(u, RICH - 1) for u in GROUP]
    trip = _Trip(prop=(armies[1], [{"uid": "x"}, {"uid": "y"}], 1800.0, 300.0))
    r = _lv_rule(ev, trip)
    acts = TripActs(armies)
    out = r._group_strike(_cands(), _plans_for(armies), _predict, acts,
                          SimpleNamespace(raw={}, main_city_index=7,
                                          resources=SimpleNamespace(exp_book=9, cereal=5000)), set())
    assert out is None and r._group_target is None
    assert trip.started == ("g2", 2) and acts.moves == [(["g2"], 7)]
    assert ev[-1][0] == "level_trip" and ev[-1][1]["pawns"] == 2



def _leveling_state(*puids):
    return SimpleNamespace(raw={"player": {"pawnLevelingQueues": [
        {"puid": u, "index": 7, "needTime": 600000, "surplusTime": 600000} for u in puids]}},
        main_city_index=7, resources=SimpleNamespace(exp_book=0, cereal=0))


def _two_win(plan):
    return SimpleNamespace(win=len(plan.armies) >= (2 if plan.target == RICH else 1),
                           loss_percent=0.0, pawn_survival=[])


def test_a_member_leveling_at_home_is_away_and_the_others_strike():
    # live 2026-12-22: Đội 4 had pawns in the leveling queue after its trip; the lock took
    # it in and the four others stood idle for 35 min
    ev = []
    r = _rule(ev)
    r._dig_stage = lambda cell, members, *_: RICH - 1
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", 7)]
    out = r._group_strike(_cands(), _plans_for(armies), _two_win, Acts(armies),
                          _leveling_state("g3-p"), set())
    locks = [d for k, d in ev if k == "group_strike"]
    assert locks and locks[0]["armies"] == ["g1", "g2"]
    assert out == "gather" and [a["uid"] for a in r._rally[0]] == ["g2"]


def test_a_lock_is_dropped_at_once_when_a_member_starts_leveling():
    import time
    ev = []
    r = _rule(ev)
    r._group_target = (RICH, time.time())          # locked with all three
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 1), _army("g3", 7)]
    out = r._group_strike(_cands(), _plans_for(armies), _predict, Acts(armies),
                          _leveling_state("g3-p"), set())
    assert ("group_strike_drop", {"cell": RICH, "xy": [RICH % W, RICH // W],
                                  "why": "một đội đang nâng cấp"}) in ev
    assert out is None and r._group_target is None   # two can't take it: farm as usual


def _four(monkeypatch=None):
    """g1-g3 can take RICH together; g4 belongs to the group too but levels at home."""
    ev = []
    r = _rule(ev)
    r.profile.army["group"] = [*GROUP, "g4"]
    r._dig_stage = lambda cell, members, *_: RICH - 1
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", RICH - 3), _army("g4", EASY)]
    return ev, r, armies


def test_a_lock_survives_the_leveling_of_an_army_it_never_counted_on(tmp_path):
    # live 2026-12-23: Đội 2 leveled at home, each sweep dropped and re-took the same lock
    ev, r, armies = _four()
    r.group_state_path = tmp_path / "g.json"
    st = _leveling_state("g4-p")
    for _ in range(3):
        assert r._group_strike(_cands(), _plans_for(armies[:3]), _predict, Acts(armies), st, set()) == "gather"
    assert [k for k, _ in ev].count("group_strike") == 1
    assert "group_strike_drop" not in [k for k, _ in ev]
    again = _rule([])                          # and across a restart
    again.group_state_path = r.group_state_path
    assert again._group_target[0] == RICH and again._group_lock == set(GROUP)


def test_the_lock_still_goes_when_an_army_it_counts_on_levels():
    ev, r, armies = _four()
    r._group_strike(_cands(), _plans_for(armies[:3]), _predict, Acts(armies), _leveling_state("g4-p"), set())
    r._group_strike(_cands(), _plans_for(armies[:2]), _predict, Acts(armies),
                    _leveling_state("g4-p", "g3-p"), set())
    assert "group_strike_drop" in [k for k, _ in ev]


def test_wounded_locked_armies_heal_instead_of_waiting_for_one_not_coming():
    ev, r, armies = _four()
    st = _leveling_state("g4-p")
    r._group_strike(_cands(), _plans_for(armies[:3]), _predict, Acts(armies), st, set())
    for a in armies[:3]:
        a["index"] = RICH - 1
        a["pawns"][0]["hp"] = {0: 10, 1: 100}

    def predict(plan):
        full = all(p["hp"][0] == 100
                   for a in plan.armies for p in a["pawns"])
        return SimpleNamespace(win=len(plan.armies) >= 3 and full, loss_percent=0.0, pawn_survival=[])
    assert r._group_strike(_cands(), _plans_for(armies[:3]), predict, Acts(armies), st, set()) == "wait"
    assert "dig_heal_wait" in [k for k, _ in ev]


# ---- the order within one kind of army (live 2026-12-29, cell (149,352)) ---- #
def _shield(uid, at, hero=False):
    a = _army(uid, at)
    a["pawns"] = [{"uid": f"{uid}-p", "id": 3202, "lv": 3 if hero else 2, "hp": {0: 100, 1: 100}}]
    return a


def _hero_before_g3(plan):
    """Clean only with the archers ahead and the hero's army (g2) before the other shields."""
    o = [a["uid"] for a in plan.armies]
    if plan.target == RICH and len(o) < 3:
        return SimpleNamespace(win=False, loss_percent=100.0, pawn_survival=[])
    ok = plan.target != RICH or o == ["g1", "g2", "g3"]
    return SimpleNamespace(win=True, loss_percent=0.0 if ok else 11.1, pawn_survival=[])


def _plans_by_kind(armies):
    from nta_agent.execution.order_strategies import colocated_orders
    return lambda i: [Plan(armies=o, target=i, label=lab, prediction=None)
                      for lab, o in colocated_orders(armies)]


def test_the_strike_uses_the_order_the_cell_was_chosen_with():
    ev = []
    r = _rule(ev)
    r._dig_stage = lambda cell, members, *_: RICH - 1
    far = [_army("g1", RICH - 1), _shield("g2", RICH - 2, True), _shield("g3", RICH - 3)]
    assert r._group_strike(_cands(), _plans_by_kind(far), _hero_before_g3, Acts(far), STATE,
                           set()) == "gather"
    # gathered; the game now lists the two shield armies the other way round
    here = [_army("g1", RICH - 1), _shield("g3", RICH - 1), _shield("g2", RICH - 1, True)]
    out = r._group_strike(_cands(), _plans_by_kind(here), _hero_before_g3, Acts(here), STATE, set())
    assert isinstance(out, Plan) and [a["uid"] for a in out.armies] == ["g1", "g2", "g3"]
    assert "group_strike_drop" not in [k for k, _ in ev]


def test_another_line_up_is_tried_before_choosing_and_before_giving_up():
    import time
    here = [_army("g1", RICH - 1), _shield("g3", RICH - 1), _shield("g2", RICH - 1, True)]
    r = _rule([])
    assert r._whole_group_wins(_cands()[1], here, _hero_before_g3, 0)
    r = _rule([])                             # the lock came back from disk: no order known
    r._group_target = (RICH, time.time())
    out = r._group_strike(_cands(), _plans_by_kind(here), _hero_before_g3, Acts(here), STATE, set())
    assert isinstance(out, Plan) and [a["uid"] for a in out.armies] == ["g1", "g2", "g3"]


def test_no_extra_line_ups_for_a_cell_the_group_loses():
    here = [_army("g1", RICH - 1), _shield("g3", RICH - 1), _shield("g2", RICH - 1, True)]
    asked = []

    def lose(plan):
        asked.append(1)
        return SimpleNamespace(win=False, loss_percent=100.0)
    assert not _rule([])._whole_group_wins(_cands()[1], here, lose, 0)
    assert len(asked) == 2                    # archers first, shields first


def test_line_ups_skip_twins_and_keep_a_forced_order():
    from nta_agent.execution.order_strategies import lineup_orders
    g = [_army("a", 1), _army("b", 1), _shield("s", 1), _shield("h", 1, True)]
    def names(order):
        return [[x["uid"] for x in o] for _l, o in lineup_orders(g, order)]
    assert names("dps_first") == [["a", "b", "h", "s"]]      # a and b fight the same
    assert sorted(names("auto")) == [["a", "b", "h", "s"], ["h", "s", "a", "b"]]
    five = [{**_army(str(i), 1), "pawns": [{"id": 3305, "lv": i}]} for i in range(5)]
    assert len(lineup_orders(five)) == 12


def test_a_cell_set_aside_is_looked_at_again_when_an_army_comes_back():
    ev = []
    r = _rule(ev)
    r._dig_stage = lambda cell, members, *_: RICH - 1
    g = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", RICH - 3)]

    def strike(armies):
        return r._group_strike(_cands(), _plans_for(armies), _predict, Acts(armies), STATE, set())
    assert strike(g[:2]) is None and RICH in r._group_skip       # two are not enough
    r._group_eval.clear()
    assert strike(g[:2]) is None and not r._group_eval           # the same two: not computed again
    assert strike(g) == "gather"                                 # the third is back: at once


def _full_wait(ev, need=3):
    """g3 is home leveling; the rich cell falls only to ``need`` armies."""
    r = _lv_rule(ev, _Trip(active={"uid": "g3"}))
    armies = [_army("g1", RICH - 1), _army("g2", RICH - 2), _army("g3", 7)]
    st = SimpleNamespace(raw={}, main_city_index=7, resources=SimpleNamespace(exp_book=9, cereal=5000))

    def pred(plan):
        return SimpleNamespace(win=len(plan.armies) >= (need if plan.target == RICH else 1),
                               loss_percent=0.0, pawn_survival=[])

    def sweep(cands=None, excl=("g3",)):
        return r._group_strike(cands or _cands(), _plans_for(armies), pred, TripActs(armies), st, set(excl))
    return r, sweep


def test_leveling_is_held_while_a_cell_waits_for_the_whole_group():
    ev = []
    r, sweep = _full_wait(ev)
    assert r.leveling_hold() == set()
    assert sweep() is None
    assert [d["armies"] for k, d in ev if k == "full_group_wait"] == [["g3"]]
    assert r.leveling_hold() == set(GROUP)
    r.level_trip = _Trip(prop=("x",))         # g3 is done: nobody else goes home, all gather
    r._dig_stage = lambda cell, members, *_: RICH - 1
    assert sweep(excl=()) == "gather" and r.level_trip.started is None
    assert r._full_want is None and r.leveling_hold() == set(GROUP)      # now the lock's armies


def test_leveling_goes_on_when_even_the_whole_group_is_not_enough():
    ev = []
    r, sweep = _full_wait(ev, need=4)
    assert sweep() is None and r.leveling_hold() == set()


def test_the_wait_for_the_whole_group_ends():
    ev = []
    r, sweep = _full_wait(ev)
    sweep()
    sweep([SimpleNamespace(index=EASY, land_id=1)])                      # the cell is gone
    assert r.leveling_hold() == set() and ev[-2][0] == "full_group_wait_end"
    r._group_skip.clear()
    sweep()
    r._full_want = (RICH, r._full_want[1] - 2701)                        # 45 min
    assert r.leveling_hold() == set()
    r._group_skip.clear()
    sweep()
    assert r.leveling_hold() == set()                                    # not again right away


def _clean_from(side):
    """The whole group takes RICH from anywhere, but loses nobody only from ``side``."""
    def predict(plan):
        if plan.target != RICH:
            return SimpleNamespace(win=True, loss_percent=0.0, pawn_survival=[])
        won = len(plan.armies) == 3
        clean = won and {a["index"] for a in plan.armies} == {side}
        return SimpleNamespace(win=won, loss_percent=0.0 if clean else 2.2 if won else 100.0,
                               pawn_survival=[])
    return predict


def test_the_group_gathers_on_the_side_the_cell_was_judged_from():
    # live 2026-12-30: judged clean, gathered on the nearest side, where it costs 2.2%
    near, far = RICH - 1, RICH + W
    r = _rule([])
    r.territory_source = lambda: ({near, far}, [])
    armies = [_army("g1", RICH - 2), _army("g2", RICH - 3), _army("g3", RICH - 4)]
    out = r._group_strike(_cands(), _plans_for(armies), _clean_from(far), Acts(armies), STATE, set())
    assert out == "gather" and r._rally[1] == far
    there = [_army(u, far) for u in GROUP]
    out = r._group_strike(_cands(), _plans_for(there), _clean_from(far), Acts(there), STATE, set())
    assert isinstance(out, Plan) and out.target == RICH


def test_a_group_standing_on_the_wrong_side_steps_over():
    near, far = RICH - 1, RICH + W
    r = _rule([])
    r.territory_source = lambda: ({near, far}, [])
    armies = [_army(u, near) for u in GROUP]
    out = r._group_strike(_cands(), _plans_for(armies), _clean_from(far), Acts(armies), STATE, set())
    assert out == "gather" and r._rally[1] == far and len(r._rally[0]) == 3


def test_a_cell_clean_from_no_side_we_hold_is_not_locked():
    r = _rule([])
    r.territory_source = lambda: ({RICH - 1}, [])
    armies = [_army("g1", RICH - 2), _army("g2", RICH - 3), _army("g3", RICH - 4)]
    out = r._group_strike(_cands(), _plans_for(armies), _clean_from(RICH + W), Acts(armies),
                          STATE, set())
    assert out is None and r._group_target is None


def test_the_side_survives_a_restart(tmp_path):
    r, again = _rule([]), _rule([])
    r.group_state_path = again.group_state_path = tmp_path / "g.json"
    r._group_stage[RICH] = RICH + W
    r._group_target = (RICH, 123.0)
    assert again._group_target == (RICH, 123.0) and again._group_stage == {RICH: RICH + W}
