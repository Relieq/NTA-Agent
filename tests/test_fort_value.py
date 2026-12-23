"""fort_value: a fort is worth the travel time it saves."""
import json

from nta_agent.execution.fort_value import _one_way, advise
from nta_agent.execution.routing import Terrain, plan
from nta_agent.runtime.fight_log import RecentFights
from nta_agent.runtime.progress import Progress

W = 600


def i(x, y):
    return y * W + x


MAIN = i(300, 300)
STRIP = {i(x, y) for x in range(270, 331) for y in range(299, 303)}
EAST, WEST = [i(331, y) for y in range(299, 303)], [i(269, y) for y in range(299, 303)]


def test_trip_times_are_the_routers():
    t = Terrain(MAIN, {i(320, 300)}, STRIP)
    way, _ = _one_way(t, EAST + WEST, 62)
    for c in EAST + WEST:
        assert abs(way[c] - plan(MAIN, c, t, attack=True)[1]) < 1e-6
        assert abs(way[c] - plan(c, MAIN, t, attack=False)[1]) < 1e-6


def test_sites_cover_different_sides_and_each_counts_the_ones_before():
    a = advise(MAIN, STRIP, [], EAST + WEST)
    first, second = a["sites"][:2]
    assert (first["x"] > 300) != (second["x"] > 300)
    assert len(first["helped"]) == len(second["helped"]) == 4
    assert a["trip_min"] > first["trip_after"] > second["trip_after"]
    assert first["save"] == a["gain"][first["index"]] == max(a["gain"].values())


def test_a_cell_beside_a_fort_is_not_worth_another():
    a = advise(MAIN, STRIP, [i(330, 300), i(270, 300)], EAST + WEST)
    assert a["sites"] == [] and a["gain"][i(328, 300)] == 0


def test_fights_pull_the_first_site_to_their_side():
    for side, x in ((EAST, 331), (WEST, 269)):
        a = advise(MAIN, STRIP, [], EAST + WEST, fights=[side[0]] * 10)
        assert (a["sites"][0]["x"] > 300) == (x > 300)


def test_never_beside_an_enemy_but_the_gain_is_still_told():
    foe = i(333, 300)
    a = advise(MAIN, STRIP, [], EAST, enemy=[foe])
    s = a["sites"][0]
    assert abs(s["x"] - 333) + abs(s["y"] - 300) >= 4
    assert a["gain"][i(330, 300)] > 0


def test_slots_and_limit():
    assert advise(MAIN, STRIP, [], EAST + WEST, slots=0)["sites"] == []
    assert len(advise(MAIN, STRIP, [], EAST + WEST, slots=1)["sites"]) == 1
    assert advise(MAIN, STRIP, [], [])["sites"] == []


def _row(ts, target, kind="expansion:octopus"):
    return json.dumps({"ts": ts, "kind": kind, "detail": {"target": target, "order": ["A"]}}) + "\n"


def test_recent_fights_reads_only_what_is_new(tmp_path):
    p, old = tmp_path / "events.jsonl", tmp_path / "events.prev.jsonl"
    now = 1_000_000.0
    old.write_text(_row(now - 4 * 86400, 1) + _row(now - 86400, 2), encoding="utf-8")
    p.write_text(_row(now - 50, 3) + '{"ts": 1, "kind": "tick"}\n' + '{"ts": 9', encoding="utf-8")
    r = RecentFights(old, p, clock=lambda: now)
    assert sorted(r.cells()) == [2, 3]          # 4 days ago is too old, half a line waits
    p.write_text(_row(now - 5, 4), encoding="utf-8")                      # rotated
    assert sorted(r.cells()) == [2, 3, 4]
    with p.open("a", encoding="utf-8") as f:
        f.write('{"ts": 1, "kind": "new_game_reset", "detail": {}}\n' + _row(now - 1, 5))
    assert r.cells() == [5]                      # another match, another map


def test_progress_writes_every_few_seconds_and_never_hurts():
    t, wrote = [0.0], []
    p = Progress(wrote.append, clock=lambda: t[0])
    for t[0] in (1, 4, 5, 6, 9, 11):
        p()
    assert wrote == [0.0, 0.0]
    p.tick_done()
    t[0] = 17
    p()
    assert wrote[-1] == 11

    def bad(_since):
        raise RuntimeError("disk")
    q = Progress(bad, clock=lambda: t[0])
    t[0] = 99
    q()
