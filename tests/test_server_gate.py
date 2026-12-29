"""Maintenance and suspended account, against a fake game server on this PC (never the real one).

Replays 2026-12-24: the server closed at 13:03 and the agent kept logging in until it was let in
again; at 17:20 the account was suspended and it logged in 29 more times.
"""
import json
import threading
import time
import types
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from nta_agent import paths
from nta_agent.execution import agent as agent_mod
from nta_agent.execution.agent import Agent
from nta_agent.io.api import client as client_mod
from nta_agent.io.api import gate
from nta_agent.io.api.client import ServerConfig
from nta_agent.io.api.session import GameSession
from nta_agent.runtime import runner
from nta_agent.runtime.config import RuntimeConfig

pytestmark = pytest.mark.skipif(not paths.schema_path().exists(), reason="no protocol schema")
_real_fetch = gate.fetch_server_info


class FakeServer:
    """``info``: what /getServerInfo answers (None = down). ``login`` / ``game``: the error of a
    login / of any in-game request, or "". ``sent``: every request that reached the gate."""

    def __init__(self):
        self.info, self.login, self.login_data, self.game = {}, "", {}, ""
        self.sent, self.asked, self.clients = [], 0, []

    def logins(self):
        return self.sent.count("lobby/HD_TryLogin")

    def push(self, route, msg_type, data):
        c = self.clients[-1]
        codec = c.owner.codec
        raw = codec.encode("S2C_RESULT", {"data": codec.encode(msg_type, data)})
        c.on_message(c, None, types.SimpleNamespace(topic=route, payload=raw))


class FakeMqtt:
    server = None

    def __init__(self, *a, **k):
        self.up = False
        self.server.clients.append(self)

    def ws_set_options(self, **k): pass
    def tls_set_context(self, c): pass
    def loop_start(self): pass
    def loop_stop(self): pass

    @property
    def owner(self):
        return self.on_message.__self__

    def connect(self, *a, **k):
        self.up = True
        self.on_connect(self, None, None, 0)

    def disconnect(self):
        self.up = False

    def publish(self, topic, body, qos=0):
        assert self.up, "sent after the connection was dropped"
        srv, codec = self.server, self.owner.codec
        route = topic.rsplit("/", 1)[0]
        srv.sent.append(route)
        err, data = "", {}
        if route == "lobby/HD_TryLogin":
            err, data = srv.login, srv.login_data or {"accountToken": "n" * 40}
        elif route == "lobby/HD_GetRoomStateInfos":
            data = {"playSid": 7}
        elif route.startswith("game/"):
            err = srv.game
        raw = codec.encode(route.replace("/", "_").upper() + "_S2C", data)
        self.on_message(self, None, types.SimpleNamespace(
            topic=topic, payload=codec.encode("S2C_RESULT", {"data": raw, "error": err})))


@pytest.fixture
def srv(monkeypatch):
    s = FakeServer()

    class Http(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            s.asked += 1
            body = json.dumps({"status": 1, "data": s.info}).encode()
            self.send_response(200 if s.info is not None else 503)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a): pass

    http = HTTPServer(("127.0.0.1", 0), Http)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    monkeypatch.setattr(gate, "fetch_server_info", _real_fetch)
    monkeypatch.setattr(gate, "INFO_URL", f"http://127.0.0.1:{http.server_address[1]}/getServerInfo")
    monkeypatch.setattr(FakeMqtt, "server", s)
    monkeypatch.setattr(client_mod.mqtt, "Client", FakeMqtt)
    yield s
    http.shutdown()
    http.server_close()


def _session(tmp_path):
    tok = tmp_path / "tok.txt"
    tok.write_text("t" * 40)
    s = GameSession(server=ServerConfig(host="fake"), token_path=tok, ban_path=tmp_path / "ban.json")
    s.connect()
    s.login()
    s._sid = 7
    return s


def _agent(sess, monkeypatch, on_sleep=lambda n: None):
    """An agent whose only rule asks the game server something every tick."""
    naps = []

    def sleep(_s):
        naps.append(1)
        assert len(naps) < 60, "the agent never stopped"
        on_sleep(len(naps))
    monkeypatch.setattr(agent_mod.time, "sleep", sleep)
    events = []

    def act(state, actions):
        sess.client.request("game/HD_GetMarchs", {})
        return []
    a = Agent(session=sess, engine=types.SimpleNamespace(tick=act),
              on_event=lambda k, d="": events.append(k))
    return a, events


def test_no_login_is_sent_while_the_server_is_down_for_maintenance(srv, tmp_path, monkeypatch):
    a, _ = _agent(_session(tmp_path), monkeypatch)
    assert srv.logins() == 1
    srv.game, srv.info = "Service(type:game) not found", {"maintainTime": 1_800_000}
    with pytest.raises(gate.Maintenance) as e:
        a.run()
    assert srv.logins() == 1                                     # today: one a minute
    assert e.value.until == pytest.approx(time.time() + 1800, abs=5)


