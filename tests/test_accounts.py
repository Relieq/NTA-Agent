"""Several accounts on one PC: nobody plays, reads or stops the wrong one."""
import base64
import io
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile

import pytest

from nta_agent import account_data, accounts, paths
from nta_agent.dashboard.server import serve
from nta_agent.io import bootstrap, profiles
from nta_agent.io.api import gate
from nta_agent.io.filelock import FileLock, LockTimeout
from nta_agent.runtime.config import ConfigError, RuntimeConfig


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("NTA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NTA_ACCOUNT", raising=False)
    return tmp_path


TK2 = accounts.Account("u10", 10, "TK2", "did-2")


# ---- who we are --------------------------------------------------------------- #
def test_without_a_list_there_is_only_main_and_its_files_stay_put(data):
    assert [a.id for a in accounts.load()] == ["main"]
    cfg = RuntimeConfig.from_env({"NTA_DISTINCT_ID": "d1"})
    assert (cfg.account, cfg.android_user) == ("main", 0)
    assert cfg.log_dir == data / "run" and cfg.token_path.parent == data


def test_second_account_has_its_own_files_and_ignores_the_env_of_main(data):
    accounts.put(TK2)
    env = {"NTA_ACCOUNT": "u10", "NTA_DISTINCT_ID": "did-main", "NTA_TOKEN_PATH": "x", "NTA_LOG_DIR": "y"}
    cfg = RuntimeConfig.from_env(env)
    assert (cfg.distinct_id, cfg.android_user) == ("did-2", 10)
    assert cfg.log_dir == data / "accounts/u10/run"
    assert cfg.token_path == data / "accounts/u10/token.txt"


def test_unknown_account_is_an_error_never_main(data):
    with pytest.raises(ConfigError):
        RuntimeConfig.from_env({"NTA_ACCOUNT": "u11", "NTA_DISTINCT_ID": "d"})


@pytest.mark.parametrize("bad", ["../x", "u0", "u", "x10", "u10/.."])
def test_an_id_never_leaves_the_data_folder(data, bad):
    with pytest.raises(ValueError):
        paths.run_dir(bad)


def test_process_paths_follow_nta_account(data, monkeypatch):
    monkeypatch.setenv("NTA_ACCOUNT", "u10")
    assert paths.run_dir() == data / "accounts/u10/run"
    assert paths.gamedata_dir() == data / "gamedata"      # shared


def test_rename_and_remove(data):
    accounts.put(TK2)
    assert accounts.rename("u10", "  Làng   Phụ ").name == "Làng Phụ"
    assert accounts.get("u10").distinct_id == "did-2"
    assert accounts.rename("u10", " ").name == ""             # back to the name in the game
    accounts.remove("u10")
    with pytest.raises(accounts.UnknownAccount):
        accounts.get("u10")
    with pytest.raises(ValueError):
        accounts.remove("main")


def test_shown_name_is_the_players_then_the_games_then_a_number(data):
    accounts.put(accounts.Account("u10", 10, "", "did-2", "TK2"))
    assert accounts.who("main") == {"name": "Tài khoản 1", "uid": ""}
    assert accounts.who("u10") == {"name": "Tài khoản 2", "uid": ""}
    run = data / "accounts/u10/run"
    run.mkdir(parents=True)
    (run / "talk.json").write_text(json.dumps({"channels": [{"msgs": [
        {"uid": "2", "mine": True, "name": "Mới"}, {"uid": "1", "mine": True, "name": "Cũ"},
        {"uid": "3", "mine": False, "name": "Ai"}]}]}), encoding="utf-8")
    assert accounts.who("u10")["name"] == "Mới"               # data from before the name was kept
    (run / "state.json").write_text('{"uid": "123", "nickname": "Làng"}', encoding="utf-8")
    assert accounts.who("u10") == {"name": "Làng", "uid": "123"}
    accounts.rename("u10", "Phụ")
    assert accounts.who("u10")["name"] == "Phụ" and accounts.get("u10").profile == "TK2"


def test_list_of_0_7_0_gives_the_profile_its_name_back(data):
    (data / "_accounts.json").write_text(json.dumps([
        {"id": "main", "android_user": 0, "name": "Tài khoản 1", "distinct_id": ""},
        {"id": "u10", "android_user": 10, "name": "TK2", "distinct_id": "d"}]), encoding="utf-8")
    main, two = accounts.load()
    assert (main.name, two.name, two.profile) == ("", "", "TK2")


