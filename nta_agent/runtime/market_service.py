"""The game's market on the dashboard. Nothing here trades by itself: each order was confirmed
by the player, and it is checked once more on fresh data right before it is sent.

Rules mirrored from the engine (BazaarModel, BuildBazaarPnlCtrl, BuildBazaarChildPnlCtrl): a
merchant carries 1000 units of load (2000 with the transport policy), books and iron weigh 100
each, scrolls and fixators 500; an offer needs merchants for the heavier of its two sides; the
exchange with the system takes a fee, has no travel time and is limited per day.
"""
from __future__ import annotations

import math
import time
from typing import ClassVar

from nta_agent.execution.caps import policy_effect
from nta_agent.runtime.errands import RES, Errands

FREE_MARKET, ALLIANCE_MARKET = 2006, 2014
LOAD = {1: 1, 2: 1, 3: 1, 7: 100, 9: 100, 13: 500, 14: 500}      # RES_TRANSIT_CAP
CARRY = 1000
BASIC = (1, 2, 3)                                # CAN_REPLACEMENT_RES
EXCHANGE_MIN, EXCHANGE_FEE, EXCHANGE_DAILY = 100, 60, 3
CELL_S = 3600 / 300                              # TRANSIT_TIME: 300 cells an hour
TRANSIT_CD, SERVICE_CHARGE = 17, 30              # CEffect
OFFERS_TTL_S = 10


def merchants_for(load: int, carry: int) -> int:
    return math.ceil(load / carry)


