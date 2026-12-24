"""Start the emulator only for as long as a token refresh needs it (player 2026-10-14: 'tránh việc
tôi cứ phải bật trình giả lập lên'). ldconsole is injected so nothing real is started."""
import pytest

from nta_agent.io import bootstrap
from nta_agent.io.emulator import Emulator, EmulatorPower, find_console, index_from_serial


class Console:
    """A fake ldconsole: remembers calls and the running state."""

    def __init__(self, running=False):
        self.calls = []
        self.running = running
        self.vm = running            # Android itself; the window can outlive it

    def __call__(self, args, timeout=60):
        self.calls.append(tuple(args))
        if args[0] == "isrunning":
            return "running" if self.running else "stop"
        if args[0] == "launch":
            self.running = self.vm = True
        if args[0] == "list2":
            return f"0,LDPlayer,1,1,{int(self.running)},{9 if self.running else -1},{8 if self.vm else -1},1600,900,240\n"
        if args[0] == "quit":
            self.calls.append(("vm at quit", self.vm))
            self.running = self.vm = False
        return ""


class DM:
    def __init__(self, console, serial="emulator-5554", boot_after=0):
        self.console, self._serial, self.boot_after, self.polls = console, serial, boot_after, 0

    @property
    def serial(self):
        return self._serial

    def devices(self):
        self.polls += 1
        return [self._serial] if self.console.running and self.polls > self.boot_after else []

    def shell(self, cmd, timeout=30):
        if "svc power shutdown" in cmd:
            self.console.vm = False
        return "1\n" if "boot_completed" in cmd else ""


def _emu(console, **kw):
    return Emulator("ldconsole.exe", index=0, runner=console, sleep=lambda s: None, **kw)


def test_index_follows_the_adb_serial():
    assert index_from_serial("emulator-5554") == 0
    assert index_from_serial("emulator-5556") == 1
    assert index_from_serial("127.0.0.1:5555") == 0
    assert index_from_serial("127.0.0.1:5557") == 1
    assert index_from_serial("weird") == 0


def test_find_console_looks_next_to_adb(tmp_path):
    (tmp_path / "adb.exe").write_bytes(b"")
    (tmp_path / "ldconsole.exe").write_bytes(b"")
    assert find_console(str(tmp_path / "adb.exe")).endswith("ldconsole.exe")
    assert find_console(str(tmp_path / "missing" / "adb.exe")) is None


def test_already_running_is_left_alone_and_never_quit():
    con = Console(running=True)
    power = EmulatorPower(_emu(con))
    assert power.ensure_up(DM(con)) is False
    power.shutdown()
    assert not [c for c in con.calls if c[0] in ("launch", "quit")]


def test_a_stopped_emulator_is_launched_waited_for_and_quit_afterwards():
    con = Console(running=False)
    power = EmulatorPower(_emu(con))
    dm = DM(con, boot_after=2)
    assert power.ensure_up(dm) is True
    assert ("launch", "--index", "0") in con.calls and dm.polls >= 3   # waited for adb to list it
    power.shutdown()
    assert con.calls[-1] == ("vm at quit", True) and con.running is False


def test_an_emulator_that_never_comes_up_is_given_up_and_quit():
    con = Console(running=False)
    power = EmulatorPower(_emu(con, ready_timeout=0))
    dm = DM(con, boot_after=10 ** 6)
    with pytest.raises(RuntimeError):
        power.ensure_up(dm)
    assert ("quit", "--index", "0") in con.calls and con.running is False


def test_the_refresher_brings_the_emulator_up_and_takes_it_down_again(tmp_path, monkeypatch):
    con = Console(running=False)
    power = EmulatorPower(_emu(con))
    dm = DM(con)
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    seen = {}

    def read(d, *a, **k):
        seen["running_during"] = con.running
        return "FRESH" + "y" * 40
    monkeypatch.setattr(bootstrap, "read_account_token", read)
    refresh = bootstrap.make_token_refresher(dm, tok, power=power)
    assert refresh() is True
    assert seen["running_during"] is True and con.running      # up until the login is over
    refresh.release(background=False)
    assert con.running is False
    assert tok.read_text().startswith("FRESH")