# ---- the lock ------------------------------------------------------------------- #
def test_lock_excludes_another_process_and_is_freed_when_it_dies(tmp_path):
    p = tmp_path / "l.lock"
    code = ("import sys,time;from nta_agent.io.filelock import FileLock;"
            "FileLock(sys.argv[1]).acquire();l=FileLock(sys.argv[1]);print('no' if not l.try_acquire() else 'yes',flush=True);"
            "k=FileLock(sys.argv[1]+'2');k.acquire();print('held',flush=True);time.sleep(60)")
    child = subprocess.Popen([sys.executable, "-c", code, str(p)], stdout=subprocess.PIPE, text=True)
    try:
        child.stdout.readline()
        assert child.stdout.readline().strip() == "held"
        mine = FileLock(str(p) + "2", poll=0.01)
        with pytest.raises(LockTimeout):
            mine.acquire(timeout=0.05)
    finally:
        child.kill()
        child.wait()
    mine.acquire(timeout=5)
    assert mine.held
    mine.release()


# ---- the emulator, per profile ---------------------------------------------------- #
class Phone:
    """Two profiles with the game; ``front`` = whose game is on the screen."""
    def __init__(self, front=None):
        self.front, self.cmds, self.opened = front, [], []

    def shell(self, cmd, timeout=30):
        self.cmds.append(cmd)
        if cmd == "pm list users":
            return "Users:\n\tUserInfo{0:Owner:4c13} running\n\tUserInfo{10:TK2:1030}\n\tUserInfo{11:Other:1030}\n"
        if cmd.startswith("pm list packages"):
            return "" if "--user 11" in cmd else "package:twgame.global.acers\n"
        if cmd.startswith("dumpsys activity"):
            return ("" if self.front is None else
                    f"  topResumedActivity=ActivityRecord{{ab12 u{self.front} twgame.global.acers/org.X t13}}")
        return ""

    def su(self, cmd, timeout=30):
        return f'<string name="randomID">did{10 if "/data/user/10/" in cmd else 0}</string>'

    def launch_game(self, user=0):
        self.opened.append(user)


def test_find_games_reads_each_profile_and_skips_those_without_the_game(monkeypatch):
    monkeypatch.setattr(bootstrap, "read_account_token", lambda dm, user=0: f"{user}" * 32 if user else "")
    found = profiles.find_games(Phone())
    assert [(p.user, p.name, p.distinct_id, p.logged_in) for p in found] == [
        (0, "Owner", "did0", False), (10, "TK2", "did10", True)]
    assert "10" * 5 not in repr(found)          # a token is never printed


def test_second_profile_is_stopped_and_opened_alone(tmp_path, monkeypatch):
    toks = iter(["a" * 40, "b" * 40])
    users = []
    monkeypatch.setattr(bootstrap, "read_account_token",
                        lambda dm, pkg=None, user=0: (users.append(user), next(toks))[1])
    monkeypatch.setattr(bootstrap, "login_screen_visible", lambda img: True)
    monkeypatch.setattr(bootstrap.time, "sleep", lambda s: None)
    dm = Phone()
    dm.screencap, dm.tap = (lambda: None), (lambda x, y: None)
    bootstrap.refresh_token_via_app(dm, tmp_path / "t.txt", user=10)
    assert dm.opened == [10] and set(users) == {10}
    stops = [c for c in dm.cmds if "force-stop" in c]
    assert stops and all("--user 10" in c for c in stops)


def test_waits_while_the_player_uses_the_other_account(tmp_path, monkeypatch):
    dm, said, lock = Phone(front=10), [], FileLock(tmp_path / "e.lock")
    monkeypatch.setattr(bootstrap, "read_account_token", lambda *a, **k: "")
    oauth = []
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", lambda *a, **k: oauth.append(dm.front))
    waits = []

    def sleep(s):
        waits.append(lock.held)
        if len(waits) == 3:
            dm.front = None
    refresh = bootstrap.make_token_refresher(dm, tmp_path / "t.txt", lock=lock, sleep=sleep, on_wait=said.append)
    assert refresh() is True
    assert oauth == [None] and said == [True, False]
    assert waits == [False] * 3                     # others may use the emulator meanwhile
    assert lock.held                                # until release()
    refresh.release()
    assert not lock.held


