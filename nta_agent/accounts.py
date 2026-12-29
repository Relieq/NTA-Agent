"""The game accounts this PC runs, each with its own agent process and data folder.

``<data>/accounts.json`` lists them; without that file there is only ``main``, whose data
stays where it always was (``<data>/run``, ``<data>/token.txt``). Any other account lives in
``<data>/accounts/<id>/``. An account is one Android profile of the emulator: ``android_user``
0 is the normal one, others hold a second copy of the game with its own login.

An agent process belongs to the account named by ``NTA_ACCOUNT`` (see ``paths``); the
dashboard has none and handles all of them. An unknown id is an error, never ``main``: the
wrong account would be played.
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from nta_agent import paths
from nta_agent.fileswap import swap_in

MAIN = paths.MAIN_ACCOUNT


class UnknownAccount(KeyError):
    def __str__(self) -> str:
        return f"không có tài khoản '{self.args[0]}'"


@dataclass(frozen=True)
class Account:
    id: str
    android_user: int = 0
    name: str = ""            # only what the player typed; see who() for what is shown
    distinct_id: str = ""     # main keeps its own in settings.json
    profile: str = ""         # name of the Android profile

    @property
    def is_main(self) -> bool:
        return self.id == MAIN


def _file() -> Path:
    return paths.data_dir() / "accounts.json"


def id_for(android_user: int) -> str:
    return f"u{int(android_user)}" if int(android_user) else MAIN


def _parse(row) -> Account | None:
    if not isinstance(row, dict):
        return None
    try:
        user = int(row.get("android_user") or 0)
    except (TypeError, ValueError):
        return None
    aid = str(row.get("id") or "")
    if aid != id_for(user):
        return None
    name, profile = str(row.get("name") or "")[:30], row.get("profile")
    if profile is None:       # 0.7.0 kept the profile's name as the account's
        name, profile = ("", name) if user else ("" if name == "Tài khoản 1" else name, "")
    return Account(aid, user, name, str(row.get("distinct_id") or ""), str(profile)[:30])


def load() -> list[Account]:
    """Every account, ``main`` first (always there)."""
    try:
        rows = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    found: dict[str, Account] = {MAIN: Account(MAIN)}
    for row in rows if isinstance(rows, list) else []:
        a = _parse(row)
        if a is not None:
            found[a.id] = a
    return list(found.values())


def _save(accounts: list[Account]) -> None:
    p = _file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps([asdict(a) for a in accounts], ensure_ascii=False, indent=1),
                   encoding="utf-8")
    swap_in(tmp, p)


def get(account_id: str) -> Account:
    for a in load():
        if a.id == account_id:
            return a
    raise UnknownAccount(account_id)


def _read(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _chat_name(folder: Path) -> str:
    """The name on our own latest chat message: for data saved before state.json had it."""
    channels = _read(folder / "talk.json").get("channels")
    mine = [m for c in (channels if isinstance(channels, list) else []) if isinstance(c, dict)
            for m in c.get("msgs") or [] if isinstance(m, dict) and m.get("mine") and m.get("name")]
    return str(max(mine, key=lambda m: str(m.get("uid") or ""))["name"]) if mine else ""


def who(account_id: str, run_dir: Path | None = None) -> dict:
    """``{name, uid}`` to show: the player's own name for it, else the one in the game (known
    once its agent has logged in), else a number."""
    ids = [a.id for a in load()]
    a, folder = get(account_id), run_dir or paths.run_dir(account_id)
    seen = _read(folder / "state.json")
    return {"name": a.name or str(seen.get("nickname") or "") or _chat_name(folder)
            or f"Tài khoản {ids.index(a.id) + 1}",
            "uid": str(seen.get("uid") or "")}


def put(account: Account) -> None:
    """Add an account or replace the one with the same id."""
    if account.id != id_for(account.android_user):
        raise ValueError("id does not match the Android profile")
    rows = load()
    if any(a.id == account.id for a in rows):
        rows = [account if a.id == account.id else a for a in rows]
    else:
        rows.append(account)
    _save(rows)


def rename(account_id: str, name: str) -> Account:
    """An empty name goes back to the one in the game."""
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:30]
    a = get(account_id)
    a = replace(a, name=name)
    put(a)
    return a


def remove(account_id: str) -> None:
    """Take an account off the list. Its folder stays, so adding it again finds its data."""
    if account_id == MAIN:
        raise ValueError("không gỡ được tài khoản chính")
    get(account_id)
    _save([a for a in load() if a.id != account_id])
