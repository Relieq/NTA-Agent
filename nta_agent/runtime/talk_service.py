"""Player chat (alliance, friends, private messages) between the game and the dashboard.

Every message sent was typed and sent by the PLAYER on the dashboard: nothing else writes
``talk_commands.jsonl`` and neither the rules nor the brain can reach this. World chat is left
out. The game client's own limits are kept: length, and a 30 s rest after sending too often.

Channels as the game names them: ``1_<alliance>`` the whole alliance, ``4_<alliance>_<sub>`` an
alliance sub-channel, ``2_<uid>_<uid>_<who opened it>`` a private chat; friends have no channel
there, here ``f_<uid>``.
"""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path

from nta_agent.execution.heroes import hero_card
from nta_agent.fileswap import swap_in
from nta_agent.runtime.commands import mark_done, read_pending

ROUTES = ("game/OnChat", "lobby/OnFriendChat")
KEEP = 50                                        # CHAT_MAX_COUNT
INTERVAL_S, TOLERATE, REST_S = 6, 3, 30          # CHAT_SEND_INTERVAL / TOLERATE_MAX_COUNT / REST_MAX_TIME
MAX_LEN, MAX_NEWLINES = 120, 4
STALE_S = 120                                    # an unsent message older than this is dropped
PM_FREE_LAND, PM_LAND_STEP = 150, 50             # NOLIMIT_PCHAT_MAX_LAND
ALLIANCE_TTL_S = 600


def alliance_on(cfg) -> bool:
    """The player's switch for the alliance chat (on until turned off)."""
    try:
        return json.loads(Path(cfg.talk_settings_path).read_text(encoding="utf-8")
                          ).get("alliance") is not False
    except (OSError, ValueError, AttributeError):
        return True


def text_width(text: str) -> int:
    """The game's length: ASCII counts 1, everything else (accented letters too) 2."""
    return sum(1 if 1 <= ord(c) <= 126 or 65376 <= ord(c) <= 65439 else 2 for c in text)


def check_text(text: str, friend: bool = False) -> str:
    if not text.strip():
        return "chưa có nội dung"
    if text_width(text.strip()) > MAX_LEN or (not friend and text.strip().count("\n") > MAX_NEWLINES):
        return "nội dung quá dài"
    return ""


def pm_other(channel: str, me: str) -> str:
    """The other player of a private channel."""
    parts = channel.split("_")[1:3]
    return next((p for p in parts if p != me), "")


class RateLimit:
    """The client's checkOftenTime."""

    def __init__(self, clock=time.time):
        self._clock, self._last, self._hits, self.rest_until = clock, 0.0, 0, 0.0

    def allow(self) -> bool:
        now = self._clock()
        if now < self.rest_until:
            return False
        self._hits = self._hits + 1 if now - self._last < INTERVAL_S else 0
        if self._hits > TOLERATE:
            self.rest_until, self._hits = now + REST_S, 0
            return False
        self._last = now
        return True


