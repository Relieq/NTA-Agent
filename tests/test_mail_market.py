"""Mailbox and market: only what the player confirmed, checked again on fresh data."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nta_agent.dashboard import server
from nta_agent.execution.actions import Actions
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.runtime.mail_service import MailService
from nta_agent.runtime.market_service import MarketService, merchants_for
from nta_agent.state.schema import Building
from nta_agent.state.store import apply_player_update, from_entry_rst

TABLES = {
    "mailText": {"title_1": {"vi": "Quà {0}"}, "content_1": {"vi": "<color=#fff>Chào</c> {0}, {1}"}},
    "ui": {"server_name_2": {"vi": "Khu Xếp Hạng {0}"}},
    "ecode": {500029: {"vi": "Thương nhân không đủ"}},
    "policy": {1: {"type": 30, "value": "10,20"}, 2: {"type": 17, "value": "50"}}}
CFG = SimpleNamespace(table=lambda t: TABLES.get(t, {}))


class Session:
    """The game server: answers by route, remembers what was asked."""

    def __init__(self):
        self.state, self._sid, self.asked, self.fail = None, 100_005, [], {}
        self.mails = [
            {"uid": "m1", "sender": "-1", "title": "An", "content": "An|@serverName_2_7", "contentId": 1,
             "items": [{"type": 1, "count": 500}, {"type": 25, "id": 1, "count": 1}],
             "createTime": 5000, "autoDelSurplusTime": 60_000, "state": 0},
            {"uid": "m2", "sender": "200", "title": "ê", "content": "x", "createTime": 9000, "state": 2},
            {"uid": "m3", "sender": "-1", "title": "t", "content": "c", "state": 1, "createTime": 1,
             "items": [{"type": 2, "count": 5}, {"type": 9, "count": 6}]}]
        self.offers = [
            {"uid": "o1", "owner": "200", "sellType": 1, "sellCount": 900, "buyType": 9, "buyCount": 3,
             "surplusTime": 60_000},
            {"uid": "o2", "owner": "100", "sellType": 2, "sellCount": 9, "buyType": 3, "buyCount": 9,
             "cancelTime": 30_000}]

    def request(self, route, params):
        self.asked.append((route.split("HD_")[1], params))
        name = self.asked[-1][0]
        if name in self.fail:
            raise RuntimeError(self.fail[name])
        if name == "GetMails":
            return {"list": [dict(m) for m in self.mails]}
        if name == "GetTradingRess":
            return {"tradingRess": [dict(o) for o in self.offers]}
        if name.startswith("Bazaar"):
            return {"items": {"flags": [4], "timber": {"value": 77}}, "merchants": [{"state": 1}],
                    **({"todayReplacementCount": 3} if name == "BazaarSellToSys" else {})}
        return {}

    def did(self, *skip):
        return [a for a in self.asked if a[0] not in ("GetMails", "GetTradingRess", *skip)]


def _state(**player):
    st = from_entry_rst(
        {"player": {"uid": "100", "mainCityIndex": 600 * 10 + 10, "allianceUid": "9",
                    "merchants": [{"state": 0}, {"state": 0}, {"state": 2}], **player},
         "world": {"players": [
             {"uid": "200", "nickname": "Lan", "mainCityIndex": 600 * 12 + 20, "allianceUid": "9"},
             {"uid": "300", "nickname": "Bình"}, {"uid": "301", "nickname": "Bình"}]}},
        user={"uid": "100", "nickname": "Tôi"})
    st.builds = [Building(id=2006, lv=3, uid="b", index=7)]
    r = st.resources
    r.cereal, r.timber, r.stone, r.iron = 1000, 5000, 1000, 10
    st.unlimited_stamina = True
    return st


@pytest.fixture
def game(tmp_path):
    now = [1_800_000_000.0]
    ses = Session()
    ses.state = _state()
    cfg = RuntimeConfig(distinct_id="t", log_dir=tmp_path)
    args = (Actions(ses), CFG, cfg, ses, lambda: now[0])
    return SimpleNamespace(ses=ses, cfg=cfg, now=now, mail=MailService(*args), market=MarketService(*args))


def do(g, what, action, **body):
    r = server.errand_order(g.cfg, what, action, body, True)
    assert r["ok"]
    path = getattr(g.cfg, f"{what}_commands_path")     # the service runs on its own clock here
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    path.write_text("\n".join(json.dumps({**x, "ts": g.now[0]}) for x in rows) + "\n", encoding="utf-8")
    getattr(g, what).tick()
    return next(x for x in server.read_errand(g.cfg, what)["results"] if x["id"] == r["id"])


# ---- mailbox --------------------------------------------------------------- #
def test_letters_are_readable(game):
    game.mail.tick()
    v = server.read_errand(game.cfg, "mail")
    assert [m["uid"] for m in v["mails"]] == ["m1", "m3", "m2"] and v["unread"] == 2
    a = v["mails"][0]
    assert (a["title"], a["text"], a["from"]) == ("Quà An", "Chào An, Khu Xếp Hạng 7", "Hệ thống")
    assert a["expires"] == game.now[0] + 60
    assert [(i["name"], i["in_game"]) for i in a["items"]] == [("lương", False), ("quà chọn tướng", True)]
    assert v["mails"][2]["from"] == "Lan"
    game.now[0] += 5000
    game.mail.tick()
    assert len(game.ses.asked) == 1                    # quiet until the game says there is new mail
    apply_player_update(game.ses.state, {"type": 33, "data_33": True})
    game.mail.tick()
    game.mail.tick()
    assert len(game.ses.asked) == 2


def test_claiming_leaves_the_hero_gift_for_the_game(game):
    game.mail.tick()
    assert do(game, "mail", "read", uid="m1")["ok"]
    assert do(game, "mail", "claim", uid="m1")["ok"]
    assert do(game, "mail", "claim", uid="m3")["ok"]
    assert game.ses.did() == [("ReadMail", {"uid": "m1"}),
                              ("ClaimMailItemOne", {"uid": "m1", "index": 0, "heroId": 0}),
                              ("ClaimMailItem", {"uid": "m3"})]
    m = {x["uid"]: x for x in server.read_errand(game.cfg, "mail")["mails"]}
    assert m["m1"]["state"] == 1 and [i["claimed"] for i in m["m1"]["items"]] == [True, False]
    assert m["m3"]["state"] == 2
    assert "trong game" in do(game, "mail", "claim", uid="m1")["error"]


def test_nothing_is_claimed_into_a_captured_city(game):
    game.ses.state.raw["player"]["captureInfo"] = {"uid": "200"}
    assert "bị chiếm" in do(game, "mail", "claim", uid="m3")["error"]
    assert game.ses.did() == []


def test_deleting_only_what_was_shown_and_never_a_gift(game):
    assert "chưa nhận" in do(game, "mail", "delete", uid="m3")["error"]
    assert do(game, "mail", "claim", uid="m3")["ok"]
    assert do(game, "mail", "delete_read", uids=["m2", "m1"])["ok"]
    assert game.ses.did()[-1] == ("RemoveAllReadMail", {"uids": ["m2"]})
    assert do(game, "mail", "delete", uid="m3")["ok"]
    assert [m["uid"] for m in server.read_errand(game.cfg, "mail")["mails"]] == ["m1"]


# ---- market ---------------------------------------------------------------- #
def test_market_is_never_asked_by_itself(game):
    for _ in range(5):
        game.now[0] += 100
        game.market.tick()
    assert game.ses.asked == []
    assert do(game, "market", "refresh")["ok"] and do(game, "market", "refresh")["ok"]
    assert len(game.ses.asked) == 1                    # the client's 10 s
    v = server.read_errand(game.cfg, "market")
    o = v["offers"][0]
    assert (o["owner"], o["mine"], o["secs"]) == ("Lan", False, (9 + 1) * 12)
    assert v["offers"][1]["mine"] and (v["free"], v["total"], v["carry"], v["fee"]) == (2, 3, 1000, 60)


def test_why_the_market_is_closed(game):
    st = game.ses.state
    st.builds = [Building(id=2014, lv=1, uid="b", index=7)]
    assert game.market._closed() == ""
    st.raw["player"]["allianceUid"] = ""
    assert "liên minh" in game.market._closed()
    st.builds = []
    assert game.market._closed() == "Chưa xây chợ"
    game.ses._sid = 2_000_001
    assert "xếp hạng" in game.market._closed()
    assert not do(game, "market", "refresh")["ok"] and game.ses.asked == []


def test_selling(game):
    assert merchants_for(1001, 1000) == 2
    order = {"sell": 2, "count": 2000, "buy": 9, "price": 20, "only_alliance": True}
    assert do(game, "market", "sell", **order)["ok"]
    assert game.ses.did() == [("BazaarSellRes", {"sellType": 2, "sellCount": 2000, "buyType": 9,
                                                 "buyCount": 20, "onlyAlli": True})]
    assert game.ses.state.resources.timber == 77       # the reply's stock and merchants
    assert server.read_errand(game.cfg, "market")["free"] == 0
    assert "không đủ gỗ" in do(game, "market", "sell", **order)["error"]


@pytest.mark.parametrize(("change", "why"), [
    ({"price": 21}, "cần 3 thương nhân"), ({"count": 0}, "lớn hơn 0"), ({"buy": 2}, "khác nhau"),
    ({"sell": 5}, "không giao dịch được"), ({"count": 5001}, "không đủ gỗ")])
def test_a_bad_sale_is_not_sent(game, change, why):
    r = do(game, "market", "sell", **{"sell": 2, "count": 100, "buy": 9, "price": 2,
                                      "only_alliance": False, **change})
    assert why in r["error"] and game.ses.did() == []


def test_buying_looks_at_the_offer_again(game):
    assert do(game, "market", "buy", uid="o1")["ok"]
    assert game.ses.did() == [("BazaarBuyRes", {"uid": "o1"})]
    assert "của bạn" in do(game, "market", "buy", uid="o2")["error"]
    game.ses.offers[0]["buyCount"] = 11
    assert "không đủ sắt" in do(game, "market", "buy", uid="o1")["error"]
    game.ses.offers = []
    assert "không còn" in do(game, "market", "buy", uid="o1")["error"]
    assert len(game.ses.did()) == 1


def test_taking_an_offer_back(game):
    assert do(game, "market", "cancel", uid="o2")["ok"]
    game.ses.offers[1].pop("cancelTime")
    assert "1 phút" in do(game, "market", "cancel", uid="o2")["error"]
    assert "của bạn" in do(game, "market", "cancel", uid="o1")["error"]
    assert game.ses.did() == [("BazaarCancelSell", {"uid": "o2"})]


def test_exchange_fee_and_daily_limit(game):
    p = game.ses.state.raw["player"]
    p["policySlots"] = {"1": {"id": 1}}
    assert (game.market._fee(), game.market._left_today()) == (50, 4)
    assert "phí" in do(game, "market", "exchange", sell=1, count=101, buy=3, get=40)["error"]
    assert "ít nhất" in do(game, "market", "exchange", sell=1, count=99, buy=3, get=49)["error"]
    assert do(game, "market", "exchange", sell=1, count=101, buy=3, get=50)["ok"]
    p["policySlots"] = {}
    assert "hết lượt" in do(game, "market", "exchange", sell=1, count=100, buy=3, get=40)["error"]
    apply_player_update(game.ses.state, {"type": 52, "data_52": {}})
    assert game.market._left_today() == 3
    assert len(game.ses.did()) == 1


def test_a_gift_goes_to_the_uid_that_was_shown(game):
    who = do(game, "market", "find", name=" Lan ")["player"]
    assert who == {"uid": "200", "name": "Lan", "secs": 120.0, "ally": True}
    assert "UID" in do(game, "market", "find", name="Bình")["error"]
    assert "không tìm thấy" in do(game, "market", "find", name="lan")["error"]
    assert not do(game, "market", "give", to="100", res=1, count=5)["ok"]
    assert not do(game, "market", "give", to="999", res=1, count=5)["ok"]
    assert do(game, "market", "give", to="200", res=9, count=10)["ok"]
    assert game.ses.did() == [("BazaarGiveRes", {"name": "200", "index": -1, "type": 9, "count": 10})]


def test_never_twice_never_late_and_no_false_failure(game):
    game.ses.fail["BazaarBuyRes"] = "timeout"
    assert "không rõ" in do(game, "market", "buy", uid="o1")["error"]
    game.ses.fail["BazaarBuyRes"] = "BazaarBuyRes failed: ecode.500029"
    assert do(game, "market", "buy", uid="o1")["error"] == "Thương nhân không đủ"
    n = len(game.ses.did())
    server.errand_order(game.cfg, "market", "buy", {"uid": "o1"}, True)
    game.now[0] += 10_000_000                         # pressed long ago
    game.market.tick()
    game.market.tick()
    assert len(game.ses.did()) == n
    assert "quá lâu" in server.read_errand(game.cfg, "market")["results"][-1]["error"]


def test_a_new_match_forgets_the_old_offers(game):
    do(game, "market", "refresh")
    game.ses.state = _state()
    game.market.tick()
    assert server.read_errand(game.cfg, "market")["offers"] == []


def test_orders_need_a_running_agent_and_known_fields(game):
    assert not server.errand_order(game.cfg, "mail", "refresh", {}, False)["ok"]
    for bad in (("steal", {}), ("give", {"to": "1"}), ("sell", {"sell": "x"})):
        with pytest.raises((ValueError, KeyError)):
            server.errand_order(game.cfg, "market", bad[0], bad[1], True)


def test_only_the_player_can_trade():
    """No rule and no brain module knows the mail or market calls."""
    keys = ("market_sell", "market_buy", "market_give", "market_exchange", "claim_mail", "remove_mail",
            "market_commands_path", "mail_commands_path")
    users = {p.name for p in Path("nta_agent").rglob("*.py")
             if any(k in p.read_text(encoding="utf-8") for k in keys)}
    assert users == {"actions.py", "config.py", "mail_service.py", "market_service.py"}
