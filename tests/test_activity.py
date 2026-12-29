"""activity.json: what each army is doing, for the dashboard (gathered, never decided)."""
import json
from types import SimpleNamespace

from nta_agent.dashboard import server
from nta_agent.execution.advisor import Plan
from nta_agent.execution.heuristics import OccupyCell
from nta_agent.execution.routing import Route, Router, Terrain
from nta_agent.execution.worldmap import WorldMap
from nta_agent.runtime.activity import build_activity, leveling_ends, write_activity

W, NOW = 600, 1_000_000.0
MAIN = 100 * W + 100


def _i(x, y):
    return y * W + x


def _state(marches=(), queue=(), at=NOW):
    return SimpleNamespace(
        user=SimpleNamespace(uid="me"), map_width=W, main_city_index=MAIN,
        world_marches={str(n): m for n, m in enumerate(marches)},
        raw={"player": {"pawnLevelingQueues": list(queue), "_pawnLevelingQueuesAt": at}})


def _army(uid, at, state=0):
    return {"uid": uid, "name": uid.upper(), "index": at, "state": state, "pawns": []}


def _march(uid, a, b, left_s, need_s=None, owner="me", rx=NOW):
    return {"owner": owner, "armyUid": uid, "startIndex": a, "targetIndex": b, "_rx": rx,
            "surplusTime": int(left_s * 1000), "needTime": int((need_s or left_s) * 1000)}


def _router(*routes):
    r = Router(lambda: Terrain(main=MAIN))
    r.routes = list(routes)
    return r


def test_a_routed_march_shows_every_stop_and_the_legs_still_to_come():
    a, stop, dest = _i(130, 100), _i(120, 100), _i(110, 100)
    r = _router(Route(["g1"], [stop], dest, True, False, NOW))
    # the server's leg takes half the formula's time: the next leg is scaled the same way
    formula = Terrain(main=MAIN).leg_s(a, stop, move=True)
    st = _state([_march("g1", a, stop, 60, need_s=formula / 2)])
    out = build_activity(st, [_army("g1", a, 1)], router=r, now=NOW)
    m = out["marches"]["g1"]
    assert m["path"] == [[130, 100], [120, 100], [110, 100]] and m["attack"] is True
    assert abs(m["later_s"] - formula / 2) < 0.2          # same length, same scale
    d = out["armies"]["g1"]
    assert d["kind"] == "march" and d["why"] == "attack" and d["stops"] == 1
    assert d["to"] == [110, 100] and abs(d["left_s"] - 60 - m["later_s"]) < 0.2


def test_other_players_marches_and_finished_ones_are_left_out():
    st = _state([_march("x", 1, 2, 60, owner="someone"), _march("g1", 1, 2, 10, rx=NOW - 60)])
    out = build_activity(st, [_army("g1", 2)], now=NOW)
    assert out["marches"] == {} and out["armies"]["g1"] == {"kind": "idle"}


def test_the_rally_says_who_arrived_and_who_is_still_coming():
    cell = _i(110, 110)
    occ = SimpleNamespace(_group_target=(cell, NOW - 90), _group_lock={"g1", "g2"},
                          cell_verdicts={}, _group_skip={}, last_pick=None)
    st = _state([_march("g2", _i(120, 110), _i(111, 110), 300)])
    armies = [_army("g1", _i(111, 110)), _army("g2", _i(120, 110), 1), _army("x", _i(111, 110))]
    out = build_activity(st, armies, occupy=occ, now=NOW)
    assert [(m["uid"], m["arrived"], m["left_s"]) for m in out["rally"]["members"]] == [
        ("g1", True, None), ("g2", False, 300.0)]
    assert out["armies"]["g1"]["kind"] == "wait_rally" and out["armies"]["x"]["kind"] == "idle"
    assert out["armies"]["g2"]["why"] == "rally"


def test_leveling_ends_adds_up_the_queue_and_names_the_trip():
    q = [{"index": 1, "auid": "g1", "puid": "a", "surplusTime": 60_000, "needTime": 100_000},
         {"index": 1, "auid": "g1", "puid": "b", "needTime": 100_000}]
    st = _state(queue=q)
    assert leveling_ends(st) == {"g1": NOW + 160}
    out = build_activity(st, [_army("g1", MAIN)], trip={"uid": "g1", "k": 4}, now=NOW)
    assert out["armies"]["g1"] == {"kind": "level", "left_s": 160.0, "pawns": 4}
    # finished, even though the list was not read again
    assert build_activity(st, [_army("g1", MAIN)], now=NOW + 200)["armies"]["g1"]["kind"] == "idle"


