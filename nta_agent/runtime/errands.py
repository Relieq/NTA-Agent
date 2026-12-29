"""The player's own errands (mail, market): dashboard orders in, a JSON view and answers out.

Same promise as the chat: every order here was pressed by the PLAYER. No rule and no brain
module writes these files, an order is marked done BEFORE it is sent (never sent twice), and
one that waited too long is dropped instead of being carried out late.
"""
from __future__ import annotations

import json
import time
from collections import deque
from pathlib import Path
from typing import ClassVar

from nta_agent.fileswap import swap_in
from nta_agent.runtime.commands import mark_done, read_pending

STALE_S = 120
RETRY_S = 60
RES = {1: "lương", 2: "gỗ", 3: "đá", 5: "vàng", 7: "sách kinh nghiệm", 9: "sắt", 13: "quyển trục",
       14: "máy cố định"}
RES_ATTR = {1: "cereal", 2: "timber", 3: "stone", 7: "exp_book", 9: "iron", 13: "up_scroll",
            14: "fixator"}


class Errands:
    """``ORDERS`` maps an action name to the method that carries it out (it returns extra fields
    for the answer, or raises ValueError with a reason for the player)."""

    ORDERS: ClassVar[dict[str, str]] = {}

    def __init__(self, actions, config, cfg, session, paths, clock=time.time):
        self.actions, self.config, self.cfg, self.session = actions, config, cfg, session
        self._view_path, self._cmd_path, self._done_path = (Path(p) for p in paths)
        self._clock = clock
        self._results: deque = deque(maxlen=20)
        self._written = None

    @property
    def _state(self):
        return self.session.state

    @property
    def _player(self) -> dict:
        return (self._state.raw or {}).get("player") or {}

    @property
    def me(self) -> str:
        return str(self._state.user.uid or self._player.get("uid") or "")

    @property
    def captured(self) -> bool:
        return bool((self._player.get("captureInfo") or {}).get("uid"))

    def players(self) -> dict[str, dict]:
        world = (self._state.raw or {}).get("world") or {}
        return {str(p["uid"]): p for p in world.get("players") or []
                if isinstance(p, dict) and p.get("uid")}

    def have(self, res: int) -> int:
        return int(getattr(self._state.resources, RES_ATTR[res], 0) or 0)

    def execute(self) -> None:
        for cmd in read_pending(self._cmd_path, self._done_path):
            mark_done(self._done_path, cmd["id"])
            res = {"id": cmd["id"], "ok": True}
            try:
                if self._clock() - float(cmd.get("ts") or 0) > STALE_S:
                    raise ValueError("lệnh để quá lâu chưa làm được nên đã bỏ")
                res.update(getattr(self, self.ORDERS[cmd.get("action")])(cmd) or {})
            except ValueError as e:
                res = {"id": cmd["id"], "ok": False, "error": str(e)}
            except Exception as e:
                res = {"id": cmd["id"], "ok": False, "error": self._why(e)}
            self._results.append(res)

    def _why(self, e: Exception) -> str:
        from nta_agent.runtime.decision_service import ecode_reason
        said = ecode_reason(self.config, str(e))
        if said or "ecode" in str(e):
            return said or str(e)[:160]
        # no answer: the game may have done it all the same
        return "không rõ game đã nhận chưa, xem lại trước khi thử lại"

    def write(self, view: dict) -> None:
        text = json.dumps({**view, "results": list(self._results)}, ensure_ascii=False)
        if text == self._written:
            return
        self._view_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._view_path.with_suffix(".json.tmp")
        tmp.write_text(text, encoding="utf-8")
        swap_in(tmp, self._view_path)
        self._written = text
