"""High-level game actions — the "hands" translate intents into API calls.

Each method wraps one or more ``_C2S`` requests behind a typed, verified call and
keeps :class:`GameState` in step with the result. Higher layers (rules, brain)
call these; they never touch the codec or MQTT client directly.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nta_agent.io.api.session import GameSession

# StudyType tp -> the player slot-map field it updates (verified in client).
TP_SLOT_KEY = {1: "policySlots", 2: "pawnSlots", 3: "equipSlots"}


def _set_drill_queues(state, queues: dict) -> None:
    """player.pawnDrillQueues = {buildUid: [DrillPawnInfo]} (engine updatePawnDrillQueue)."""
    import time as _time
    raw = state.raw if isinstance(state.raw, dict) else {}
    state.raw = raw
    player = raw.setdefault("player", {})
    player["pawnDrillQueues"] = {str(k): list((v or {}).get("list") or []) if isinstance(v, dict)
                                 else list(v or []) for k, v in queues.items()}
    player["_pawnDrillQueuesAt"] = _time.time()


@dataclass
class Actions:
    session: GameSession
    # March router (execution/routing.Router): every move/occupy goes through it so armies
    # take the fastest route (main-city zone, city<->fort x3), not a straight line.
    router: Any = None
    # called between the steps of long work, to keep the dashboard fresh (runtime/progress)
    progress: Any = None

    @property
    def _state(self):
        return self.session.state

    def _player(self) -> dict[str, Any]:
        raw = self._state.raw or {}
        return raw.get("player") or {}

    def main_city_index(self) -> int:
        """The player's main city index (from the live Entry rst)."""
        if self._state.main_city_index:
            return self._state.main_city_index
        idx = self._player().get("mainCityIndex")
        if idx:
            return int(idx)
        mc = self._state.main_city
        return mc.index if mc else 0

    # ---- resource economy ------------------------------------------------ #
    def _apply_result(self, reply: dict, queue: str | None = None) -> None:
        """Keep GameState current from an action reply (output + the right queue).

        ``queues`` means different things per reply: the BUILD queue for build
        actions, the drill queue for DrillPawn, the pawn-leveling queue for
        PawnLving. Only ``queue="build"`` may set ``state.build_queue`` (drill /
        leveling replies used to overwrite it — phantom builds, 2026-09-26)."""
        from nta_agent.state.store import apply_update_output
        out = reply.get("output")
        if isinstance(out, dict):
            apply_update_output(self._state, out)
        qs = reply.get("queues")
        if not isinstance(qs, list):
            return
        if queue == "build":
            self._state.build_queue = qs
        elif queue == "leveling":
            import time as _time
            raw = self._state.raw if isinstance(self._state.raw, dict) else {}
            self._state.raw = raw
            player = raw.setdefault("player", {})
            idxs = {int(q.get("index", 0) or 0) for q in qs if isinstance(q, dict)}
            keep = [q for q in (player.get("pawnLevelingQueues") or [])
                    if isinstance(q, dict) and int(q.get("index", 0) or 0) not in idxs]
            player["pawnLevelingQueues"] = keep + list(qs)
            player["_pawnLevelingQueuesAt"] = _time.time()

    def _with_output(self, route: str, key: str, params: dict) -> dict:
        """Send, then apply the reply's UpdateOutPut block ``key`` (output/rewards)."""
        reply = self.session.request(route, params)
        if isinstance(reply.get(key), dict):
            from nta_agent.state.store import apply_update_output
            apply_update_output(self._state, reply[key])
        return reply

    def collect_city_output(self, index: int | None = None) -> dict:
        """Claim accumulated output from a city (default: the main city).

        Safe and beneficial: gathers the player's own produced resources.
        Returns the decoded ``UpdateOutPut`` rewards.
        """
        idx = index if index is not None else self.main_city_index()
        if not idx:
            raise ValueError("no city index to collect from")
        reply = self.session.request("game/HD_ClaimCityOutput", {"index": int(idx)})
        rewards = reply.get("rewards", {})
        if isinstance(rewards, dict):
            from nta_agent.state.store import apply_update_output
            apply_update_output(self._state, rewards)
        return rewards

    # ---- construction ---------------------------------------------------- #
    def upgrade_build(self, index: int, uid: str = "") -> dict:
        """Upgrade the building at a tile index (GAME_HD_UPAREABUILD)."""
        params = {"index": int(index)}
        if uid:
            params["uid"] = uid
        reply = self.session.request("game/HD_UpAreaBuild", params)
        self._apply_result(reply, queue="build")
        return reply

    # ---- free extras (lobby routes, answered on the same connection as game/...) ---------- #
    # Nothing here spends ingots or watches ads: BuyWheelNoCd / BuyFreeForecast are NOT wrapped.
    def wheel_info(self) -> dict:
        """LOBBY_HD_GETWHEELINFO: ``info`` {wheelWaitTime ms, wheelResidueCount, wheelCurrCount…}."""
        return self.session.request("lobby/HD_GetWheelInfo", {})

    def wheel_begin(self) -> dict:
        """LOBBY_HD_WHEELBEGIN: ``info.wheelWaitTime`` > 0 while the free spin cools down."""
        return self.session.request("lobby/HD_WheelBegin", {})

    def wheel_ret(self, ok: bool = True) -> dict:
        """LOBBY_HD_GETWHEELRET {ok}: the spin result (sector ``id``, ``rewards``, records)."""
        return self.session.request("lobby/HD_GetWheelRet", {"ok": bool(ok)})

    def buy_free_gold(self) -> dict:
        """LOBBY_HD_BUYFREEGOLD: the shop's free gold -> {gold, buyFreeGoldSurplusTime ms}."""
        return self.session.request("lobby/HD_BuyFreeGold", {})

    def buy_free_war_token(self) -> dict:
        """LOBBY_HD_BUYFREEWARTOKEN: the shop's free war token -> {warToken, ...SurplusTime}."""
        return self.session.request("lobby/HD_BuyFreeWarToken", {})

    def newbie_reward_info(self) -> dict:
        """LOBBY_HD_GETNEWBIEREWARDINFO: ``list`` of NewbieGiftPackProgress."""
        return self.session.request("lobby/HD_GetNewbieRewardInfo", {})

    def claim_newbie_reward(self, product_id: str) -> dict:
        """LOBBY_HD_CLAIMNEWBIEREWARD {productId}: one day of an owned newbie gift pack."""
        return self.session.request("lobby/HD_ClaimNewbieReward", {"productId": str(product_id)})

    def add_build(self, index: int, build_id: int) -> dict:
        """Construct a new IN-CITY building (type 1); server auto-places it
        (GAME_HD_AddAreaBuild). Fort/Cứ Điểm (ui=BuildCity) uses create_city instead.
        The reply ``{build, queues, output}`` is applied at once (issue #82: without
        it the planner re-picked the same id and hit ecode.500013 every cycle)."""
        reply = self.session.request("game/HD_AddAreaBuild",
                                     {"index": int(index), "id": int(build_id)})
        self._apply_result(reply, queue="build")
        if isinstance(reply.get("build"), dict):
            from nta_agent.state.store import _apply_build_update
            _apply_build_update(self._state, reply["build"], add=True)
        return reply

    def resync_city_builds(self, index: int | None = None) -> None:
        """Replace our buildings of a city with the server's (GAME_HD_GetAreaInfo)
        — after a build rejection that says our state is out of sync (#82)."""
        from nta_agent.state.store import _building
        idx = int(index if index is not None else self.main_city_index())
        area = (self.get_area(idx) or {}).get("data") or {}
        builds = area.get("builds")
        if not isinstance(builds, list):
            return
        keep = [b for b in self._state.builds if int(b.index) != idx]
        fresh = [_building({**b, "index": b.get("index") or idx})
                 for b in builds if isinstance(b, dict)]
        self._state.builds = keep + fresh

    def create_city(self, index: int, build_id: int) -> dict:
        """Create a city-type structure at an owned cell — used for a Cứ Điểm / fort
        (build 2102, ui=BuildCity). AddAreaBuild rejects these with ecode.500009
        ("Kiến trúc không tồn tại"); the game builds them via GAME_HD_CreateCity."""
        return self._with_output("game/HD_CreateCity", "output",
                                    {"index": int(index), "id": int(build_id)})

    def cancel_create_city(self, index: int) -> dict:
        """Stop a city-type structure under construction (GAME_HD_CancelCreateCity{index});
        the game gives nothing back."""
        return self.session.request("game/HD_CancelCreateCity", {"index": int(index)})

    def build_queue(self) -> list[dict]:
        """In-city constructions running now, as the state knows them."""
        return list(self._state.build_queue or [])

    def cancel_build(self, index: int, uid: str) -> dict:
        """Stop an in-city construction / upgrade (GAME_HD_CancelBT{index, uid}) ->
        ``{output, queues}``, applied at once. An upgrade refunds part of its price."""
        reply = self.session.request("game/HD_CancelBT", {"index": int(index), "uid": str(uid)})
        self._apply_result(reply, queue="build")
        return reply

    def worship_hero(self, slot: int, hero_id: int) -> dict:
        """Put a hero in a Tướng Điện slot, for good (GAME_HD_WorshipHero{index: 0-3, id}) ->
        ``{slot, unlockPawnIds, pawnSlots}``: it also unlocks its troop type."""
        from nta_agent.state.store import apply_hero_slot
        reply = self.session.request("game/HD_WorshipHero", {"index": int(slot), "id": int(hero_id)})
        apply_hero_slot(self._state, reply.get("slot"))
        if isinstance(self._state.raw, dict):
            player = self._state.raw.setdefault("player", {})
            if isinstance(reply.get("unlockPawnIds"), list):
                player["unlockPawnIds"] = reply["unlockPawnIds"]
            if isinstance(reply.get("pawnSlots"), dict) and reply["pawnSlots"]:
                player["pawnSlots"] = reply["pawnSlots"]
        return reply

    def change_pawn_portrayal(self, index: int, army_uid: str, pawn_uid: str, hero_id: int) -> dict:
        """A soldier becomes a hero (GAME_HD_ChangePawnPortrayal) -> ``{slot}``."""
        from nta_agent.state.store import apply_hero_slot
        reply = self.session.request("game/HD_ChangePawnPortrayal", {
            "index": int(index), "armyUid": str(army_uid), "uid": str(pawn_uid),
            "portrayalId": int(hero_id)})
        apply_hero_slot(self._state, reply.get("slot"))
        return reply

    # ---- player chat (only ever called for what the player typed) ---------- #
    def get_chats(self) -> list[dict]:
        """GAME_HD_GetChats -> ChatInfo of every channel we are in."""
        return self.session.request("game/HD_GetChats", {}).get("list") or []

    def send_chat(self, uid: str, channel: str, text: str, reply_uid: str = "") -> dict:
        """GAME_HD_SendChat -> ``{bannedSurplusTime}`` (ms, > 0 = not sent: muted)."""
        return self.session.request("game/HD_SendChat", {
            "uid": uid, "channel": channel, "content": text, "replyUid": reply_uid})

    def add_private_chat(self, name: str) -> dict:
        """GAME_HD_AddPChat{name or uid} -> ``{uid}`` of that player."""
        return self.session.request("game/HD_AddPChat", {"name": name})

    def get_friend_chats(self, uid: str) -> list[dict]:
        return self.session.request("lobby/HD_GetFriendChats", {
            "uid": uid, "start": 0, "count": 50}).get("chats") or []

    def send_friend_chat(self, uid: str, friend_uid: str, text: str, reply_uid: str = "") -> dict:
        return self.session.request("lobby/HD_FriendChat", {
            "uid": uid, "friendUid": friend_uid, "content": text, "replyUid": reply_uid})

    def friend_chat_read(self, uid: str) -> dict:
        return self.session.request("lobby/HD_FriendChatRead", {"uid": uid})

    # ---- mailbox and market (only ever called for what the player confirmed) - #
    def get_mails(self, sid: int) -> list[dict]:
        """MAIL_HD_GetMails{sid} -> MailInfo list."""
        return self.session.request("mail/HD_GetMails", {"sid": int(sid)}).get("list") or []

    def read_mail(self, uid: str) -> dict:
        return self.session.request("mail/HD_ReadMail", {"uid": uid})

    def claim_mail(self, uid: str) -> dict:
        """Everything still in the letter."""
        return self._with_output("mail/HD_ClaimMailItem", "rewards", {"uid": uid})

    def claim_mail_item(self, uid: str, index: int) -> dict:
        return self._with_output("mail/HD_ClaimMailItemOne", "rewards",
                                 {"uid": uid, "index": int(index), "heroId": 0})

    def remove_mail(self, uid: str) -> dict:
        return self.session.request("mail/HD_RemoveMail", {"uid": uid})

    def remove_read_mails(self, uids: list[str]) -> dict:
        return self.session.request("mail/HD_RemoveAllReadMail", {"uids": list(uids)})

    def _trade(self, route: str, params: dict) -> dict:
        """A market call: its reply carries the new stock and the merchants."""
        reply = self._with_output(route, "items", params)
        player = self._player()
        if isinstance(reply.get("merchants"), list):
            player["merchants"] = reply["merchants"]
        if "todayReplacementCount" in reply:
            player["todayReplacementCount"] = int(reply["todayReplacementCount"] or 0)
        return reply

    def get_protected_areas(self) -> dict[int, int]:
        """GAME_HD_GetAvoidWarDist -> area cell -> ms its protection still lasts."""
        reply = self.session.request("game/HD_GetAvoidWarDist", {})
        return {int(i): int(ms or 0) for key in ("avoidWarAreas", "avoidWarAreas2")
                for i, ms in (reply.get(key) or {}).items()}

    def get_market_offers(self) -> list[dict]:
        """GAME_HD_GetTradingRess -> TradingRessInfo list."""
        return self.session.request("game/HD_GetTradingRess", {}).get("tradingRess") or []

    def market_sell(self, sell: int, count: int, buy: int, price: int, only_alliance: bool) -> dict:
        return self._trade("game/HD_BazaarSellRes", {
            "sellType": sell, "sellCount": count, "buyType": buy, "buyCount": price,
            "onlyAlli": bool(only_alliance)})

    def market_cancel(self, uid: str) -> dict:
        return self._trade("game/HD_BazaarCancelSell", {"uid": uid})

    def market_buy(self, uid: str) -> dict:
        return self._trade("game/HD_BazaarBuyRes", {"uid": uid})

    def market_give(self, to: str, res: int, count: int) -> dict:
        """``to`` = nickname or uid; index -1 = "by name", as the client sends it."""
        return self._trade("game/HD_BazaarGiveRes", {
            "name": to, "index": -1, "type": res, "count": count})

    def market_exchange(self, sell: int, count: int, buy: int) -> dict:
        """With the system: instant, minus the fee, a few times a day."""
        return self._trade("game/HD_BazaarSellToSys", {
            "sellType": sell, "sellCount": count, "buyType": buy})

    def get_alliance(self, alliance_uid: str) -> dict:
        """An alliance's info incl. ``members[{uid, nickname, job, ...}]``
        (GAME_HD_GetAlliance{uid}) — its members are our allies."""
        reply = self.session.request("game/HD_GetAlliance", {"uid": str(alliance_uid)})
        return reply.get("alliance") or {}

    def get_bt_city_queues(self) -> list[dict]:
        """City-type structures under construction (GAME_HD_GetBTCityQueues):
        ``[{index, id, needTime, surplusTime}]`` (ms) — a Cứ Điểm being built."""
        reply = self.session.request("game/HD_GetBTCityQueues", {})
        return reply.get("btCityQueues", []) or []

    # ---- reads ----------------------------------------------------------- #
    def get_area(self, index: int, no_record: bool = True) -> dict:
        if self.router is not None and hasattr(self.router, "pump"):
            self.router.pump(self)       # reading a hundred cells: armies at a stop go on
        if self.progress is not None:
            self.progress()
        return self.session.request(
            "game/HD_GetAreaInfo", {"index": int(index), "noRecord": no_record}
        )

    def get_marches(self) -> dict:
        return self.session.request("game/HD_GetMarchs", {})

    def get_map_chunk(self, chunk_id: int) -> dict:
        """Fetch a packed map chunk: cells: map<playerUid, PlayerCellBytesInfo>."""
        return self.session.request("game/HD_GetMapChunk", {"chunkId": int(chunk_id)})

    def get_select_armys(self, index: int, type_: int = 0) -> dict:
        return self.session.request("game/HD_GetSelectArmys", {"index": int(index), "type": type_})

    def select_armies(self, cell_index: int, type_: int = 0) -> list[dict]:
        """The armies (AreaArmyInfo) available to send at ``cell_index``."""
        out = self.get_select_armys(cell_index, type_).get("list", []) or []
        return self.router.mark_busy(out) if self.router is not None else out

    # ---- recruiting ------------------------------------------------------ #
    def drill_pawn(
        self,
        build_uid: str,
        pawn_id: int,
        *,
        index: int | None = None,
        army_uid: str = "",
        army_name: str = "",
    ) -> dict:
        """Recruit a pawn at a spawn building (GAME_HD_DRILLPAWN).

        ``army_uid`` empty + ``army_name`` set creates a new army; otherwise the
        pawn joins the given army. Defaults to the main city.
        """
        idx = index if index is not None else self.main_city_index()
        reply = self.session.request("game/HD_DrillPawn", {
            "index": int(idx), "buildUid": str(build_uid), "id": int(pawn_id),
            "armyUid": str(army_uid), "armyName": str(army_name),
        })
        self._apply_result(reply)
        # the drill queues {buildUid: {list}} — Recruit needs them to see a full slot
        # (258x ecode.500018 before, 2026-09-27)
        if isinstance(reply.get("queues"), dict):
            _set_drill_queues(self._state, reply["queues"])
        return reply

    def building_uid(self, build_id: int) -> str:
        """The uid of the player's building with ``build_id`` (0/'' if none)."""
        for b in self._state.builds:
            if b.id == build_id:
                return b.uid
        return ""

    # ---- task rewards ---------------------------------------------------- #
    def _apply_task_reply(self, reply: dict, list_updates: dict[str, str]) -> dict:
        """Apply a claim reply: credit ``rewards`` and refresh player task lists.

        ``list_updates`` maps a reply key (e.g. ``"tasks"``) to the player key it
        replaces (e.g. ``"guideTasks"``). An empty list is not sent at all (protobuf), so a
        missing key = no task left: the LAST guide task stayed listed after its reward was
        claimed (2026-12-29).
        """
        rewards = reply.get("rewards", {})
        if isinstance(rewards, dict):
            from nta_agent.state.store import apply_update_output
            apply_update_output(self._state, rewards)
        player = (self._state.raw or {}).setdefault("player", {})
        for reply_key, player_key in list_updates.items():
            player[player_key] = list(reply.get(reply_key) or [])
        return rewards

    def claim_task(self, task_id: int) -> dict:
        """Claim a completed guide/chapter task (GAME_HD_CLAIMTASKREWARD)."""
        reply = self.session.request("game/HD_ClaimTaskReward", {"id": int(task_id)})
        return self._apply_task_reply(reply, {"tasks": "guideTasks", "todayTasks": "todayTasks"})

    def claim_other_task(self, task_id: int, treasure_index: int = 0, select_index: int = 0) -> dict:
        """Claim a completed 'other' task (GAME_HD_CLAIMOTHERTASKREWARD)."""
        reply = self.session.request("game/HD_ClaimOtherTaskReward", {
            "id": int(task_id), "treasureIndex": int(treasure_index), "selectIndex": int(select_index),
        })
        return self._apply_task_reply(reply, {"otherTasks": "otherTasks"})

    def claim_today_task(self, task_id: int, treasure_index: int = 0, select_index: int = 0) -> dict:
        """Claim a completed today/daily task (GAME_HD_CLAIMTODAYTASKREWARD)."""
        reply = self.session.request("game/HD_ClaimTodayTaskReward", {
            "id": int(task_id), "treasureIndex": int(treasure_index), "selectIndex": int(select_index),
        })
        return self._apply_task_reply(reply, {"todayTasks": "todayTasks"})

    # ---- ceri: unlock pawn / policy / equip (human-reserved) ------------- #
    def study_select(self, lv: int, ceri_id: int, tp: int) -> dict:
        """Pick a ceri option (GAME_HD_StudySelect). Applies returned slots."""
        reply = self.session.request("game/HD_StudySelect",
                                     {"lv": int(lv), "id": int(ceri_id), "tp": int(tp)})
        slots = reply.get("slots")
        key = TP_SLOT_KEY.get(int(tp))
        if isinstance(slots, dict) and key:
            player = (self._state.raw or {}).setdefault("player", {})
            player[key] = slots
        return reply

    def ceri_reset(self, lv: int, tp: int) -> dict:
        """Reroll the ceri options for a track/level (GAME_HD_CeriResetSelect).

        The reply carries the fresh ``selectIds``/``resetCount`` directly (not a
        slot map), so apply them onto the matching pending slot — otherwise the
        local state keeps the old options and the reroll looks like a no-op.
        """
        reply = self.session.request("game/HD_CeriResetSelect", {"lv": int(lv), "tp": int(tp)})
        key = TP_SLOT_KEY.get(int(tp))
        select_ids = reply.get("selectIds")
        player = (self._state.raw or {}).get("player") if self._state else None
        if player and key and isinstance(select_ids, list):
            for slot in (player.get(key) or {}).values():
                if (isinstance(slot, dict) and int(slot.get("lv", 0) or 0) == int(lv)
                        and (slot.get("id") or 0) <= 0):
                    slot["selectIds"] = select_ids
                    if "resetCount" in reply:
                        slot["resetCount"] = reply["resetCount"]
        return reply

    # ---- captcha (anti-cheat) ------------------------------------------- #
    def get_anticheat_question(self) -> dict:
        """Fetch the current anti-cheat captcha (GAME_HD_GetAntiCheatQuestion)."""
        return self.session.request("game/HD_GetAntiCheatQuestion", {})

    def answer_anticheat(self, answer: int) -> dict:
        """Submit a captcha answer (GAME_HD_AntiCheatAnswer)."""
        return self.session.request("game/HD_AntiCheatAnswer", {"answer": int(answer)})

    # ---- equipment (gear assignment) ------------------------------------ #
    def change_pawn_equip(self, pawn_id: int, equip_uid: str,
                          skin_id: int = 0, attack_speed: int = 0) -> dict:
        """Set the equip CONFIG for a pawn type (GAME_HD_ChangeConfigPawnEquip).

        This is the default applied to pawns drilled AFTER it — existing pawns keep
        their gear. Use ``change_pawn_attr(..., sync_equip=1)`` to also equip the
        pawns already on the field. The server replies {}; mirror the engine
        (``configPawnMap[id] = {...}``) so the dashboard shows the new gear."""
        reply = self.session.request("game/HD_ChangeConfigPawnEquip", {
            "id": int(pawn_id), "equipUid": str(equip_uid),
            "skinId": int(skin_id), "attackSpeed": int(attack_speed),
        })
        raw = self._state.raw if isinstance(self._state.raw, dict) else {}
        self._state.raw = raw
        player = raw.setdefault("player", {})
        if not isinstance(player.get("configPawnMap"), dict):
            player["configPawnMap"] = {}
        player["configPawnMap"][str(int(pawn_id))] = {
            "equipUid": str(equip_uid), "skinId": int(skin_id), "attackSpeed": int(attack_speed)}
        return reply

    def change_pawn_attr(self, index: int, army_uid: str, pawn_uid: str,
                         equip_uid: str, *, sync_equip: int = 1,
                         skin_id: int = 0, attack_speed: int = 0) -> dict:
        """Equip an EXISTING pawn (GAME_HD_ChangePawnAttr). ``sync_equip=1`` applies
        the equip to every pawn of the same type across all non-marching armies (the
        engine's changePawnEquip mode 1), =2 to the pawn's army, =0 to just it."""
        return self.session.request("game/HD_ChangePawnAttr", {
            "index": int(index), "armyUid": str(army_uid), "uid": str(pawn_uid),
            "equipUid": str(equip_uid), "syncEquip": int(sync_equip),
            "skinId": int(skin_id), "attackSpeed": int(attack_speed),
        })

    def forge_equip(self, equip_uid: str) -> dict:
        """Forge/recast an equip (GAME_HD_ForgeEquip). Costs iron unless a free
        recast is available (only from policy). Reply carries the new equip
        attrs + iron + nextForgeFree/recastCount."""
        reply = self.session.request("game/HD_ForgeEquip", {"uid": str(equip_uid)})
        self._apply_result(reply)
        # Mirror the engine: the reply's currForgeEquip marks the forge busy right
        # away (FORGE_EQUIP_RET clears it on completion) and a recast re-rolls the
        # equip's nextForgeFree chance.
        player = self._state.raw.setdefault("player", {})
        if isinstance(reply.get("currForgeEquip"), dict):
            player["currForgeEquip"] = reply["currForgeEquip"]
        if "nextForgeFree" in reply:
            for e in player.get("equips") or []:
                if isinstance(e, dict) and str(e.get("uid")) == str(equip_uid):
                    e["nextForgeFree"] = bool(reply["nextForgeFree"])
        return reply

    def get_world_random_info(self) -> dict:
        """This match's random config (GAME_HD_GetWorldRandomInfo): the effect pool of
        each EXCLUSIVE equip (``exclusiveMap{equipId: {arr}}`` — per match, not
        equipBase.effect) and ``pawnCostMap``. Flattened to
        ``{"exclusive": {id: [effectType]}, "pawn_cost": {id: n}}``."""
        reply = self.session.request("game/HD_GetWorldRandomInfo", {})
        ex = {}
        for k, v in (reply.get("exclusiveMap") or {}).items():
            arr = v.get("arr") if isinstance(v, dict) else v
            ex[int(k)] = [int(x) for x in (arr or [])]
        cost = {int(k): int(v or 0) for k, v in (reply.get("pawnCostMap") or {}).items()}
        return {"exclusive": ex, "pawn_cost": cost}

    def smelting_equip(self, main_uid: str, vice_ids: list[int]) -> dict:
        """Smelt common equips' effects into an exclusive one (GAME_HD_SmeltingEquip).
        Timed: the reply's ``currSmeltEquip`` marks it busy until notify 64."""
        reply = self.session.request("game/HD_SmeltingEquip",
                                     {"mainUid": str(main_uid),
                                      "viceIds": [int(i) for i in vice_ids]})
        cur = reply.get("currSmeltEquip")
        if cur:
            raw = self._state.raw if isinstance(self._state.raw, dict) else {}
            self._state.raw = raw
            raw.setdefault("player", {})["currSmeltEquip"] = cur
        return reply

    def restore_smelt_equip(self, uid: str) -> dict:
        """Undo a smelt: the exclusive back to before it (GAME_HD_RestoreSmeltEquip,
        engine param ``mainUid``). The reply's ``equip`` replaces ours right away."""
        reply = self.session.request("game/HD_RestoreSmeltEquip", {"mainUid": str(uid)})
        eq = reply.get("equip")
        if isinstance(eq, dict) and eq.get("uid"):
            raw = self._state.raw if isinstance(self._state.raw, dict) else {}
            self._state.raw = raw
            equips = raw.setdefault("player", {}).setdefault("equips", [])
            for i, e in enumerate(equips):
                if isinstance(e, dict) and str(e.get("uid")) == str(eq["uid"]):
                    equips[i] = eq
                    break
            else:
                equips.append(eq)
        return reply

    def lock_equip_effect(self, equip_uid: str, effect: int) -> dict:
        """Lock an exclusive equip's effect (GAME_HD_LockEquipEffect). Free itself;
        every later recast then costs +1 fixator. The reply carries no data, so
        mirror the engine (``equip.lockEffect = effect``) into our state."""
        reply = self.session.request("game/HD_LockEquipEffect",
                                     {"uid": str(equip_uid), "effect": int(effect)})
        raw = self._state.raw if isinstance(self._state.raw, dict) else {}
        for e in (raw.get("player") or {}).get("equips") or []:
            if isinstance(e, dict) and str(e.get("uid")) == str(equip_uid):
                e["lockEffect"] = int(effect)
        return reply

    # ---- army reads ----------------------------------------------------- #
    def get_player_armys(self, *, raw: bool = False) -> list[dict]:
        """All of the player's armies with their pawns (GAME_HD_GetPlayerArmys). An army
        between two legs of a route reads as marching unless ``raw``."""
        reply = self.session.request("game/HD_GetPlayerArmys", {})
        out = reply.get("list", []) or []
        if self.router is not None and not raw:
            return self.router.mark_busy(out)
        return out

    def rename_army(self, index: int, army_uid: str, name: str) -> dict:
        """Rename an army (GAME_HD_ModifyAmryName — the game's own misspelling).

        The client enforces name length <= 12 and no newline (toast.text_len_limit_name);
        mirror that here so we never send a request the server will reject."""
        name = str(name).strip()
        if not name:
            raise ValueError("army name is empty")
        if len(name) > 12 or "\n" in name:
            raise ValueError("army name too long (>12) or has a newline: %r" % name)
        return self.session.request(
            "game/HD_ModifyAmryName",
            {"index": int(index), "armyUid": str(army_uid), "name": name})

    # ---- battle records (read-only ground truth) ------------------------ #
    def get_battle_records_list(self) -> list[dict]:
        """List the player's stored battles (GAME_HD_GetBattleRecordsList)."""
        reply = self.session.request("game/HD_GetBattleRecordsList", {})
        return reply.get("list", []) or []

    def get_battle_record(self, uid: str) -> dict:
        """Fetch one battle's full frame record (GAME_HD_GetBattleRecord)."""
        reply = self.session.request("game/HD_GetBattleRecord", {"uid": str(uid)})
        return reply.get("record", {}) or {}

    # ---- treasures (chests from occupying cells) ------------------------ #
    def open_army_treasure(self, index: int, army_uid: str) -> dict:
        """Open an army's earned treasures (GAME_HD_OpenArmyTreasure)."""
        return self.session.request("game/HD_OpenArmyTreasure",
                                    {"index": int(index), "auid": str(army_uid)})

    def claim_army_treasure(self, index: int, army_uid: str) -> dict:
        """Claim an army's opened treasures (GAME_HD_ClaimArmyTreasure)."""
        return self._with_output("game/HD_ClaimArmyTreasure", "rewards",
                                    {"index": int(index), "auid": str(army_uid)})

    def open_armys_treasure(self, targets: list[dict]) -> dict:
        """Batch-open earned treasures (GAME_HD_OpenArmysTreasure).

        ``targets`` = [{"index": int, "auid": str}, ...].
        """
        return self.session.request("game/HD_OpenArmysTreasure", {"targets": targets})

    def claim_armys_treasure(self, targets: list[dict]) -> dict:
        """Batch-claim opened treasures (GAME_HD_ClaimArmysTreasure)."""
        return self._with_output("game/HD_ClaimArmysTreasure", "rewards", {"targets": targets})

    def claim_treasure(self, army_uid: str, pawn_uid: str, uid: str) -> dict:
        """Claim ONE opened chest of a soldier (GAME_HD_ClaimTreasure)."""
        return self._with_output("game/HD_ClaimTreasure", "rewards",
                                 {"auid": str(army_uid), "puid": str(pawn_uid), "uid": str(uid)})

    def _claim_held(self, army_uid: str, pawn_uid: str | None = None) -> None:
        """Chests kept back for lack of storage vanish with a dismissed soldier: claim first."""
        held = getattr(self, "held_chests", None) or []
        for c in [c for c in held if c.auid == str(army_uid)
                  and (pawn_uid is None or c.puid == str(pawn_uid))]:
            held.remove(c)
            try:
                self.claim_treasure(c.auid, c.puid, c.uid)
            except Exception:
                pass  # best-effort: already claimed, or the army cannot right now

    # ---- formation (tank troop order) ----------------------------------- #
    def move_area_pawns(self, index: int, army_uid: str, assignment: dict) -> dict:
        """Set the grid positions of an army's pawns (GAME_HD_MoveAreaPawns).

        ``assignment`` maps pawn uid -> {"x","y"} point.
        """
        pawns = [{"uid": str(u), "point": {"x": int(p["x"]), "y": int(p["y"])}}
                 for u, p in assignment.items()]
        return self.session.request("game/HD_MoveAreaPawns",
                                    {"index": int(index), "armyUid": str(army_uid), "pawns": pawns})

    def exchange_pawn_army(self, index: int, army_uid: str, uid1: str, uid2: str,
                           army_uid2: str | None = None) -> dict:
        """Swap two pawns' slots (GAME_HD_ExchangePawnArmy).

        Within one army (default) this reorders ``army.pawns`` — the tank
        troop-order lever. Pass ``army_uid2`` to swap across two armies.
        """
        return self.session.request("game/HD_ExchangePawnArmy", {
            "index": int(index), "armyUid1": str(army_uid), "uid1": str(uid1),
            "armyUid2": str(army_uid2 or army_uid), "uid2": str(uid2),
        })

    # ---- combat ---------------------------------------------------------- #
    def occupy_cell(
        self,
        target: int,
        armies: list[dict],
        *,
        auto_back_type: int = 0,
        same_speed: bool = False,
        direct: bool = False,
    ) -> dict:
        """March ``armies`` to occupy/attack cell ``target`` (GAME_HD_OCCUPYCELL).

        ``armies`` are AreaArmyInfo dicts (need ``index`` and ``uid``). With a router the
        armies take the fastest route there (the attack is its last leg); ``direct``
        sends this very leg (the router's own call).
        """
        if self.router is not None and not direct and not auto_back_type:
            return self.router.send(self, armies, target, attack=True, same_speed=same_speed)
        indexs = [int(a["index"]) for a in armies]
        uids = [str(a["uid"]) for a in armies]
        reply = self.session.request("game/HD_OccupyCell", {
            "indexs": indexs, "uids": uids, "target": int(target),
            "autoBackType": int(auto_back_type), "isSameSpeed": bool(same_speed),
        })
        self._apply_result(reply)
        return reply

    def cure_injury_pawn(self, index: int, army_uid: str, army_name: str,
                         pawn_uid: str) -> dict:
        """Revive a dead pawn into an army at a city (GAME_HD_CureInjuryPawn).

        ``army_uid`` empty + ``army_name`` set creates a new army; otherwise the
        revived pawn joins that army (must be stationed at ``index``). Costs
        resources + a curing-queue slot + time. Optimistically drops the pawn
        from the local ``injuryPawns`` so it isn't retried before the next sync.
        """
        reply = self.session.request("game/HD_CureInjuryPawn", {
            "index": int(index), "armyUid": str(army_uid),
            "armyName": str(army_name), "pawnUid": str(pawn_uid),
        })
        self._apply_result(reply)
        player = self._player()
        inj = player.get("injuryPawns")
        if isinstance(inj, list):
            player["injuryPawns"] = [p for p in inj if str(p.get("uid")) != str(pawn_uid)]
        return reply

    def change_pawn_army(self, index: int, army_uid: str, pawn_uid: str,
                         new_army_uid: str = "", *, is_new_create: bool = False,
                         army_name: str = "", only_change: bool = True) -> dict:
        """Move a pawn to another army (GAME_HD_ChangePawnArmy).

        ``is_new_create`` creates a brand-new army for the pawn (agent's leveling
        army); otherwise it moves into ``new_army_uid``.

        Create path mirrors the verified sibling APIs (``DrillPawn``,
        ``CureInjuryPawn``) which create with an EMPTY target + ``armyName``: we
        omit ``newArmyUid`` entirely when creating, because sending
        ``newArmyUid=""`` made the server validate a non-existent army first and
        reject with ecode.500011 ("Đội quân không tồn tại")."""
        params = {"index": int(index), "armyUid": str(army_uid), "uid": str(pawn_uid)}
        if is_new_create:
            params["isNewCreate"] = True
            if army_name:
                params["armyName"] = str(army_name)
        else:
            params["newArmyUid"] = str(new_army_uid)
            params["onlyChangeArmy"] = bool(only_change)
        reply = self.session.request("game/HD_ChangePawnArmy", params)
        self._apply_result(reply)
        return reply

    def dismiss_army(self, index: int, army_uid: str, pawn_id: int = 0) -> dict:
        """Dismiss an army (GAME_HD_DismissArmy). ``pawn_id`` 0 = whole army."""
        self._claim_held(army_uid)
        return self.session.request("game/HD_DismissArmy",
                                    {"index": int(index), "armyUid": str(army_uid),
                                     "pawnId": int(pawn_id)})  # schema name (was "id": dropped)

    def dismiss_pawn(self, index: int, army_uid: str, pawn_uid: str) -> dict:
        """Dismiss a SINGLE pawn by uid (GAME_HD_DismissPawn) — the normal way to drop
        individual soldiers (returns a small resource refund). An army that reaches 0
        pawns is auto-removed by the server."""
        self._claim_held(army_uid, pawn_uid)
        return self.session.request("game/HD_DismissPawn",
                                    {"index": int(index), "armyUid": str(army_uid), "uid": str(pawn_uid)})

    def cancel_pawn_lving(self, index: int, queue_uid: str) -> dict:
        """Cancel a queued normal level-up (GAME_HD_CancelPawnLving ``{index, uid}``, uid = the
        QUEUE entry's uid). The cost comes back only if it had not started yet (engine)."""
        return self.session.request("game/HD_CancelPawnLving",
                                    {"index": int(index), "uid": str(queue_uid)})

    def pawn_lving(self, index: int, army_uid: str, pawn_uid: str) -> dict:
        """Normal (exp-book) pawn level-up (GAME_HD_PawnLving). Queued/timed; locks
        the army (LVING). Reply carries updated queues + army."""
        reply = self.session.request("game/HD_PawnLving", {
            "index": int(index), "auid": str(army_uid), "puid": str(pawn_uid)})
        self._apply_result(reply, queue="leveling")
        if isinstance(reply.get("cost"), dict):  # the reply's resources are in `cost`
            from nta_agent.state.store import apply_update_output
            apply_update_output(self._state, reply["cost"])
        return reply

    def move_cell_army(
        self,
        armies: list[dict],
        target: int,
        *,
        same_speed: bool = False,
        direct: bool = False,
    ) -> dict:
        """March ``armies`` to ``target`` without attacking (GAME_HD_MoveCellArmy).

        ``armies`` are AreaArmyInfo dicts (need ``index`` and ``uid``). With a router the
        armies take the fastest route; ``direct`` sends this very leg.
        """
        if self.router is not None and not direct:
            return self.router.send(self, armies, target, attack=False, same_speed=same_speed)
        indexs = [int(a["index"]) for a in armies]
        uids = [str(a["uid"]) for a in armies]
        reply = self.session.request("game/HD_MoveCellArmy", {
            "indexs": indexs, "uids": uids, "target": int(target),
            "isSameSpeed": bool(same_speed),
        })
        self._apply_result(reply)
        return reply

    # ---- prediction ------------------------------------------------------ #
    def predict_occupy(self, cell_index: int, my_pawns: list[dict], predictor=None, *, use_sim=True):
        """Predict occupying ``cell_index`` with ``my_pawns``.

        Prefers the headless engine sim (authoritative, matches the in-game
        forecast) when the sidecar is reachable; otherwise runs the stats
        heuristic. Returns a BattlePrediction.
        """
        from nta_agent.execution.predictors.battle import (
            BattlePredictor,
            enemy_pawns_of_area,
        )
        area = self.get_area(cell_index).get("data", {})
        if predictor is None and use_sim:
            # Try the real engine first; fall back to stats on any unavailability.
            from nta_agent.execution.predictors.sim_bridge import SimUnavailable, get_bridge
            if get_bridge().available():
                from nta_agent.execution.predictors.sim_predictor import SimBattlePredictor
                army = {"index": self.main_city_index(), "uid": "", "name": "D1", "pawns": my_pawns}
                dist = abs(self.main_city_index() % 600 - cell_index % 600) + abs(
                    self.main_city_index() // 600 - cell_index // 600)
                try:
                    return SimBattlePredictor().predict_target(
                        self._state, army, target_index=cell_index,
                        land_id=int(area.get("landId", 0) or 0), distance=dist,
                    )
                except SimUnavailable:
                    pass
        if predictor is None:
            # Prefer the config-driven army-value model; fall back to the hp/lv proxy.
            try:
                predictor = BattlePredictor.from_stats()
            except FileNotFoundError:
                predictor = BattlePredictor()
        enemy = enemy_pawns_of_area(area, my_uid=self._state.user.uid)
        return predictor.predict(my_pawns, enemy)
