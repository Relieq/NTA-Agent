"""Engine march formula + route choice. speed=360 -> 1 cell = 10 s (C), so the numbers are
the hand-computed cell counts x C divided by the engine's multiplier (the engine floors a
boosted leg at 1 s, so 1 cell must be well above that)."""
from itertools import pairwise, permutations
from types import SimpleNamespace

import pytest

from nta_agent.execution.routing import STOP_COST_S, Terrain, plan

W = 600
S = 360
C = 10


def i(x, y):
    return y * W + x


MAIN = i(100, 100)                      # block (100..101, 100..101)
FORT = i(100, 94)                       # 6 cells north of the block


def ring_cells(r=6):
    out = set()
    for x in range(100 - r, 102 + r):
        for y in range(100 - r, 102 + r):
            dx = max(100 - x, 0, x - 101)
            dy = max(100 - y, 0, y - 101)
            if 0 < dx + dy <= r:
                out.add(i(x, y))
    return out


T = Terrain(main=MAIN, forts=frozenset({FORT}), owned=frozenset(ring_cells() | {FORT}))


def test_ring_multiplier_uses_the_farther_end():
    assert T.leg_s(MAIN, i(104, 100), move=True, speed=S) == pytest.approx(C * (3 / 3.0))   # ring 3: x3
    assert T.leg_s(i(102, 100), i(104, 100), move=True, speed=S) == pytest.approx(C * (2 / 3.0))
    assert T.leg_s(i(106, 100), i(107, 100), move=True, speed=S) == pytest.approx(C * (1 / 1.5))  # ring 5->6


def test_city_to_fort_move_adds_x3_but_an_attack_does_not():
    assert T.leg_s(MAIN, FORT, move=True, speed=S) == pytest.approx(C * (6 / 4.5))   # 3 + ring 6 (1.5)
    assert T.leg_s(MAIN, FORT, move=False, speed=S) == pytest.approx(C * (6 / 1.5))


def test_no_speed_zone_around_a_fort():
    far_fort = Terrain(main=MAIN, forts=frozenset({i(200, 200)}))
    assert far_fort.leg_s(i(203, 200), i(205, 200), move=True, speed=S) == pytest.approx(C * (2))


def test_outside_the_ring_and_one_end_outside_is_plain_speed():
    assert T.leg_s(i(120, 100), i(130, 100), move=True, speed=S) == pytest.approx(C * (10))
    assert T.leg_s(MAIN, i(108, 100), move=True, speed=S) == pytest.approx(C * (7))  # ring 7: none


def test_far_from_the_zone_goes_straight():
    stops, secs = plan(i(140, 100), i(150, 100), T, attack=True, speed=S, stop_s=0)
    assert stops == [] and secs == pytest.approx(C * (10))


def test_crossing_the_zone_enters_near_the_start_and_leaves_near_the_target():
    """The user's case: from a just-taken cell to another whose straight line crosses
    the main city's zone -> one stop near each end (maybe the city between them)."""
    a, b = i(93, 100), i(109, 101)
    straight = T.leg_s(a, b, move=False, speed=S)
    stops, secs = plan(a, b, T, attack=True, speed=S, stop_s=0)
    assert 2 <= len(stops) <= 3
    assert T.dist(a, stops[0]) <= 3 and T.dist(stops[-1], b) <= 3
    assert secs < straight * 0.75
    assert all(s in T.owned or T.is_hub(s) for s in stops)


def test_return_home_through_the_fort():
    a = i(100, 88)                       # 6 north of the fort, 12 from the city
    stops, secs = plan(a, MAIN, T, attack=False, speed=S, stop_s=0)
    assert stops == [FORT]
    assert secs == pytest.approx(C * (6 + 6 / 4.5))


def test_a_stop_costs_a_tick():
    a, b = i(93, 100), i(109, 101)
    free, _ = plan(a, b, T, attack=True, speed=S, stop_s=0)
    pricey, secs = plan(a, b, T, attack=True, speed=S, stop_s=1000)
    assert free and pricey == [] and secs == pytest.approx(T.leg_s(a, b, move=False, speed=S))


