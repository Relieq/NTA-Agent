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
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from nta_agent import paths

MAIN = paths.MAIN_ACCOUNT


class UnknownAccount(KeyError):
    def __str__(self) -> str:
        return f"không có tài khoản '{self.args[0]}'"


@dataclass(frozen=True)
class Account:
    id: str
    android_user: int = 0
    name: str = ""
    distinct_id: str = ""     # main keeps its own in settings.json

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
    return Account(aid, user, str(row.get("name") or "")[:30], str(row.get("distinct_id") or ""))


def load() -> list[Account]:
    """Every account, ``main`` first (always there)."""
    try:
        rows = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    found: dict[str, Account] = {MAIN: Account(MAIN, 0, "Tài khoản 1")}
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
    os.replace(tmp, p)


def get(account_id: str) -> Account:
    for a in load():
        if a.id == account_id:
            return a
    raise UnknownAccount(account_id)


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
    name = re.sub(r"\s+", " ", str(name or "")).strip()[:30]
    if not name:
        raise ValueError("tên không được để trống")
    a = get(account_id)
    a = Account(a.id, a.android_user, name, a.distinct_id)
    put(a)
    return a


def remove(account_id: str) -> None:
    """Take an account off the list. Its folder stays, so adding it again finds its data."""
    if account_id == MAIN:
        raise ValueError("không gỡ được tài khoản chính")
    get(account_id)
    _save([a for a in load() if a.id != account_id])