class TalkService:
    def __init__(self, actions, config, cfg, session, clock=time.time):
        self.actions, self.config, self.cfg, self.session = actions, config, cfg, session
        self._clock = clock
        self._inbox: deque = deque(maxlen=1000)      # filled by the network thread
        session.chat_sink = lambda route, data: self._inbox.append((route, data))
        self._seen = None                            # the state object the chats were read for
        self._alli = alliance_on(cfg)                # off: alliance messages are thrown away
        self._retry_at = 0.0
        self.limit = {"game": RateLimit(clock), "friend": RateLimit(clock)}
        self.banned_until = 0.0
        self._results: deque = deque(maxlen=20)
        self._uid_last = 0
        self._reset()

    def _reset(self) -> None:
        self.msgs: dict[str, list[dict]] = {}
        self.loaded: set[str] = set()                # friends whose history was read
        self.names: dict[str, str] = {}
        self.opened: dict[str, str] = {}             # private chats without a message yet
        self.alliance, self._alliance_at = {}, 0.0
        self.unread: dict[str, int] = {}             # friends: the server's own count
        self._written = None

    # ---- what the state knows -------------------------------------------- #
    @property
    def _state(self):
        return self.session.state

    @property
    def _user(self) -> dict:
        return self._state.user.raw if isinstance(self._state.user.raw, dict) else {}

    @property
    def _player(self) -> dict:
        return (self._state.raw or {}).get("player") or {}

    @property
    def me(self) -> str:
        return str(self._state.user.uid or self._player.get("uid") or "")

    def _friends(self) -> dict[str, dict]:
        return {str(f["uid"]): f for f in self._user.get("friendsList") or [] if f.get("uid")}

    def _name(self, uid: str) -> str:
        if uid == self.me:
            return self._state.user.nickname or "Bạn"
        f = self._friends().get(uid) or {}
        return f.get("noteName") or f.get("nickname") or self.names.get(uid) or f"Người chơi {uid}"

    # ---- reading --------------------------------------------------------- #
    def _load(self) -> None:
        self._reset()
        world = (self._state.raw or {}).get("world") or {}
        self.names = {str(p["uid"]): p["nickname"] for p in world.get("players") or []
                      if p.get("uid") and p.get("nickname")}
        self.unread = {u: int(f.get("notReadCount") or 0) for u, f in self._friends().items()}
        self._read_alliance()
        for m in self.actions.get_chats():
            self._add(str(m.get("channel") or ""), m)
        hidden = self._player.get("hidePChatChannels") or {}
        for ch, uid in hidden.items():               # deleted by the player up to that message
            rows = self.msgs.get(ch) or []
            i = next((i for i, m in enumerate(rows) if m["uid"] == str(uid)), None)
            if i is not None:
                self.msgs[ch] = rows[i + 1:]
        self.msgs = {ch: rows for ch, rows in self.msgs.items() if rows}

    def _read_alliance(self) -> None:
        uid = str(self._player.get("allianceUid") or "") if self._alli else ""
        self._alliance_at = self._clock()
        if not uid:
            self.alliance = {}
            return
        info = self.actions.get_alliance(uid)
        self.alliance = {"uid": uid, "name": info.get("name") or "Liên minh", "subs": [
            {"uid": str(c["uid"]), "name": c.get("name") or "Kênh riêng"}
            for c in info.get("chatChannels") or []
            if c.get("uid") and (not c.get("memberFilter")
                                 or self.me in [str(u) for u in c.get("memberUids") or []])]}
        self.names.update({str(m["uid"]): m["nickname"] for m in info.get("members") or []
                           if m.get("uid") and m.get("nickname")})

    def _content(self, m: dict) -> str:
        if int(m.get("bannedSurplusTime") or 0) > 0:
            return "(người này đang bị cấm nói)"
        if m.get("content"):
            return str(m["content"])
        if m.get("emoji"):
            return "(biểu cảm)"
        if (m.get("portrayalInfo") or {}).get("id"):
            return "(tướng " + hero_card(self.config, m["portrayalInfo"])["name"] + ")"
        eq = m.get("equipInfo") or {}
        if eq.get("uid") or eq.get("id"):
            from nta_agent.execution.equipment import _equip_id, equip_name
            return "(trang bị " + equip_name(self.config, _equip_id(eq)) + ")"
        if m.get("battleInfo"):
            i = int(m["battleInfo"].get("index") or 0)
            return f"(chiến báo tại ({i % 600}, {i // 600}))"
        return "(tin không đọc được)"

    def _add(self, channel: str, m: dict) -> None:
        if channel.split("_")[0] not in ("1", "2", "4", "f"):
            return                                   # world chat
        if not self._alli and channel.split("_")[0] in ("1", "4"):
            return
        sender = str(m.get("sender") or "")
        if m.get("senderNickname"):
            self.names[sender] = m["senderNickname"]
        at = int(m.get("time") or 0)
        blocked = next((b for b in self._user.get("blacklists") or []
                        if str(b.get("uid")) == sender), None)
        if blocked and at >= int(blocked.get("time") or 0):
            return
        reply = m.get("replyInfo") or {}
        row = {"uid": str(m.get("uid") or ""), "from": sender, "mine": sender == self.me,
               "text": self._content(m), "at": at / 1000}
        if reply.get("text"):
            row["reply"] = str(reply["text"])
        rows = [r for r in self.msgs.get(channel) or [] if r["uid"] != row["uid"]]
        self.msgs[channel] = sorted([*rows, row], key=lambda r: r["at"])[-KEEP:]

    def _switch(self, on: bool) -> None:
        """The player turned the alliance chat on (read what was missed) or off (forget it)."""
        self._alli = on
        if not on:
            self.alliance = {}
            self.msgs = {c: r for c, r in self.msgs.items() if c.split("_")[0] not in ("1", "4")}
            return
        try:
            self._read_alliance()
            for m in self.actions.get_chats():
                self._add(str(m.get("channel") or ""), m)
        except Exception:
            self._alli = False                       # asked again after the rest
            raise

    def _drain(self) -> None:
        while self._inbox:
            route, data = self._inbox.popleft()
            if route == "game/OnChat" and isinstance(data.get("data"), dict):
                self._add(str(data["data"].get("channel") or ""), data["data"])
            elif route == "lobby/OnFriendChat" and isinstance(data.get("chatInfo"), dict):
                uid = str(data.get("uid") or "")
                self._add("f_" + uid, data["chatInfo"])
                if str(data["chatInfo"].get("sender")) != self.me:
                    self.unread[uid] = self.unread.get(uid, 0) + 1

    # ---- the player's orders --------------------------------------------- #
    def _uid(self) -> str:
        """The client's ut.UID: ms * 1000 + a counter."""
        self._uid_last = max(self._uid_last + 1, int(self._clock() * 1000) * 1000 + 1)
        return str(self._uid_last)

    def _open(self, channel: str) -> None:
        if not channel.startswith("f_"):
            return
        uid = channel[2:]
        if channel not in self.loaded:
            for m in self.actions.get_friend_chats(uid):
                self._add(channel, m)
            self.loaded.add(channel)
        if self.unread.get(uid):
            self.actions.friend_chat_read(uid)
            self.unread[uid] = 0

    def _channels(self) -> list[dict]:
        out = []
        if self.alliance:
            a = self.alliance["uid"]
            out.append({"id": f"1_{a}", "kind": "alli", "name": self.alliance["name"]})
            out += [{"id": f"4_{a}_{c['uid']}", "kind": "alli", "name": c["name"]}
                    for c in self.alliance["subs"]]
        out += [{"id": "f_" + u, "kind": "friend", "name": self._name(u),
                 "unread": self.unread.get(u, 0), "loaded": "f_" + u in self.loaded}
                for u in self._friends()]
        pms = {**self.opened, **{c: pm_other(c, self.me) for c in self.msgs if c.startswith("2_")}}
        out += [{"id": c, "kind": "pm", "name": self._name(u)} for c, u in pms.items()]
        return out

    def _send(self, cmd: dict) -> None:
        channel, text = str(cmd["channel"]), str(cmd["text"]).strip()
        friend = channel.startswith("f_")
        now = self._clock()
        if now - float(cmd.get("ts") or now) > STALE_S:
            raise ValueError("tin để quá lâu chưa gửi được nên đã bỏ, bạn gửi lại nhé")
        why = check_text(text, friend)
        if why:
            raise ValueError(why)
        if not any(c["id"] == channel for c in self._channels()):
            raise ValueError("kênh này không còn")
        if not friend and now < self.banned_until:
            raise ValueError("tài khoản đang bị game cấm nói")
        lim = self.limit["friend" if friend else "game"]
        if not lim.allow():
            raise ValueError(f"gửi quá nhanh, đợi {max(1, round(lim.rest_until - now))} giây")
        uid, reply = self._uid(), str(cmd.get("reply") or "")
        if friend:
            self.actions.send_friend_chat(uid, channel[2:], text, reply)
        else:
            banned = int(self.actions.send_chat(uid, channel, text, reply)
                         .get("bannedSurplusTime") or 0)
            if banned > 0:
                self.banned_until = now + banned / 1000
                raise ValueError("game đang cấm tài khoản này nói")
        said = next((m["text"] for m in self.msgs.get(channel) or [] if m["uid"] == reply), "")
        self._add(channel, {"uid": uid, "sender": self.me, "content": text, "time": int(now * 1000),
                            "replyInfo": {"text": said}})

    def _add_pm(self, name: str) -> str:
        """Open a private chat with a player by name or uid -> its channel."""
        if self._state.user.login_type == "guest":
            raise ValueError("tài khoản khách không gửi được PM")
        if not name.strip():
            raise ValueError("chưa nhập tên")
        uid = next((u for u, n in self.names.items() if name.strip() in (u, n)), "")
        found = self._pm_with(uid) if uid else ""
        if found:
            return found
        land = max(int(self._user.get("maxLandCount") or 0), self._land())
        mine = sum(1 for c in {*self.opened, *(c for c in self.msgs if c.startswith("2_"))}
                   if c.split("_")[3:] == [self.me])
        if land < PM_FREE_LAND and mine >= land // PM_LAND_STEP:
            raise ValueError(f"game yêu cầu {PM_LAND_STEP * (mine + 1)} ô đất để mở PM thứ {mine + 1}")
        uid = str(self.actions.add_private_chat(name.strip()).get("uid") or "")
        if not uid or uid == self.me:
            raise ValueError("không tìm thấy người chơi này")
        self.names.setdefault(uid, name.strip())
        found = self._pm_with(uid)
        if found:
            return found
        pair = "_".join(sorted((uid, self.me)))
        channel = f"2_{pair}_{self.me}"
        self.opened[channel] = uid
        return channel

    def _pm_with(self, uid: str) -> str:
        """The channel already open with this player, or the hidden one the game keeps."""
        known = [*self.msgs, *self.opened, *(self._player.get("hidePChatChannels") or {})]
        channel = next((c for c in known if c.startswith("2_") and pm_other(c, self.me) == uid
                        and self.me in c.split("_")[1:3]), "")
        if channel:
            self.opened.setdefault(channel, uid)
        return channel

    def _land(self) -> int:
        try:
            return int(json.loads(Path(self.cfg.forts_path).read_text(encoding="utf-8"))
                       .get("owned_count") or 0)
        except (OSError, ValueError, AttributeError):
            return 0

    def _execute(self) -> None:
        for cmd in read_pending(self.cfg.talk_commands_path, self.cfg.talk_done_path):
            mark_done(self.cfg.talk_done_path, cmd["id"])     # first: never sent twice
            res = {"id": cmd["id"], "ok": True}
            try:
                if cmd.get("action") == "send":
                    self._send(cmd)
                elif cmd.get("action") == "open":
                    self._open(str(cmd["channel"]))
                elif cmd.get("action") == "add":
                    res["channel"] = self._add_pm(str(cmd["name"]))
            except Exception as e:
                from nta_agent.runtime.decision_service import ecode_reason
                res = {"id": cmd["id"], "ok": False,
                       "error": ecode_reason(self.config, str(e)) or str(e)[:160]}
            self._results.append(res)

    # ---- every tick, and in the middle of long work ----------------------- #
    def tick(self) -> None:
        now = self._clock()
        if self._seen is not self._state and now >= self._retry_at:
            self._retry_at = now + 60                # a failure is not asked again at once
            self._load()
            self._seen, self._retry_at = self._state, 0.0
        if self._seen is not self._state:
            return
        self._drain()
        on = alliance_on(self.cfg)
        if on != self._alli and (not on or now >= self._retry_at):
            self._retry_at = now + 60
            self._switch(on)
            self._retry_at = 0.0
        moved = str(self._player.get("allianceUid") or "") != self.alliance.get("uid", "")
        if self._alli and now - self._alliance_at > (60 if moved else ALLIANCE_TTL_S):
            self._read_alliance()
        self._execute()
        self._write()

    def _write(self) -> None:
        view = {"me": self.me, "guest": self._state.user.login_type == "guest",
                "banned_until": self.banned_until, "results": list(self._results),
                "channels": [{**c, "msgs": [{**m, "name": self._name(m["from"])}
                                            for m in self.msgs.get(c["id"]) or []]}
                             for c in self._channels()]}
        text = json.dumps(view, ensure_ascii=False)
        if text == self._written:
            return
        path = Path(self.cfg.talk_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        swap_in(tmp, path)
        self._written = text