def test_own_game_on_the_screen_does_not_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "read_account_token", lambda *a, **k: "")
    monkeypatch.setattr(bootstrap, "refresh_token_via_app", lambda *a, **k: None)
    refresh = bootstrap.make_token_refresher(Phone(front=0), tmp_path / "t.txt",
                                             sleep=lambda s: pytest.fail("waited"))
    assert refresh() is True


def test_lock_is_kept_until_the_emulator_is_off_and_free_for_the_next_try(tmp_path, monkeypatch):
    from nta_agent.io.emulator import EmulatorPower
    lock, off = FileLock(tmp_path / "e.lock"), threading.Event()

    class Emu:
        def is_running(self): return False
        def launch(self): pass
        def wait_ready(self, dm, timeout=None): return True
        def power_off(self, dm=None): off.wait(5)
    dm = Phone()
    dm.serial, dm.devices = "e", list
    monkeypatch.setattr(bootstrap, "read_account_token", lambda *a, **k: "z" * 40)
    refresh = bootstrap.make_token_refresher(dm, tmp_path / "t.txt", power=EmulatorPower(Emu()), lock=lock)
    assert refresh() is True
    refresh.release()                # closes in the background
    assert lock.held
    threading.Timer(0.1, off.set).start()
    monkeypatch.setattr(bootstrap, "read_account_token", lambda *a, **k: "y" * 40)
    assert refresh() is True         # waited for the shutdown, then took the lock again
    assert lock.held
    refresh.release(background=False)
    assert not lock.held


# ---- a suspended account ------------------------------------------------------------ #
def test_other_account_suspended_after_the_start_counts_an_older_one_does_not(data):
    accounts.put(TK2)
    now = time.time()
    gate.write_ban(data / "accounts/u10/run/ban.json", gate.ban_info(2, now=now))
    assert gate.other_banned("main", now - 60) == "TK2"
    assert gate.other_banned("main", now + 60) is None       # started again on purpose
    assert gate.other_banned("u10", now - 60) is None        # its own is handled elsewhere


# ---- export / import ------------------------------------------------------------------ #
def _bundle(files: dict) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, v in files.items():
            z.writestr(n, v if isinstance(v, (str, bytes)) else json.dumps(v))
    return b.getvalue()


def _cfg(root, city=0):
    cfg = RuntimeConfig(distinct_id="", log_dir=root / "run", token_path=root / "token.txt")
    cfg.log_dir.mkdir(parents=True, exist_ok=True)
    if city:
        cfg.snapshot_path.write_text(json.dumps({"main_city_index": city}), encoding="utf-8")
    return cfg


def test_export_then_import_and_nothing_secret_goes_along(tmp_path):
    a, b = _cfg(tmp_path / "a"), _cfg(tmp_path / "b")
    a.profile_path.write_text('{"build": {"order": [2001], "skip": []}}', encoding="utf-8")
    a.token_path.write_text("SECRET")
    (a.log_dir / "talk.json").write_text('{"m": "SECRET"}')
    (a.log_dir / "lessons.json").write_text("[]")
    raw = account_data.export(a)
    assert set(zipfile.ZipFile(io.BytesIO(raw)).namelist()) == {"profile.json", "lessons.json"}
    b.profile_path.write_text('{"build": {"order": [1], "skip": []}}', encoding="utf-8")
    assert sorted(account_data.import_(b, raw)) == ["lessons.json", "profile.json"]
    assert json.loads(b.profile_path.read_text())["build"]["order"] == [2001]
    kept = list((b.log_dir / "import_backup").glob("*.zip"))
    assert len(kept) == 1 and account_data.read_bundle(kept[0].read_bytes())["profile.json"]["build"]["order"] == [1]


@pytest.mark.parametrize("raw", [
    b"not a zip", _bundle({}), _bundle({"../profile.json": {}}), _bundle({"token.txt": "x"}),
    _bundle({"profile.json": {}, "evil.py": "x"}), _bundle({"profile.json": []}),
    _bundle({"profile.json": {"army": []}}), _bundle({"lessons.json": "{oops"}),
    _bundle({"lessons.json": "[" + " " * 3_000_000 + "]"}),
])
def test_bad_bundle_changes_nothing(tmp_path, raw):
    cfg = _cfg(tmp_path)
    cfg.profile_path.write_text('{"notes": ["mine"]}')
    with pytest.raises(account_data.BadBundle):
        account_data.import_(cfg, raw)
    assert [p.name for p in cfg.log_dir.iterdir()] == ["profile.json"]
    assert "mine" in cfg.profile_path.read_text()


