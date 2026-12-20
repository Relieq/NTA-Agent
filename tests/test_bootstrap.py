"""read_account_token parsing, with a fake device that stages a synthetic db."""

import sqlite3
from pathlib import Path

from nta_agent.io.bootstrap import read_account_token


class FakeDM:
    def __init__(self, token: str):
        self.token = token

    def su(self, command: str, timeout: float = 30) -> str:
        return ""

    def pull(self, remote: str, local: str, timeout: float = 60) -> str:
        p = Path(local)
        if p.exists():
            p.unlink()
        con = sqlite3.connect(local)
        con.execute("CREATE TABLE data (key TEXT PRIMARY KEY, value TEXT)")
        con.execute("INSERT INTO data VALUES (?, ?)", ("slg_account_token", self.token))
        con.execute("INSERT INTO data VALUES (?, ?)", ("__slg_lang__", "vi"))
        con.commit()
        con.close()
        return local


def test_read_account_token_extracts_key():
    tok = "e3e836e696445f2814c89ea39083338a15c6407b87ad3e84e885ccf39fbfb08a"
    assert read_account_token(FakeDM(tok)) == tok


def test_read_account_token_missing_returns_empty():
    class NoTokenDM(FakeDM):
        def pull(self, remote, local, timeout=60):
            p = Path(local)
            if p.exists():
                p.unlink()
            con = sqlite3.connect(local)
            con.execute("CREATE TABLE data (key TEXT, value TEXT)")
            con.commit()
            con.close()
            return local

    assert read_account_token(NoTokenDM("")) == ""


def test_refresher_first_reuses_the_token_the_game_already_has(tmp_path, monkeypatch):
    # user 2026-09-27: after logging in to the game in the emulator (then quitting),
    # the agent should pick that token up by itself — no Setup step, no app restart
    from nta_agent.io import bootstrap
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    oauth = []
    monkeypatch.setattr(bootstrap, "read_account_token", lambda dm, *a, **k: "FRESH" + "y" * 40)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", lambda dm, p, **k: oauth.append(1))
    refresh = bootstrap.make_token_refresher(object(), tok)
    assert refresh() is True and tok.read_text().startswith("FRESH") and oauth == []
    # the game's token is the same one (already tried/spent) -> the OAuth flow
    assert refresh() is True and oauth == [1]


def test_refresher_goes_to_oauth_when_the_game_token_is_ours(tmp_path, monkeypatch):
    from nta_agent.io import bootstrap
    tok = tmp_path / "t.txt"
    tok.write_text("SAME" + "z" * 40)
    oauth = []
    monkeypatch.setattr(bootstrap, "read_account_token", lambda dm, *a, **k: "SAME" + "z" * 40)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", lambda dm, p, **k: oauth.append(1))
    assert bootstrap.make_token_refresher(object(), tok)() is True and oauth == [1]


def test_login_tries_the_refresher_twice(monkeypatch):
    # 1st refresh (game token) may itself be spent -> a 2nd refresh (OAuth) is tried
    from nta_agent.io.api import session as sess
    from nta_agent.io.api.client import ApiError
    s = sess.GameSession.__new__(sess.GameSession)
    s._distinct_id, s._login_opts = "", {}
    tries = iter([ApiError("x: ecode.500002"), ApiError("x: ecode.500002"), {"ok": 1}])

    def fake_try(tok, timeout=15):
        r = next(tries)
        if isinstance(r, Exception):
            raise r
        return r
    s._try_login = fake_try
    calls = []
    s.token_refresher = lambda: calls.append(1) or True
    assert s.login() == {"ok": 1} and len(calls) == 2


# --- the OAuth tap waits for the login screen instead of a fixed 16 s (a cold emulator start
#     can be slower; the 2026-11-02 refresh failure itself was the missing `monkey`) ---
from PIL import Image

from nta_agent.io import bootstrap


def _login_screen():
    im = Image.new("RGB", (900, 1600), (90, 186, 231))
    for y, c in ((973, (99, 150, 231)), (1087, (0, 0, 0)), (1200, (74, 105, 189))):
        for x in range(215, 686):
            for dy in range(-30, 31):
                im.putpixel((x, y + dy), c)
    return im


def _loading_screen():
    return Image.new("RGB", (900, 1600), (230, 240, 250))


def test_recognises_the_login_screen_only():
    assert bootstrap.login_screen_visible(_login_screen()) is True
    assert bootstrap.login_screen_visible(_loading_screen()) is False
    assert bootstrap.login_screen_visible(Image.new("RGB", (1600, 900))) is False   # wrong orientation


class OAuthDM(FakeDM):
    """Shows `loading` screens first, then the login screen; the token changes after the tap."""
    def __init__(self, loading: int):
        super().__init__("old" * 22)
        self.loading, self.events = loading, []

    def shell(self, cmd, timeout=30):
        self.events.append(("shell", cmd))
        return ""

    def launch_game(self):
        self.events.append(("launch",))

    def screencap(self, retries=2):
        self.events.append(("cap",))
        if self.loading > 0:
            self.loading -= 1
            return _loading_screen()
        return _login_screen()

    def tap(self, x, y):
        self.events.append(("tap", x, y))
        self.token = "new" * 22


def test_taps_google_only_once_the_login_screen_is_up(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    dm = OAuthDM(loading=5)
    tok = bootstrap.refresh_token_via_app(dm, tmp_path / "t.txt")
    assert tok == "new" * 22
    kinds = [e[0] for e in dm.events]
    assert kinds.index("tap") > 5 and kinds[:kinds.index("tap")].count("cap") == 6


def test_still_taps_when_the_screen_never_matches(tmp_path, monkeypatch):
    t = {"now": 0.0}
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: t.__setitem__("now", t["now"] + s))
    monkeypatch.setattr(bootstrap.time, "time", lambda: t["now"])
    dm = OAuthDM(loading=10 ** 6)
    bootstrap.refresh_token_via_app(dm, tmp_path / "t.txt")
    assert any(e[0] == "tap" for e in dm.events)          # fallback: the old blind tap


def test_refresher_retries_oauth_once_and_says_why(tmp_path, monkeypatch, capsys):
    # 2026-12-20: a cold emulator start opened the game too slowly, the one OAuth try found
    # no token and the agent died with no reason in its log. Try once more, and log why.
    tok = tmp_path / "t.txt"
    tok.write_text("SAME" + "z" * 40)
    calls = []

    def oauth(dm, p, **k):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("token refresh failed: no fresh token after OAuth")
    monkeypatch.setattr(bootstrap, "read_account_token", lambda dm, *a, **k: "SAME" + "z" * 40)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", oauth)
    assert bootstrap.make_token_refresher(object(), tok)() is True and len(calls) == 2
    assert "no fresh token" in capsys.readouterr().err


def test_refresher_logs_when_the_emulator_does_not_come_up(tmp_path, capsys):
    class Power:
        def ensure_up(self, dm):
            raise RuntimeError("giả lập không sẵn sàng")

        def shutdown(self):
            pass
    assert bootstrap.make_token_refresher(object(), tmp_path / "t.txt", power=Power())() is False
    assert "giả lập không sẵn sàng" in capsys.readouterr().err