def test_the_refresher_without_a_launcher_behaves_as_before(tmp_path, monkeypatch):
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    monkeypatch.setattr(bootstrap, "read_account_token", lambda d, *a, **k: "FRESH" + "y" * 40)
    assert bootstrap.make_token_refresher(object(), tok)() is True


def test_a_launch_failure_makes_the_refresh_fail_cleanly(tmp_path, monkeypatch):
    con = Console(running=False)
    power = EmulatorPower(_emu(con, ready_timeout=0))
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    monkeypatch.setattr(bootstrap, "read_account_token", lambda d, *a, **k: "FRESH" + "y" * 40)
    assert bootstrap.make_token_refresher(DM(con, boot_after=10 ** 6), tok, power=power)() is False
    assert con.running is False                                          # nothing left running


class FlakyDM(DM):
    """Booted, then adb goes 'offline' for a few polls (adbd restarting as root)."""

    def __init__(self, console, blip):
        super().__init__(console)
        self.blip = set(blip)
        self.reconnects = 0

    def devices(self):
        self.polls += 1
        return [] if self.polls in self.blip or not self.console.running else [self._serial]

    def reconnect_offline(self):
        self.reconnects += 1


def test_ready_means_steady_for_several_polls_not_one():
    con = Console(running=True)
    emu = _emu(con, settle_polls=3)
    dm = FlakyDM(con, blip={2})          # ready, offline, then ready again
    assert emu.wait_ready(dm) is True
    assert dm.polls == 5                 # 1 ok, 2 blip, 3-5 three in a row


def test_an_offline_device_is_waited_for_and_does_not_use_up_the_tries(tmp_path, monkeypatch):
    # live 2026-12-22: every command failed with 'device offline' right after boot, the two
    # tries went in seconds and the agent quit; the second start a minute later worked
    con = Console(running=False)
    power = EmulatorPower(_emu(con))
    dm = FlakyDM(con, blip=set())
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    calls = {"n": 0}

    def read(d, *a, **k):
        raise RuntimeError("adb shell ... failed: adb.exe: device offline")

    def oauth(d, path, **k):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("adb shell am force-stop failed: adb.exe: device offline")
        path.write_text("FRESH" + "y" * 40)
    monkeypatch.setattr(bootstrap, "read_account_token", read)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", oauth)
    refresh = bootstrap.make_token_refresher(dm, tok, power=power)
    assert refresh() is True
    refresh.release(background=False)
    assert dm.reconnects >= 2 and calls["n"] == 3 and tok.read_text().startswith("FRESH")
    assert con.running is False


def test_an_emulator_closed_while_starting_is_launched_again_and_stopped_after(tmp_path, monkeypatch):
    # live 2026-12-22: adb still listed LDPlayer as the player closed it, every command then
    # said 'offline' and the agent waited ~12 min for a device that was never coming back
    con = Console(running=True)
    power = EmulatorPower(_emu(con))
    dm = DM(con)
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)

    def read(d, *a, **k):
        return "SPENT" + "x" * 40

    closed = {"n": 0}

    def before(d):
        if closed["n"] == 0:             # the player closes LDPlayer right now
            closed["n"] += 1
            con.running = False
            raise RuntimeError("adb shell dumpsys failed: adb.exe: device offline")

    def oauth(d, path, **k):
        assert con.running              # it was launched again
        path.write_text("FRESH" + "y" * 40)
    monkeypatch.setattr(bootstrap, "read_account_token", read)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", oauth)
    refresh = bootstrap.make_token_refresher(dm, tok, power=power, before_oauth=before)
    assert refresh() is True
    refresh.release(background=False)
    assert ("launch", "--index", "0") in con.calls
    assert con.running is False          # we launched it, so we put it back


