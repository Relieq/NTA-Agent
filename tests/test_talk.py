"""Player chat: what is shown, the game's limits, and that only the player's words go out."""
import json
import subprocess
from pathlib import Path
from shutil import which
from types import SimpleNamespace

import pytest

from nta_agent.dashboard import server
from nta_agent.runtime.commands import append_command
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.runtime.talk_service import RateLimit, TalkService, check_text, text_width
from nta_agent.state.store import from_entry_rst

ALLI, SUB, PM, FRIEND = "1_9", "4_9_5", "2_100_200_200", "f_300"


class Acts:
    def __init__(self):
        self.sent, self.banned, self.reads, self.fail = [], 0, [], None
        self.chats = [
            {"uid": "a1", "channel": ALLI, "sender": "200", "content": "xin chào", "time": 1000},
            {"uid": "w1", "channel": "0", "sender": "5", "content": "thế giới", "time": 1000},
            {"uid": "p2", "channel": PM, "sender": "200", "emoji": 3, "time": 3000},
            {"uid": "p1", "channel": PM, "sender": "200", "content": "ê", "time": 2000},
            {"uid": "x1", "channel": ALLI, "sender": "666", "content": "bị chặn", "time": 5000}]

    def get_chats(self):
        if self.fail:
            raise RuntimeError(self.fail)
        return self.chats

    def get_alliance(self, uid):
        return {"name": "Rồng", "members": [{"uid": "200", "nickname": "Lan"}], "chatChannels": [
            {"uid": "5", "name": "Tướng lĩnh", "memberFilter": True, "memberUids": ["100"]},
            {"uid": "6", "name": "Kín", "memberFilter": True, "memberUids": ["200"]}]}

    def send_chat(self, uid, channel, text, reply_uid=""):
        self.sent.append((channel, text, reply_uid))
        return {"bannedSurplusTime": self.banned}

    def send_friend_chat(self, uid, friend, text, reply_uid=""):
        self.sent.append(("friend", friend, text))
        return {}

    def get_friend_chats(self, uid):
        return [{"uid": "f1", "sender": uid, "content": "lâu quá", "time": 4000}]

    def friend_chat_read(self, uid):
        self.reads.append(uid)

    def add_private_chat(self, name):
        return {"uid": "400"}


def _entry(login="google", land=500):
    return from_entry_rst(
        {"player": {"uid": "100", "allianceUid": "9"},
         "world": {"players": [{"uid": "400", "nickname": "Mai"}]}},
        user={"uid": "100", "nickname": "Tôi", "loginType": login, "maxLandCount": land,
              "friendsList": [{"uid": "300", "nickname": "Bình", "notReadCount": 2}],
              "blacklists": [{"uid": "666", "time": 4000}]})


@pytest.fixture
def talk(tmp_path):
    now = [1_800_000_000.0]
    ses = SimpleNamespace(state=_entry(), chat_sink=None)
    cfg = RuntimeConfig(distinct_id="t", log_dir=tmp_path)
    acts = Acts()
    svc = TalkService(acts, None, cfg, ses, clock=lambda: now[0])
    svc.tick()
    return SimpleNamespace(svc=svc, ses=ses, cfg=cfg, acts=acts, now=now,
                           view=lambda: {c["id"]: c for c in server.read_talk(cfg)["channels"]})


def _order(t, what, **body):
    return server.talk_order(t.cfg, what, body, True)


def _result(t, order):
    # the queue stamps the wall clock: here the service's clock is the one that counts
    rows = [json.loads(x) for x in t.cfg.talk_commands_path.read_text(encoding="utf-8").splitlines()]
    t.cfg.talk_commands_path.write_text(
        "\n".join(json.dumps({**r, "ts": t.now[0]}) for r in rows) + "\n", encoding="utf-8")
    t.svc.tick()
    return next(r for r in server.read_talk(t.cfg)["results"] if r["id"] == order["id"])