def test_bundle_of_another_account_is_asked_about(tmp_path):
    raw = _bundle({"profile.json": {"army": {"home_city": 7}}})
    with pytest.raises(account_data.OtherCity):
        account_data.import_(_cfg(tmp_path / "a", city=8), raw)
    new = _cfg(tmp_path / "b")
    with pytest.raises(account_data.OtherCity):
        account_data.import_(new, raw, others=[_cfg(tmp_path / "c", city=7)])
    assert account_data.import_(new, raw, others=[_cfg(tmp_path / "d", city=9)])
    assert account_data.import_(_cfg(tmp_path / "a", city=8), raw, force=True)


def test_new_account_starts_from_the_choices_of_main_without_its_armies(tmp_path):
    main, new = _cfg(tmp_path / "a"), _cfg(tmp_path / "b")
    main.profile_path.write_text(json.dumps({
        "army": {"group": ["1"], "home_city": 5, "strike_target": [{"pawn_id": 1}], "presets": {"x": {"group": ["1"]}}},
        "occupy": {"avoid_monsters": [4109]}, "build": {"order": [2001], "skip": [2012]},
        "leveling": {"enabled": True, "target_lv": 3, "groups": [{"armies": ["1"]}]}}))
    assert account_data.seed(new, main) is True
    p = json.loads(new.profile_path.read_text(encoding="utf-8"))
    assert p["build"] == {"order": [2001], "skip": [2012]} and p["occupy"]["avoid_monsters"] == [4109]
    assert p["leveling"]["target_lv"] == 3 and p["leveling"]["groups"] == []
    assert not p["army"]["group"] and not p["army"]["presets"] and not p["army"]["home_city"]
    assert account_data.seed(new, main) is False             # its own data is never replaced


# ---- the dashboard ---------------------------------------------------------------------- #
class Sup:
    def __init__(self): self.pid, self.calls = None, []
    def status(self): return {"engine": "RUNNING" if self.pid else "STOPPED", "pid": self.pid, "uptime": 0}
    def start(self): self.pid = 1; self.calls.append("start"); return self.status()
    def stop(self): self.pid = None; self.calls.append("stop"); return self.status()
    pause = resume = status


@pytest.fixture
def dash(data):
    accounts.put(TK2)
    srv = serve(RuntimeConfig.from_env(require_distinct=False), 0)
    for s in srv.hub.slots():
        s.supervisor = Sup()
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}"

    def call(path, body=None):
        req = urllib.request.Request(url + path, method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req) as r:
                raw, code = r.read(), r.status
        except urllib.error.HTTPError as e:
            raw, code = e.read(), e.code
        try:
            return code, json.loads(raw)
        except ValueError:
            return code, raw
    call.srv, call.data = srv, data
    yield call
    srv.shutdown()
    srv.server_close()


def test_each_account_has_its_own_agent_and_files(dash):
    main, two = dash.srv.hub.slot("main"), dash.srv.hub.slot("u10")
    dash("/api/agent/start?account=u10", {})
    assert two.running and not main.running
    dash("/api/agent/start", {})
    dash("/api/agent/stop?account=u10", {})
    assert main.running and not two.running
    dash("/api/profile?account=u10", {"order": [2001], "skip": []})
    assert two.cfg.profile_path.exists() and not main.cfg.profile_path.exists()


def test_unknown_account_is_refused(dash):
    code, r = dash("/api/agent/start?account=u99", {})
    assert code == 400 and r["unknown_account"]
    assert dash("/api/state?account=u99")[0] == 400
    assert not dash.srv.hub.any_running()


def test_list_tells_what_is_wrong_with_each(dash):
    two = dash.srv.hub.slot("u10")
    gate.write_ban(two.cfg.ban_path, gate.ban_info(2))
    rows = {r["id"]: r for r in dash("/api/accounts")[1]["accounts"]}
    assert rows["u10"]["trouble"] == "banned" and rows["main"]["trouble"] == ""


