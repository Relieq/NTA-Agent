"""The emulator's Android profiles: each can hold its own copy of the game with its own login.

Profile 0 is the normal one. A second one is off again after every start of the emulator and
its icons are not on LDPlayer's home screen, so it has to be started, and its game opened,
from here.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from nta_agent.io.adb import GAME_ACTIVITY

PACKAGE = "twgame.global.acers"


class ProfileError(RuntimeError):
    """Something the player has to know, in their words."""


@dataclass(frozen=True)
class Profile:
    user: int
    name: str
    distinct_id: str = ""
    logged_in: bool = False
    token: str = field(default="", repr=False)


def data_path(user: int, package: str = PACKAGE) -> str:
    return f"/data/data/{package}" if not user else f"/data/user/{int(user)}/{package}"


def start_profile(dm, user: int) -> None:
    if user:
        dm.shell(f"am start-user -w {int(user)}", timeout=60)


def list_users(dm) -> list[tuple[int, str]]:
    return [(int(u), n) for u, n in re.findall(r"UserInfo\{(\d+):(.*?):[0-9a-f]+\}",
                                               dm.shell("pm list users"))]


def has_game(dm, user: int) -> bool:
    out = dm.shell(f"pm list packages --user {int(user)} {PACKAGE}")
    return f"package:{PACKAGE}" in out.split()


def read_distinct_id(dm, user: int = 0) -> str:
    xml = dm.su(f"cat {data_path(user)}/shared_prefs/com.thinkingdata.analyse.xml")
    m = re.search(r'name="randomID">([^<]+)<', xml)
    return m.group(1).strip() if m else ""


def find_games(dm) -> list[Profile]:
    """Every profile that has the game, and whether somebody logged in there."""
    from nta_agent.io import bootstrap
    out = []
    for user, name in list_users(dm):
        if not has_game(dm, user):
            continue
        start_profile(dm, user)
        try:
            did = read_distinct_id(dm, user)
            token = bootstrap.read_account_token(dm, user=user)
        except Exception:       # the game was never opened there: no files yet
            did, token = "", ""
        ok = bool(did) and len(token) >= 32
        out.append(Profile(user, name, did, ok, token if ok else ""))
    return out


def game_in_front(dm) -> int | None:
    """The profile whose game is on the screen now, or None."""
    m = re.search(r"topResumedActivity=ActivityRecord\{\S+ u(\d+) ([\w.]+)/",
                  dm.shell("dumpsys activity activities"))
    return int(m.group(1)) if m and m.group(2) == PACKAGE else None


def open_game(dm, user: int) -> None:
    if user not in [u for u, _ in list_users(dm)]:
        raise ProfileError(f"Không tìm thấy hồ sơ Android số {user} trong LDPlayer.")
    start_profile(dm, user)
    out = dm.shell(f"am start --user {int(user)} -n {PACKAGE}/{GAME_ACTIVITY} 2>&1")
    if "Error" in out:
        raise ProfileError(f"Không mở được game: {out.strip()[:200]}")
