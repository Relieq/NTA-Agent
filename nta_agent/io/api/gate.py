"""May we talk to the game server right now? Asked before every login, like the game does.

The game client (engine 4.6.2) learns about a maintenance from four places, and so do we:

* ``POST https://<host>:8080/getServerInfo`` before the login screen: ``data.maintainTime``
  (ms left, > 0 = down for maintenance) and ``data.openServerTime`` (epoch ms, in the future =
  not open to players yet);
* the push ``game/OnGameClose`` when the server goes down;
* the notice ``lobby/OnNotify`` type 2 with id 200001 (start, min and max minutes) or 200002
  (start, days), some time before;
* ``ecode.500004`` on a login that was tried anyway.

A suspended account (``game/OnKick`` type 1, or ``ecode.500222``) is remembered on disk: no
login is sent again until the player says the account is open.

A :class:`ServerStop` is deliberately NOT an ApiError / ConnectionError: nothing may treat it
as a dropped connection and log in again.
"""
from __future__ import annotations

import json
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nta_agent.fileswap import swap_in

INFO_URL = "https://{host}:8080/getServerInfo"
ROOM_CLOSED = "ecode.500004"
BANNED = "ecode.500222"
NOTICE_IDS = (200001, 200002)
LEAVE_BEFORE_S = 300        # out of the game this long before the announced start
WATCH_EVERY_S = 300         # how often a closed server is asked whether it is open again
_SERVER_TZ = timezone(timedelta(hours=8))


class ServerStop(RuntimeError):
    """The server wants players out. Send nothing more; the player decides what is next."""


class Maintenance(ServerStop):
    """``until``: epoch s the server expects to be back, or None. ``starts``: epoch s of an
    announced maintenance that has not begun yet, or None."""

    def __init__(self, why: str, until: float | None = None, starts: float | None = None):
        super().__init__(f"server maintenance ({why})")
        self.why, self.until, self.starts = why, until, starts


class AccountBanned(ServerStop):
    def __init__(self, info: dict):
        super().__init__("the account is suspended")
        self.info = info


class Kicked(ServerStop):
    """The server removed us (``game/OnKick`` type 2 or 3): the game exits, so do we."""


class LoggedInElsewhere(ServerStop):
    """``game/OnKick`` type 0: somebody opened this account on another device. Logging in
    again would throw them out, so only the player starts the agent again."""


class ServerInfoUnreachable(ConnectionError):
    """No answer about the server's state, so no login. Like any dropped connection it is
    asked again later."""


def fetch_server_info(host: str, timeout: float = 5.0) -> dict:
    """The ``data`` of ``/getServerInfo``; raises ServerInfoUnreachable without a clear answer."""
    req = urllib.request.Request(INFO_URL.format(host=host), data=b"{}",
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = json.loads(r.read())
    except (OSError, ValueError) as e:
        raise ServerInfoUnreachable(f"getServerInfo: {e}") from e
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        raise ServerInfoUnreachable("getServerInfo: answer without data")
    return data


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def closed(info: dict, now: float) -> Maintenance | None:
    """The maintenance ``info`` reports, or None when players may log in."""
    opens = _num(info.get("openServerTime")) / 1000
    if opens > now:
        return Maintenance("not_open_yet", until=opens)
    left = _num(info.get("maintainTime")) / 1000
    if left > 0:
        return Maintenance("maintaining", until=now + left)
    return None


def check(host: str) -> None:
    """Raise unless the server says it is open to players."""
    stop = closed(fetch_server_info(host), time.time())
    if stop is not None:
        raise stop


# ---- the announcement ------------------------------------------------------- #
def notice_start(text: str, now: float) -> float | None:
    """Epoch s named by a notice, or None. The notice does not say its time zone, so it is read
    both as this PC's and as the server's (UTC+8); the earlier one still ahead wins, because
    leaving too early is harmless and too late is not."""
    text = str(text).strip()
    if re.fullmatch(r"\d{10}|\d{13}", text):
        return float(text) / (1000 if len(text) == 13 else 1)
    m = re.search(r"(?:(?:(\d{4})[-/.])?(\d{1,2})[-/.](\d{1,2})\D+)?(\d{1,2}):(\d{2})", text)
    if not m:
        return None
    year, month, day, hour, minute = (int(g) if g else None for g in m.groups())
    found = []
    for tz in (datetime.fromtimestamp(now).astimezone().tzinfo, _SERVER_TZ):
        base = datetime.fromtimestamp(now, tz)
        try:
            at = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if month:
                at = at.replace(year=year or base.year, month=month, day=day)
            elif at.timestamp() < now - LEAVE_BEFORE_S:
                at += timedelta(days=1)
        except ValueError:
            return None
        found.append(at.timestamp())
    ahead = [t for t in found if t >= now - LEAVE_BEFORE_S]
    return min(ahead) if ahead else None


def notice_maintenance(notice: dict, now: float) -> Maintenance | None:
    """The maintenance a system notice announces. A start we cannot read counts as now."""
    if int(_num(notice.get("id"))) not in NOTICE_IDS:
        return None
    params = [str(p) for p in notice.get("parames") or []]
    starts = notice_start(params[0], now) if params else None
    starts = now if starts is None else starts
    last = _num(params[-1]) if len(params) > 1 else 0
    length = last * (86400 if int(notice["id"]) == 200002 else 60)
    return Maintenance("announced", starts=starts, until=starts + length if length else None)


# ---- the suspended account --------------------------------------------------- #
def other_banned(account: str, since: float) -> str | None:
    """The name of another account of this PC that was suspended after ``since``. The agents
    of the others stop too and wait for the player; one started later on purpose plays on."""
    from nta_agent import accounts, paths
    for a in accounts.load():
        if a.id == account:
            continue
        ban = read_ban(paths.run_dir(a.id) / "ban.json")
        if ban is not None and _num(ban.get("at")) >= since:
            return accounts.who(a.id)["name"]
    return None


def default_ban_path() -> Path:
    from nta_agent import paths
    return paths.run_dir() / "ban.json"


def read_ban(path) -> dict | None:
    p = Path(path)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = None
    return d if isinstance(d, dict) else {}     # a damaged file still blocks the login


def write_ban(path, info: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    swap_in(tmp, p)


def ban_info(ban_type, surplus_ms=None, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    left = _num(surplus_ms) / 1000
    return {"at": now, "type": int(_num(ban_type)) or None, "until": now + left if left else None}


# ---- waiting ------------------------------------------------------------------ #
def watch(host: str, stop: Maintenance, *, stopped, sleep=time.sleep, clock=time.time,
          every: float = WATCH_EVERY_S, step: float = 2.0) -> bool:
    """Ask every ``every`` s, never logging in, until the server is open again (True) or
    ``stopped()`` (False). An 'open' answer counts only once the maintenance was seen or is due
    to be over: right after the announcement the server still says it is open."""
    seen = stop.why in ("maintaining", "not_open_yet")
    due = stop.until or (stop.starts or clock()) + 600
    while True:
        waited = 0.0
        while waited < every:
            if stopped():
                return False
            sleep(step)
            waited += step
        try:
            now_closed = closed(fetch_server_info(host), clock())
        except ServerInfoUnreachable:
            seen = True            # down altogether
            continue
        if now_closed is not None:
            seen = True
        elif seen or clock() >= due:
            return True