def test_game_data_update_wants_every_agent_stopped(dash):
    dash("/api/agent/start?account=u10", {})
    assert dash("/api/gameupdate/apply", {})[0] == 409


def test_stop_all(dash):
    for s in dash.srv.hub.slots():
        s.supervisor.start()
    dash.srv.hub.stop_all()
    assert not dash.srv.hub.any_running()


def test_scan_add_and_open(dash, monkeypatch):
    accounts.remove("u10")
    monkeypatch.setattr(bootstrap, "read_account_token", lambda dm, user=0: "t" * 40)
    phone = Phone()
    dash.srv.hub._emulator = lambda: (phone, None)
    assert dash("/api/accounts/add", {"android_user": 10})[0] == 400      # not found yet
    assert dash("/api/accounts/scan", {})[0] == 200
    dash.srv.hub.join()
    _code, view = dash("/api/accounts")
    assert view["found"] == [{"android_user": 10, "name": "TK2", "logged_in": True}]
    assert "tttt" not in json.dumps(view)
    assert dash("/api/accounts/add", {"android_user": 10})[1] == {"ok": True, "id": "u10"}
    slot = dash.srv.hub.slot("u10")
    assert slot.cfg.distinct_id == "did10" and slot.cfg.token_path.read_text() == "t" * 40
    assert not slot.running                                              # off until the player says so
    assert dash("/api/accounts/open?account=u10", {})[0] == 200
    dash.srv.hub.join()
    assert any(c.startswith("am start --user 10 -n") for c in phone.cmds)


def test_open_asks_when_the_agent_runs(dash):
    dash.srv.hub._emulator = lambda: pytest.fail("opened without asking")
    dash("/api/agent/start?account=u10", {})
    code, r = dash("/api/accounts/open?account=u10", {})
    assert code == 400 and r["confirm"]


def test_import_over_http(dash):
    raw = base64.b64encode(_bundle({"profile.json": {"build": {"order": [2008], "skip": []}}})).decode()
    two = dash.srv.hub.slot("u10")
    two.supervisor.start()
    assert dash("/api/accounts/import?account=u10", {"data": raw})[0] == 400
    two.supervisor.stop()
    assert dash("/api/accounts/import?account=u10", {"data": raw})[1]["ok"]
    assert json.loads(two.cfg.profile_path.read_text())["build"]["order"] == [2008]
    assert dash("/api/accounts/import?account=u10", {"data": "%%%"})[0] == 400
    code, z = dash("/api/accounts/export?account=u10")
    assert code == 200 and zipfile.ZipFile(io.BytesIO(z)).namelist() == ["profile.json"]


def test_supervisor_tells_the_agent_which_account_it_plays(data, monkeypatch):
    from nta_agent.dashboard import supervisor as sup_mod
    accounts.put(TK2)
    seen = {}

    class P:
        pid = 1
        def poll(self): return None
    monkeypatch.setattr(sup_mod.subprocess, "Popen", lambda *a, **k: (seen.update(k), P())[1])
    monkeypatch.setattr(sup_mod, "pid_alive", lambda pid: False)
    sup_mod.AgentSupervisor(RuntimeConfig.from_env({}, account="u10")).start()
    assert seen["env"]["NTA_ACCOUNT"] == "u10"


# ---- the brain by itself ------------------------------------------------------------------ #
def test_brain_is_off_by_default_and_its_hidden_setting_is_undone_once(tmp_path):
    from nta_agent.execution.profile import load_profile
    from nta_agent.runtime.brain_service import BrainService
    cfg = _cfg(tmp_path)
    assert cfg.brain_auto is False
    cfg.profile_path.write_text('{"logistics": {"enabled": true, "target": 2, "exclude": ["9"]}}')
    prof = load_profile(cfg.profile_path)
    b = BrainService(prof, cfg, llm_propose=lambda *a: pytest.fail("asked the brain"))
    assert b.retire() is True
    for p in (prof, load_profile(cfg.profile_path)):
        assert (p.logistics["enabled"], p.logistics["target"], p.logistics["exclude"]) == (False, 9, ["9"])
    prof.logistics["enabled"] = True
    assert b.retire() is False and prof.logistics["enabled"] is True      # the player's own later choice
    for _ in range(200):
        b.tick(None)
