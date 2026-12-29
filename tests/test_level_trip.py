"""Leveling trips: one farm army home to level a batch (user 2026-12-21)."""
from nta_agent.execution.heuristics import Leveling
from nta_agent.execution.level_trip import LevelTrip, batch
from tests.test_leveling_rule import MAIN, FakeActions, _army, _prof, _state

# pawnAttr rows: id*1000+lv -> cost "cereal|books", lv_time
ROWS = {3101000 + lv: {"lv_cost": f"1,0,100|7,0,{1 if lv < 3 else 2}", "lv_time": 600 * lv}
        for lv in range(1, 9)}
AWAY = MAIN + 10


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def test_batch_takes_lowest_first_within_books_and_time():
    a = _army("A", [("p3", 3), ("p2", 2), ("p9", 9)])
    pawns, secs = batch(a, 4, ROWS, books=10, max_session_s=3600)
    assert [p["uid"] for p in pawns] == ["p2", "p3"] and secs == 1200 + 1800
    pawns, _ = batch(a, 4, ROWS, books=1, max_session_s=3600)
    assert [p["uid"] for p in pawns] == ["p2"]             # books ran out
    pawns, _ = batch(a, 4, ROWS, books=10, max_session_s=1500)
    assert [p["uid"] for p in pawns] == ["p2"]             # an optional cap
    a6 = _army("H", [("h1", 5), ("h2", 5)])
    pawns, secs = batch(a6, 6, ROWS, books=10, max_session_s=None)
    assert len(pawns) == 2 and secs == 6000                # no cap by default: books decide


def test_propose_skips_a_walk_longer_than_the_stay_is_worth():
    trip = LevelTrip(ratio=3.0)
    a = _army("A", [("x", 3)], index=AWAY)                 # 1800 s of leveling
    assert trip.propose([a], 4, ROWS, 10, lambda _a: 700) is None
    assert trip.propose([a], 4, ROWS, 10, lambda _a: 600)[0]["uid"] == "A"


def test_propose_prefers_the_army_with_the_most_pawns_to_level():
    trip = LevelTrip()
    few = _army("F", [("a", 3)], index=AWAY)
    many = _army("M", [("b", 2), ("c", 3)], index=AWAY)
    busy = {**_army("B", [("d", 1), ("e", 1), ("f", 1)], index=AWAY), "state": 1}
    got = trip.propose([few, many, busy], 4, ROWS, 10, lambda _a: 60)
    assert got[0]["uid"] == "M" and len(got[1]) == 2


def test_trip_survives_a_restart(tmp_path):
    path = tmp_path / "level_trip.json"
    LevelTrip(path=path).start("A", 2, 300, 1800)
    again = LevelTrip(path=path)
    assert again.uids() == {"A"} and again.active()["k"] == 2
    again.finish()
    assert LevelTrip(path=path).active() is None


class TripActions(FakeActions):
    def __init__(self, armies):
        super().__init__(armies)
        self.moves = []

    def move_cell_army(self, armies, target, **kw):
        self.moves.append(([a["uid"] for a in armies], target))
        return {}


def _rule(trip, events):
    r = Leveling(profile=_prof(group=("A", "B"), target_lv=4), trip=trip,
                 on_event=lambda k, d: events.append((k, d)))
    r._rows = ROWS
    return r


def _rich(cereal=10000):
    st = _state()
    st.resources.cereal = cereal
    return st


def test_trip_marches_home_then_queues_its_batch_then_ends():
    clock = Clock()
    trip = LevelTrip(clock=clock)
    trip.start("A", 2, 300, 1800)
    events = []
    rule = _rule(trip, events)
    a = _army("A", [("p2", 2), ("p3", 3), ("p4", 4)], index=AWAY)
    b = _army("B", [("q1", 1)])                    # home and under target, but not on the trip
    acts = TripActions([a, b])
    assert rule.applies(_rich(), acts) is True
    rule.act(acts)
    assert acts.moves == [(["A"], MAIN)] and acts.calls == []
    a["index"] = MAIN                              # arrived
    for _ in range(2):
        rule._cooldown = 0
        assert rule.applies(_rich(), acts) is True
        rule.act(acts)
    assert acts.calls == [("level", "A", "p2"), ("level", "A", "p3")]
    rule._cooldown = 0
    assert rule.applies(_rich(), acts) is False   # batch queued, still leveling
    assert trip.active() is not None
    a["pawns"][0]["lv"], a["pawns"][1]["lv"] = 3, 4
    rule._cooldown = 0
    assert rule.applies(_rich(), acts) is False
    assert trip.active() is None
    assert events[-1][0] == "level_trip_done" and events[-1][1]["leveled"] == 2


def test_trip_ends_when_it_overstays():
    clock = Clock()
    trip = LevelTrip(clock=clock, slack_s=100)
    trip.start("A", 1, 300, 600)
    events = []
    rule = _rule(trip, events)
    acts = TripActions([_army("A", [("p2", 2)], index=AWAY)])
    clock.t += 2 * 300 + 600 + 101
    assert rule.applies(_rich(), acts) is False
    assert trip.active() is None and events[-1][1]["why"] == "quá giờ"


