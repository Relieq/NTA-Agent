"""Open the game of one Android profile in LDPlayer (desktop shortcut for the second account).

The LDPlayer home screen only shows the main profile's icons, so the game installed in a
second profile has no icon to click. ``--user`` is the Android user id (0 = main profile).

    .venv/Scripts/pythonw.exe tools/open_game.py --user 10
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nta_agent.config import load_settings
from nta_agent.io.adb import GAME_ACTIVITY, DeviceManager
from nta_agent.io.bootstrap import PACKAGE
from nta_agent.io.emulator import Emulator, find_console, index_from_serial


def open_game(dm, emu, user: int) -> None:
    if not emu.is_running():
        emu.launch()
    if not emu.wait_ready(dm):
        raise RuntimeError("LDPlayer chưa sẵn sàng, bạn thử lại sau ít phút.")
    if f"UserInfo{{{user}:" not in dm.shell("pm list users"):
        raise RuntimeError(f"Không tìm thấy hồ sơ Android số {user} trong LDPlayer.")
    if user:
        dm.shell(f"am start-user -w {user}", timeout=60)  # off again after every reboot
    out = dm.shell(f"am start --user {user} -n {PACKAGE}/{GAME_ACTIVITY} 2>&1")
    if "Error" in out:
        raise RuntimeError(f"Không mở được game: {out.strip()}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--user", type=int, default=0)
    user = ap.parse_args().user
    try:
        settings = load_settings()
        console = find_console(settings.adb_path)
        if not console:
            raise RuntimeError("Không tìm thấy LDPlayer trên máy này.")
        serial = settings.serial or "emulator-5554"
        open_game(DeviceManager(settings, serial), Emulator(console, index_from_serial(serial)), user)
    except Exception as e:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, str(e), "Mở game", 0x30)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