def test_stops_are_never_unowned():
    bare = Terrain(main=MAIN, forts=frozenset(), owned=frozenset())
    stops, _ = plan(i(93, 100), i(109, 101), bare, attack=True, speed=S, stop_s=0)
    assert all(bare.is_hub(s) for s in stops)


# ---- Router: executing a route leg by leg ---------------------------------- #
from nta_agent.execution.routing import Router


class Acts:
    """Records the legs actually sent to the game (direct=True)."""

    def __init__(self, armies, fail=None):
        self.armies = armies
        self.calls = []
        self.fail = fail or set()

    def get_player_armys(self, raw=False):
        return self.armies

    def move_cell_army(self, armies, cell, same_speed=False, direct=False):
        assert direct
        if ("move", cell) in self.fail:
            raise RuntimeError("game/HD_MoveCellArmy: ecode.500037")
        self.calls.append(("move", cell, [a["uid"] for a in armies]))
        return {}

    def occupy_cell(self, cell, armies, same_speed=False, direct=False):
        assert direct
        self.calls.append(("occupy", cell, [a["uid"] for a in armies]))
        return {}


def _army(uid, at, state=0):
    return {"uid": uid, "index": at, "state": state, "pawns": [{"uid": "p" + uid}]}


def test_router_walks_the_route_then_attacks():
    a, b = i(93, 100), i(109, 101)
    stops, _ = plan(a, b, T, attack=True)
    assert stops
    events = []
    r = Router(lambda: T, on_event=lambda k, d: events.append(k))
    acts = Acts([_army("A", a)])
    r.send(acts, [{"uid": "A", "index": a}], b, attack=True)
    assert acts.calls == [("move", stops[0], ["A"])] and "route" in events
    for k, stop in enumerate(stops):
        acts.armies = [_army("A", stop, state=1)]   # marching: nothing happens
        r.tick(acts)
        assert len(acts.calls) == k + 1
        acts.armies = [_army("A", stop)]            # arrived, idle -> next leg
        r.tick(acts)
    assert acts.calls[-1] == ("occupy", b, ["A"])
    assert [c[1] for c in acts.calls[:-1]] == stops
    assert r.routes == []


def test_router_marks_routed_armies_busy_at_a_stop():
    a, b = i(93, 100), i(109, 101)
    r = Router(lambda: T)
    r.send(Acts([_army("A", a)]), [{"uid": "A", "index": a}], b, attack=True)
    out = r.mark_busy([_army("A", i(94, 100)), _army("B", i(94, 100))])
    assert out[0]["state"] == 1 and out[1]["state"] == 0


def test_router_drops_a_route_when_the_army_was_moved_elsewhere():
    a, b = i(93, 100), i(109, 101)
    r = Router(lambda: T)
    acts = Acts([_army("A", a)])
    r.send(acts, [{"uid": "A", "index": a}], b, attack=True)
    acts.armies = [_army("A", i(50, 50))]
    r.tick(acts)
    assert r.routes == [] and len(acts.calls) == 1


def test_router_refused_stop_goes_straight():
    a, b = i(93, 100), i(109, 101)
    stops, _ = plan(a, b, T, attack=True)
    r = Router(lambda: T)
    acts = Acts([_army("A", a)], fail={("move", stops[0])})
    r.send(acts, [{"uid": "A", "index": a}], b, attack=True)
    assert acts.calls == [("occupy", b, ["A"])] and r.routes == []


def test_router_without_terrain_goes_straight():
    r = Router(lambda: None)
    acts = Acts([])
    r.send(acts, [{"uid": "A", "index": i(93, 100)}], MAIN, attack=False)
    assert acts.calls == [("move", MAIN, ["A"])]