class MarketService(Errands):
    ORDERS: ClassVar[dict[str, str]] = {"refresh": "_refresh", "sell": "_sell", "cancel": "_cancel", "buy": "_buy",
              "exchange": "_exchange", "find": "_find", "give": "_give"}

    def __init__(self, actions, config, cfg, session, clock=time.time):
        super().__init__(actions, config, cfg, session,
                         (cfg.market_path, cfg.market_commands_path, cfg.market_done_path), clock)
        self.offers: list[dict] = []
        self._offers_at, self._seen = 0.0, None

    # ---- what the state knows -------------------------------------------- #
    def _closed(self) -> str:
        """Why the market can not be used, '' when it can."""
        if self.captured:
            return "Thành chính đang bị chiếm"
        lv = {b.id: b.lv for b in self._state.builds if b.id in (FREE_MARKET, ALLIANCE_MARKET)}
        if lv.get(FREE_MARKET, 0) > 0:
            return ""
        if lv.get(ALLIANCE_MARKET, 0) > 0:
            return "" if self._alliance() else "Chợ Liên Minh chỉ dùng được khi có liên minh"
        if int(getattr(self.session, "_sid", 0) or 0) // 1_000_000 == 2:
            return "Khu xếp hạng không có chợ"
        return "Chưa xây chợ"

    def _alliance(self) -> str:
        return str(self._player.get("allianceUid") or "")

    def _policy(self, typ: int) -> int:
        return policy_effect(self._state, self.config, typ)

    def _merchants(self) -> tuple[int, int]:
        rows = [m for m in self._player.get("merchants") or [] if isinstance(m, dict)]
        return sum(1 for m in rows if not m.get("state")), len(rows)

    def _carry(self) -> int:
        return CARRY * (2 if self._policy(TRANSIT_CD) > 0 else 1)

    def _fee(self) -> int:
        return max(EXCHANGE_FEE - self._policy(SERVICE_CHARGE), 0)

    def _left_today(self) -> int:
        daily = EXCHANGE_DAILY + (1 if self._policy(SERVICE_CHARGE) > 0 else 0)
        return max(0, daily - int(self._player.get("todayReplacementCount") or 0))

    def _travel(self, uid: str) -> float | None:
        """Seconds between the two main cities (2x2 each), None when theirs is unknown."""
        a = int(self._player.get("mainCityIndex") or 0)
        b = int((self.players().get(uid) or {}).get("mainCityIndex") or 0)
        if a <= 0 or b <= 0:
            return None
        gap = (max(0, abs(a % 600 - b % 600) - 1), max(0, abs(a // 600 - b // 600) - 1))
        return sum(gap) * CELL_S

    def _name(self, uid: str) -> str:
        return (self.players().get(uid) or {}).get("nickname") or f"Người chơi {uid}"

    # ---- the player's orders --------------------------------------------- #
    def _load(self) -> None:
        self.offers = self.actions.get_market_offers()
        self._offers_at = self._clock()

    def _ready(self) -> None:
        why = self._closed()
        if why:
            raise ValueError(why[0].lower() + why[1:])

    def _amount(self, cmd: dict, key: str) -> int:
        n = int(cmd[key])
        if n <= 0:
            raise ValueError("số lượng phải lớn hơn 0")
        return n

    def _res(self, cmd: dict, key: str, allowed=tuple(LOAD)) -> int:
        t = int(cmd[key])
        if t not in allowed:
            raise ValueError("loại tài nguyên này không giao dịch được")
        return t

    def _afford(self, res: int, count: int) -> None:
        if count > self.have(res):
            raise ValueError(f"không đủ {RES[res]}, đang có {self.have(res)}")

    def _hire(self, load: int) -> None:
        need, (free, _) = merchants_for(load, self._carry()), self._merchants()
        if need > free:
            raise ValueError(f"cần {need} thương nhân, đang rảnh {free}")

    def _refresh(self, cmd: dict) -> None:
        self._ready()
        if self._clock() - self._offers_at > OFFERS_TTL_S:
            self._load()

    def _sell(self, cmd: dict) -> None:
        self._ready()
        a, b = self._res(cmd, "sell"), self._res(cmd, "buy")
        n, price = self._amount(cmd, "count"), self._amount(cmd, "price")
        if a == b:
            raise ValueError("hai bên phải là hai loại tài nguyên khác nhau")
        self._afford(a, n)
        self._hire(max(n * LOAD[a], price * LOAD[b]))
        only = bool(cmd.get("only_alliance"))
        if only and not (self._alliance() and self._state.unlimited_stamina):
            raise ValueError("không giới hạn cho liên minh được ở khu này")
        self.actions.market_sell(a, n, b, price, only)
        self._reload()

    def _offer(self, cmd: dict) -> dict:
        self._load()                             # it may be sold or gone by now
        o = next((o for o in self.offers if str(o.get("uid")) == str(cmd["uid"])), None)
        if o is None:
            raise ValueError("món này không còn trên chợ")
        return o

    def _cancel(self, cmd: dict) -> None:
        self._ready()
        o = self._offer(cmd)
        if str(o.get("owner")) != self.me:
            raise ValueError("đây không phải hàng của bạn")
        if int(o.get("cancelTime") or 0) <= 0:
            raise ValueError("chỉ gỡ được trong 1 phút sau khi treo")
        self.actions.market_cancel(str(o["uid"]))
        self._reload()

    def _buy(self, cmd: dict) -> None:
        self._ready()
        o = self._offer(cmd)
        if str(o.get("owner")) == self.me:
            raise ValueError("đây là hàng của bạn")
        self._afford(self._res(o, "buyType"), int(o.get("buyCount") or 0))
        self.actions.market_buy(str(o["uid"]))
        self._reload()

    def _reload(self) -> None:
        """The trade is done; failing to re-read the list must not look like a failed trade."""
        try:
            self._load()
        except Exception:
            self._offers_at = 0.0

    def _exchange(self, cmd: dict) -> None:
        self._ready()
        a, b = self._res(cmd, "sell", BASIC), self._res(cmd, "buy", BASIC)
        n = self._amount(cmd, "count")
        if a == b:
            raise ValueError("hai bên phải là hai loại tài nguyên khác nhau")
        if n < EXCHANGE_MIN:
            raise ValueError(f"đổi ít nhất {EXCHANGE_MIN}")
        if self._left_today() <= 0:
            raise ValueError("hôm nay đã hết lượt đổi")
        self._afford(a, n)
        if n * (100 - self._fee()) // 100 != int(cmd["get"]):
            raise ValueError("phí đổi vừa thay đổi, xem lại số nhận được")
        self.actions.market_exchange(a, n, b)

    def _find(self, cmd: dict) -> dict:
        """Who exactly is meant: the player confirms this name before anything is given."""
        self._ready()
        who = str(cmd["name"]).strip()
        rows = self.players()
        hits = [who] if who in rows else [u for u, p in rows.items() if p.get("nickname") == who]
        if not hits:
            raise ValueError("không tìm thấy người chơi này trong trận")
        if len(hits) > 1:
            raise ValueError("có nhiều người trùng tên, hãy nhập UID")
        if hits[0] == self.me:
            raise ValueError("đây là chính bạn")
        ally = str(rows[hits[0]].get("allianceUid") or "")
        secs = self._travel(hits[0])
        if secs is not None:
            secs *= 1 - self._policy(TRANSIT_CD) / 100
        return {"player": {"uid": hits[0], "name": self._name(hits[0]), "secs": secs,
                           "ally": bool(ally) and ally == self._alliance()}}

    def _give(self, cmd: dict) -> None:
        self._ready()
        to = str(cmd["to"])
        if to not in self.players() or to == self.me:
            raise ValueError("không tìm thấy người nhận")
        res, n = self._res(cmd, "res"), self._amount(cmd, "count")
        self._afford(res, n)
        self._hire(n * LOAD[res])
        self.actions.market_give(to, res, n)

    # ---- every tick ------------------------------------------------------- #
    def tick(self) -> None:
        if self._seen is not self._state:        # a new entry, maybe another match
            self.offers, self._offers_at, self._seen = [], 0.0, self._state
        self.execute()
        free, total = self._merchants()
        self.write({
            "closed": self._closed(), "free": free, "total": total, "carry": self._carry(),
            "load": LOAD, "fee": self._fee(), "left_today": self._left_today(),
            "min": EXCHANGE_MIN, "at": self._offers_at,
            "can_limit": bool(self._alliance() and self._state.unlimited_stamina),
            "offers": [self._view(o) for o in self.offers]})

    def _view(self, o: dict) -> dict:
        def until(key):
            ms = int(o.get(key) or 0)
            return self._offers_at + ms / 1000 if ms > 0 else 0
        owner = str(o.get("owner") or "")
        return {"uid": str(o.get("uid")), "mine": owner == self.me, "owner": self._name(owner),
                "sell": int(o.get("sellType") or 0), "count": int(o.get("sellCount") or 0),
                "buy": int(o.get("buyType") or 0), "price": int(o.get("buyCount") or 0),
                "until": until("surplusTime"), "cancel_until": until("cancelTime"),
                "secs": self._travel(owner)}