def test_the_three_kinds_and_nothing_of_the_world_chat(talk):
    v = talk.view()
    assert list(v) == [ALLI, SUB, FRIEND, PM]
    assert (v[ALLI]["name"], v[SUB]["name"], v[PM]["name"]) == ("Rồng", "Tướng lĩnh", "Lan")
    assert [m["text"] for m in v[PM]["msgs"]] == ["ê", "(biểu cảm)"]        # oldest first
    assert [m["name"] for m in v[ALLI]["msgs"]] == ["Lan"]                  # the blocked one is gone
    assert (v[ALLI]["unread"], v[PM]["unread"], v[FRIEND]["unread"]) == (0, 2, 2)


def test_reading_clears_the_count_and_tells_the_game_for_a_friend(talk):
    _order(talk, "read", channel=PM)
    assert talk.view()[PM]["unread"] == 0
    _order(talk, "read", channel=FRIEND)
    talk.svc.tick()
    assert talk.acts.reads == ["300"]
    f = talk.view()[FRIEND]
    assert f["loaded"] and [m["text"] for m in f["msgs"]] == ["lâu quá"] and f["unread"] == 0


def test_a_push_arrives_and_our_own_echo_is_not_doubled(talk):
    talk.ses.chat_sink("game/OnChat", {"data": {"uid": "n", "channel": ALLI, "sender": "200",
                                                "content": "đánh nào", "time": 9000}})
    r = _order(talk, "send", channel=ALLI, text=" tới đây ", reply="a1")
    assert _result(talk, r)["ok"]
    assert talk.acts.sent == [(ALLI, "tới đây", "a1")]
    mine = talk.view()[ALLI]["msgs"][-1]
    assert mine["mine"] and mine["reply"] == "xin chào"
    talk.ses.chat_sink("game/OnChat", {"data": {"uid": mine["uid"], "channel": ALLI, "sender": "100",
                                                "content": "tới ***", "time": 1_800_000_000_500}})
    talk.svc.tick()
    assert [m["text"] for m in talk.view()[ALLI]["msgs"]] == ["xin chào", "đánh nào", "tới ***"]


def test_nothing_is_sent_twice_or_late(talk):
    append_command(talk.cfg.talk_commands_path,
                   {"action": "send", "channel": ALLI, "text": "cũ", "ts": talk.now[0] - 600})
    talk.svc.tick()
    talk.svc.tick()
    assert talk.acts.sent == []
    assert "quá lâu" in server.read_talk(talk.cfg)["results"][-1]["error"]


def test_the_games_limits(talk):
    assert text_width("abc") == 3 and text_width("đánh") == 6
    assert check_text("a" * 120) == "" and check_text("ế" * 61) and check_text(" ")
    now = [0.0]
    lim = RateLimit(lambda: now[0])
    now[0] = 100
    assert [lim.allow() for _ in range(5)] == [True, True, True, True, False]
    now[0] = 129
    assert not lim.allow()
    now[0] = 131
    assert lim.allow()
    assert not server.talk_order(talk.cfg, "send", {"channel": ALLI, "text": "x"}, False)["ok"]


def test_a_muted_account_stops_trying(talk):
    talk.acts.banned = 60_000
    assert "cấm" in _result(talk, _order(talk, "send", channel=ALLI, text="a"))["error"]
    assert "cấm" in _result(talk, _order(talk, "send", channel=ALLI, text="b"))["error"]
    assert len(talk.acts.sent) == 1
    assert _result(talk, _order(talk, "send", channel=FRIEND, text="c"))["ok"]     # friends are apart


def test_opening_a_private_chat(talk):
    r = _result(talk, _order(talk, "add", name="Mai"))
    assert r["channel"] == "2_100_400_100"
    assert talk.view()[r["channel"]]["name"] == "Mai"
    assert _result(talk, _order(talk, "add", name="Lan"))["channel"] == PM         # already there
    talk.ses.state = _entry(land=60)
    talk.svc.tick()
    talk.svc.opened = {"2_100_1_100": "1"}
    assert "100 ô" in _result(talk, _order(talk, "add", name="Mai"))["error"]
    talk.ses.state = _entry(login="guest")
    talk.svc.tick()
    assert "khách" in _result(talk, _order(talk, "add", name="Mai"))["error"]


