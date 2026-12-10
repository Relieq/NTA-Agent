"""ecode 500060 ('version too old') after a game update: the agent updates the game data
itself and asks to be restarted, instead of retrying a login the server will never accept."""
import types

import pytest

from nta_agent.execution import agent as agent_mod
from nta_agent.execution.agent import Agent, GameDataUpdated
from nta_agent.io.api.client import ApiError


def _agent(fails, updater, monkeypatch, clock=None):
    monkeypatch.setattr(agent_mod.time, "sleep", lambda s: None)
    sess = types.SimpleNamespace(n=0)

    def recover():
        sess.n += 1
        if sess.n <= fails:
            raise ApiError("lobby/HD_TryLogin: ecode.500060")
        return True
    sess.recover = recover
    events = []
    a = Agent(session=sess, engine=types.SimpleNamespace(tick=lambda s, ac: []),
              on_event=lambda k, d="": events.append((k, d)), version_updater=updater)
    if clock is not None:
        a.clock = clock
    return a, sess, events


def test_500060_runs_the_updater_and_asks_for_a_restart(monkeypatch):
    calls = []
    a, _s, events = _agent(5, lambda: calls.append(1) or {"ok": True, "scripts_version": "4.6.1"},
                           monkeypatch)
    with pytest.raises(GameDataUpdated):
        a._recover()
    assert calls == [1]
    assert ("game_update", {"ok": True, "scripts_version": "4.6.1"}) in events


def test_no_newer_apk_keeps_retrying_without_re_downloading(monkeypatch):
    calls = []
    t = [0.0]

    def clock():
        t[0] += 60.0                       # each retry ~1 minute apart
        return t[0]
    a, sess, _e = _agent(5, lambda: calls.append(1) or {"ok": False, "skipped": True,
                                                        "detail": "chưa có bản mới"},
                         monkeypatch, clock=clock)
    a._recover()                            # 5 refusals, then the server accepts
    assert sess.n == 6 and calls == [1]     # tried ONCE; the cooldown holds the rest


def test_other_ecodes_do_not_touch_the_updater(monkeypatch):
    calls = []
    monkeypatch.setattr(agent_mod.time, "sleep", lambda s: None)
    sess = types.SimpleNamespace(n=0)

    def recover():
        sess.n += 1
        if sess.n == 1:
            raise ApiError("lobby/HD_TryLogin: ecode.500004")
        return True
    sess.recover = recover
    a = Agent(session=sess, engine=types.SimpleNamespace(tick=lambda s, ac: []),
              version_updater=lambda: calls.append(1))
    a._recover()
    assert calls == []


def test_refusal_at_startup_updates_then_starts_over():
    from nta_agent.runtime import runner
    log = types.SimpleNamespace(rows=[])
    log.append = lambda k, d=None: log.rows.append((k, d))
    err = ApiError("lobby/HD_TryLogin: ecode.500060")
    assert runner._update_after_rejection(err, log, updater=lambda: {"ok": True}) is True
    assert [k for k, _ in log.rows] == ["game_update", "game_updated"]
    # no newer APK yet -> False: the caller re-raises (the supervisor shows why it stopped)
    assert runner._update_after_rejection(err, log, updater=lambda: {"ok": False}) is False
    # an unrelated ecode never triggers a download
    assert runner._update_after_rejection(ApiError("ecode.500004"), log,
                                          updater=lambda: 1 / 0) is False


def test_500114_flags_login_security(monkeypatch):
    monkeypatch.setattr(agent_mod.time, "sleep", lambda s: None)
    sess = types.SimpleNamespace(n=0)

    def recover():
        sess.n += 1
        if sess.n == 1:
            raise ApiError("lobby/HD_TryLogin: ecode.500114")
        return True
    sess.recover = recover
    events = []
    a = Agent(session=sess, engine=types.SimpleNamespace(tick=lambda s, ac: []),
              on_event=lambda k, d="": events.append(k))
    a._recover()
    assert "login_security_required" in events