def test_no_login_before_the_opening_time(srv, tmp_path):
    srv.info = {"openServerTime": int((time.time() + 600) * 1000)}
    with pytest.raises(gate.Maintenance):
        _session(tmp_path)
    assert srv.sent == [] and srv.clients == []                  # not even a connection


def test_no_login_while_the_state_is_unknown_then_one_when_open(srv, tmp_path, monkeypatch):
    seen = []

    def on_sleep(n):
        seen.append(srv.logins())
        if n == 4:
            srv.info, srv.game = {}, ""
    a, events = _agent(_session(tmp_path), monkeypatch, on_sleep)
    srv.game, srv.info = "Service(type:game) not found", None
    a.run(ticks=1)
    assert seen == [1, 1, 1, 1]
    assert srv.logins() == 2 and "recovered" in events           # an ordinary drop still heals


def test_the_close_push_stops_everything_at_once(srv, tmp_path, monkeypatch):
    sess = _session(tmp_path)
    a, _ = _agent(sess, monkeypatch)

    def act(state, actions):                                     # closed in the middle of a tick
        srv.push("game/OnGameClose", "GAME_ONGAMECLOSE_NOTIFY", {})
        for _ in range(3):
            try:                                                 # rules swallow their errors
                sess.client.request("game/HD_GetMarchs", {})
            except Exception:
                pass
        return []
    a.engine = types.SimpleNamespace(tick=act)
    n = len(srv.sent)
    with pytest.raises(gate.Maintenance):
        a.run()
    assert len(srv.sent) == n and not srv.clients[-1].up


def test_server_closed_error_on_login_is_a_maintenance(srv, tmp_path):
    srv.login = "ecode.500004"
    with pytest.raises(gate.Maintenance):
        _session(tmp_path)
    assert srv.logins() == 1


def test_one_refused_login_is_enough_when_suspended(srv, tmp_path, monkeypatch):
    a, _ = _agent(_session(tmp_path), monkeypatch)
    srv.game, srv.login = "Service(type:game) not found", "ecode.500222"
    srv.login_data = {"banAccountType": 3, "banAccountSurplusTime": 86_400_000}
    with pytest.raises(gate.AccountBanned):
        a.run()
    assert srv.logins() == 2                                     # the first one + ONE refusal
    ban = gate.read_ban(tmp_path / "ban.json")
    assert ban["type"] == 3 and ban["until"] == pytest.approx(time.time() + 86400, abs=5)
    n = len(srv.sent)
    with pytest.raises(gate.AccountBanned):
        _session(tmp_path)                                       # a later start sends nothing
    assert len(srv.sent) == n


def test_kick_for_suspension_is_remembered(srv, tmp_path):
    sess = _session(tmp_path)
    srv.push("game/OnKick", "GAME_ONKICK_NOTIFY", {"type": 1, "banType": 2})
    assert isinstance(sess.halted, gate.AccountBanned)
    assert gate.read_ban(tmp_path / "ban.json")["type"] == 2


def test_other_kicks(srv, tmp_path):
    sess = _session(tmp_path)
    srv.push("game/OnKick", "GAME_ONKICK_NOTIFY", {"type": 0})   # right after our login: that was us
    assert sess.halted is None
    srv.push("game/OnKick", "GAME_ONKICK_NOTIFY", {"type": 2})
    assert isinstance(sess.halted, gate.Kicked)
    assert gate.read_ban(tmp_path / "ban.json") is None


def test_login_on_another_device_stops_without_a_new_login(srv, tmp_path):
    asked = []
    sess = _session(tmp_path)
    sess.token_refresher = lambda: asked.append(1)
    sess._login_at -= 60
    srv.push("game/OnKick", "GAME_ONKICK_NOTIFY", {"type": 0})
    assert isinstance(sess.halted, gate.LoggedInElsewhere)
    n = len(srv.sent)
    with pytest.raises(gate.LoggedInElsewhere):
        sess.recover()
    assert len(srv.sent) == n and not asked

    from nta_agent.dashboard.server import login_block
    from nta_agent.runtime.eventlog import EventLog
    from nta_agent.runtime.runner import server_stop
    log = EventLog(tmp_path / "e.jsonl")
    server_stop(None, sess.halted, log)
    assert login_block(tmp_path / "e.jsonl")["reason"] == "login_elsewhere"


@pytest.mark.parametrize("wrapped", [True, False])
def test_leaves_five_minutes_before_an_announced_maintenance(srv, tmp_path, monkeypatch, wrapped):
    sess = _session(tmp_path)
    start = time.time() + 3600
    item = {"type": 2, "data_2": {"id": 200001, "parames": [str(int(start)), "30", "60"]}}
    if wrapped:
        srv.push("lobby/OnNotify", "LOBBY_ONNOTIFY_NOTIFY", {"list": [item]})
    else:
        srv.push("lobby/OnNotify", "OnUpdateLobbyNotify", item)
    assert sess.halted is None
    now = time.time
    monkeypatch.setattr(time, "time", lambda: now() + 3600 - 310)
    assert sess.halted is None
    monkeypatch.setattr(time, "time", lambda: now() + 3600 - 290)
    assert isinstance(sess.halted, gate.Maintenance)
    assert sess.halted.until == pytest.approx(start + 3600, abs=2)