def test_cell_verdicts_and_the_groups_own_failures():
    occ = SimpleNamespace(_group_target=None, _group_lock=None, last_pick=(7, NOW),
                          cell_verdicts={5: {"why": "win", "loss": 23.0, "at": NOW},
                                         6: {"why": "lose", "loss": 100.0, "at": NOW - 90_000}},
                          _group_skip={5: (NOW + 600, None), 8: (NOW - 1, None)})
    out = build_activity(_state(), [], occupy=occ, now=NOW)
    assert out["cells"] == {"5": {"why": "win", "loss": 23.0, "at": NOW, "group_until": NOW + 600}}
    assert out["pick"]["cell"] == 7 and out["rally"] is None


def test_the_rule_keeps_the_best_forecast_of_a_cell():
    r = OccupyCell()
    r._note_verdict(5, why="lose", loss=100.0)
    r._note_verdict(5, why="win", loss=20.0)
    r._note_verdict(5, why="win", loss=60.0)
    r._note_verdict(6, why="avoid", monster=4109)
    assert (r.cell_verdicts[5]["why"], r.cell_verdicts[5]["loss"]) == ("win", 20.0)
    assert r.cell_verdicts[6]["monster"] == 4109
    assert Plan(armies=[], target=5, label="", prediction=None).target == 5


def test_the_dashboard_reads_the_file_and_survives_without_it(tmp_path):
    cfg = SimpleNamespace(activity_path=tmp_path / "activity.json")
    assert server.read_activity(cfg)["armies"] == {}
    write_activity(cfg.activity_path, build_activity(_state(), [_army("g1", 5)], now=NOW))
    assert server.read_activity(cfg)["armies"]["g1"]["kind"] == "idle"


def test_land_view_encodes_kind_and_level(tmp_path):
    rows = [{"id": 1, "type": 3, "lv": 1, "occupy": 1}, {"id": 2, "type": 5, "lv": 4, "occupy": 1},
            {"id": 3, "type": 9, "lv": 0, "occupy": 0}, {"id": 4, "type": 6, "lv": 0, "occupy": 1}]
    cells = [1] * (W * W)
    cells[_i(301, 300)], cells[_i(302, 300)], cells[_i(303, 300)] = 2, 3, 4
    world = WorldMap({"maps_1": cells}, rows)
    cfg = SimpleNamespace(forts_path=tmp_path / "forts.json", snapshot_path=tmp_path / "s.json",
                          pending_forts_path=tmp_path / "p.json", pending_cities_path=tmp_path / "pc.json", commands_path=tmp_path / "c",
                          commands_done_path=tmp_path / "d")
    cfg.forts_path.write_text(json.dumps({"owned_cells": [[300, 300]], "frontier": []}))
    v = server.read_land_view(cfg, world)
    at = lambda x, y: v["t"][(y - v["y0"]) * (v["x1"] - v["x0"] + 1) + x - v["x0"]]
    assert [at(x, 300) for x in (300, 301, 302, 303)] == ["A", "N", ".", "0"]


def test_tail_events_can_leave_out_routine_kinds(tmp_path):
    from nta_agent.dashboard.data import tail_events
    log = tmp_path / "events.jsonl"
    log.write_text("".join(json.dumps({"kind": k, "i": i}) + "\n"
                           for i, k in enumerate(["a", "tick", "b", "tick", "tick", "c", "tick"])))
    assert [e["kind"] for e in tail_events(log, 2)] == ["c", "tick"]
    assert [e["kind"] for e in tail_events(log, 2, ["tick"])] == ["b", "c"]
    assert tail_events(log, 0) == [] and tail_events(log, 0, ["tick"]) == []


def test_tail_events_reads_only_the_end_of_a_big_log(tmp_path):
    from nta_agent.dashboard import data
    log = tmp_path / "events.jsonl"
    rows = [json.dumps({"kind": "k", "i": i, "t": "Đội " + "ệ" * 400}, ensure_ascii=False) for i in range(1500)]
    log.write_bytes(("\n".join(rows) + "\n{bad").encode("utf-8"))      # many blocks, a half-written end
    got = data.tail_events(log, 700)
    assert [e["i"] for e in got] == list(range(800, 1500)) and got[0]["t"].endswith("ệ")
    assert len(data.tail_events(log, 5000)) == 1500
    with open(log, "rb") as f:
        next(data._lines_from_end(f, data.TAIL_MAX))
        assert f.tell() == log.stat().st_size                 # one block read, from the end


def test_a_rally_whose_attack_began_is_a_fight_not_a_wait():
    cell = _i(110, 110)
    occ = SimpleNamespace(_group_target=(cell, NOW - 900), _group_lock={"g1", "g2", "g3"},
                          cell_verdicts={}, _group_skip={}, last_pick=None)
    armies = [_army("g1", cell, 2), _army("g2", _i(130, 110), 2), _army("g3", _i(130, 111))]
    r = build_activity(_state([]), armies, occupy=occ, now=NOW)["rally"]
    assert r["fighting"] is True
    assert [(m["arrived"], m["fighting"], m["busy"]) for m in r["members"]] == [
        (True, True, False), (False, False, True), (False, False, False)]
