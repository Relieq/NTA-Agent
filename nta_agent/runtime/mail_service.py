"""The game's mailbox on the dashboard: read, claim, delete, each only when the player asks."""
from __future__ import annotations

import re
import time
from typing import ClassVar

from nta_agent.runtime.errands import RES, RETRY_S, Errands

NEW, UNCLAIMED, READ = range(3)                  # MailStateType
HERO_OPT = 25                                    # a hero to pick: only the game's own window does it
_MARKUP = re.compile(r"</?(?:c|color|b)(?:=[^>]*)?>", re.IGNORECASE)
_ITEM = {6: "rương", 10: "danh hiệu", 11: "trang phục lính", 15: "bản vẽ trang bị", 16: "binh chủng",
         17: "chính sách", 18: "mỗi loại lương, gỗ, đá", 21: "điểm thắng", 22: "KNB", 23: "Binh Phù",
         24: "mảnh tướng", 25: "quà chọn tướng", 26: "thể lực", 28: "vật phẩm trang phục",
         29: "giao diện thành", 30: "xu xếp hạng", 31: "ảnh đại diện", 32: "biểu cảm", 44: "giao diện công trình",
         48: "quà chọn tướng", 49: "khung ảnh đại diện", **RES}
# kept by the account; the rest belongs to the match and is lost while the main city is captured
_ACCOUNT = {5, 10, 11, 21, 22, 23, 24, 25, 28, 29, 30, 31, 32, 33, 44, 45, 48, 49}


class MailService(Errands):
    ORDERS: ClassVar[dict[str, str]] = {"refresh": "_refresh", "read": "_read", "claim": "_claim", "delete": "_delete",
              "delete_read": "_delete_read"}

    def __init__(self, actions, config, cfg, session, clock=time.time):
        super().__init__(actions, config, cfg, session,
                         (cfg.mail_path, cfg.mail_commands_path, cfg.mail_done_path), clock)
        self.mails: list[dict] = []
        self._seen, self._retry_at, self._at = None, 0.0, 0.0

    # ---- reading --------------------------------------------------------- #
    def _text(self, key: str, params: list[str]) -> str:
        row = self.config.table("mailText").get(key) or {}
        text = row.get("vi") or row.get("en") or ""
        for i, p in enumerate(params):
            text = text.replace("{%d}" % i, self._param(p))
        return text

    def _param(self, p: str) -> str:
        parts = p.split("_")
        if p.startswith("@serverName") and len(parts) >= 3:
            row = self.config.table("ui").get("server_name_" + parts[1]) or {}
            return (row.get("vi") or "{0}").replace("{0}", parts[2])
        return "trang phục lính" if p.startswith("@skinIds") else p

    def _load(self) -> None:
        sid = int(getattr(self.session, "_sid", 0) or 0)
        self._player.pop("_newMail", None)
        self.mails = self.actions.get_mails(sid)
        self._at = self._clock()

    def _row(self, m: dict) -> dict:
        title, text, cid = str(m.get("title") or ""), str(m.get("content") or ""), m.get("contentId")
        if cid:
            title = self._text(f"title_{cid}", title.split("|")) or "Thư của hệ thống"
            text = self._text(f"content_{cid}", text.split("|"))
        sender, state = str(m.get("sender") or ""), int(m.get("state") or 0)
        system = sender in ("", "-1")
        claimed = {int(i) for i in m.get("oneClaims") or []}
        left = int(m.get("autoDelSurplusTime") or 0)
        return {"uid": str(m["uid"]), "title": _MARKUP.sub("", title), "text": _MARKUP.sub("", text),
                "from": "Hệ thống" if system else m.get("senderName")
                or (self.players().get(sender) or {}).get("nickname") or f"Người chơi {sender}",
                "at": int(m.get("createTime") or 0) / 1000, "state": state,
                "expires": self._at + left / 1000 if left else 0,
                "items": [{"type": int(i.get("type") or 0), "count": int(i.get("count") or 0),
                           "name": _ITEM.get(int(i.get("type") or 0), "vật phẩm khác"),
                           "claimed": state == READ or n in claimed,
                           "in_game": int(i.get("type") or 0) == HERO_OPT}
                          for n, i in enumerate(m.get("items") or [])]}

    def _mail(self, cmd: dict) -> dict:
        m = next((m for m in self.mails if str(m["uid"]) == str(cmd["uid"])), None)
        if m is None:
            raise ValueError("thư này không còn")
        return m

    # ---- the player's orders --------------------------------------------- #
    def _refresh(self, cmd: dict) -> None:
        if self._clock() - self._at > 10:
            self._load()

    def _read(self, cmd: dict) -> None:
        m = self._mail(cmd)
        if int(m.get("state") or 0) == NEW:
            self.actions.read_mail(str(m["uid"]))
            m["state"] = UNCLAIMED if m.get("items") else READ

    def _claim(self, cmd: dict) -> None:
        m = self._mail(cmd)
        items, claimed = m.get("items") or [], [int(i) for i in m.get("oneClaims") or []]
        if int(m.get("state") or 0) == READ:
            raise ValueError("thư này không còn gì để nhận")
        todo = [n for n in range(len(items)) if n not in claimed]
        take = [n for n in todo if int(items[n].get("type") or 0) != HERO_OPT]
        if not take:
            raise ValueError("quà chọn tướng phải nhận trong game" if todo
                             else "thư này không còn gì để nhận")
        if self.captured and any(int(items[n].get("type") or 0) not in _ACCOUNT for n in take):
            raise ValueError("thành chính đang bị chiếm, nhận bây giờ sẽ mất tài nguyên trong thư")
        if len(take) == len(todo) and len(take) > 1:
            self.actions.claim_mail(str(m["uid"]))
            claimed += take
        else:
            for n in take:                       # one by one, so the hero gift is left alone
                self.actions.claim_mail_item(str(m["uid"]), n)
                claimed.append(n)
                m["oneClaims"] = list(claimed)
        m["oneClaims"] = claimed
        m["state"] = READ if len(claimed) >= len(items) else UNCLAIMED

    def _delete(self, cmd: dict) -> None:
        m = self._mail(cmd)
        if int(m.get("state") or 0) != READ and m.get("items"):
            raise ValueError("thư còn quà chưa nhận")
        self.actions.remove_mail(str(m["uid"]))
        self.mails = [x for x in self.mails if x is not m]

    def _delete_read(self, cmd: dict) -> None:
        """Only the letters the player was shown when confirming."""
        shown = {str(u) for u in cmd.get("uids") or []}
        uids = [str(m["uid"]) for m in self.mails
                if int(m.get("state") or 0) == READ and str(m["uid"]) in shown]
        if not uids:
            raise ValueError("không có thư đã đọc nào")
        self.actions.remove_read_mails(uids)
        self.mails = [m for m in self.mails if str(m["uid"]) not in uids]

    def tick(self) -> None:
        now = self._clock()
        if (self._seen is not self._state or self._player.get("_newMail")) and now >= self._retry_at:
            self._retry_at = now + RETRY_S       # a failure is not asked again at once
            self._load()
            self._seen, self._retry_at = self._state, 0.0
        if self._seen is not self._state:
            return
        self.execute()
        rows = sorted((self._row(m) for m in self.mails), key=lambda r: (r["state"], -r["at"]))
        self.write({"captured": self.captured, "mails": rows})
