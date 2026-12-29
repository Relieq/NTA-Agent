"""Heroes: readable cards, slot states, who may be chosen, and the two player commands."""
import json
import time
from pathlib import Path

import pytest

from nta_agent.dashboard import server
from nta_agent.data.config import GameConfig
from nta_agent.execution import heroes as H
from nta_agent.execution.actions import Actions
from nta_agent.runtime.commands import append_command
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.runtime.decision_service import DecisionService
from nta_agent.state.schema import Building
from nta_agent.state.store import apply_player_update, from_entry_rst

pytestmark = pytest.mark.skipif(not (GameConfig().config_dir / "portrayalBase.json").exists(),
                                reason="config tables not extracted")
CFG = GameConfig.load() if (GameConfig().config_dir / "portrayalBase.json").exists() else None
TRAN_DAO, TRIEU_VAN = 310101, 310102           # both Lính Trường Thương (3101)
OWNED = {"id": TRIEU_VAN, "level": 4, "attrs": [{"attr": [2, 20001]}, {"attr": [2, 10001]}]}


def _state(slots=(), hall=10, portrayals=(OWNED,), pawns=(3101,)):
    st = from_entry_rst({"player": {
        "uid": "me", "mainCityIndex": 7, "heroSlots": list(slots),
        "pawnSlots": {str(i): {"lv": i, "id": p} for i, p in enumerate(pawns, 1)}}},
        user={"uid": "me", "portrayals": list(portrayals)})
    st.builds = [Building(id=2015, lv=hall, uid="h", index=7)]
    return st


def _army(uid="A", state=0, hero=False, pid=3101):
    pawns = [{"uid": uid + "1", "id": pid, "lv": 2}, {"uid": uid + "2", "id": pid, "lv": 5}]
    if hero:
        pawns.append({"uid": uid + "h", "id": 3101, "lv": 1, "portrayal": {"id": TRAN_DAO}})
    return {"uid": uid, "name": "Đội " + uid, "index": 42, "state": state, "pawns": pawns}


def test_a_card_reads_like_the_game():
    c = H.hero_card(CFG, OWNED)
    assert (c["name"], c["pawn_id"], c["quality"]) == ("Triệu Vân", 3101, "Tứ phẩm")
    assert (c["hp"], c["attack"]) == (180, 10)            # the 4th of "150|150|180|180|..."
    assert "13%" in c["skill"]["text"] and "{" not in c["skill"]["text"] and "<" not in c["skill"]["text"]
    assert c["strategies"][0]["text"] == c["pawn_name"] + " +[2/4/6] Công"
    assert "30%" in c["strategies"][1]["text"]


def test_an_unrepaired_portrait_adds_nothing():
    c = H.hero_card(CFG, {"id": TRIEU_VAN})
    assert (c["level"], c["hp"], c["attack"], c["strategies"]) == (0, 0, 0, [])
    assert c["quality"] == "Bức Họa Tàn Khuyết" and "10%" in c["skill"]["text"]


def test_no_hero_text_keeps_a_placeholder():
    for hid, row in CFG.table("portrayalBase").items():
        ids = [int(x) for x in str(row.get("strategy") or "").split("|") if x]
        c = H.hero_card(CFG, {"id": hid, "level": 8, "attrs": [[2, i] for i in ids]})
        for t in [c["skill"]["text"], *(s["text"] for s in c["strategies"])]:
            assert t and "{" not in t and "<" not in t, (hid, t)


def test_slots_open_with_the_hall_and_a_placed_hero_is_not_offered_again():
    v = H.heroes_view(_state([{"lv": 1, "hero": OWNED}, {"lv": 10}]), CFG, time.time())
    assert [s["open"] for s in v["slots"]] == [True, True, False, False]
    assert [s["state"] for s in v["slots"]] == [H.FREE, H.EMPTY, H.EMPTY, H.EMPTY]
    ids = [c["id"] for c in v["choices"]]
    assert TRAN_DAO in ids and TRIEU_VAN not in ids
    assert {c["pawn_id"] for c in v["choices"]} == {3101}     # only what the barracks recruits


def test_an_owned_hero_of_a_locked_troop_is_shown_with_the_reason():
    v = H.heroes_view(_state(pawns=(3201,)), CFG, time.time())
    c = next(c for c in v["choices"] if c["id"] == TRIEU_VAN)
    assert "Chưa mở khóa" in c["why"]
    assert H.check_worship(v, 0, TRIEU_VAN) == c["why"]
    assert H.check_worship(v, 2, c["id"]) == "vị trí này chưa mở"


def test_the_server_pushes_replace_the_slot_and_waits_run_down():
    st = _state([{"lv": 1, "hero": OWNED, "avatarArmyUID": "A"}])
    apply_player_update(st, {"type": 102, "data_102": {"state": 1, "slot": {
        "lv": 1, "hero": OWNED, "reviveSurplusTime": 60_000}}})
    now = time.time()
    assert H.slot_state(st.heroes[0].raw, now)[0] == H.DEAD
    assert H.slot_state(st.heroes[0].raw, now + 61)[0] == H.FREE
    apply_player_update(st, {"type": 70, "data_70": {"lv": 10, "hero": {"id": TRAN_DAO},
                             "prison": {"jailerUid": "x", "surplusTime": 5000}}})
    assert [h.lv for h in st.heroes] == [1, 10]
    assert H.slot_state(st.heroes[1].raw, now)[0] == H.PRISON