def test_a_failed_read_waits_before_asking_again(talk):
    talk.acts.fail = "timeout"
    talk.ses.state = _entry()
    talk.now[0] += 100
    with pytest.raises(RuntimeError):
        talk.svc.tick()
    talk.svc.tick()                       # quiet: no second question yet
    talk.acts.fail = None
    talk.now[0] += 61
    talk.svc.tick()
    assert ALLI in talk.view()


def test_only_the_player_can_send():
    """No rule and no brain module knows the chat calls."""
    users = [p.name for p in Path("nta_agent").rglob("*.py")
             if any(k in p.read_text(encoding="utf-8")
                    for k in ("send_chat", "send_friend_chat", "talk_commands_path"))]
    assert sorted(users) == ["actions.py", "config.py", "server.py", "talk_service.py"]


@pytest.mark.skipif(which("node") is None, reason="node missing")
def test_the_page_counts_like_the_service():
    js = Path("nta_agent/dashboard/static/talkview.js").resolve().as_uri()
    out = subprocess.run(["node", "--input-type=module", "-e", f"""
import {{ textWidth, sections }} from "{js}";
const c=(id,kind,at)=>({{id,kind,name:id,msgs:at?[{{at}}]:[]}});
console.log(JSON.stringify([textWidth("đánh"),textWidth("abc"),
 sections([c("a","pm",1),c("b","pm",5),c("z","alli",0),c("y","alli",9)]).map(s=>s.rows.map(r=>r.id))]));"""],
                         capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [6, 3, [["z", "y"], [], ["b", "a"]]]


# ---- the alliance chat can be turned off (user 2026-12-29) ---- #
def _alli(t, on):
    assert server.talk_order(t.cfg, "alliance", {"on": on}, False)["ok"]      # agent stopped: fine


def _push(t, uid, channel=ALLI):
    t.ses.chat_sink("game/OnChat", {"data": {"uid": uid, "channel": channel, "sender": "200",
                                             "content": uid, "time": 9000}})


def test_the_alliance_chat_off_forgets_it_and_leaves_the_rest(talk):
    asked = []
    get = talk.acts.get_alliance
    talk.acts.get_alliance = lambda uid: asked.append(uid) or get(uid)
    _alli(talk, False)
    assert list(talk.view()) == [FRIEND, PM]                   # at once, before the agent looks
    _push(talk, "n1")
    _push(talk, "n2", PM)
    talk.svc.tick()
    talk.now[0] += 5000
    talk.svc.tick()
    assert ALLI not in talk.svc.msgs and SUB not in talk.svc.msgs and asked == []
    assert "Rồng" not in talk.cfg.talk_path.read_text(encoding="utf-8")
    assert talk.view()[PM]["msgs"][-1]["text"] == "n2"
    assert not server.read_talk(talk.cfg)["alliance_on"]


def test_turned_on_again_it_reads_what_was_missed(talk):
    _alli(talk, False)
    talk.svc.tick()
    talk.acts.chats.append({"uid": "a9", "channel": ALLI, "sender": "200", "content": "lỡ",
                            "time": 8000})
    _alli(talk, True)
    talk.acts.fail = "timeout"
    with pytest.raises(RuntimeError):
        talk.svc.tick()
    talk.svc.tick()                                            # quiet until the rest is over
    talk.acts.fail = None
    talk.now[0] += 61
    talk.svc.tick()
    v = talk.view()
    assert [m["text"] for m in v[ALLI]["msgs"]] == ["xin chào", "lỡ"] and SUB in v
    assert len(v[PM]["msgs"]) == 2                             # nothing doubled


def test_the_switch_outlives_a_restart(talk):
    _alli(talk, False)
    TalkService(talk.acts, None, talk.cfg, talk.ses, clock=lambda: talk.now[0]).tick()
    assert list(talk.view()) == [FRIEND, PM]
