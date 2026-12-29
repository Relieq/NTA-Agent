"""tools/open_game.py: opens the game of the asked Android profile only (fakes, no emulator)."""
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "open_game", Path(__file__).resolve().parents[1] / "tools" / "open_game.py")
open_game = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(open_game)


class Dm:
    def __init__(self, users="UserInfo{0:Owner:4c13} running UserInfo{10:TK2:1030}"):
        self.users, self.calls = users, []

    def shell(self, cmd, timeout=30):
        self.calls.append(cmd)
        return self.users if cmd == "pm list users" else "Starting: Intent"


class Emu:
    def __init__(self, up, ready=True):
        self.up, self.ready, self.launched = up, ready, 0

    def is_running(self):
        return self.up

    def launch(self):
        self.launched += 1

    def wait_ready(self, dm):
        return self.ready


def test_starts_the_emulator_then_the_profile_then_the_game():
    dm, emu = Dm(), Emu(up=False)
    open_game.open_game(dm, emu, 10)
    assert emu.launched == 1
    assert dm.calls[1] == "am start-user -w 10"
    assert dm.calls[2].startswith("am start --user 10 -n twgame.global.acers/")


def test_running_emulator_is_not_launched_again():
    emu = Emu(up=True)
    open_game.open_game(Dm(), emu, 10)
    assert emu.launched == 0


def test_missing_profile_never_opens_the_main_account():
    dm = Dm(users="UserInfo{0:Owner:4c13} running")
    with pytest.raises(RuntimeError):
        open_game.open_game(dm, Emu(up=True), 10)
    assert not any(c.startswith("am start") for c in dm.calls)
