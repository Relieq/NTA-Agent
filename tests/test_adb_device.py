"""Integration tests that require a live BlueStacks device (run: pytest -m device)."""

import pytest

from nta_agent.io.adb import DeviceManager


@pytest.fixture(scope="module")
def dm() -> DeviceManager:
    # connect() trusts the configured serial, so check the emulator is really attached
    # (LDPlayer is normally closed day to day — skip instead of failing the suite).
    try:
        d = DeviceManager.connect()
        listed = d._raw(["devices"], timeout=10).decode("utf-8", "ignore")
    except Exception as e:
        pytest.skip(f"no adb/emulator: {e}")
    if f"{d.serial}\tdevice" not in listed:
        pytest.skip(f"emulator {d.serial} not attached")
    return d


@pytest.mark.device
def test_screencap_matches_current_display(dm: DeviceManager):
    # screencap follows the live rotation (the game may lock portrait), while the
    # configured resolution is orientation-agnostic — assert it's one orientation.
    img = dm.screencap()
    assert set(img.size) == {dm.settings.screen_w, dm.settings.screen_h}


@pytest.mark.device
def test_current_focus_reports_a_window(dm: DeviceManager):
    assert dm.current_focus()  # non-empty string


def test_adb_runs_from_its_own_folder(monkeypatch):
    # the adb daemon inherits the working dir of the first adb call; from app\ it
    # locked that folder and broke updates (2026-09-27)
    from nta_agent.config import Settings
    from nta_agent.io import adb as adbmod
    seen = []

    class P:
        returncode, stdout, stderr = 0, b"List of devices attached\n", b""
    monkeypatch.setattr(adbmod.subprocess, "run", lambda args, **kw: seen.append(kw.get("cwd")) or P())
    dm = adbmod.DeviceManager(settings=Settings(adb_path=r"C:\LD\adb.exe", serial="emulator-5554"))
    dm.devices()
    assert seen == [r"C:\LD"]


def test_launch_game_uses_am_start_not_monkey():
    # live 2026-11-02: LDPlayer 14 (Android 14) has no `monkey` -> the token refresh died
    # at "open the game" and the agent could not log in again by itself
    from nta_agent.config import Settings
    from nta_agent.io.adb import AdbError

    class DM(DeviceManager):
        def __init__(self, fail_am=False):
            super().__init__(settings=Settings(adb_path="adb", serial="emulator-5554"))
            self.cmds, self.fail_am = [], fail_am

        def shell(self, command, timeout=30):
            self.cmds.append(command)
            if command.startswith("monkey"):
                raise AdbError("monkey: inaccessible or not found")
            if self.fail_am and command.startswith("am start"):
                return "Error: Activity class does not exist."
            return "Starting: Intent"

    d = DM()
    d.launch_game()
    assert d.cmds == ["am start -n twgame.global.acers/org.cocos2dx.javascript.AppActivity"]
    d2 = DM(fail_am=True)          # activity renamed in some build: fall back to monkey
    with pytest.raises(AdbError):
        d2.launch_game()
    assert d2.cmds[-1].startswith("monkey")