def test_actions_route_moves_through_the_router():
    from nta_agent.execution.actions import Actions

    class Sess:
        def __init__(self):
            self.sent = []
            self.state = None

        def request(self, route, body):
            self.sent.append((route, body["target"]))
            return {}

    s = Sess()
    act = Actions(s)
    act.router = Router(lambda: T)
    a = i(100, 88)
    act.move_cell_army([{"uid": "A", "index": a}], MAIN)
    assert s.sent == [("game/HD_MoveCellArmy", FORT)]      # first leg: to the fort
    act.router.routes.clear()
    s.sent.clear()
    act.occupy_cell(i(140, 100), [{"uid": "A", "index": i(150, 100)}])
    assert s.sent == [("game/HD_OccupyCell", i(140, 100))]  # far from the zone: straight


def test_router_logs_the_servers_march_time_next_to_the_prediction():
    a = i(100, 88)
    events = []
    r = Router(lambda: T, on_event=lambda k, d: events.append((k, d)))
    acts = Acts([_army("A", a)])
    acts.get_marches = lambda: {"list": [{"startIndex": a, "targetIndex": FORT,
                                          "surplusTime": 348000}]}
    r.send(acts, [{"uid": "A", "index": a, "march_speed": 62}], MAIN, attack=False)
    leg = next(d for k, d in events if k == "route_leg")
    assert leg["dist"] == 6 and leg["mul"] == 0 and leg["game_s"] == 348.0
    assert leg["predicted_s"] == pytest.approx(6 * 3600 / 62, abs=0.1)


def test_router_claims_the_cell_it_is_on_the_way_to_attack():
    a, b = i(93, 100), i(109, 101)
    r = Router(lambda: T)
    r.send(Acts([_army("A", a)]), [{"uid": "A", "index": a}], b, attack=True)
    r.send(Acts([_army("B", a)]), [{"uid": "B", "index": a}], MAIN, attack=False)
    assert r.claimed_dests() == {b}


def test_router_does_not_attack_a_cell_that_became_ours_on_the_way():
    # live 2026-12-21: a 2nd army reached a cell the 1st had taken -> ecode 500000
    a, b = i(93, 100), i(109, 101)
    terrain = {"t": T}
    events = []
    r = Router(lambda: terrain["t"], on_event=lambda k, d: events.append((k, d)))
    acts = Acts([_army("A", a)])
    r.send(acts, [{"uid": "A", "index": a}], b, attack=True)
    stops = list(r.routes[0].stops)
    terrain["t"] = Terrain(main=MAIN, forts=T.forts, owned=T.owned | {b})
    for stop in stops:
        acts.armies = [_army("A", stop)]
        r.tick(acts)
    assert all(c[0] == "move" for c in acts.calls) and r.routes == []
    assert ("route_dropped", {"why": "already_ours", "dest_xy": [109, 101]}) in events


def test_launch_cell_is_the_last_stop_of_the_attack_route():
    # a battle's entry side depends on where the attack leg leaves from: the forecast asks
    # the router for it instead of using where the army stands now
    from nta_agent.execution.routing import Router, plan
    t = _terrain_for_launch()
    start, dest = t.main, 573 * 600 + 259
    stops, _ = plan(start, dest, t, attack=True)
    r = Router(lambda: t)
    assert r.launch_cell(start, dest) == (stops[-1] if stops else start)
    assert r.launch_cell(dest, dest) == dest
    assert Router(lambda: None).launch_cell(start, dest) == start


def _terrain_for_launch():
    from nta_agent.execution.routing import Terrain
    main = 579 * 600 + 266
    owned = {y * 600 + x for x in range(258, 276) for y in range(568, 586)}
    return Terrain(main=main, forts={573 * 600 + 267}, owned=owned)


def test_a_new_order_for_one_army_leaves_the_others_on_their_route():
    # live 2026-12-21: sending one army home stranded the two it marched with
    a, b = i(93, 100), i(109, 101)
    r = Router(lambda: T)
    acts = Acts([_army("A", a), _army("B", a)])
    r.send(acts, [{"uid": "A", "index": a}, {"uid": "B", "index": a}], b, attack=True)
    r.send(acts, [{"uid": "A", "index": a}], i(50, 50), attack=False)
    assert [rt.uids for rt in r.routes if rt.dest == b] == [["B"]]