def test_a_running_emulator_offline_is_waited_for_only_briefly():
    con = Console(running=True)
    clock = {"t": 0.0}
    emu = Emulator("ldconsole.exe", index=0, runner=con, sleep=lambda s: clock.update(t=clock["t"] + s),
                   clock=lambda: clock["t"])
    power = EmulatorPower(emu)
    dm = FlakyDM(con, blip=set(range(1, 10_000)))   # never comes back
    assert power.recover(dm, timeout=60) is False
    assert clock["t"] <= 63 and ("launch", "--index", "0") not in con.calls


def _login(tmp_path, monkeypatch, con, accepted, oauth="NEW"):
    """A whole session login: the server accepts only the tokens in ``accepted``."""
    from nta_agent.io.api.client import ApiError
    from nta_agent.io.api.session import TOKEN_INVALID, GameSession
    tok = tmp_path / "t.txt"
    tok.write_text("SPENT" + "x" * 40)
    monkeypatch.setattr(bootstrap, "read_account_token", lambda d, *a, **k: "GAME" + "y" * 40)
    monkeypatch.setattr(bootstrap, "refresh_token_via_app",
                        lambda d, path, **k: path.write_text(oauth + "z" * 40))
    s = GameSession(server=None, token_path=tok)
    power = EmulatorPower(_emu(con))
    s.token_refresher = bootstrap.make_token_refresher(DM(con), tok, power=power)

    def try_login(token, *, timeout=15):
        if tok.read_text()[:3] not in accepted:
            raise ApiError(TOKEN_INVALID)
        return {"ok": 1}
    monkeypatch.setattr(s, "_try_login", try_login)
    return s, power


def test_one_login_boots_the_emulator_once_even_when_the_games_token_is_spent(tmp_path, monkeypatch):
    # live 2026-12-24 07:38: closed 39 s into its boot, then started again 40 s later
    con = Console()
    s, power = _login(tmp_path, monkeypatch, con, {"NEW"})
    assert s.login() == {"ok": 1}
    power._settle()                                      # the clean shutdown runs behind the agent
    assert [c[0] for c in con.calls].count("launch") == 1
    assert [c for c in con.calls if c[0] == "vm at quit"] == [("vm at quit", False)]


def test_a_login_that_fails_for_good_still_closes_the_emulator(tmp_path, monkeypatch):
    from nta_agent.io.api.session import TokenChainBroken
    con = Console()
    s, power = _login(tmp_path, monkeypatch, con, set())
    with pytest.raises(TokenChainBroken):
        s.login()
    power._settle()
    assert con.running is False and [c[0] for c in con.calls].count("launch") == 1


def test_the_players_own_emulator_stays_open_after_a_login(tmp_path, monkeypatch):
    con = Console(running=True)
    s, power = _login(tmp_path, monkeypatch, con, {"NEW"})
    s.login()
    power._settle()
    assert con.running and not [c for c in con.calls if c[0] in ("launch", "quit")]


def test_android_that_does_not_shut_down_is_cut_off_after_the_limit():
    con, clock = Console(running=True), {"t": 0.0}
    emu = Emulator("ldconsole.exe", runner=con, clock=lambda: clock["t"],
                   sleep=lambda x: clock.update(t=clock["t"] + x))
    dm = DM(con)
    dm.shell = lambda cmd, timeout=30: ""                # accepts the command, stays on
    emu.power_off(dm)
    assert con.calls[-1] == ("vm at quit", True) and 30 <= clock["t"] <= 32


def test_a_window_left_without_android_is_closed_and_started_again():
    con = Console(running=True)
    con.vm = False
    dm = DM(con)
    dm.devices = lambda: ["emulator-5554"] if con.vm else []
    power = EmulatorPower(_emu(con))
    assert power.ensure_up(dm) is True
    assert [c[0] for c in con.calls if c[0] in ("quit", "launch")] == ["quit", "launch"]