def test_notice_times():
    tz = timezone(timedelta(hours=8))
    now = datetime(2026, 12, 24, 9, 0, tzinfo=tz).timestamp()
    at = datetime(2026, 12, 24, 14, 0, tzinfo=tz).timestamp()
    for text in ("14:00", "2026-12-24 14:00:00", "12/24 14:00", str(int(at * 1000))):
        t = gate.notice_start(text, now)
        assert t is not None and now < t <= at                   # never later than the server's
    assert gate.notice_start("soon", now) is None
    m = gate.notice_maintenance({"id": 200001, "parames": ["soon", "30", "60"]}, now)
    assert m.starts == now                                       # unreadable -> leave now
    assert gate.notice_maintenance({"id": 5, "parames": []}, now) is None


def test_watch_waits_for_the_end_and_can_be_stopped(monkeypatch):
    t = [1000.0]
    answers = [{}, {"maintainTime": 5000}, None, {}]             # still open, down, dead, open
    asked = []

    def info(host, timeout=5):
        asked.append(t[0])
        a = answers[len(asked) - 1]
        if a is None:
            raise gate.ServerInfoUnreachable("x")
        return a
    monkeypatch.setattr(gate, "fetch_server_info", info)
    kw = dict(sleep=lambda s: t.__setitem__(0, t[0] + s), clock=lambda: t[0])
    assert gate.watch("h", gate.Maintenance("closing"), stopped=lambda: False, **kw) is True
    assert len(asked) == 4 and asked[1] - asked[0] == gate.WATCH_EVERY_S
    assert gate.watch("h", gate.Maintenance("closing"), stopped=lambda: True, **kw) is False


def _cfg(tmp_path):
    return RuntimeConfig.from_env({"NTA_DISTINCT_ID": "x", "NTA_LOG_DIR": str(tmp_path / "run")})


def _kinds(cfg):
    return [json.loads(x)["kind"] for x in cfg.event_log_path.read_text("utf-8").splitlines()]


def test_the_run_ends_and_does_not_start_over(tmp_path, monkeypatch):
    from nta_agent.dashboard.server import read_alerts
    cfg = _cfg(tmp_path)

    def closed(cfg):
        raise gate.Maintenance("maintaining", until=time.time() + 60)
    monkeypatch.setattr(runner, "build_session", closed)
    monkeypatch.setattr(gate, "watch", lambda *a, **k: False)
    assert runner.run(cfg) is not True                           # True = "log in again"
    assert _kinds(cfg) == ["maintenance"]
    assert read_alerts(cfg)["login_block"]["reason"] == "maintenance"
    monkeypatch.setattr(gate, "watch", lambda *a, **k: True)
    assert runner.run(cfg) is not True
    assert read_alerts(cfg)["login_block"]["reason"] == "maintenance_over"


def test_sent_out_in_the_middle_of_a_run(srv, tmp_path, monkeypatch):
    from nta_agent.execution.heuristics import RuleEngine
    cfg = _cfg(tmp_path)
    sess = _session(tmp_path)
    monkeypatch.setattr(gate, "watch", lambda *a, **k: True)
    srv.push("game/OnGameClose", "GAME_ONGAMECLOSE_NOTIFY", {})
    n = len(srv.sent)
    assert runner.run(cfg, session=sess, engine=RuleEngine(rules=[])) is not True
    kinds = _kinds(cfg)
    assert "maintenance" in kinds and "maintenance_over" in kinds and "loop_fatal" not in kinds
    assert len(srv.sent) == n


def test_a_suspended_account_keeps_the_agent_off(tmp_path, monkeypatch):
    from nta_agent.dashboard import supervisor as sup_mod
    from nta_agent.dashboard.server import read_alerts
    cfg = _cfg(tmp_path)
    gate.write_ban(cfg.ban_path, {"at": 1, "type": 3, "until": None})
    spawned = []
    monkeypatch.setattr(sup_mod.subprocess, "Popen", lambda *a, **k: spawned.append(1))
    sup = sup_mod.AgentSupervisor(cfg)
    assert "bị khóa" in sup.start()["error"] and spawned == []
    with pytest.raises(gate.AccountBanned):
        runner.build_session(cfg)                                # before the emulator is touched
    assert read_alerts(cfg)["login_block"]["reason"] == "banned"
    assert "error" not in sup.clear_ban() and spawned == []      # clearing does not start it
    assert read_alerts(cfg)["login_block"] is None
    cfg.ban_path.write_text("{broken")
    assert "error" in sup.start()                                # damaged file: still blocked