@pytest.mark.parametrize("start,dest", [
    (MAIN, i(110, 103)),          # from the city out past the edge
    (i(105, 100), MAIN),          # home from inside the zone
    (i(104, 102), i(112, 96)),    # from inside the zone out
    (i(112, 104), i(88, 98)),     # across the zone, both ends outside
])
def test_stops_are_only_the_city_a_fort_or_the_zone_edge(start, dest):
    # user 2026-12-21: armies were seen parked between the city and the edge
    stops, _ = plan(start, dest, T, attack=False, speed=S)
    for s in stops:
        assert T.is_hub(s) or T.ring(s) == 6, (s % W, s // W, T.ring(s))


def test_inside_the_zone_there_is_no_entry_stop():
    stops, _ = plan(i(105, 100), MAIN, T, attack=False, speed=S)
    assert all(T.is_hub(s) for s in stops)


@pytest.mark.parametrize("attack", [True, False])
def test_from_the_city_out_it_stops_on_the_edge(attack):
    # live 2026-12-22: city -> (303,578), 37 cells, went straight; a stop on the edge
    # on the way was faster (no entry stop from inside the zone took the exit with it)
    dest = i(140, 100)
    stops, secs = plan(MAIN, dest, T, attack=attack, speed=S)
    assert len(stops) == 1 and T.ring(stops[0]) == 6 and not T.is_hub(stops[0])
    assert secs < T.leg_s(MAIN, dest, move=not attack, speed=S)


def test_heals_on_way_when_the_route_stops_in_the_city_or_a_fort():
    r = Router(lambda: T)
    far = i(140, 100)
    stops, _ = plan(i(112, 104), i(88, 98), T, attack=True, speed=S)
    assert r.heals_on_way(i(112, 104), i(88, 98), speed=S) == any(T.is_hub(c) for c in stops)
    assert r.heals_on_way(i(150, 100), i(152, 100)) is False        # straight, no stop
    assert r.heals_on_way(far, far) is False
    assert Router(lambda: None).heals_on_way(MAIN, far) is False


def test_the_forecast_sees_an_army_healed_when_its_route_passes_a_hub():
    # live 2026-12-22: Đội 2 forecast with its hero at 260/467 (clean win), healed at a
    # fort and in the city on the way, fought at 467 and lost all nine
    from nta_agent.execution.heuristics import OccupyCell

    class R:
        def __init__(self, heal):
            self.heal = heal

        def launch_cell(self, start, dest, **kw):
            return start + 1

        def heals_on_way(self, start, dest, **kw):
            return self.heal

    army = {"uid": "A", "index": 10, "pawns": [{"uid": "p", "id": 3101, "hp": [260, 467]}]}
    healed = OccupyCell._from_launch([army], 99, SimpleNamespace(router=R(True)))
    assert healed[0]["pawns"][0]["hp"][0] == 467 and healed[0]["index"] == 11
    as_is = OccupyCell._from_launch([army], 99, SimpleNamespace(router=R(False)))
    assert as_is[0]["pawns"][0]["hp"] == [260, 467]


# ---- as many stops as pay, only at allowed places (user 2026-12-23) -------- #
def _live():
    """The land around the live city: (266,579), its edge, and the two forts Đội 5 used."""
    main = i(266, 579)
    owned = {i(x, y) for x in range(255, 281) for y in range(556, 592)}
    return Terrain(main=main, forts={i(264, 566), i(267, 573)}, owned=owned)


def test_edge_then_city_then_fort_is_allowed():
    # live 2026-12-23: Đội 5 (279,583) -> (264,556) walked 15 cells home at plain speed,
    # because a third stop could not be a fort
    t = _live()
    start, dest = i(279, 583), i(264, 556)
    stops, secs = plan(start, dest, t, attack=True)
    assert t.ring(stops[0]) == 6 and not t.is_hub(stops[0])
    assert t.main in stops and stops[-1] == i(264, 566)
    old = [start, t.main, i(264, 566)]
    was = sum(t.leg_s(a, b, move=True) + STOP_COST_S for a, b in pairwise(old))
    assert secs < was + t.leg_s(old[-1], dest, move=False)


@pytest.mark.parametrize("attack", [True, False])
def test_no_allowed_route_is_faster(attack):
    """Against every route of up to three stops, by brute force on a small land."""
    edge = {i(94, 100), i(107, 100), i(100, 107), i(106, 102)}
    t = Terrain(main=MAIN, forts={FORT, i(100, 80)}, owned=edge)
    places = [MAIN, FORT, i(100, 80), *edge]
    for start, dest in [(i(88, 98), i(112, 104)), (i(100, 78), i(101, 112)), (MAIN, i(100, 77)),
                        (i(109, 99), i(98, 79)), (i(103, 100), i(90, 90))]:
        def cost(path, start=start, dest=dest):
            pts = [start, *path, dest]
            return sum(t.leg_s(a, b, move=not attack or b != dest, speed=S)
                       for a, b in pairwise(pts)) + 7 * len(path)
        best = min(cost(p) for n in range(4) for p in permutations(places, n)
                   if start not in p and dest not in p)
        stops, secs = plan(start, dest, t, attack=attack, speed=S, stop_s=7)
        assert secs == pytest.approx(cost(stops)) and secs <= best + 1e-6
        assert set(stops) <= set(places)


class _Clocked(Acts):
    """A game whose marches take ``march_s`` seconds of a clock the test moves."""

    def __init__(self, armies, march_s=100):
        super().__init__(armies)
        self.now, self.march_s, self.asked = 1000.0, march_s, 0

    def get_player_armys(self, raw=False):
        self.asked += 1
        return self.armies

    def get_marches(self):
        _kind, cell, uids = self.calls[-1]
        at = next(a["index"] for a in self.armies if a["uid"] in uids)
        return {"list": [{"startIndex": at, "targetIndex": cell, "surplusTime": self.march_s * 1000}]}


def _on_the_way():
    a = _army("A", i(93, 100))
    acts = _Clocked([a])
    r = Router(lambda: T, on_event=lambda *_: None, clock=lambda: acts.now)
    r.send(acts, [a], i(109, 101), attack=True)
    assert r.routes, "needs a route with a stop"
    a["state"] = 1
    return a, acts, r


def test_pump_sends_the_next_leg_as_soon_as_it_is_due():
    a, acts, r = _on_the_way()
    first = acts.calls[0][1]
    acts.now += 50
    r.pump(acts)
    assert acts.asked == 0 and len(acts.calls) == 1      # still walking: nothing asked
    acts.now += 51
    a.update(index=first, state=0)
    r.pump(acts)
    assert len(acts.calls) == 2
    r.pump(acts)
    assert acts.asked == 1                                # not again before the next leg ends


def test_pump_waits_while_paused_and_never_cuts_into_a_send():
    a, acts, r = _on_the_way()
    acts.now += 200
    a.update(index=acts.calls[0][1], state=0)
    r.paused = lambda: True
    r.pump(acts)
    assert len(acts.calls) == 1
    r.paused = lambda: False
    r._working = True
    r.pump(acts)
    assert len(acts.calls) == 1
    r._working = False
    r.pump(acts)
    assert len(acts.calls) == 2


def test_forecasts_and_cell_reads_let_armies_go_on():
    from nta_agent.execution.actions import Actions
    from nta_agent.execution.predictors.sim_bridge import SimBridge
    seen = []
    b = SimBridge()
    b._send = lambda *_: {"win": True}
    b.before_forecast = lambda: seen.append("sim") or 1 / 0       # a failing errand is ignored
    assert b.forecast({"x": 1})["win"] is True and seen == ["sim"]
    acts = Actions(SimpleNamespace(request=lambda *_: {"ok": 1}, state=None))
    acts.router = SimpleNamespace(pump=lambda _a: seen.append("area"))
    assert acts.get_area(5) == {"ok": 1} and seen == ["sim", "area"]
