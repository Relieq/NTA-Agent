"""GameSession — authenticated, stateful layer over GameClient.

Responsibilities:
* log in (lobby/HD_TryLogin) and keep the connection alive,
* correlate request/reply (delegated to GameClient),
* capture server *pushes* (state the gate sends unprompted) with best-effort
  decode, so we can observe the live message flow and feed GameState.

The push decode is best-effort: a push arrives on topic ``module/HD_Event`` and
its ``S2C_RESULT.data`` is decoded as ``MODULE_HD_EVENT_S2C`` when that type
exists, else kept raw. This lets us learn unknown flows without guessing.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from nta_agent.io.api import gate
from nta_agent.io.api.client import ApiError, GameClient, ServerConfig
from nta_agent.state.schema import GameState
from nta_agent.state.store import apply_user
from nta_agent.version import GAME_VERSION, handshake_version

# The server rotates the single-use accountToken; reusing a spent one fails here.
TOKEN_INVALID = "ecode.500002"


# our own new login ends our old session: a "logged in elsewhere" this soon after it is us
OWN_LOGIN_S = 10.0


class TokenChainBroken(RuntimeError):
    """Login failed because the stored accountToken is spent/invalid.

    Recovery needs a fresh token from the app's OAuth flow (see io bootstrap),
    which the agent can drive over ADB.
    """


class NoMatchError(RuntimeError):
    """Logged in, but the account is in no match (no playSid/allotPlaySid): the season
    ended or the match it applied to has not opened yet. Carries the still-connected
    ``session`` and the lobby replies (``HD_GetRoomStateInfos`` / ``HD_GetTeamInfo``)."""

    def __init__(self, session, rooms: dict, team: dict):
        super().__init__("no game server assigned (allotPlaySid/playSid empty)")
        self.session, self.rooms, self.team = session, rooms or {}, team or {}


@dataclass
class PushRecord:
    ts: float
    route: str
    msg_type: str          # the S2C type we decoded as, or "" if raw
    data: dict[str, Any]
    error: str = ""


def decode_push(codec, msg_type: str, raw: bytes) -> dict[str, Any]:
    """Decode a server push. The GAME_ON*INFO_NOTIFY schema types wrap a repeated
    ``list`` of items, but live pushes arrive as a SINGLE item (first byte 0x08 =
    the item's ``type`` varint; a wrapper would start 0x0a = ``list``). Decode the
    item and wrap it as ``{list: [item]}`` so the appliers see one shape. Payloads
    that really are wrapped, and item-shaped schemas (area notify), decode as-is."""
    fields = (codec.schema.get(msg_type) or {}).get("fields") or []
    wrapper_item = next((f.get("sub") for f in fields
                         if f.get("name") == "list" and f.get("rule") == "repeated"), None)
    if wrapper_item and raw and raw[0] != 0x0A:
        item = codec.decode(wrapper_item, raw)
        if isinstance(item.get("type"), int):
            return {"list": [item]}
    return codec.decode(msg_type, raw)


@dataclass
class GameSession:
    server: ServerConfig
    token_path: Path | None = None  # when set, login reads/writes the rotating token here
    client: GameClient = field(init=False)
    state: GameState = field(default_factory=GameState)
    pushes: list[PushRecord] = field(default_factory=list)
    # called with no args when the token chain is broken; should refresh token_path
    # (e.g. re-auth via the app over ADB) and return True on success.
    token_refresher: Callable[[], bool] | None = None
    ban_path: Path | None = None    # where a suspended account is remembered
    maintenance: gate.Maintenance | None = None   # announced, not begun yet
    # chat pushes go straight to the chat service (called on the network thread)
    chat_sink: Callable[[str, dict], None] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _distinct_id: str = ""
    _sid: int | None = None
    _in_game: bool = False
    _login_at: float = 0.0
    _bt_deadlines: dict = field(default_factory=dict)  # build uid -> completion time
    _last_activity: float = field(default_factory=time.time)  # F1: last server contact
    _login_opts: dict = field(default_factory=lambda: {
        "lang": "vi", "os": "Android 9", "platform": "google", "version": GAME_VERSION})

    def touch(self) -> None:
        """Mark that we just heard from the server (a push or a successful request).
        The health monitor uses this to detect a silent half-open connection."""
        self._last_activity = time.time()

    @property
    def last_activity(self) -> float:
        return self._last_activity

    def __post_init__(self):
        self.client = GameClient(server=self.server)
        self.client.on_push = self._on_push
        if self.ban_path is None:
            self.ban_path = gate.default_ban_path()

    # ---- may we be here? -------------------------------------------------- #
    @property
    def halted(self) -> Exception | None:
        """Why nothing may be sent any more (a :class:`gate.ServerStop`), or None. An announced
        maintenance counts from a few minutes before its start."""
        m = self.maintenance
        if self.client.halted is None and m is not None \
                and time.time() >= (m.starts or 0) - gate.LEAVE_BEFORE_S:
            self.client.halt(m)
        return self.client.halted

    def _gate(self) -> None:
        """Before connecting and before EVERY login: raises unless the account is not known to
        be suspended and the server says it is open to players."""
        if self.halted is not None:
            raise self.halted
        ban = gate.read_ban(self.ban_path)
        if ban is not None:
            raise gate.AccountBanned(ban)
        gate.check(self.server.host)

    def _banned(self, ban_type, surplus_ms=None) -> gate.AccountBanned:
        info = gate.ban_info(ban_type, surplus_ms)
        gate.write_ban(self.ban_path, info)
        return gate.AccountBanned(info)

    def _ask(self, route: str, params: dict, **kw) -> dict:
        """A login/entry request: 'server closed' and 'account suspended' end the session."""
        try:
            return self.client.request(route, params, **kw)
        except ApiError as e:
            if gate.BANNED in str(e):
                stop = self._banned(e.data.get("banAccountType"),
                                    e.data.get("banAccountSurplusTime"))
            elif gate.ROOM_CLOSED in str(e):
                stop = gate.Maintenance("closed")
            else:
                raise
            self.client.halt(stop)
            raise stop from e

    def _on_stop_push(self, route: str, data: dict) -> None:
        """The pushes with which the server sends players out (network thread)."""
        if route == "game/OnGameClose":
            self.client.halt(gate.Maintenance("closing"))
        elif route == "game/OnKick":
            kind = int(data.get("type") or 0)
            if kind == 1:
                self.client.halt(self._banned(data.get("banType")))
            elif kind in (2, 3):
                self.client.halt(gate.Kicked(f"kicked by the server (type {kind})"))
            elif kind == 0 and time.time() - self._login_at > OWN_LOGIN_S:
                self.client.halt(gate.LoggedInElsewhere("logged in on another device"))
        elif route == "lobby/OnNotify":
            for item in data.get("list") or []:
                if item.get("type") == 2:
                    m = gate.notice_maintenance(item.get("data_2") or {}, time.time())
                    if m is not None:
                        self.maintenance = m

    # ---- lifecycle ------------------------------------------------------- #
    def connect(self, timeout: float = 15) -> None:
        self._gate()
        self.client.connect(timeout=timeout)

    def close(self) -> None:
        self.client.close()

    def login(
        self,
        account_token: str | None = None,
        distinct_id: str = "",
        *,
        lang: str = "vi",
        os: str = "Android 9",
        platform: str = "google",
        version: str | None = None,
        timeout: float = 15,
    ) -> dict:
        """lobby/HD_TryLogin; populates state.user and returns the raw reply.

        The accountToken is single-use: the server rotates it and returns the next
        one. If ``token_path`` is set, the token is read from there when not given
        and the rotated token is written back, so the chain self-maintains and the
        agent never needs the app again after the first bootstrap.
        """
        self._distinct_id = distinct_id or self._distinct_id
        version = version or handshake_version()
        self._login_opts = {"lang": lang, "os": os, "platform": platform, "version": version}
        try:
            return self._try_login(account_token, timeout=timeout)
        except ApiError as e:
            if TOKEN_INVALID not in str(e):
                raise
            # spent/invalid token: refresh (the game's own token first, then app
            # OAuth over ADB) — up to twice, since the first candidate may be spent
            err = e
            for _ in range(2):
                if not (self.token_refresher and self.token_refresher()):
                    break
                try:
                    return self._try_login(None, timeout=timeout)
                except ApiError as e2:
                    if TOKEN_INVALID not in str(e2):
                        raise
                    err = e2
            raise TokenChainBroken(str(err)) from err
        finally:                     # the emulator started for the token is not needed now
            release = getattr(self.token_refresher, "release", None)
            if release is not None:
                try:
                    release()
                except Exception:
                    pass

    def _try_login(self, account_token: str | None, *, timeout: float = 15) -> dict:
        if account_token is None:
            if not self.token_path or not self.token_path.exists():
                raise ValueError("no account_token given and token_path is empty")
            account_token = self.token_path.read_text().strip()
        opts = self._login_opts
        self._gate()
        self._login_at = time.time()
        reply = self._ask(
            "lobby/HD_TryLogin",
            {
                "accountToken": account_token,
                "distinctId": self._distinct_id,
                "os": opts["os"],
                "lang": opts["lang"],
                "platform": opts["platform"],
                "version": opts["version"],
            },
            timeout=timeout,
        )
        new_token = reply.get("accountToken")
        if new_token and self.token_path:
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(new_token)
        user = reply.get("user")
        if isinstance(user, dict):
            apply_user(self.state, user)
        self.state.source = "api"
        return reply

    def enter_game(
        self,
        *,
        sid: int | None = None,
        distinct_id: str = "",
        lang: str = "vi",
        version: str | None = None,
        rooms: dict | None = None,
    ) -> dict:
        """Enter the assigned match server and load state into self.state.

        Flow: GetRoomStateInfos (for the sid) -> SelectGameServer -> game/HD_Entry.
        The Entry ``rst`` is authoritative, so it replaces self.state (preserving user).
        Returns the raw Entry reply.
        """
        distinct_id = distinct_id or self._distinct_id
        version = version or handshake_version()
        is_reconnect = self._in_game and sid is not None
        room_type = self.state.room_type   # a reconnect does not ask for the rooms again
        if sid is None:
            rooms = self.client.request("lobby/HD_GetRoomStateInfos", {})
            sid = rooms.get("playSid") or rooms.get("allotPlaySid") or 0
        # current mode = the active room state (state==2); roomType 0=free 1=newbie 2=ranked
        for stt in (rooms or {}).get("states") or []:
            if isinstance(stt, dict) and stt.get("state") == 2:
                room_type = int(stt.get("roomType", 0) or 0)
                break
        if not sid:
            # between matches (the season ended; the one applied to opens later): hand the
            # lobby picture to the caller, who waits instead of crashing
            try:
                team = self.client.request("lobby/HD_GetTeamInfo", {})
            except Exception:
                team = {}
            raise NoMatchError(self, rooms, team)

        self._ask("lobby/HD_SelectGameServer", {"sid": int(sid)})
        entry = self._ask("game/HD_Entry", {
            "sid": int(sid), "version": version, "isReconnect": is_reconnect,
            "distinctId": distinct_id, "lang": lang, "os": "Android 9",
            "platform": "google", "pos": 0,
        })
        rst = entry.get("rst")
        if isinstance(rst, dict):
            from nta_agent.state.store import from_entry_rst
            user = self.state.user
            self.state = from_entry_rst(rst, user=user.raw or None)
            if not self.state.user.uid:
                self.state.user = user
            self.state.room_type = room_type
            # the client's isFreeServer: 0 = sid / 1e6, 1 = sid / 1e5 % 10
            self.state.unlimited_stamina = int(sid) // 100_000 == 1
            self.state._stamina_at = time.time()   # the reply's number is true as of now
        self._sid = int(sid)
        self._in_game = True
        return entry

    def recover(self, timeout: float = 15) -> bool:
        """Rebuild a dropped session: reconnect -> re-login -> re-enter the game.

        Replays the remembered distinct_id/sid. Raises TokenChainBroken (via login)
        if the token is spent and no refresher fixes it. Returns True on success.
        """
        self._gate()
        self.client.reconnect(timeout=timeout)
        self.login(distinct_id=self._distinct_id, timeout=timeout)
        if self._sid is not None:
            # ask again instead of replaying the old server: the match may have ended
            # (season over -> NoMatchError, the runner waits) or a new one may have begun
            rooms = self.client.request("lobby/HD_GetRoomStateInfos", {})
            sid = int(rooms.get("playSid") or rooms.get("allotPlaySid") or 0)
            if not sid:
                try:
                    team = self.client.request("lobby/HD_GetTeamInfo", {})
                except Exception:
                    team = {}
                raise NoMatchError(self, rooms, team)
            if sid != self._sid:
                self._in_game = False  # a new match: a fresh entry, not a reconnect
            self.enter_game(sid=sid, distinct_id=self._distinct_id, rooms=rooms)
        return True

    # ---- convenience passthrough ---------------------------------------- #
    def request(self, route: str, params: dict | None = None, timeout: float = 15) -> dict:
        reply = self.client.request(route, params, timeout=timeout)
        self.touch()  # a successful round-trip proves the connection is live
        return reply

    # ---- push capture ---------------------------------------------------- #
    def _push_type(self, route: str) -> str:
        # Pushes are named MODULE_ONEVENT_NOTIFY or MODULE_HD_X_S2C depending on
        # the route; try the common suffixes and the bare route-derived name.
        base = route.replace("/", "_").upper()
        for name in (base + "_NOTIFY", base + "_S2C", base):
            if self.client.codec.has(name):
                return name
        return ""

    def _on_push(self, route: str, payload: dict) -> None:
        raw = payload.get("_raw", b"")
        msg_type = self._push_type(route)
        data: dict[str, Any] = {}
        if msg_type and raw:
            try:
                data = decode_push(self.client.codec, msg_type, raw)
            except Exception:
                data = {"_raw_len": len(raw)}
        elif raw:
            data = {"_raw_len": len(raw)}
        self._on_stop_push(route, data)
        if self.chat_sink is not None and route in ("game/OnChat", "lobby/OnFriendChat"):
            self.chat_sink(route, data)
        rec = PushRecord(ts=time.time(), route=route, msg_type=msg_type, data=data)
        with self._lock:
            self.pushes.append(rec)
        self.touch()  # a server push proves the connection is live

    def drain_pushes(self) -> list[PushRecord]:
        with self._lock:
            out = list(self.pushes)
            self.pushes.clear()
        return out

    def sync(self) -> GameState:
        """Apply pending player/user update pushes into state, keeping it current."""
        from nta_agent.state import stamina
        from nta_agent.state.store import (
            accrue_output,
            apply_area_notify,
            apply_notify,
            apply_world_notify,
            expire_build_queue,
        )
        for p in self.drain_pushes():
            if not isinstance(p.data, dict):
                continue
            # Area notifies are NOT list-wrapped ({type, index, data_<type>}): they
            # carry building level-ups / new / removed buildings of our city.
            if "AREAINFO" in (p.msg_type or "").upper():
                apply_area_notify(self.state, p.data)
                continue
            if "list" not in p.data:
                continue
            # World notifies share NotifyType numbering with player ones — route them
            # separately (marches / capture), never through the player updater.
            if "WORLDINFO" in (p.msg_type or "").upper():
                apply_world_notify(self.state, p.data)
            else:
                apply_notify(self.state, p.data)
        # Fill resources from production locally (the client does this; the server
        # only pushes on changes) so stock never freezes between pushes.
        accrue_output(self.state, time.time())
        stamina.refill(self.state, time.time())
        # Belt-and-suspenders: drop finished builds by wall-clock even if the
        # build-complete push was missed, so construction never freezes.
        before = list(self.state.build_queue or [])
        self.state.build_queue, self._bt_deadlines = expire_build_queue(
            self.state.build_queue, self._bt_deadlines, time.time())
        # A finished item's building reaches the item's target level (like the
        # client's local countdown); a later authoritative push/ENTRY overrides.
        from nta_agent.state.store import _apply_build_update
        for item in before:
            if item in self.state.build_queue or not item.get("uid"):
                continue
            cur = next((b for b in self.state.builds if b.uid == str(item["uid"])), None)
            if cur is None or int(item.get("lv", 0) or 0) > cur.lv:
                _apply_build_update(self.state, {k: item.get(k) for k in
                                                 ("index", "uid", "id", "lv")})
        # Stamp an absolute completion time so the dashboard can count down live
        # (surplusTime alone is static between server updates -> looks frozen).
        for item in self.state.build_queue:
            uid = str(item.get("uid", ""))
            if uid in self._bt_deadlines:
                item["endAt"] = int(self._bt_deadlines[uid] * 1000)
        return self.state