def test_a_revived_hero_is_announced_once_and_stays_flagged_until_used():
    def view(**slot):
        return H.heroes_view(_state([{"lv": 1, "hero": OWNED, **slot}]), CFG, time.time())
    alive, dead = view(avatarArmyUID="A"), view(reviveSurplusTime=60_000)
    assert [k for k, _ in H.changes(alive, dead)] == ["hero_dead"]
    back = view()
    assert H.changes(dead, back) == [("hero_ready", {"hero": "Triệu Vân"})]
    again = view()
    assert H.changes(back, again) == [] and again["slots"][0]["back"]
    used = view(avatarArmyUID="A")
    assert H.changes(again, used) == [] and "back" not in used["slots"][0]


class Session:
    def __init__(self, state, reply):
        self.state, self.reply, self.sent = state, reply, []

    def request(self, route, params):
        self.sent.append((route, params))
        return self.reply


def _service(tmp_path, st, armies=(), reply=None):
    ses = Session(st, reply or {})
    act = Actions(ses)
    act.get_player_armys = lambda: list(armies)
    events, cfg = [], RuntimeConfig(distinct_id="t", log_dir=tmp_path)
    svc = DecisionService(act, CFG, cfg, on_event=lambda k, d: events.append((k, d)))
    svc._write_decisions = svc._write_equipment = lambda state: None
    return svc, ses, events, cfg


def test_placing_a_hero_end_to_end(tmp_path):
    st = _state()
    svc, ses, events, cfg = _service(tmp_path, st, reply={"slot": {"lv": 1, "hero": OWNED}})
    svc.tick(st)
    assert server.order_hero(cfg, "worship", {"slot": 2, "hero_id": TRIEU_VAN})["ok"] is False
    assert server.order_hero(cfg, "worship", {"slot": 0, "hero_id": TRIEU_VAN}) == {"ok": True}
    svc.tick(st)
    assert ses.sent == [("game/HD_WorshipHero", {"index": 0, "id": TRIEU_VAN})]
    assert ("hero_placed", {"hero": "Triệu Vân"}) in events
    assert json.loads(cfg.heroes_path.read_text(encoding="utf-8"))["slots"][0]["state"] == H.FREE
    # the same order again (a double click): refused, nothing sent
    append_command(cfg.commands_path, {"action": "worship_hero", "slot": 0, "hero_id": TRIEU_VAN})
    svc.tick(st)
    assert len(ses.sent) == 1 and any(k == "decision_error" for k, _ in events)


def test_a_soldier_becomes_the_hero_end_to_end(tmp_path):
    st = _state([{"lv": 1, "hero": OWNED}])
    armies = [_army("A"), _army("B", state=1), _army("C", hero=True), _army("D", pid=3201)]
    svc, ses, events, cfg = _service(tmp_path, st, armies, reply={
        "slot": {"lv": 1, "hero": OWNED, "avatarArmyUID": "A"}})
    svc.tick(st)
    rows = server.read_heroes(cfg)["soldiers"][str(TRIEU_VAN)]
    assert [(r["army_uid"], r.get("why")) for r in rows] == [
        ("A", None), ("B", "đang hành quân"), ("C", "đã có một tướng")]
    assert [p["lv"] for p in rows[0]["pawns"]] == [5, 2]
    for army in ("B", "C", "D"):
        assert not server.order_hero(cfg, "avatar", {"hero_id": TRIEU_VAN, "army_uid": army,
                                                     "pawn_uid": army + "1"})["ok"]
    body = {"hero_id": TRIEU_VAN, "army_uid": "A", "pawn_uid": "A2"}
    assert server.order_hero(cfg, "avatar", body)["ok"]
    svc.tick(st)
    assert ses.sent == [("game/HD_ChangePawnPortrayal", {
        "index": 42, "armyUid": "A", "uid": "A2", "portrayalId": TRIEU_VAN})]
    assert ("hero_avatar", {"hero": "Triệu Vân", "army": "A"}) in events
    assert not server.order_hero(cfg, "avatar", body)["ok"]       # already in an army


def test_the_army_left_meanwhile(tmp_path):
    st = _state([{"lv": 1, "hero": OWNED}])
    svc, ses, events, cfg = _service(tmp_path, st, [_army("A", state=1)])
    svc._state = st
    append_command(cfg.commands_path, {"action": "avatar_hero", "hero_id": TRIEU_VAN,
                                       "army_uid": "A", "pawn_uid": "A1"})
    svc.tick(st)
    assert ses.sent == []
    assert "đang hành quân" in next(d for k, d in events if k == "decision_error")["error"]


def test_the_page_asks_before_both_choices():
    src = Path("nta_agent/dashboard/static/components/HeroPanel.js")
    text = src.read_text(encoding="utf-8")
    for part in ("Xác nhận chọn", "Xác nhận hóa thân", "không đổi lại được", "/api/heroes/worship",
                 "/api/heroes/avatar"):
        assert part in text, part