def test_trip_waits_at_home_for_cereal_without_a_refused_call():
    trip = LevelTrip()
    trip.start("A", 1, 60, 600)
    events = []
    rule = _rule(trip, events)
    acts = TripActions([_army("A", [("p3", 3)])])
    assert rule.applies(_rich(cereal=50), acts) is False
    assert acts.calls == [] and events[-1][0] == "level_trip_wait"
    assert events[-1][1]["short"] == ["lương"] and events[-1][1]["need"]["lương"] == 100
    rule._cooldown = 0
    assert rule.applies(_rich(cereal=500), acts) is True


def test_a_level_up_costs_this_matchs_price_and_needs_the_cereal_on_hand():
    # live 2026-12-21: 3101 lv3 cost 6 x 274 = 1644 cereal (table: 464) -> ecode.500012
    a = _army("A", [("p3", 3), ("q3", 3)])
    cost = {3101: 274}
    pawns, secs = batch(a, 4, ROWS, books=10, cost_map=cost, cereal=2000)
    assert [p["uid"] for p in pawns] == ["p3"] and secs == 1644    # 2 x 1644 > 2000
    assert batch(a, 4, ROWS, books=10, cost_map=cost, cereal=1000)[0] == []
    trip = LevelTrip(cost_source=lambda: cost)
    assert trip.propose([_army("A", [("p3", 3)], index=AWAY)], 4, ROWS, 10,
                        lambda _a: 60, cereal=1000) is None


def test_the_trip_waits_for_the_match_price_not_the_tables():
    trip = LevelTrip(cost_source=lambda: {3101: 274})
    trip.start("A", 1, 60, 600)
    events = []
    rule = _rule(trip, events)
    acts = TripActions([_army("A", [("p3", 3)])])
    assert rule.applies(_rich(cereal=1000), acts) is False
    assert events[-1][1]["need"]["lương"] == 1644 and acts.calls == []


def test_trip_waits_while_the_drill_ground_is_full():
    trip = LevelTrip()
    trip.start("A", 7, 300, 1800)
    events = []
    rule = _rule(trip, events)
    a = _army("A", [(f"p{i}", 2) for i in range(7)])
    acts = TripActions([a])
    for _ in range(9):                                     # the state never shows the queue
        rule._cooldown = 0
        if rule.applies(_rich(), acts):
            rule.act(acts)
    assert len(acts.calls) == 6 and trip.active() is not None
    first = acts.calls[0][2]
    next(p for p in a["pawns"] if p["uid"] == first)["lv"] = 3   # one is done
    rule._cooldown = 0
    assert rule.applies(_rich(), acts) is True
    rule.act(acts)
    assert len(acts.calls) == 7 and len({c[2] for c in acts.calls}) == 7


def test_no_trip_while_others_still_fill_the_leveling_queue():
    from types import SimpleNamespace

    from nta_agent.execution.army_health import leveling_wait_s
    a = {"uid": "A", "state": 0, "pawns": [{"uid": "p", "id": 3101, "lv": 2}]}
    t = LevelTrip()

    def go(queue_s, march=60):
        return t.propose([a], 3, ROWS, 10, lambda _a: march, queue_s=queue_s)
    alone = go(0)
    assert alone is not None
    assert go(3500) is None                          # an hour behind the others
    assert go(200)[2] == alone[2] + 140              # a short wait is part of the stay
    assert go(50)[2] == alone[2]                     # empty by the time it gets home
    q = [{"puid": "x", "surplusTime": 100_000, "needTime": 900_000}, {"puid": "y", "needTime": 600_000}]
    st = SimpleNamespace(raw={"player": {"pawnLevelingQueues": q, "_pawnLevelingQueuesAt": 1000.0}})
    assert leveling_wait_s(st, 1000.0) == 700 and leveling_wait_s(st, 1400.0) == 300
    assert leveling_wait_s(st, 9999.0) == 0 and leveling_wait_s(SimpleNamespace(raw={}), 5.0) == 0


def test_an_army_the_group_needs_gets_nothing_new_in_the_queue():
    trip, events = LevelTrip(clock=Clock()), []
    trip.start("A", 3, 300, 1800)
    rule = _rule(trip, events)
    a, b = _army("A", [("p2", 2), ("p3", 3)]), _army("B", [("q1", 1)])
    acts = TripActions([a, b])
    assert rule.applies(_rich(), acts) is True
    rule.act(acts)                                  # p2 queued
    rule.hold_source = lambda: {"A", "B"}
    rule._cooldown = 0
    assert rule.applies(_rich(), acts) is False and trip.active() is not None   # p2 finishes
    a["pawns"][0]["lv"] = 3
    for _ in range(3):
        rule._cooldown = 0
        assert rule.applies(_rich(), acts) is False   # neither the trip nor in place
    assert trip.active() is None and acts.calls == [("level", "A", "p2")]
    rule.hold_source = None
    rule._cooldown = 0
    assert rule.applies(_rich(), acts) is True
