"""Deterministic rule engine — the "hands" decide without spending LLM tokens.

A :class:`Rule` inspects :class:`GameState` and, when it applies, performs one
action via :class:`Actions`. The :class:`RuleEngine` runs every applicable rule
per tick (rules must be idempotent). Strategy-level choices (which build order,
whom to attack) belong to the brain, not here — these rules are the routine
housekeeping that keeps the account ticking over.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Protocol

from nta_agent.execution.actions import Actions
from nta_agent.execution.captcha import ANTI_CHEAT_ECODE, CaptchaRequired
from nta_agent.fileswap import swap_in
from nta_agent.state.schema import GameState
from nta_agent.state.stamina import Spending


class Rule(Protocol):
    name: str

    def applies(self, state: GameState, actions: Actions) -> bool: ...
    def act(self, actions: Actions) -> None: ...


def _forts_from(source) -> list | None:
    """Fort cell indices from a rule's ``forts_source`` (chunk-decoded built forts),
    or None to fall back to ``fortAutoSupports``. Best-effort: never raises."""
    if source is None:
        return None
    try:
        return list(source() or [])
    except Exception:
        return None


def _record_res_block(rule, resource: str | None) -> None:
    """Report a resource-shortage back-off to the failure ledger (F2/brain).

    Best-effort: the runner may set ``rule.ledger``; absent it, this is a no-op.
    ``resource`` is the resource the rule characteristically needs, so the brain's
    digest can aggregate pressure by resource."""
    led = getattr(rule, "ledger", None)
    if led is None:
        return
    try:
        led.record("res_depletion", {"rule": getattr(rule, "name", "?"), "resource": resource})
    except Exception:
        pass  # ledger I/O must never break a rule


def _caps(state: GameState) -> tuple[int, int]:
    """(granaryCap, warehouseCap) from the live player block; 0 if unknown."""
    player = (state.raw or {}).get("player") or {}
    return int(player.get("granaryCap", 0) or 0), int(player.get("warehouseCap", 0) or 0)


@dataclass
class CollectCityOutput:
    """Collect the main city's output while storage has room for it.

    Safe and always beneficial; skipped when storage is at cap (the server would
    reject it anyway) to avoid pointless requests.
    """
    name: str = "collect_city_output"
    fail_cooldown: int = 20    # ticks to wait after a hard rejection before retrying
    max_cooldown: int = 720    # cap on the unclaimable back-off (~1h at 5s ticks)
    _cooldown: int = 0
    _unclaimable: int = 0      # consecutive "nothing to claim" -> escalating wait

    # The server rejects a claim with nothing accrued yet as ecode.500171
    # ("Unclaimable"). It is an expected timing condition, not an error: whether
    # output is ready is not in the state we fetch (no cityOutputMap), so we
    # discover it by trying, then back off progressively so a city that simply has
    # no claimable output goes dormant instead of retrying forever.
    UNCLAIMABLE_ECODE = "ecode.500171"

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        # Resources auto-fill from production (see store.accrue_output) — the agent
        # does NOT need to claim to keep its stock fresh. ClaimCityOutput only
        # gathers any separately-accrued city-output pile; collect it when storage
        # has room. Caps unknown -> skip (don't spam claims; accrual keeps stock
        # fresh regardless).
        granary, warehouse = _caps(state)
        if not (granary or warehouse):
            return False  # caps unknown -> skip; local accrual keeps stock fresh
        r = state.resources
        return (
            (granary and r.cereal < granary)
            or (warehouse and r.timber < warehouse)
            or (warehouse and r.stone < warehouse)
        )

    def act(self, actions: Actions) -> None:
        try:
            actions.collect_city_output()
            self._unclaimable = 0  # a real claim -> reset the back-off
        except Exception as e:
            if self.UNCLAIMABLE_ECODE in str(e):
                # nothing to claim yet — expected; back off progressively, stay quiet
                self._unclaimable += 1
                self._cooldown = min(self.fail_cooldown * 2 ** (self._unclaimable - 1),
                                     self.max_cooldown)
                return
            self._cooldown = self.fail_cooldown  # other rejection -> surface it
            raise


@dataclass
class FortBuild:
    """Build queued Cứ Điểm (forts) with priority over normal construction.

    A user 'build fort' click enqueues a cell (fort_queue). Each tick this retries
    ``create_city`` for the next queued cell; on insufficient resources (500012) it
    keeps the cell queued and backs off (so it builds once resources allow), on
    success it drops it, and on a permanent error it drops it so the queue never
    jams. BuildOrder yields while the queue is non-empty, so resources go to the
    fort first."""
    name: str = "fort_build"
    fail_cooldown: int = 8
    res_cooldown: int = 24     # ~2min between retries when short on resources
    pending_source: object = None   # callable -> list[int] of queued fort cells
    remove_fn: object = None        # callable(index) to drop a cell from the queue
    on_event: object = None
    _cooldown: int = 0
    _pending: object = None

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        if self.pending_source is None:
            return False
        try:
            q = list(self.pending_source() or [])
        except Exception:
            return False
        if not q:
            return False
        self._pending = int(q[0])
        return True

    def act(self, actions: Actions) -> None:
        idx, self._pending = self._pending, None
        if idx is None:
            return
        from nta_agent.runtime.fort_service import FORT_BUILD_ID
        try:
            actions.create_city(idx, FORT_BUILD_ID)
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            if ecode == "500012":   # not enough resources yet -> keep queued, retry
                self._cooldown = self.res_cooldown
                if self.on_event:
                    self.on_event("fort_wait", {"index": idx, "reason": "resources"})
                return
            if ecode == "500041":   # "Đang xây": already being built -> done here, not an error
                if self.remove_fn is not None:
                    self.remove_fn(idx)
                if self.on_event:
                    self.on_event("fort_building", {"index": idx})
                return
            # permanent (bad cell / cap / already there) -> drop so it never jams
            if self.remove_fn is not None:
                self.remove_fn(idx)
            self._cooldown = self.fail_cooldown
            if self.on_event:
                self.on_event("fort_build_error", {"index": idx, "ecode": ecode})
            return
        if self.remove_fn is not None:
            self.remove_fn(idx)
        if self.on_event:
            self.on_event("fort_built", {"index": idx})



@dataclass
class ResourceBuild:
    """Build the farms / sawmills / quarries the player ordered on the map (``city_queue``).

    Forts go first. One still asking for a building level waits (``BuildOrder`` raises that
    level); one short of resources waits while ``BuildOrder`` spends nothing else."""
    name: str = "resource_build"
    fail_cooldown: int = 24
    config: object = None
    pending_source: object = None   # callable -> [{"index", "id"}]
    forts_source: object = None     # callable -> queued fort cells
    remove_fn: object = None        # callable(index)
    changed_fn: object = None       # callable(): the map changed, look again
    on_event: object = None
    _cooldown: int = 0
    _pending: object = None

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        rows = list(self.pending_source() or []) if self.pending_source else []
        if not rows or not self.config or (self.forts_source and list(self.forts_source() or [])):
            return False
        from nta_agent.data.config import parse_cost
        from nta_agent.execution.build_planner import _affordable
        from nta_agent.execution.resource_city import missing
        self._pending = next(
            (r for r in rows if not missing(self.config, r["id"], state.builds)
             and _affordable(parse_cost((self.config.table("city").get(r["id"]) or {})
                                        .get("bt_cost", "")), state)), None)
        return self._pending is not None

    def act(self, actions: Actions) -> None:
        r, self._pending = self._pending, None
        if r is None:
            return
        kind, detail = "city_building", dict(r)
        try:
            actions.create_city(r["index"], r["id"])
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            if not ecode:
                raise                   # the connection, not the order: it stays queued
            if ecode != "500041":       # 500041 "Đang xây": already on its way
                self._cooldown = self.fail_cooldown
                if ecode in ("500012", "500033"):   # resources / levels not there yet
                    return
                kind, detail = "city_refused", {**r, "ecode": ecode}
        if self.remove_fn is not None:
            self.remove_fn(r["index"])
        if self.changed_fn is not None:
            self.changed_fn()
        if self.on_event:
            self.on_event(kind, detail)


def _army_pawn_cap(state) -> int:
    """Pawns per army right now (main-city effect 63; 9 when unknown) — issue #83."""
    from nta_agent.execution import caps as _caps
    return _caps.army_pawn_cap(state)


_BUILD_RESOURCES = {"timber", "stone", "cereal"}   # what constructions spend


def _held_elsewhere(source) -> set[str]:
    """Uids a higher-priority owner holds right now (``ArmyClaims.blocked_for``); empty when no
    source is wired or it fails."""
    if source is None:
        return set()
    try:
        return {str(u) for u in (source() or ())}
    except Exception:
        return set()


def _holds_builds(missing) -> bool:
    """A waiting craft makes construction yield only if it is short of resources builds
    spend AND of nothing else (iron/gold short -> it can't happen soon either way)."""
    keys = set(missing or {})
    return bool(keys) and keys <= _BUILD_RESOURCES

@dataclass
class BuildOrder:
    """Upgrade buildings along a priority order, respecting prereqs and cost.

    ``sequence`` is a list of build ids in priority order (like the old fixed
    build order); when None, all owned buildings are considered lowest-id first.
    Needs the config tables; if they're absent the rule simply never applies.
    """
    name: str = "build_order"
    sequence: list[int] | None = None
    config: object | None = None
    profile: object = None   # tactics profile: build.order / build.skip
    pending_forts_source: object = None  # callable -> queued fort cells (yield to them)
    craft_pending_source: object = None  # callable -> Forge.craft_waiting (yield to them)
    cities_source: object = None  # callable -> [{"index", "id"}] resource buildings ordered
    held_source: object = None    # callable -> building ids whose construction was cancelled
    cells_source: object = None   # callable -> cells we own (0 = unknown); the main hall needs them
    queue_cooldown: int = 24  # back off when the build queue is busy (~2min)
    on_event: object = None   # on_event(kind, detail): rejected builds are reported (#82)
    _pending: object = None  # BuildAction chosen in applies()
    _state_ref: object = None  # state seen by the last applies() (for per-id parking)
    _city: int = 0           # main-city index for construction
    _cooldown: int = 0        # global back-off (queue full / already queued)
    _blocked: set = field(default_factory=set)  # server-rejected steps (2 key shapes)
    _sig: tuple = ()  # last builds signature; changing it clears blocks (retry)
    _streak: int = 0          # consecutive queue rejections (drives the progressive back-off)
    _qsig: tuple = ()         # last build-queue signature: a change = the world moved
    # The server keeps saying "queue full" while ours looks free (it holds something we
    # can't see). Retrying can't help until our view of the queue changes (a push / a finish),
    # so after the 2nd such rejection in a row stay quiet until it does — or for ``hold_s``.
    hold_s: float = 1800.0
    clock: object = None      # callable -> now (tests)
    _hold: object = None      # (queue signature at rejection, hold-until time)
    # build id -> (its levels when refused, retry-after): ecode 500013 means THIS building id
    # is already in the build queue (client rule getBtQueues().has('id', id)) — not that the
    # queue is busy, so only that id waits (until it changes level / hold_s), the rest go on.
    _inq: dict = field(default_factory=dict)
    # Storage relief (last resort, see ``storage_relief``): only while chests go to waste
    bags_full_source: object = None    # callable -> bool (ClaimTreasures.bags_full)
    cereal_wanted_source: object = None  # callable -> cereal a revive / recruit waits for
    pawn_cost_source: object = None    # callable -> {pawn_id: base cost} of THIS match
    relief_every_s: float = 6 * 3600.0
    relief_check_s: float = 300.0    # between two looks that found nothing to raise
    _relief_next: float = 0.0          # look again
    _relief_wait: float = 0.0          # raised one: not again before
    storage_status: object = None      # last assessment, for the dashboard
    _relief_last: object = None        # the last raise, for the dashboard
    _stage: str = ""                   # what construction is busy with ("" = nothing to build)
    _relief_why: object = None         # detail of the pending relief upgrade

    # Global (not per-build) queue conditions: the drill/recruit task holds the
    # build slot but isn't always synced into our build_queue, so the pre-check
    # passes and the server rejects. Back off quietly instead of churning every
    # tick through the whole build list. 500014 = queue full (global). 500013 is NOT here:
    # it is per building id (see ``_inq``).
    QUEUE_ECODES = ("ecode.500014",)

    def _now(self) -> float:
        import time as _time
        return float((self.clock or _time.time)())

    def _cfg(self):
        if self.config is None:
            from nta_agent.data.config import GameConfig
            try:
                self.config = GameConfig.load()
            except FileNotFoundError:
                self.config = False  # sentinel: unavailable
        return self.config or None

    def applies(self, state: GameState, actions: Actions) -> bool:
        ok = self._applies(state, actions)
        try:
            self._report(state, actions)
        except Exception as e:       # only a view: never in the way of building
            self.storage_status = {"at": self._now(), "error": str(e)[:120]}
        return ok

    def _applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        # A queued Cứ Điểm has priority over normal construction: yield so its
        # resources aren't spent on other buildings first. Resumes once the queue
        # is empty (the fort was built or dropped).
        cfg = self._cfg()
        asked = self._ordered(state, cfg)
        if asked["fort"] or asked["city"]:
            self._stage = "fort" if asked["fort"] else "city"
            return False
        # An unlocked equip waiting to be CRAFTED for want of timber/stone/cereal has
        # priority too: builds spent those first and the craft never happened (live
        # 2026-09-27). Crafts are cheap (~300 each), so this is a short yield — and ONLY
        # when those are the craft's sole shortfall: if iron (or gold) is short as well,
        # waiting would stall construction for nothing (user 2026-10-01).
        if self.craft_pending_source is not None:
            try:
                if any(_holds_builds(w.get("missing"))
                       for w in (self.craft_pending_source() or [])):
                    self._stage = "craft"
                    return False
            except Exception:
                pass
        if not cfg:
            return False
        # The build queue holds concurrent build/upgrade tasks; when it is full the
        # server rejects any further build with ecode.500014 ("Construction Queue
        # Full"). Skip entirely rather than churn the whole build list against it.
        slots = state.build_queue_slots or 0
        if slots and len(state.build_queue) >= slots:
            self._stage = "queue"
            return False
        # When any building level changes, retry previously-blocked steps.
        sig = tuple(sorted((b.uid, b.lv) for b in state.builds))
        if sig != self._sig:
            self._sig = sig
            self._blocked.clear()
            self._streak = 0
        qsig = tuple(sorted(str(q.get("uid", "")) for q in state.build_queue))
        if qsig != self._qsig:   # something started/finished: the server state moved too
            self._qsig = qsig
            self._streak = 0
        if self._hold is not None:
            held_sig, until = self._hold
            if qsig == held_sig and self._now() < until:
                self._stage = "queue"
                return False     # still the same picture of a queue the server calls full
            self._hold = None
        from nta_agent.execution.build_planner import next_build_action
        if self._inq:
            now = self._now()
            levels = lambda i: tuple(sorted(b.lv for b in state.builds if b.id == i))
            self._inq = {i: v for i, v in self._inq.items()
                         if now < v[1] and levels(i) == v[0]}
        seq, skip = self._plan_order(state, cfg)
        blocked = self._refused(state)
        self._pending = None
        for bid in asked["levels"]:     # what an ordered building still needs comes first
            if bid not in self._inq:
                self._pending = next_build_action(state, cfg, [bid], blocked,
                                                  room_type=state.room_type)
            if self._pending is not None:
                break
        if self._pending is None:
            self._pending = next_build_action(state, cfg, seq, blocked, skip=skip,
                                              room_type=state.room_type)
        self._stage = f"build:{self._pending.build_id}" if self._pending is not None else ""
        if self._pending is None:
            self._pending = self._relief(state, cfg, actions, seq, skip)
        self._city = state.main_city_index
        self._state_ref = state
        return self._pending is not None

    def _ordered(self, state, cfg) -> dict:
        """What the player ordered on the map: ``fort`` / ``city`` = one only waits for its
        resources (construction yields), ``levels`` = building ids to raise first because an
        order asks for them, or because the warehouse can't hold its price."""
        def read(source):
            try:
                return list(source() or []) if source is not None else []
            except Exception:
                return []
        from nta_agent.data.config import parse_cost
        from nta_agent.execution.build_planner import MAIN_HALL_ID, WAREHOUSE_BUILD
        from nta_agent.execution.resource_city import missing
        from nta_agent.runtime.fort_service import FORT_BUILD_ID
        rows = [("fort", FORT_BUILD_ID) for _ in read(self.pending_forts_source)]
        rows += [("city", r["id"]) for r in read(self.cities_source)]
        out = {"fort": False, "city": False, "levels": []}
        main_lv = max((b.lv for b in state.builds if b.id == MAIN_HALL_ID), default=0)
        for kind, bid in rows:
            need = missing(cfg, bid, state.builds) if cfg and kind == "city" else {}
            cost = (cfg.table("city").get(bid) or {}).get("bt_cost", "") if cfg and need == {} else ""
            cap = state.warehouse_cap or 0
            if cap and any(n > cap for n in parse_cost(cost).values()):
                store = max((b.lv for b in state.builds if b.id == WAREHOUSE_BUILD), default=0)
                need = {WAREHOUSE_BUILD: store + 1}
            if not need:
                out[kind] = True
                continue
            if any(lv > main_lv for lv in need.values()):
                need = {MAIN_HALL_ID: 0, **need}    # nothing grows past the main hall
            out["levels"] += [i for i in need if i not in out["levels"]]
        return out

    def _refused(self, state) -> set:
        """Steps not to take: refused by the server, cancelled by the player, or asking for
        more cells than we own (a refusal would block the step long after we have them)."""
        try:
            held = set(self.held_source() or ()) if self.held_source is not None else set()
        except Exception:
            held = set()
        return (self._blocked | {("construct", i) for i in held}
                | {(b.uid, b.lv + 1) for b in state.builds if b.id in held}
                | self._short_of_cells(state))

    def _short_of_cells(self, state) -> set:
        from nta_agent.execution.build_planner import cells_needed
        cfg = self._cfg()
        try:
            cells = int(self.cells_source() or 0) if self.cells_source is not None else 0
        except Exception:
            cells = 0
        if not cells or not cfg:
            return set()
        return {(b.uid, b.lv + 1) for b in state.builds
                if (up := cfg.build_upgrade(b.id, b.lv + 1)) is not None
                and cells_needed(up.prep_cond) > cells}

    def _plan_order(self, state, cfg) -> tuple[list, list]:
        """The order to build in and what to leave out. A storage that already stands is
        always left out: it grows only when a wanted building costs more than it holds or as
        a relief (user 2026-12-29: keep storage upgrades to the least possible)."""
        from nta_agent.execution.build_planner import GRANARY_BUILD, WAREHOUSE_BUILD
        have = {b.id for b in state.builds}
        rest = sorted(set(cfg.in_city_build_ids(state.room_type)) | have)
        seq, skip = self.sequence or rest, []
        if self.profile is not None:
            b = self.profile.build
            order = list(b.get("order") or [])
            seq, skip = order + [i for i in rest if i not in order], list(b.get("skip") or [])
        return seq, (skip + [i for i in (GRANARY_BUILD, WAREHOUSE_BUILD) if i in have]
                     + list(self._inq))

    def _bags_full(self) -> bool:
        try:
            return bool(self.bags_full_source is not None and self.bags_full_source())
        except Exception:
            return False

    def _assess(self, state, cfg, actions, seq, skip) -> list:
        from nta_agent.execution.storage_relief import assess
        armies = []

        def owned():
            if not armies:
                armies.append(actions.get_player_armys() or [])
            return armies[0]
        return assess(state, cfg, seq, skip, self._refused(state),
                      cereal_spend=lambda: self._cereal_spend(state, cfg, owned),
                      cereal_wanted=self._cereal_price(state, cfg, owned))

    def _relief(self, state, cfg, actions, seq, skip):
        """Nothing else can be built: raise a storage if resources and chests go to waste, or
        if the soldiers' next job costs more cereal than the granary holds."""
        self._relief_why = None
        now = self._now()
        if now < max(self._relief_next, self._relief_wait):
            return None
        self._relief_next = now + self.relief_check_s
        rows = [w for w in self._assess(state, cfg, actions, seq, skip)
                if w["build_id"] not in self._inq]
        small = [w for w in rows if w["small"]]
        waste = [w for w in rows if w["waste"]] if self._bags_full() else []
        if not small and not waste:
            return None
        w = small[0] if small else max(waste, key=lambda x: x["lost"])
        why = {"need": w["wanted"]} if small else {"lost": w["lost"]}
        self._relief_why = {"build_id": w["build_id"], "level": w["lv"] + 1,
                            "resource": w["resource"], **why}
        return w["action"]

    def _report(self, state, actions) -> None:
        """Once a minute: where the storage rule stands, for the dashboard."""
        now = self._now()
        cfg = self._cfg()
        if not cfg or not state.builds or (
                self.storage_status and 0 <= now - self.storage_status["at"] < 60):
            return
        seq, skip = self._plan_order(state, cfg)
        rows = [{k: v for k, v in w.items() if k != "action"}
                for w in self._assess(state, cfg, actions, seq, skip)]
        self.storage_status = {
            "at": now, "stage": self._stage, "bags_full": self._bags_full(),
            "wait_until": self._relief_wait if self._relief_wait > now else 0,
            "raised": self._relief_last,
            "free": state.unlimited_stamina, "stores": rows}

    def _leveling(self) -> tuple[bool, int]:
        lev = getattr(self.profile, "leveling", None) or {}
        return bool(lev.get("enabled")), max(
            [int(lev.get("target_lv") or 0)]
            + [int(g.get("target_lv") or 0) for g in lev.get("groups") or []])

    def _wanted_cereal(self) -> int:
        try:
            return int(self.cereal_wanted_source() or 0) if self.cereal_wanted_source else 0
        except Exception:
            return 0

    def _step(self, cfg):
        from nta_agent.execution.level_trip import step_cost
        costs = self.pawn_cost_source() if self.pawn_cost_source else {}
        rows = cfg.table("pawnAttr")
        return lambda p: step_cost(rows, p, costs)

    def _cereal_price(self, state, cfg, owned) -> int:
        """Cereal of the dearest single soldier job ahead: revive / recruit / level-up."""
        price = self._wanted_cereal()
        on, target = self._leveling()
        # a level-up costs 10x a soldier's base at most: with that much room, don't ask
        if on and state.granary_cap and state.granary_cap < 6000:
            step = self._step(cfg)
            price = max([price] + [int((step(p) or {}).get("cereal") or 0)
                                   for a in owned() for p in a.get("pawns") or []
                                   if int(p.get("lv") or 1) < target])
        return price

    def _cereal_spend(self, state, cfg, owned) -> float:
        """Cereal about to be used by soldiers; endless while a revive / recruit waits for it."""
        if self._wanted_cereal():
            return float("inf")
        on, target = self._leveling()
        if not on:
            return 0
        from nta_agent.execution.storage_relief import leveling_spend
        return leveling_spend(owned(), target, state.resources.exp_book, self._step(cfg))

    def act(self, actions: Actions) -> None:
        action = self._pending
        self._pending = None
        if action is None:
            return
        try:
            if action.kind == "construct":
                actions.add_build(self._city, action.build_id)
            else:
                actions.upgrade_build(action.build.index, uid=action.build.uid)
            self._streak = 0   # accepted: the queue was free after all
            if self._relief_why:
                self._relief_wait = self._now() + self.relief_every_s
                self._relief_last = {**self._relief_why, "at": self._now()}
                self.storage_status = None      # show it at the next look
                if self.on_event:
                    self.on_event("storage_relief", self._relief_why)
            self._relief_why = None
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            what = ({"kind": "construct", "build_id": action.build_id}
                    if action.kind == "construct"
                    else {"kind": "upgrade", "build_id": action.build.id,
                          "uid": action.build.uid})
            # A queue-busy / duplicate rejection means our state disagrees with the
            # server (issue #82): say so, and resync the buildings from the server.
            if ecode in ("500013", "500014", "500034"):
                if self.on_event:
                    self.on_event("build_rejected", {**what, "ecode": ecode})
                resync = getattr(actions, "resync_city_builds", None)
                if callable(resync):
                    try:
                        resync()
                    except Exception:
                        pass
            if ecode == "500013":
                # this building id is already queued (our queue view missed it): park it
                # alone and let the next tick try the next building — a free slot is not
                # wasted behind it.
                bid = what["build_id"]
                st = self._state_ref
                lvs = tuple(sorted(b.lv for b in getattr(st, "builds", []) if b.id == bid))
                self._inq[bid] = (lvs, self._now() + self.hold_s)
                return
            # Queue busy (full / already-queued) is GLOBAL, not this step's fault —
            # back off for the whole queue rather than blocking one id and churning
            # the rest against the same full queue.
            if any(q in str(e) for q in self.QUEUE_ECODES):
                # The server says busy while our queue looked free: ask again later and
                # later (x2 up to x8) instead of every ~2 min for as long as it stays full.
                self._cooldown = self.queue_cooldown * min(2 ** self._streak, 8)
                self._streak += 1
                if self._streak >= 2:   # asked twice, still full: wait for our view to change
                    self._hold = (self._qsig, self._now() + self.hold_s)
                return
            # Otherwise it's a per-step rejection (e.g. 500034 duplicate-not-maxed):
            # block just this step until the builds signature changes, and surface it.
            if action.kind == "construct":
                self._blocked.add(("construct", action.build_id))
            else:
                self._blocked.add((action.build.uid, action.up.level))
            # name the step so errors.jsonl says what was refused (#82)
            raise RuntimeError(f"{e} [{what['kind']} build_id={what['build_id']}]") from e


RICH_DETOUR_MIN = 5.0     # extra march accepted to take the cell nearer to rich land
RICH_FORECASTS = 8        # extra forecasts one choice may spend on that (~0.4 s each)


@dataclass
class OccupyCell:
    """Occupy a nearby resource cell the agent can win, spending stamina for loot.

    Discovers candidates around the main city (GetAreaInfo probe), predicts each
    with battle-A, and sends the strongest garrison army at the lowest-loss win.
    Discovery is throttled (it costs one request per probed cell).
    """
    name: str = "occupy_cell"
    radius: int = 2
    discover_every: int = 8   # ticks between discovery sweeps
    fail_cooldown: int = 8
    predictor: object = None
    use_sim: bool = False      # prefer the headless engine sim for the win verdict
    sim: object = None
    on_event: object = None    # optional on_event(kind, detail) to surface the plan
    profile: object = None     # Profile: group + occupy/loot policy (farming)
    config: object = None      # GameConfig for treasure model (lazy)
    _sim_off: bool = False     # sidecar checked and unavailable -> stop retrying
    threats_source: object = None  # callable -> enemy index set (P2 defense); wired in runner
    territory_source: object = None  # callable -> (owned_set, zone_centers) for bridging
    route_terrain: object = None     # callable -> routing.Terrain (march-time ranking)
    _route_cache: dict = field(default_factory=dict)
    locked_source: object = None   # callable -> army-uid set the ArmyComposer is arranging
    lessons_source: object = None  # callable -> active lessons (Inc 3 contextual recall)
    dig_source: object = None      # callable -> the dig's next cell or None (DigService)
    _heal_wanted_at: float = 0.0   # when the dig last said its group must go heal (0 = no)
    # Group strike (user 2026-12-21: "không biết hội quân để đánh"): a rich land (lv>=3) no
    # co-located part of the farm group can take but the WHOLE group can is taken the dig way —
    # wait for busy members, gather next to it, swap/heal the wounded, attack together.
    group_strike: bool = True
    group_strike_min_lv: int = 3
    cell_verdicts: dict = field(default_factory=dict)   # cell -> last forecast (dashboard)
    rich_steps: object = None          # () -> {cell: steps to rich land} (execution/outlook)
    last_pick: object = None           # (cell, when) of the last cell chosen (dashboard)
    group_strike_top: int = 2          # rich cells checked with the whole group per sweep
    group_strike_patience_s: float = 2700.0   # locked this long without attacking -> let go
    group_strike_cool_s: float = 1800.0       # a cell the whole group can't take is left this long
    group_state_path: object = None    # file keeping the group-strike lock across restarts
    _group_target_v: object = None     # (cell, locked_at)
    level_trip: object = None          # LevelTrip: one army home leveling, the rest strike
    _group_loaded: bool = False
    _group_lock: object = None         # uids the lock counts on (None = unknown)
    _stage_block: dict = field(default_factory=dict)  # gather cell -> retry-after (it was full)
    _group_skip: dict = field(default_factory=dict)  # cell -> (retry-after, uids that failed)
    _leveling_away: set = field(default_factory=set)  # group armies with pawns in the leveling queue
    cereal_hold_source: object = None  # callable -> cereal kept for a revive (a trip waits for the rest)
    full_group_wait_s: float = 2700.0      # leveling is held this long for a cell that needs all
    full_group_rest_s: float = 7200.0      # ...then goes on at least this long
    _full_want: object = None              # (cell, since): only the full group takes it cleanly
    _full_rest: dict = field(default_factory=dict)  # cell -> no new wait for it before
    _group_order: dict = field(default_factory=dict)  # cell -> army uids, the order that won it
    _group_eval: dict = field(default_factory=dict)  # (cell, roster, stages) -> (verdict, at)
    _group_stage: dict = field(default_factory=dict)  # cell -> where the group won it from
    ally_frontier_max: int = 40    # cells touching ally land probed per sweep (one request each)
    dig_hard_sink: object = None   # callable(cell): the dig group can't win it now
    dig_live_source: object = None  # callable -> bool: a dig is on (reserve its group)
    away_source: object = None      # callable -> uids stepping over to swap with a buffer
    buffer_source: object = None    # callable -> buffer army uids (never sent to occupy)
    spare_reserved_source: object = None  # callable -> spares being gathered/sorted
    contest_range: int = 1     # a winnable candidate within this of an enemy is contested
    _pending: object = None    # (armies_list, target_index)
    _rally: object = None       # (armies_to_move, city, for_target) — consolidate then attack
    _heal: object = None        # (army_move, node) — route a wounded army to heal first
    _balance: object = None     # [(army uid, cell, [(uid, uid) swaps])] — level the wear in place
    _balance_cell: int = 0
    _balance_block: dict = field(default_factory=dict)  # cell -> retry-after (a swap was refused)
    _cooldown: int = 0
    _state_ref: object = None  # stashed for act()'s formation optimization
    _land_ref: int = 0
    _cells: object = None      # CellMemory: what the server said about the frontier cells
    _protection: object = None   # Protection: land we may not attack yet
    _spending: Spending = field(default_factory=Spending)   # stamina of the cells we take
    _sim_fail: str = ""        # last reason the engine sim was skipped (diagnostic)
    chest_saving: object = None  # rich cells left for the next stamina refill (dashboard)
    poor_hold_path: object = None  # file: how long the poor cells have waited today
    _poor_hold: object = None      # PoorHold
    _can: dict = field(default_factory=dict)    # cell -> (our forecasts could take it, when)
    _stamina: int = 0          # stamina on hand this sweep (a chest only drops if it covers the cost)
    _main: int = 0             # main city index this sweep (distance picks the landAttr row)

    def _pred(self):
        if self.predictor is None:
            from nta_agent.execution.predictors.battle import BattlePredictor
            try:
                self.predictor = BattlePredictor.from_stats()
            except FileNotFoundError:
                self.predictor = BattlePredictor()
        return self.predictor

    def _sim_pred(self):
        """The headless-sim predictor if enabled and the sidecar is reachable."""
        if not self.use_sim or self._sim_off:
            return None
        if self.sim is None:
            from nta_agent.execution.predictors.sim_bridge import get_bridge
            from nta_agent.execution.predictors.sim_predictor import SimBattlePredictor
            if not get_bridge().available():
                self._sim_off = True
                return None
            self.sim = SimBattlePredictor()
        return self.sim

    @staticmethod
    def _dist(a: int, b: int, width: int = 600) -> int:
        return abs(a % width - b % width) + abs(a // width - b // width)

    def _plan_dist(self, plan) -> float:
        """March cost for a plan: from its (co-located) armies to the target — the routed
        march time in cells (engine formula, execution/routing) when the terrain is known,
        else the straight distance. Prefers a group already near the target over a far one
        that ties on loss, and a cell that is near in TIME over one near as the crow flies."""
        if not plan.armies:
            return 0
        start = int(plan.armies[0].get("index", 0) or 0)
        terrain = None
        if self.route_terrain is not None:
            try:
                terrain = self.route_terrain()
            except Exception:
                terrain = None
        if terrain is not None and terrain.main:
            from nta_agent.execution.routing import DEFAULT_SPEED
            from nta_agent.execution.routing import plan as route_plan
            key = (start, plan.target, terrain)
            hit = self._route_cache.get(key)
            if hit is None:
                _stops, secs = route_plan(start, plan.target, terrain, attack=True)
                hit = self._route_cache[key] = secs * DEFAULT_SPEED / 3600.0
                if len(self._route_cache) > 4096:
                    self._route_cache.clear()
            return hit
        return self._dist(start, plan.target)

    def _config(self):
        if self.config is None:
            from nta_agent.data.config import GameConfig
            try:
                self.config = GameConfig.load()
            except FileNotFoundError:
                self.config = False
        return self.config or None

    def _farm_select(self, cands, plans_for, predict, state):
        """Pick the target maximizing loot within the chest budget (profile)."""
        from nta_agent.execution.advisor import best_plan
        from nta_agent.execution.farming import plan_farm
        from nta_agent.execution.treasure_model import cell_loot, chest_budget
        cfg = self._config()
        if cfg is None:  # no treasure model -> fall back to safest win
            return best_plan(cands, plans_for, predict, distance=self._plan_dist)
        occ = self.profile.occupy
        picks = plan_farm(
            cands,
            lambda c: best_plan([c], plans_for, predict, distance=self._plan_dist),
            lambda c: cell_loot(c.land_id, cfg, dist=self._city_dist(c.index)),
            budget=chest_budget(state),
            max_loss=occ.get("max_loss", 0),
            min_reward_per_chest=(occ.get("loot") or {}).get("min_reward_per_chest", 0),
            max_march_ms=occ.get("max_march_ms", 0),
        )
        return picks[0].plan if picks else None

    def _label_lands(self, cands, owned, world=None) -> None:
        """Give each candidate its LAND id from the static world map: ``get_area`` never sends it,
        so every candidate carried land_id 0 and land value / chest value / stamina were all
        blind (live 2026-10-16: of 1172 octopus picks 562 were lv1 and only 6 were lv5)."""
        try:
            if world is None:
                from nta_agent.execution.worldmap import shared_world
                world = shared_world()
            if owned:
                # the map is picked from OUR cells every sweep (a new server / world brings a
                # different map: live 2026-10-16 maps_14 fits 278/278 owned, maps_15 only 241)
                # and used only when it explains (nearly) all of them
                if not world.detect(owned) or world.match_ratio(owned) < 0.9:
                    return
            elif not world.cells:
                return
            for c in cands:
                if not c.land_id:
                    lid = world.land_id(c.index)
                    if lid > 0:
                        c.land_id = lid
        except Exception:
            pass

    def _stamina_needs(self, cands) -> dict[int, int]:
        """Stamina each of these cells costs when it falls."""
        from nta_agent.execution.treasure_model import need_stamina
        cfg = self._config()
        return {} if cfg is None else {
            int(c.index): need_stamina(cfg, c.land_id, self._city_dist(c.index))
            for c in cands if c.land_id}

    def _stamina_left(self, state, coming) -> int:
        """Stamina on hand, less what the cells our armies are already on their way to will
        cost when they fall. A free match never runs out."""
        if state.unlimited_stamina:
            return 10 ** 6
        have = int(getattr(state.resources, "stamina", 0) or 0)
        return max(0, have - sum(self._stamina_needs(coming).values()))

    def _city_dist(self, idx: int) -> int:
        """Distance from the main city's 2x2 block (engine getToMapCellDis)."""
        m = int(self._main or 0)
        if not m:
            return 1
        return max(1, min(self._dist(idx, b) for b in (m, m + 1, m + 600, m + 601)))

    def _chest_pays(self, cand, cfg) -> bool:
        """A winnable level>=3 wild land whose chest the stamina on hand can pay for."""
        if cfg is None or not cand.land_id:
            return False
        try:
            from nta_agent.execution.treasure_model import need_stamina
            lv = int((cfg.table("land").get(int(cand.land_id)) or {}).get("lv", 0) or 0)
            need = need_stamina(cfg, cand.land_id, self._city_dist(cand.index))
        except Exception:
            return False
        return lv >= 3 and need > 0 and int(self._stamina or 0) >= need

    def _expansion_select(self, cands, plans_for, predict, mode, starts=None):
        """Pick the winnable target that best fits the expansion pattern.

        Respects the same max_loss cap as farming; ranks survivors by the
        preset's key (octopus: richest land; hybrid: then least exposure).

        ``starts``: cells where the armies that may be sent stand. They bound how near
        any plan for a cell can be, so equally good cells are tried nearest first and the
        search stops once no other cell can beat the pick. None = unknown: try them all.
        """
        from nta_agent.execution.advisor import Plan
        from nta_agent.execution.expansion import land_value, sort_key
        cfg = self._config()
        max_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0

        def head(c):
            # the preset key without its last part (the loss): known before any sim
            key = sort_key(mode, owned_neighbors=c.owned_neighbors,
                           land_value=land_value(cfg, c.land_id) if cfg else 0,
                           loss_percent=0.0)[:-1]
            if mode in ("octopus", "hybrid"):   # richness-driven modes: take the lands whose chest we can pay
                key = (0 if self._chest_pays(c, cfg) else 1,) + key
            return key

        # The loss only breaks ties inside one head, so simulate head by head (best
        # first) and stop at the first head with a winner: same pick, far fewer sims
        # (live 2026-12-22: ~880 sims, 5 min, for 147 cells of which the lv0/lv1 ones
        # could never be picked while a lv2 one was winnable).
        groups: dict = {}
        for c in cands:
            groups.setdefault(head(c), []).append(c)
        # Inside one head: lowest loss, then nearest, then discovery order. A cell can't be
        # nearer than the nearest army is to it, so walk the cells by that bound: with a
        # 0-loss win in hand every cell further away is settled without a sim (live
        # 2026-12-23: 308 sims, 181 s, for a pick the nearest cells already held).
        def bound(c):
            if not starts:
                return 0.0
            return min(self._plan_dist(Plan(armies=[{"index": i}], target=c.index, label="",
                                            prediction=None)) for i in starts)

        def attempt(c, reach=None, left=None):
            """This cell's best plan as ((loss, dist, size), plan), or None. ``reach`` caps
            the march, ``left`` ([n]) the forecasts."""
            # the nearest, then the smallest force first: the first clean one is this
            # cell's best plan (same order as advisor.best_plan)
            plans = sorted(((self._plan_dist(p), len(p.armies), k, p)
                            for k, p in enumerate(plans_for(c.index))),
                           key=lambda t: t[:3])
            mine = None
            for dist, size, _k, plan in plans:
                if reach is not None and dist > reach:
                    break
                if left is not None:
                    if left[0] <= 0:
                        break
                    left[0] -= 1
                pred = predict(plan)
                if pred is None or not pred.win or pred.loss_percent > max_loss:
                    continue
                if mine is None or (pred.loss_percent, dist, size) < mine[0]:
                    plan.prediction = pred
                    mine = ((pred.loss_percent, dist, size), plan)
                if pred.loss_percent <= 0:
                    break
            return mine

        self._toward = None
        for key in sorted(groups):
            best = None                       # ((loss, dist, discovery order), plan)
            walk = sorted((bound(c), n, c) for n, c in enumerate(groups[key]))
            tried = {}                        # discovery order -> what its forecasts said
            for low, n, c in walk:
                if best is not None and best[0][0] <= 0 and low > best[0][1]:
                    break
                mine = tried[n] = attempt(c)
                if mine is not None:
                    rank = (mine[0][0], mine[0][1], n)
                    if best is None or rank < best[0]:
                        best = (rank, mine[1])
            if best is not None:
                if mode in ("octopus", "hybrid"):
                    return self._toward_rich(best, walk, tried, attempt)
                return best[1]
        return None

    def _toward_rich(self, best, walk, tried, attempt):
        """Of cells just as good (same head, same loss), take the one on the way to rich
        land instead of simply the nearest: always taking the nearest kept the front
        rolling wherever it already was (user 2026-12-23). It may cost ``RICH_DETOUR_MIN``
        more minutes of march and ``RICH_FORECASTS`` more forecasts, never more."""
        (loss, dist, _n), plan = best
        try:
            steps = self.rich_steps() if self.rich_steps is not None else {}
        except Exception:
            steps = {}
        if not steps:
            return plan
        from nta_agent.execution.routing import DEFAULT_SPEED
        far = 10 ** 6
        have = steps.get(int(plan.target), far)
        reach = dist + RICH_DETOUR_MIN * DEFAULT_SPEED / 60.0
        left = [RICH_FORECASTS]
        pick = plan
        for n, _low, k, c in sorted((steps.get(int(c.index), far), low, k, c) for low, k, c in walk
                                    if low <= reach and steps.get(int(c.index), far) < have):
            if k not in tried and left[0] <= 0:
                continue
            mine = tried[k] if k in tried else attempt(c, reach, left)
            if mine is not None and mine[0][0] <= loss and mine[0][1] <= reach:
                pick, have = mine[1], n
                break
        was = steps.get(int(plan.target))
        self._toward = {"steps": have if have < far else None, "nearest_steps": was,
                        "nearest": int(plan.target), "forecasts": RICH_FORECASTS - left[0]}
        return pick

    @staticmethod
    def _taken_cells(actions, state) -> set[int]:
        """Cells our armies are heading to (any leg) or fighting on. The router alone knows
        only routes with stops still ahead: the last leg, a direct march and the battle
        itself were invisible, so a second army was sent to 62 of 188 cells in 12 h, and
        siege army CT only ever "won" against guardians another army had half killed (live
        2026-12-23). Asked from the server, so it also holds right after a restart."""
        taken: set[int] = set()
        router = getattr(actions, "router", None)
        if router is not None:
            try:
                taken |= {int(c) for c in router.claimed_dests()}
            except Exception:
                pass
        me = str(getattr(getattr(state, "user", None), "uid", "") or "")
        try:
            marches = (actions.get_marches() or {}).get("list") or []
        except Exception:                 # what the server pushed is nearly as good
            marches = list((getattr(state, "world_marches", None) or {}).values())
        taken |= {int(m.get("targetIndex", -1)) for m in marches
                  if me and isinstance(m, dict) and str(m.get("owner", "")) == me}
        try:
            taken |= {int(a.get("index", 0) or 0) for a in actions.get_player_armys()
                      if int(a.get("state", 0) or 0) == 2}
        except Exception:
            pass
        return taken

    @staticmethod
    def _idle_cells(actions, excluded) -> set[int] | None:
        """Where the armies that may attack now stand; None when that is unknown."""
        from nta_agent.execution.army_health import is_idle
        try:
            return {int(a.get("index", 0) or 0) for a in actions.get_player_armys()
                    if is_idle(a) and a.get("pawns")
                    and str(a.get("uid")) not in excluded} or None
        except Exception:
            return None

    def _select_idle(self, actions, i, locked):
        """Idle, unlocked armies that can attack cell ``i``. Returns [] when the cell
        already has enough/max of our armies — HD_GetSelectArmys then rejects with a
        benign ecode (500037 area-full / 500081 enough-advancing / 500080 in-training);
        a single such candidate must NOT abort the whole occupy sweep, so we skip it."""
        from nta_agent.execution.army_health import is_idle
        try:
            sel = actions.select_armies(i)
        except Exception as e:
            ec = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            if ec in ("500037", "500081", "500080"):
                return []
            raise
        return [a for a in sel
                if is_idle(a) and not a.get("drillPawns") and not a.get("curingPawns")
                and str(a.get("uid")) not in locked]

    def _recall_order(self, cand, default):
        """Inc 3 contextual recall: if an active lesson's trigger matches this cell's
        guardian monster ids and prescribes an attack order, use it here (overriding
        the global occupy.policy.order). Falls back to ``default`` otherwise."""
        if self.lessons_source is None or cand is None or not getattr(cand, "defenders", None):
            return default
        try:
            lessons = self.lessons_source() or []
        except Exception:
            return default
        if not lessons:
            return default
        from nta_agent.brain.lessons import match_lessons
        ids = [int(p.get("id")) for p in cand.defenders if p.get("id")]
        for lz in match_lessons(lessons, {"kind": "battle_loss", "monster_ids": ids}):
            order = ((((lz.resolution or {}).get("lever_edits") or {}).get("occupy") or {})
                     .get("policy") or {}).get("order")
            if order in ("tank_first", "dps_first", "auto"):
                if self.on_event:
                    self.on_event("lesson_recall", {"cell": cand.index, "order": order,
                                                    "lesson": lz.id, "monster_ids": ids})
                return order
        return default

    def _protected(self):
        if self._protection is None:
            from nta_agent.execution.protection import Protection
            self._protection = Protection()
        return self._protection

    def _note_verdict(self, cell, *, why, loss=None, monster=None, until=None):
        """Remember the best forecast of this sweep for a cell, for the dashboard only
        ("why was this cell left alone"). Nothing in the rule reads it back."""
        import time as _time
        cell, now = int(cell), _time.time()
        old = self.cell_verdicts.get(cell)
        rank = (why != "win", 1e9 if loss is None else loss)
        if (old is not None and now - old["at"] < 60 and why not in ("avoid", "taken", "save", "rich_first", "protected")
                and (old["why"] != "win", 1e9 if old.get("loss") is None else old["loss"]) <= rank):
            return
        row = {"why": why, "at": now}
        if loss is not None:
            row["loss"] = loss
        if monster is not None:
            row["monster"] = monster
        if until is not None:
            row["until"] = until
        self.cell_verdicts[cell] = row

    def _defensive_select(self, cands, plans_for, predict, enemy):
        """P2: when an enemy is contesting a border cell, claim the winnable cell
        nearest the enemy to wall it off (deny the silent creep). Returns a plan or
        None if nothing is contested/winnable within ``occupy.max_loss`` (the same
        cap farming/expansion honour — defending is no excuse to lose troops)."""
        from nta_agent.execution.advisor import best_plan
        max_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0
        w = 600
        epos = [(e % w, e // w) for e in enemy]
        if not epos:
            return None
        best = None
        best_key = None
        for c in cands:
            cx, cy = c.index % w, c.index // w
            edist = min(abs(cx - ex) + abs(cy - ey) for ex, ey in epos)
            if edist > self.contest_range:
                continue  # not contested by an enemy
            plan = best_plan([c], plans_for, predict, distance=self._plan_dist)
            if (plan is None or not plan.prediction.win
                    or plan.prediction.loss_percent > max_loss):
                continue
            key = (edist, plan.prediction.loss_percent)  # closest-to-enemy, then safest
            if best_key is None or key < best_key:
                best_key = key
                best = plan
        return best

    @staticmethod
    def _is_buffer_army(army) -> bool:
        """An agent-managed leveling buffer ("Nâng Cấp N") — never sent to occupy."""
        return str((army or {}).get("name", "")).startswith("Nâng Cấp")

    @staticmethod
    def _rally_pool(allarmies, grp, excluded) -> list:
        """Idle armies of the group the rally may call home (never an excluded one)."""
        from nta_agent.execution.army_health import is_idle
        return [a for a in allarmies
                if is_idle(a) and (a.get("pawns"))
                and not a.get("drillPawns") and not a.get("curingPawns")
                and (not grp or str(a.get("uid")) in grp)
                and str(a.get("uid")) not in excluded]

    def _away_uids(self) -> set[str]:
        """Armies away from the farm right now: stepping over to swap with a buffer, or
        home on a leveling trip (the rest of the group carries on without them)."""
        out: set[str] = set(getattr(self, "_leveling_away", ()) or ())
        if self.level_trip is not None:
            out |= self.level_trip.uids()
        if self.away_source is None:
            return out
        try:
            return out | {str(u) for u in (self.away_source() or ())}
        except Exception:
            return out

    def _dig_reserved(self) -> set[str]:
        """The dig group while a confirmed dig is on (active OR waiting) — farming
        and expansion must leave it alone so it stays together for the dig."""
        if self.dig_live_source is None:
            return set()
        try:
            live = bool(self.dig_live_source())
        except Exception:
            live = False
        return self._dig_group() if live else set()

    def _dig_group(self) -> set[str]:
        if self.profile is None:
            return set()
        try:
            from nta_agent.execution.profile import active_formation
            return {str(x) for x in (active_formation(self.profile).get("group") or [])}
        except Exception:
            return set()

    def _dig_select(self, cands, plans_for, predict, cell, all_armies=None, busy_pawns=(),
                    expected=None):
        """Dig: attack only the planned next cell (DigService), only with the dig
        group (the active formation = farm group), within ``occupy.max_loss``.

        The group digs TOGETHER: with ``all_armies`` known, a member that is busy
        (marching/healing/…) means 'wait', and an idle group scattered over
        several cells is first gathered on an owned cell next to the target
        (returns ``"gather"``, the move is in ``self._rally``). Only the whole
        group, assembled, can call a cell hard (``dig_hard_sink``) — a lone army
        losing proves nothing (live 2026-09-25: that re-routed the dig every
        minute). ``expected``: the armies this cell was picked for — one that is away but
        not among them is not waited for."""
        from nta_agent.execution.advisor import best_plan
        from nta_agent.execution.army_health import is_idle
        cand = next((c for c in cands if c.index == cell), None)
        if cand is None:
            return None
        grp = self._dig_group()
        away_now = self._away_uids()  # stepping over to swap with a buffer
        members = [a for a in (all_armies or [])
                   if str(a.get("uid")) in grp and (a.get("pawns") or [])
                   and str(a.get("uid")) not in away_now]
        someone_away = bool(grp & away_now & (expected if expected is not None else grp))
        busy_pawns = {str(u) for u in (busy_pawns or ())}

        def busy(a) -> bool:  # marching/fighting, recruiting, reviving or leveling
            return (not is_idle(a) or bool(a.get("drillPawns")) or bool(a.get("curingPawns"))
                    or any(str(p.get("uid")) in busy_pawns for p in (a.get("pawns") or [])))
        if grp and members:
            if any(busy(a) for a in members):
                return None  # part of the group is busy: wait for it
            spots = {int(a.get("index", 0) or 0) for a in members}
            stage = None
            if len(spots) > 1 or self._group_stage.get(int(cell), min(spots)) not in spots:
                stage = self._dig_stage(cell, members, all_armies)
            if stage is not None and spots != {stage}:
                away = [a for a in members if int(a.get("index", 0) or 0) != stage]
                self._rally = (away, stage, cell)
                self._pending = None
                if self.on_event:
                    self.on_event("dig_gather", {
                        "to": stage, "to_xy": [stage % 600, stage // 600], "cell": cell,
                        "armies": [a.get("name") or a.get("uid") for a in away]})
                return "gather"
        plans = [p for p in plans_for(cell)
                 if not grp or all(str(a.get("uid")) in grp for a in p.armies)]
        if not plans:
            return None
        whole = bool(grp and members) and any(
            {str(a.get("uid")) for a in p.armies} >= {str(a.get("uid")) for a in members}
            for p in plans)
        if grp and members and not whole:
            return None  # the assembled group isn't selectable for this cell yet
        max_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0
        # the order this cell was chosen with, whatever order the armies are listed in now
        won = self._group_order.get(int(cell))
        by_uid = {str(a.get("uid")): a for a in max((p.armies for p in plans), key=len)}
        if won and set(won) == set(by_uid) and not any(
                tuple(str(a.get("uid")) for a in p.armies) == won for p in plans):
            from nta_agent.execution.advisor import Plan
            plans = [Plan(armies=[by_uid[u] for u in won], target=cell, label="chosen",
                          prediction=None), *plans]
        plan = best_plan([cand], lambda _i: plans, predict, distance=self._plan_dist)
        if someone_away and (plan is None or plan.prediction.loss_percent > max_loss):
            return None  # the rest can't take it cleanly: wait for the swapper (no 'hard')
        if plan is None or plan.prediction.loss_percent > max_loss:
            # Wounded now but clean at full hp -> it's a heal case: HealRouting sends
            # the group to the nearest fort/city and the dig resumes after. Only a
            # cell the group can't take even healed is hard (route around it).
            from nta_agent.execution.advisor import Plan
            from nta_agent.execution.occupy_planner import full_hp_pawns
            healed = [Plan(armies=[{**a, "pawns": full_hp_pawns(a.get("pawns") or [])}
                                   for a in p.armies],
                           target=cell, label=p.label, prediction=None) for p in plans]
            fresh = best_plan([cand], lambda _i: healed, predict, distance=self._plan_dist)
            if fresh is not None and fresh.prediction.loss_percent <= max_loss:
                # before a trip home: swap the pawns that lost the most hp with healthy
                # same-type ones (the player's way) — keep digging if the sim then calls it clean
                if self._balance_try(plans, predict, cell, max_loss):
                    self._heal_wanted_at = 0.0
                    return "balance"
                import time as _time
                self._heal_wanted_at = _time.time()
                if self.on_event:
                    self.on_event("dig_heal_wait", {"cell": cell, "xy": [cell % 600, cell // 600]})
                return None
            if fresh is not None:     # won, but with losses: try more line-ups before giving up
                again = self._other_lineup(cand, list(by_uid.values()), predict, max_loss)
                if again is not None:
                    return again
            if self.dig_hard_sink is not None:
                self.dig_hard_sink(cell)
            return None
        self._heal_wanted_at = 0.0   # healthy enough to dig on: no trip home
        return plan

    def _other_lineup(self, cand, armies, predict, max_loss):
        """A clean line-up of the whole group the usual orders don't offer, or None."""
        from nta_agent.execution.advisor import Plan
        from nta_agent.execution.order_strategies import lineup_orders
        order = "auto"
        if self.profile is not None:
            order = (self.profile.occupy.get("policy") or {}).get("order") or "auto"
        cell = int(cand.index)
        for label, line in lineup_orders(armies, self._recall_order(cand, order)):
            p = Plan(armies=line, target=cell, label=label, prediction=None)
            p.prediction = predict(p)
            if (p.prediction is not None and p.prediction.win
                    and p.prediction.loss_percent <= max_loss):
                self._group_order[cell] = tuple(str(a.get("uid")) for a in line)
                self._heal_wanted_at = 0.0
                return p
        return None

    def _keep_rich(self, cands, state) -> set[int]:
        """Cells to leave alone for the stamina's sake (``chest_reserve``): rich ones until
        it is back, poor ones while the rich can use all of it. None in a free match, where
        chests never cost stamina."""
        import time as _time

        from nta_agent.execution.chest_reserve import (
            RICH_LV,
            PoorHold,
            keep_for_refill,
            rich_need,
        )
        from nta_agent.execution.expansion import land_resource, land_value
        from nta_agent.execution.treasure_model import need_stamina
        cfg, now = self._config(), _time.time()
        if cfg is None or state.unlimited_stamina:
            self.chest_saving = None
            return set()
        rows, poor = [], []
        for c in cands:
            lv = self._land_lv(c)
            dist = self._city_dist(c.index)
            if lv < RICH_LV:
                need = need_stamina(cfg, c.land_id, dist) if lv else 0
                if need:
                    poor.append((int(c.index), need))
                continue
            can, at = self._can.get(int(c.index), (True, 0.0))
            rows.append({"index": int(c.index), "lv": lv, "dist": dist,
                         "need": need_stamina(cfg, c.land_id, dist),
                         "value": land_value(cfg, c.land_id),
                         "res": land_resource(cfg, c.land_id),
                         "beatable": can or now - at > 86400})
        kept, info = keep_for_refill(rows, self._stamina)
        need = rich_need(rows, self._stamina)
        wait = {i for i, n in poor if need > 0 and self._stamina - need < n}
        if self._poor_hold is None:
            self._poor_hold = PoorHold(self.poor_hold_path)
        left = self._poor_hold.ask(bool(wait), now)
        if not left:
            wait = set()
        was = bool((self.chest_saving or {}).get("cells"))
        waited = bool((self.chest_saving or {}).get("poor"))
        self.chest_saving = {**info, "at": now, "poor": len(wait), "poor_left_s": int(left),
                             "rich_need": need}
        if wait and not waited and self.on_event:
            self.on_event("poor_wait", {"cells": len(wait), "stamina": self._stamina,
                                        "need": need})
        for i in wait:
            self._note_verdict(i, why="rich_first")
        if kept and not was and self.on_event:
            self.on_event("rich_kept", info)
        for i in kept:
            self._note_verdict(i, why="save")
        return kept | wait

    def _land_lv(self, cand) -> int:
        cfg = self._config()
        if cfg is None or not getattr(cand, "land_id", 0):
            return 0
        try:
            return int((cfg.table("land").get(int(cand.land_id)) or {}).get("lv", 0) or 0)
        except Exception:
            return 0

    def _group_members(self, all_armies, excluded) -> list:
        grp = self._dig_group()
        return [a for a in (all_armies or []) if str(a.get("uid")) in grp
                and (a.get("pawns") or []) and str(a.get("uid")) not in excluded]

    def _whole_group_wins(self, cand, members, predict, max_loss, all_armies=None) -> bool:
        """The whole group, healed and standing together, takes ``cand`` within max_loss.

        Judged from each cell it could gather on, and the one that works is kept for the
        gathering: the side it enters from decides who is hit first (live 2026-12-30: a lv5
        cell clean from the west was gathered for in the north, where it costs 2.2%, so
        five armies walked 20 minutes and gave up)."""
        import time as _time

        from nta_agent.execution.advisor import Plan
        from nta_agent.execution.occupy_planner import full_hp_pawns
        from nta_agent.execution.order_strategies import colocated_orders, lineup_orders
        roster = tuple(sorted((str(a.get("uid")), len(a.get("pawns") or [])) for a in members))
        cell = int(cand.index)
        spots = {int(a.get("index", 0) or 0) for a in members}
        stages = self._stages(cell, members, all_armies)
        if len(spots) == 1:                   # together already: from right here first
            stages = [*spots, *(s for s in stages if s not in spots)]
        stages = stages or [self._dig_stage(cell, members, all_armies)]
        key = (cell, roster, tuple(sorted(stages)))
        hit = self._group_eval.get(key)
        if hit is not None and _time.time() - hit[1] < 1800:
            return hit[0]
        fit = [{**a, "pawns": full_hp_pawns(a.get("pawns") or [])} for a in members]
        order = "auto"
        if self.profile is not None:
            order = (self.profile.occupy.get("policy") or {}).get("order") or "auto"
        # the order the attack itself will use (a lesson for these guardians can force one):
        # judged with every order, (276,582) looked clean and then wasn't (live 2026-12-21)
        order = self._recall_order(cand, order)
        ok = wins = False

        def clean(label, armies) -> bool:
            nonlocal wins
            try:
                pr = predict(Plan(armies=armies, target=int(cand.index), label=label,
                                  prediction=None))
            except Exception:
                pr = None
            if pr is None or not pr.win:
                return False
            wins = True
            if pr.loss_percent > max_loss:
                return False
            self._group_order[cell] = tuple(str(a.get("uid")) for a in armies)
            self._group_stage[cell] = int(armies[0]["index"])
            return True
        self._group_stage.pop(cell, None)
        # the usual orders from every side, then (taken, but with losses) other line-ups
        for orders in (colocated_orders, lineup_orders):
            for stage in stages:
                healed = [{**a, "index": stage} for a in fit]
                ok = any(clean(label, armies) for label, armies in orders(healed, order)
                         if len(armies) >= len(members))
                if ok or not wins:       # lost outright: another side does not turn that
                    break
            if ok or not wins:
                break
        self._group_eval[key] = (ok, _time.time())
        return ok

    def _group_strike(self, cands, plans_for, predict, actions, state, excluded):
        """One step of the group strike. Returns a Plan (attack now), "gather"/"balance"
        (the move is set up), "wait" (the group is kept for its target) or None (no target:
        farm as usual)."""
        import time as _time

        from nta_agent.execution.advisor import best_plan
        from nta_agent.execution.army_health import leveling_pawn_uids
        now = _time.time()
        by_index = {int(c.index): c for c in cands}
        max_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0

        def say(kind, cell, **kw):
            if self.on_event:
                self.on_event(kind, {"cell": cell, "xy": [cell % 600, cell // 600], **kw})

        try:
            all_armies = actions.get_player_armys()
        except Exception:
            all_armies = []
        # A member with a pawn in the leveling queue can't move for as long as the queue
        # runs: it is away like an army on a trip, and the others strike without it
        # (live 2026-12-22: Đội 4 leveled at home after its trip, the strike locked a lv5
        # cell with it and the four others stood idle for 35 min).
        lv_pawns = {str(u) for u in leveling_pawn_uids(state)}
        grp = self._dig_group()
        self._leveling_away = {str(a.get("uid")) for a in all_armies
                               if str(a.get("uid")) in grp
                               and any(str(p.get("uid")) in lv_pawns
                                       for p in a.get("pawns") or [])}
        # Only an army the lock counts on matters: Đội 2 leveling at home for 80 min made
        # every sweep drop and re-take the very same lock (live 2026-12-23).
        if (self._group_target is not None and self._leveling_away
                and (self._group_lock is None or self._leveling_away & self._group_lock)):
            cell, _at = self._group_target
            self._group_target = None           # re-pick with the armies at hand
            say("group_strike_drop", cell, why="một đội đang nâng cấp")
        if self._group_target is not None:
            cell, at = self._group_target
            if cell not in by_index:            # ours now (or no longer attackable)
                self._group_target = None
                say("group_strike_done", cell)
            elif now - at > self.group_strike_patience_s:
                self._group_target = None
                self._group_skip[cell] = (now + self.group_strike_cool_s, None)
                say("group_strike_drop", cell, why="chờ nhóm quá lâu")
        members = self._group_members(all_armies, set(excluded) | self._leveling_away)
        # Between two strikes one army may go home to level (one trip at a time). The
        # others carry on: ``members`` leaves out the army on a trip, so the group strike
        # only locks what the armies at hand can take (user 2026-12-21).
        if self._full_want is not None and self._full_want[0] not in by_index:
            self._end_full_wait("ô không còn đánh được")
        if (self._group_target is None and self.level_trip is not None
                and not self.leveling_hold()       # a cell waits for everyone
                and self.level_trip.active() is None
                and self._start_level_trip(members, state, actions)):
            return None
        if len(members) < 2:
            self._group_target = None
            return None
        here = frozenset(str(a.get("uid")) for a in members)

        def set_aside(index) -> bool:
            """Not again for a while, unless an army is here that wasn't when it failed."""
            until, failed = self._group_skip.get(int(index), (0, None))
            return until > now and (failed is None or here <= failed)
        if self._group_target is None:
            rich = [c for c in cands if self._land_lv(c) >= self.group_strike_min_lv
                    and not set_aside(c.index)]
            cfg = self._config()
            from nta_agent.execution.expansion import land_value
            rich.sort(key=lambda c: (-(land_value(cfg, c.land_id) if cfg else 0),
                                     self._city_dist(c.index)))
            checked, part_ok, lost = 0, 0, []
            for c in rich:
                part = best_plan([c], plans_for, predict, distance=self._plan_dist)
                if part is not None and part.prediction.win \
                        and part.prediction.loss_percent <= max_loss:
                    part_ok += 1
                    continue                   # a part of the group can: plain expansion takes it
                if checked >= self.group_strike_top:
                    break
                checked += 1
                if self._whole_group_wins(c, members, predict, max_loss, all_armies):
                    self._group_lock = {str(a.get("uid")) for a in members}
                    self._group_target = (int(c.index), now)
                    self._full_want = None
                    say("group_strike", int(c.index), lv=self._land_lv(c),
                        armies=[a.get("name") or a.get("uid") for a in members])
                    break
                lost.append([int(c.index) % 600, int(c.index) // 600])
                # not even the whole group: set it aside so the next sweep looks further down
                # the list (live 2026-12-21: the two lv5 lands were re-checked every sweep and
                # the twelve lv3 ones never)
                self._group_skip[int(c.index)] = (now + self.group_strike_cool_s, here)
                if self._full_want is None and self._full_rest.get(int(c.index), 0) <= now:
                    away = [a for a in all_armies if str(a.get("uid")) in grp - here
                            and (a.get("pawns") or []) and self._leveling_or_trip(a)]
                    if away and self._whole_group_wins(c, members + away, predict, max_loss,
                                                       all_armies):
                        self._full_want = (int(c.index), now)
                        say("full_group_wait", int(c.index), lv=self._land_lv(c),
                            armies=[a.get("name") or a.get("uid") for a in away],
                            minutes=round(self.full_group_wait_s / 60))
            if self._group_target is None:
                # why nothing was picked — once per change or every 15 min (not every sweep)
                lv = {}
                for c in cands:
                    k = self._land_lv(c)
                    lv[k] = lv.get(k, 0) + 1
                info = {"cands": len(cands), "by_lv": {str(k): v for k, v in sorted(lv.items())},
                        "rich": len(rich), "part_ok": part_ok, "whole_lost_xy": lost,
                        "members": len(members)}
                last = getattr(self, "_group_scan_last", (None, 0.0))
                if self.on_event and (info != last[0] or now - last[1] > 900):
                    self._group_scan_last = (info, now)
                    self.on_event("group_strike_scan", info)
                return None
        cell = self._group_target[0]
        hard = []
        sink, self.dig_hard_sink = self.dig_hard_sink, hard.append
        try:
            res = self._dig_select(cands, plans_for, predict, cell, all_armies=all_armies,
                                   busy_pawns=leveling_pawn_uids(state),
                                   expected=self._group_lock)
        finally:
            self.dig_hard_sink = sink
        if hard:                               # the assembled group still can't: leave it
            self._group_target = None
            self._group_skip[cell] = (now + self.group_strike_cool_s, here)
            say("group_strike_drop", cell, why="cả nhóm vẫn không đánh sạch được")
            return None
        return "wait" if res is None else res

    def _spendable_cereal(self, state) -> int:
        have = int(state.resources.cereal or 0)
        if self.cereal_hold_source is not None:   # a revive comes first
            try:
                have -= int(self.cereal_hold_source() or 0)
            except Exception:
                pass
        return max(have, 0)

    def _leveling_or_trip(self, army) -> bool:
        uid = str(army.get("uid"))
        return uid in self._leveling_away or (
            self.level_trip is not None and uid in self.level_trip.uids())

    def _end_full_wait(self, why) -> None:
        cell, _at = self._full_want
        self._full_want = None
        if self.on_event:
            self.on_event("full_group_wait_end", {
                "cell": cell, "xy": [cell % 600, cell // 600], "why": why})

    def leveling_hold(self) -> set:
        """Armies that get no NEW pawn into the leveling queue now: the ones a strike is
        gathering, or the whole group while a cell waits for all of it. What is already
        queued finishes. Bounded, so one cell never stops leveling for good."""
        import time as _time
        now = _time.time()
        if self._group_target is not None:
            if now - self._group_target[1] > self.group_strike_patience_s:
                return set()               # overdue: the next sweep lets it go
            return set(self._group_lock or self._dig_group())
        if self._full_want is None:
            return set()
        cell, at = self._full_want
        if now - at > self.full_group_wait_s:
            self._full_rest[cell] = now + self.full_group_rest_s
            self._end_full_wait("đã chờ quá lâu")
            return set()
        return set(self._dig_group())

    def _start_level_trip(self, members, state, actions) -> bool:
        """Between two group strikes: send the farm army with the most under-target
        pawns home to level them (as many as the books allow), when the stay is worth
        the march (LevelTrip)."""
        from nta_agent.execution.army_health import leveling_wait_s
        from nta_agent.execution.level_trip import leveling_target, march_home_s
        target, grp = leveling_target(self.profile)
        if not target:
            return False
        cfg = self._config()
        try:
            rows = cfg.table("pawnAttr") if cfg else {}
        except Exception:
            rows = {}
        main = actions.main_city_index()
        cand = [a for a in members if str(a.get("uid")) in grp]
        prop = self.level_trip.propose(cand, target, rows, state.resources.exp_book,
                                       lambda a: march_home_s(actions, a, main),
                                       cereal=self._spendable_cereal(state),
                                       queue_s=leveling_wait_s(state))
        if prop is None:
            return False
        army, pawns, stay, march = prop
        self.level_trip.start(army["uid"], len(pawns), march, stay)
        try:
            actions.move_cell_army([{"uid": str(army["uid"]),
                                     "index": int(army.get("index", 0) or 0)}], main)
        except Exception:
            pass                        # the leveling rule sends it again
        if self.on_event:
            self.on_event("level_trip", {"army": army.get("name") or army["uid"],
                                         "pawns": len(pawns), "stay_min": round(stay / 60, 1),
                                         "march_min": round(march / 60, 1)})
        return True

    def dig_heal_wanted(self, ttl: float = 300.0) -> bool:
        """True while the dig has said its group can't take the next cell until it heals.
        Only then may HealRouting send dig-group armies home — a wound the sim still
        calls clean must not cost the dig a ~30 min trip (live 2026-10-16)."""
        import time as _time
        return bool(self._heal_wanted_at) and _time.time() - self._heal_wanted_at < ttl

    def _balance_try(self, plans, predict, cell: int, max_loss: float) -> bool:
        """Find the fewest wounded<->healthy pawn swaps after which the group wins ``cell``
        within ``max_loss``; remember them in ``self._balance`` (applied by ``act``)."""
        import time as _time

        from nta_agent.execution.advisor import Plan
        from nta_agent.execution.balance import apply_swaps, balance_swaps
        if self._balance_block.get(cell, 0) > _time.time():
            return False
        for p in plans:
            per = [balance_swaps(a.get("pawns") or []) for a in p.armies]
            kmax = max((len(x) for x in per), default=0)
            for k in range(1, kmax + 1):
                chosen = [x[min(k, len(x)) - 1] if x else [] for x in per]
                armies = [{**a, "pawns": apply_swaps(a.get("pawns") or [], sw)} if sw else a
                          for a, sw in zip(p.armies, chosen)]
                try:
                    pred = predict(Plan(armies=armies, target=cell, label=p.label, prediction=None))
                except Exception:
                    return False
                if pred is not None and pred.win and pred.loss_percent <= max_loss:
                    self._balance = [(str(a.get("uid")), int(a.get("index", 0) or 0), sw)
                                     for a, sw in zip(p.armies, chosen) if sw]
                    self._balance_cell = cell
                    self._pending = None
                    if self.on_event:
                        self.on_event("dig_balance", {
                            "cell": cell, "xy": [cell % 600, cell // 600],
                            "armies": [b[0] for b in self._balance],
                            "pairs": sum(len(b[2]) for b in self._balance)})
                    return True
        return False

    @property
    def _group_target(self):
        """The rich cell the whole farm group is gathering for, (cell, locked_at). Kept on
        disk: a restart used to drop it and the group was gathered again from scratch."""
        if not self._group_loaded:
            self._group_loaded = True
            if self.group_state_path is not None:
                try:
                    import json
                    v = json.loads(Path(self.group_state_path).read_text(encoding="utf-8"))
                    if v:
                        self._group_target_v = (int(v[0]), float(v[1]))
                        if len(v) > 2 and v[2]:
                            self._group_lock = {str(u) for u in v[2]}
                        if len(v) > 3 and v[3] is not None:
                            self._group_stage[int(v[0])] = int(v[3])
                except Exception:
                    pass
        return self._group_target_v

    @_group_target.setter
    def _group_target(self, value):
        self._group_loaded = True
        self._group_target_v = value
        if value is None:
            self._group_lock = None
        if self.group_state_path is not None:
            try:
                import json
                Path(self.group_state_path).write_text(
                    json.dumps([*value, sorted(self._group_lock or ()),
                                self._group_stage.get(int(value[0]))] if value else None),
                    encoding="utf-8")
            except Exception:
                pass

    @staticmethod
    def _from_launch(armies, target: int, actions):
        """The armies as they will stand when the attack leg leaves: each group (armies on
        one cell travel together) moved to its route's last stop, and healed to full when
        the route stops in the city or at a fort (instant heal there). The forecast reads
        the entry side and the hp from there — the state the battle will really see."""
        router = getattr(actions, "router", None)
        if router is None or not hasattr(router, "launch_cell"):
            return armies
        speeds: dict[int, int] = {}
        for a in armies:
            i = int(a.get("index", 0) or 0)
            sp = int(a.get("march_speed", 0) or 0) or 0
            if sp:
                speeds[i] = min(speeds.get(i, sp), sp)
        from nta_agent.execution.occupy_planner import full_hp_pawns
        launch: dict[int, int] = {}
        heals: dict[int, bool] = {}
        out = []
        for a in armies:
            i = int(a.get("index", 0) or 0)
            if i not in launch:
                kw = {"speed": speeds[i]} if i in speeds else {}
                try:
                    launch[i] = int(router.launch_cell(i, int(target), attack=True, **kw))
                except Exception:
                    launch[i] = i
                try:
                    heals[i] = bool(hasattr(router, "heals_on_way")
                                    and router.heals_on_way(i, int(target), attack=True, **kw))
                except Exception:
                    heals[i] = False
            b = a if launch[i] == i else {**a, "index": launch[i]}
            if heals[i]:
                b = {**b, "pawns": full_hp_pawns(b.get("pawns") or [])}
            out.append(b)
        return out

    def _dig_stage(self, cell: int, members, all_armies=None) -> int:
        """Where to gather the dig group: the cell a group strike was judged from, else the
        nearest of ``_stages``, else where most of them stand."""
        idxs = [int(a.get("index", 0) or 0) for a in members]
        stages = self._stages(cell, members, all_armies)
        want = self._group_stage.get(int(cell))
        if want is not None and (want in stages or want in idxs):
            return want
        if stages:
            return stages[0]
        from collections import Counter
        return Counter(idxs).most_common(1)[0][0]

    def _stages(self, cell: int, members, all_armies=None) -> list[int]:
        """The owned 4-neighbours of ``cell`` the group can gather on and attack from,
        nearest to the members first.

        A cell holds at most 5 armies, those on their way there included (engine
        isAreaFullArmyAndAddTimesByMove -> 500081). A neighbour other armies already
        fill, or one the server just refused, is not a gathering place (live
        2026-12-21: a farm army marched onto the stage and the last two of the group
        were refused 12 minutes in a row)."""
        import time as _time
        owned = set()
        if self.territory_source is not None:
            try:
                owned = set(self.territory_source()[0])
            except Exception:
                owned = set()
        x, y = cell % 600, cell // 600
        nbrs = [ny * 600 + nx for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1))
                if 0 <= nx < 600 and 0 <= ny < 600 and ny * 600 + nx in owned]
        idxs = [int(a.get("index", 0) or 0) for a in members]
        now = _time.time()
        mine = {str(a.get("uid")) for a in members}
        others: dict[int, int] = {}
        for a in all_armies or []:
            if str(a.get("uid")) not in mine:
                i = int(a.get("index", 0) or 0)
                others[i] = others.get(i, 0) + 1
        open_ = [n for n in nbrs if self._stage_block.get(n, 0) <= now]
        roomy = [n for n in open_ if others.get(n, 0) + len(members) <= 5]
        pick = roomy or open_ or nbrs
        return sorted(pick, key=lambda n: (sum(self._dist(i, n) for i in idxs), n))

    def _heal_diversion(self, cands, predict, idle_grp, state):
        """Route a wounded army to heal when its wounds tip its nearest target from
        clean (0-loss) to lossy AND it's convenient (route near, or <4 cells from a
        heal node). Returns (army_move, node_index, name) or None. Cheap: only the
        most-wounded army × its single nearest candidate (2 sims)."""
        if self.territory_source is None or not cands or not idle_grp:
            return None
        from nta_agent.execution.advisor import Plan
        from nta_agent.execution.army_health import army_wound_frac
        from nta_agent.execution.occupy_planner import full_hp_pawns, heal_convenient
        try:
            _owned, centers = self.territory_source()
        except Exception:
            return None
        main = int(state.main_city_index)
        block = {main, main + 1, main + 600, main + 601}
        heal_nodes = [main] + [c for c in centers if c not in block]  # city + forts
        wounded = sorted((a for a in idle_grp if army_wound_frac(a) > 0),
                         key=army_wound_frac, reverse=True)
        for a in wounded:
            ai = int(a.get("index", 0) or 0)
            c = min(cands, key=lambda c: self._dist(ai, c.index))
            if not heal_convenient(ai, c.index, heal_nodes):
                continue
            actual = {"uid": str(a.get("uid")), "index": ai, "pawns": a.get("pawns") or []}
            full = {**actual, "pawns": full_hp_pawns(a.get("pawns") or [])}
            try:
                pa = predict(Plan(armies=[actual], target=c.index, label="heal?", prediction=None))
                pf = predict(Plan(armies=[full], target=c.index, label="heal?", prediction=None))
            except Exception:  # noqa: S112 - a sim hiccup on one army: just skip it
                continue
            actual_clean = bool(pa and pa.win and pa.loss_percent == 0)
            full_clean = bool(pf and pf.win and pf.loss_percent == 0)
            if full_clean and not actual_clean:
                node = min(heal_nodes, key=lambda n: self._dist(ai, n))
                return ({"uid": str(a.get("uid")), "index": ai}, node,
                        a.get("name") or a.get("uid"))
        return None

    def applies(self, state: GameState, actions: Actions) -> bool:
        # Stamina is NOT a gate: with too little the game still lets us occupy, it just gives no
        # treasure chest (battle end `noTreasureByNotStamina`); only tonden needs it
        # (ecode 500233). Expanding must go on at 0 stamina (user 2026-10-01).
        if not state.main_city_index:
            return False
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        from nta_agent.execution.occupy_planner import discover_around, discover_frontier

        def get_area(i):
            return actions.get_area(i).get("data", {})

        from nta_agent.execution.cell_memory import CellMemory
        if self._cells is None:
            self._cells = CellMemory()
        cells = self._cells
        cells.start_sweep((str(state.user.uid), int(state.main_city_index)))
        # Primary: follow the OWNED FRONTIER from map chunks (grows with territory,
        # no fixed radius). Fall back to a fixed-radius probe around the city + idle
        # armies only if the chunk scan fails or yields no frontier.
        cands, owned_now = [], None
        try:
            from nta_agent.execution.alliance import ally_uids
            from nta_agent.execution.territory import scan_map
            scanned = scan_map(actions, state.main_city_index, state.user.uid,
                               allies=ally_uids(actions, state))
            owned_now = set(scanned.get("owned") or ()) or None
            frontier = set(scanned.get("frontier") or ())
            # cells touching an ally's land are attackable too (surrounded by allies the
            # owned frontier is empty). Each cell costs a request: take the nearest few.
            main_i = int(state.main_city_index)
            near_ally = sorted(scanned.get("frontier_ally") or (),
                               key=lambda c: (abs(c % 600 - main_i % 600)
                                              + abs(c // 600 - main_i // 600), c))
            frontier |= set(near_ally[:self.ally_frontier_max])
            if frontier:
                cells.keep_only(frontier)
                try:   # one of our armies there: fighting or about to — always look again
                    for a in actions.get_player_armys():
                        cells.drop(int(a.get("index", 0) or 0))
                except Exception:
                    cells.clear()
                cands = discover_frontier(lambda i: cells.read(i, get_area), frontier, state.user.uid)
                self._label_lands(cands, scanned.get("owned"))
        except Exception:
            frontier = None
        if not frontier:  # scan unavailable -> radius fallback around city + idle armies
            from nta_agent.execution.army_health import is_idle as _idle
            centers = {state.main_city_index}
            try:
                centers |= {int(a.get("index", 0) or 0)
                            for a in actions.get_player_armys() if _idle(a)}
            except Exception:
                pass
            cands = discover_around(get_area, centers, self.radius, state.user.uid)
        # a cell one of our armies is on its way to, or fighting on, is not a candidate for
        # another one; only the group strike still sees its own target, or it would think
        # the cell was done and let the group go
        taken = self._taken_cells(actions, state)
        held, coming = [], []
        if taken:
            goal = self._group_target[0] if self._group_target is not None else None
            held = [c for c in cands if int(c.index) in taken and int(c.index) == goal]
            for c in cands:
                if int(c.index) in taken:
                    self._note_verdict(c.index, why="taken")
            coming = [c for c in cands if int(c.index) in taken]
            cands = [c for c in cands if int(c.index) not in taken]
        # land near a city still under protection: the server refuses the attack, after our
        # army has walked there (live 2026-12-29: 8 refusals at one cell)
        safe = self._protected().until([c.index for c in cands], state, actions)
        for i, end in safe.items():
            self._note_verdict(i, why="protected", until=end)
        cands = [c for c in cands if int(c.index) not in safe]
        # guardians the player has said to leave alone for now (occupy.avoid_monsters; user
        # 2026-12-21: every pawn lost today died to 4109, which the forecast called clean)
        avoid = set()
        if self.profile is not None:
            try:
                avoid = {int(x) for x in (self.profile.occupy.get("avoid_monsters") or ())}
            except (TypeError, ValueError):
                avoid = set()
        if avoid:
            keep = []
            for c in cands:
                bad = next((int(p.get("id", 0) or 0) for p in (c.defenders or [])
                            if int(p.get("id", 0) or 0) in avoid), None)
                if bad is None:
                    keep.append(c)
                else:
                    self._note_verdict(c.index, why="avoid", monster=bad)
            cands = keep
        self._cooldown = self.discover_every  # throttle regardless of outcome
        self._main = int(state.main_city_index or 0)
        self._spending.look(state, owned_now, taken, self._stamina_needs(coming))
        self._stamina = self._stamina_left(state, coming)
        predictor = self._pred()      # stats: fallback verdict
        sim = self._sim_pred()        # engine: authoritative win verdict when available
        # Per decision, not sticky: a failure from an earlier sweep must not ride along
        # on every later event (that made 19 real failures look like 497 in the log).
        self._sim_fail = ""
        from nta_agent.execution.advisor import Plan, best_plan
        from nta_agent.execution.order_strategies import colocated_orders
        from nta_agent.execution.predictors.sim_bridge import SimUnavailable

        cand_by_index = {c.index: c for c in cands}
        reserved: set[str] = set()  # filled after the dig step: only the dig uses its group
        off_limits = self._away_uids()  # buffers + armies away swapping: never occupy with them
        if self.spare_reserved_source is not None:  # spares being gathered/sorted
            try:
                off_limits |= {str(u) for u in (self.spare_reserved_source() or ())}
            except Exception:
                pass
        if self.buffer_source is not None:
            try:
                off_limits |= {str(u) for u in (self.buffer_source() or ())}
            except Exception:
                pass

        from nta_agent.execution.army_health import leveling_pawn_uids
        lving = leveling_pawn_uids(state)

        def plans_for(i):
            # Candidate selection-orders from the active formation group (or all reachable).
            # Only IDLE armies can be sent (skip marching/fighting/recruiting/leveling).
            # Origin distance does NOT matter — the target only needs to adjoin owned
            # land (verified live). But an army mid-recruit/cure (pending drill/curing
            # pawns) can't be sent and poisons the whole occupy with ecode.500000, so
            # exclude those (they show no busy `state`, so check the pawn queues).
            # Armies the ArmyComposer is arranging are LOCKED — never send them to
            # occupy (would fight over pawns / rally). Composer takes priority.
            locked = set()
            if self.locked_source is not None:
                try:
                    locked = {str(u) for u in (self.locked_source() or ())}
                except Exception:
                    locked = set()
            avail = [a for a in self._select_idle(actions, i, locked)
                     if str(a.get("uid")) not in reserved and str(a.get("uid")) not in off_limits
                     and not self._is_buffer_army(a)
                     # a pawn leveling in the drill ground pins its army (state stays 0):
                     # sending it gets the WHOLE occupy refused with ecode.500080
                     and not any(str(pw.get("uid")) in lving for pw in (a.get("pawns") or []))]
            grp = []
            if self.profile is not None:
                from nta_agent.execution.profile import active_formation
                grp = active_formation(self.profile).get("group") or []
            pools = [avail]
            if grp:
                gs = {str(x) for x in grp}
                chosen = [a for a in avail if str(a.get("uid")) in gs]
                # the farm group plans on its own; the spare armies get their OWN
                # plans too (never mixed with the group in one attack) — user
                # 2026-09-26: spares that can win should be used, not left idle
                others = [a for a in avail if str(a.get("uid")) not in gs]
                pools = [chosen, others] if chosen else [avail]
            # Only combine CO-LOCATED armies: the sim models the engine's wave
            # schedule from per-army marchTime, but we feed marchTime=0, so it
            # assumes the same-origin schedule (lead at frame 0, others a frame+
            # later). That matches same-cell armies; scattered origins (different
            # distances) arrive on a schedule the sim can't see. See colocated_orders.
            # BRAIN policy: occupy.policy.order picks the lead army (tank_first /
            # dps_first) or lets the planner choose by loss (auto). Hands execute it.
            order_policy = "auto"
            if self.profile is not None:
                order_policy = (self.profile.occupy.get("policy") or {}).get("order") or "auto"
            # Inc 3: a lesson matching THIS cell's guardians overrides the order here
            # (a monster-specific lesson applies only when facing that monster).
            order_policy = self._recall_order(cand_by_index.get(i), order_policy)
            return [Plan(armies=order, target=i, label=label, prediction=None)
                    for pool in pools if pool
                    for label, order in colocated_orders(pool, order_policy)]

        def predict(plan):
            c = cand_by_index[plan.target]
            dist = self._dist(state.main_city_index, c.index)
            if sim is not None:
                try:
                    # Pass the REAL guardians (from get_area) as the enemy — letting the
                    # sim generate them from land_id fails here (get_area gives no
                    # land_id, so land_id=0 -> the generator throws -> SimUnavailable ->
                    # fell back to the pessimistic stats predictor).
                    enemy = None
                    if c.defenders:
                        enemy = {"armys": [{"index": c.index, "uid": "npc", "owner": "",
                                            "state": 2, "pawns": c.defenders}],
                                 "hp": [c.hp[0], c.hp[1]]}
                    # a policy waiting to be sent counts for battles it will reach in time
                    hold = getattr(getattr(actions, "router", None), "policy", None)
                    seen = hold.state_for(state, plan.armies, c.index) if hold else state
                    pred = sim.predict_armies(
                        seen, self._from_launch(plan.armies, c.index, actions),
                        target_index=c.index, land_id=c.land_id,
                        distance=dist, enemy_army_conf=enemy)
                    pred.source = "sim"
                    return pred
                except SimUnavailable as e:
                    self._sim_fail = str(e)[:120]  # why the accurate sim was skipped
            pawns = [p for a in plan.armies for p in (a.get("pawns") or [])]
            pred = predictor.predict(pawns, c.defenders)
            pred.source = "stats"
            return pred

        # one prediction per (cell, armies, order) a sweep: the group strike and the expansion
        # ranking ask about the same plans
        _raw_predict, _memo = predict, {}
        import time as _clock
        now_s = _clock.time()
        cap_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0

        def predict(plan):
            # pawns too: a "healed" copy of the same armies must not get the wounded verdict
            key = (int(plan.target), plan.label,
                   tuple((str(a.get("uid")), int(a.get("index", 0) or 0),
                          repr([(p.get("uid"), p.get("id"), p.get("hp"))
                                for p in a.get("pawns") or []]))
                         for a in plan.armies))
            if key not in _memo:
                pr = _memo[key] = _raw_predict(plan)
                if pr is not None:
                    fine = bool(pr.win and pr.loss_percent <= cap_loss)
                    if fine or now_s - self._can.get(int(plan.target), (True, 0.0))[1] > 0:
                        self._can[int(plan.target)] = (fine, now_s)
                    self._note_verdict(plan.target, why="win" if pr.win else "lose",
                                       loss=round(float(pr.loss_percent), 1))
            return _memo[key]

        # Selection priority: DEFENSE (claim a border cell an enemy is contesting)
        # > expansion preset > farming loot budget > plain safest-win.
        from nta_agent.execution import expansion as _exp
        mode = (self.profile.occupy.get("expansion") if self.profile else None) or "none"
        loot_on = (self.profile is not None
                   and (self.profile.occupy.get("loot") or {}).get("enabled", True))
        # Border defense (claim a free cell an enemy touches, before anything else) is the
        # player's switch, off by default (user 2026-12-21: it kept borrowing the farm group
        # and no group strike ever assembled).
        defend = bool(self.profile is not None and self.profile.occupy.get("defend_border", False))
        enemy = set(self.threats_source() or ()) if (self.threats_source and defend) else set()
        # A live dig outranks border defense: its group is not borrowed for it (live
        # 2026-10-16: defense kept marching the 4 dig armies 20 cells away to the same cell
        # while the dig sat at 0/14 for 80 min — the territory looked frozen).
        dig_held = self._dig_reserved() if enemy else set()
        reserved |= dig_held
        plan = self._defensive_select(cands, plans_for, predict, enemy) if enemy else None
        reserved -= dig_held
        dig_cell = None
        if plan is None and self.dig_source is not None:
            try:
                dig_cell = self.dig_source()
            except Exception:
                dig_cell = None
            if dig_cell is not None:
                try:
                    all_armies = actions.get_player_armys()
                except Exception:
                    all_armies = None
                from nta_agent.execution.army_health import leveling_pawn_uids
                plan = self._dig_select(cands, plans_for, predict, int(dig_cell),
                                        all_armies=all_armies,
                                        busy_pawns=leveling_pawn_uids(state))
                if plan in ("gather", "balance"):  # assembling the group / levelling its wear
                    return True
        if plan is None:  # the other armies keep farming; the dig group is kept for the dig
            reserved.update(self._dig_reserved() | (self._dig_group() if dig_cell is not None else set()))
            # without stamina a rich cell gives no chest: the best wait for the refill. The
            # player's own dig and the border defence above are not held back by this.
            keep = self._keep_rich(cands, state)
            if keep:
                cands = [c for c in cands if int(c.index) not in keep]
                for i in keep:
                    cand_by_index.pop(i, None)
                if self._group_target is not None and self._group_target[0] in keep:
                    cell, self._group_target = self._group_target[0], None
                    if self.on_event:
                        self.on_event("group_strike_drop", {
                            "cell": cell, "xy": [cell % 600, cell // 600],
                            "why": "hết thể lực, để dành ô này"})
        if plan is not None:
            kind = "dig_step" if dig_cell is not None else "defend_border"
        elif mode in _exp.MODES:
            g = None
            if mode in ("octopus", "hybrid") and self.group_strike and self.profile is not None:
                cand_by_index.update({c.index: c for c in held})
                g = self._group_strike(cands + held, plans_for, predict, actions, state,
                                       reserved | off_limits | self._away_uids())
            if g in ("gather", "balance"):
                return True
            if self.level_trip is not None:   # a trip may have started just now: the
                reserved.update(self.level_trip.uids())   # sweep below must not use it
            if g is None or g == "wait":
                for c in held:
                    cand_by_index.pop(c.index, None)
            if g is not None and g != "wait":
                plan, kind = g, "group_strike_attack"
            else:
                if g == "wait":                # the group is kept for its target
                    reserved.update(self._dig_group())
                plan = self._expansion_select(
                    cands, plans_for, predict, mode,
                    starts=self._idle_cells(actions, reserved | off_limits))
                kind = f"expansion:{mode}"
        elif loot_on:
            plan = self._farm_select(cands, plans_for, predict, state)
            kind = "farm_plan"
        else:
            plan = best_plan(cands, plans_for, predict, distance=self._plan_dist)
            kind = "occupy_plan"
        if plan is None:
            # No single/co-located force wins outright. If the FULL idle group,
            # once rallied together at the city, WOULD win a reachable target,
            # consolidate them there ("tập hợp trước") so a co-located attack can
            # follow next tick — instead of attacking scattered (which loses pawns
            # to staggered arrival). Only fires as a fallback, so it never
            # displaces a real single-army win.
            from nta_agent.execution.occupy_planner import plan_rally
            grp = set()
            if self.profile is not None:
                from nta_agent.execution.profile import active_formation
                grp = {str(x) for x in (active_formation(self.profile).get("group") or [])}
            try:
                allarmies = actions.get_player_armys()
            except Exception:
                allarmies = []
            locked_now = set()
            if self.locked_source is not None:
                try:
                    locked_now = {str(u) for u in (self.locked_source() or ())}
                except Exception:
                    locked_now = set()
            # never pull an army that is swapping with a buffer, is a buffer/spare being
            # sorted, or is locked by the composer / a chat pawn move (live 2026-10-02: the
            # rally dragged a swapping army home 30 s into its swaps)
            idle_grp = self._rally_pool(allarmies, grp, reserved | off_limits | locked_now)
            max_loss = float(self.profile.occupy.get("max_loss", 0) or 0) if self.profile else 0.0

            # HEAL first: a wounded army that would clean-win its nearest target at
            # FULL hp but not now (wounds tip it from 0-loss to lossy), and is
            # convenient to a heal node (route passes near, or < 4 cells from the
            # city/a fort), is routed to heal — then attacks once recovered.
            hd = self._heal_diversion(cands, predict, idle_grp, state)
            if hd is not None:
                self._heal = hd
                self._pending = None
                if self.on_event:
                    w = 600
                    self.on_event("heal_divert", {
                        "army": hd[2], "to": hd[1], "to_xy": [hd[1] % w, hd[1] // w]})
                return True

            def _eval(armies, tgt):
                if tgt not in cand_by_index:
                    return None
                return predict(Plan(armies=armies, target=tgt, label="rally", prediction=None))
            ry = plan_rally(idle_grp, state.main_city_index, list(cand_by_index),
                            _eval, max_loss)
            if ry is not None:
                self._rally = (ry[0], state.main_city_index, ry[1])
                self._pending = None
                if self.on_event:
                    w = 600
                    self.on_event("rally", {
                        "to": state.main_city_index,
                        "armies": [a.get("name") or a.get("uid") for a in ry[0]],
                        "for_target": ry[1], "for_target_xy": [ry[1] % w, ry[1] // w]})
                return True
            return False
        # The guardians may come from memory: look once more before sending anyone.
        if not cells.still_true(plan.target, get_area):
            if self.on_event:
                self.on_event("cell_changed", {
                    "cell": plan.target, "xy": [plan.target % 600, plan.target // 600]})
            self._cooldown = 0            # choose again next tick, from fresh answers
            return False
        self._rally = None
        self._heal = None
        self._pending = (list(plan.armies), plan.target)
        import time as _t
        self.last_pick = (int(plan.target), _t.time())
        self._state_ref = state
        self._land_ref = cand_by_index[plan.target].land_id
        if self.on_event:
            pr = plan.prediction
            surv = pr.pawn_survival or []
            pred_deaths = sum(1 for s in surv
                              if s.get("camp") == 2 and not s.get("alive", True))
            self.on_event(kind, {
                "target": plan.target,
                "label": plan.label,
                "order": [a.get("name") or a.get("uid") for a in plan.armies],
                "loss_percent": round(pr.loss_percent, 1),
                # DIAGNOSTIC: which predictor decided this, its predicted deaths, and
                # (if the accurate engine sim was skipped) why it fell back to stats.
                "src": getattr(pr, "source", ""),
                "pred_deaths": pred_deaths,
                "sim_fail": self._sim_fail or None,
                # on the way to rich land: how it compares with simply the nearest cell
                **({"toward": self._toward} if kind.startswith("expansion") and self._toward else {}),
            })
        return True

    def _optimize_formations(self, actions, armies, target) -> None:
        """Reorder each melee army so the beefiest pawn tanks (fewest deaths, tie
        -> best damage spread), applied via ExchangePawnArmy swaps in the city.
        Best-effort: never block the occupy.

        Formation pawns (with hp/id, in list order) come from get_area(city);
        points are stripped before scoring so the sim decides by ORDER (pawns
        stack at the entry, just like a real battle)."""
        from nta_agent.execution.formation import candidate_orderings, swaps_for
        from nta_agent.execution.order_strategies import is_archer_army
        from nta_agent.execution.predictors.sim_bridge import SimUnavailable
        sim = self._sim_pred()
        if sim is None or self._state_ref is None:
            return
        city = self._state_ref.main_city_index
        dist = self._dist(city, target)
        try:
            area = actions.get_area(city).get("data", {})
        except Exception:
            return
        area_by_uid = {a.get("uid"): a for a in (area.get("armys") or [])}

        for army in armies:
            area_army = area_by_uid.get(army.get("uid"))
            if area_army is None:
                continue
            pawns = list(area_army.get("pawns") or [])
            if is_archer_army(area_army) or len(pawns) < 2:
                continue
            cands = candidate_orderings(area_army)
            if len(cands) < 2:
                continue

            au = army.get("uid")
            aidx = area_army.get("index", city)

            def _score(order, au=au, aidx=aidx):
                # strip points -> pawns stack at entry -> ORDER decides who tanks
                posed = {"uid": au, "index": aidx,
                         "pawns": [{k: v for k, v in p.items() if k != "point"} for p in order]}
                try:
                    pred = sim.predict_armies(self._state_ref, [posed], target_index=target,
                                              land_id=self._land_ref, distance=dist)
                except SimUnavailable:
                    return None
                if pred is None or not pred.win:
                    return None
                surv = pred.pawn_survival or []
                worst = max((100 - s.get("curHp", 0) for s in surv if s.get("camp") == 2), default=0)
                return (pred.loss_percent, worst)

            best = None
            for label, order in cands:
                sc = _score(order)
                if sc is None:
                    continue
                if best is None or sc < best[0]:
                    best = (sc, label, order)
            if best is None:
                continue
            sc, label, order = best
            cur_uids = [p.get("uid") for p in pawns]
            target_uids = [p.get("uid") for p in order]
            swaps = swaps_for(cur_uids, target_uids)
            if not swaps:
                continue
            try:
                for a_uid, b_uid in swaps:
                    actions.exchange_pawn_army(city, army["uid"], a_uid, b_uid)
                if self.on_event:
                    self.on_event("formation_plan", {
                        "army": army.get("name") or army.get("uid"),
                        "label": label, "loss_percent": round(sc[0], 1)})
            except Exception:
                pass  # never block the occupy

    def act(self, actions: Actions) -> None:
        if self._balance is not None:
            import time as _time
            bal, cell, self._balance = self._balance, self._balance_cell, None
            try:
                for army_uid, index, swaps in bal:
                    for a, b in swaps:
                        actions.exchange_pawn_army(index, army_uid, a, b)
            except Exception as e:
                # the game refused (or the army moved): heal the usual way, ask again much later
                self._balance_block[cell] = _time.time() + 600
                self._cooldown = self.fail_cooldown
                if self.on_event:
                    ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
                    self.on_event("dig_balance_error", {"ecode": ecode, "msg": str(e)[:160],
                                                        "cell": cell})
            return
        if self._heal is not None:
            move, node, _name = self._heal
            self._heal = None
            # move the wounded army to the heal node (city/fort) to recover; it
            # attacks again once healed. Re-validate it's still idle with pawns.
            from nta_agent.execution.army_health import is_idle
            try:
                fresh = {str(a.get("uid")): a for a in actions.get_player_armys()}
            except Exception:
                fresh = {}
            cur = fresh.get(str(move.get("uid"))) if fresh else move
            if cur is not None and is_idle(cur) and (cur.get("pawns") or []):
                try:
                    actions.move_cell_army(
                        [{"uid": str(move["uid"]), "index": int(cur.get("index", 0) or 0)}], node)
                except Exception:
                    self._cooldown = self.fail_cooldown
            return
        if self._rally is not None:
            armies, city, _tgt = self._rally
            self._rally = None
            # One MoveCellArmy can pull armies from several cells home at once
            # (no battle, so staggered arrival is harmless). Re-validate to idle
            # armies that still have pawns, using their CURRENT index.
            from nta_agent.execution.army_health import is_idle
            try:
                fresh = {str(a.get("uid")): a for a in actions.get_player_armys()}
            except Exception:
                fresh = {}
            move = []
            for a in armies:
                cur = fresh.get(str(a.get("uid"))) if fresh else a
                if cur is not None and is_idle(cur) and (cur.get("pawns") or []):
                    move.append({"uid": str(cur.get("uid")),
                                 "index": int(cur.get("index", 0) or 0)})
            if move:
                try:
                    actions.move_cell_army(move, city)
                except Exception as e:
                    self._cooldown = self.fail_cooldown
                    ec = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
                    if ec in ("500081", "500037"):   # that cell is full: gather elsewhere
                        import time as _time
                        self._stage_block[int(city)] = _time.time() + 600
                    if self.on_event:  # a silent failure left a dig gather looping
                        ecode = ec
                        self.on_event("rally_error", {
                            "ecode": ecode, "msg": str(e)[:160], "to": city,
                            "to_xy": [city % 600, city // 600],
                            "armies": [m["uid"] for m in move]})
            return
        if not self._pending:
            return
        armies, target = self._pending
        self._pending = None
        # Re-validate against fresh army state: between applies() and now, Logistics
        # (or a march/battle) may have emptied, moved or busied an army chosen from
        # the stale select_armys snapshot. Sending a stale/0-pawn army can make the
        # whole occupy fail (ecode.500000). Keep only armies that still exist, are
        # idle and have pawns, using their CURRENT index.
        from nta_agent.execution.army_health import is_idle
        try:
            fresh = {str(a.get("uid")): a for a in actions.get_player_armys()}
        except Exception:
            fresh = {}
        if fresh:
            valid = []
            for a in armies:
                cur = fresh.get(str(a.get("uid")))
                # skip armies that got emptied, moved-busy, or a pending drill/cure
                # between applies() and now — any of those makes the occupy 500000.
                if (cur is not None and is_idle(cur) and (cur.get("pawns") or [])
                        and not cur.get("drillPawns") and not cur.get("curingPawns")):
                    valid.append({"uid": str(cur.get("uid")), "index": int(cur.get("index", 0) or 0)})
            armies = valid
        if not armies:
            self._cooldown = self.fail_cooldown
            return
        # The route (entry into the main city's zone, city/fort hubs, exit near the
        # target) is chosen by the march router inside occupy_cell (execution/routing);
        # the old bridge here staged at cells "near a fort" that gain no speed.
        self._optimize_formations(actions, armies, target)
        try:
            if len(armies) > 1 and len({int(a.get("index", 0) or 0) for a in armies}) == 1:
                # 1-tile (CLAUDE.md): same-cell group -> isSameSpeed, all arrive together
                # at the slowest's march time — what the sim assumes for this group.
                # Without it a slower army joined late as its own wave (loss at 69580).
                actions.occupy_cell(target, armies, same_speed=True)
            else:
                actions.occupy_cell(target, armies)
        except Exception as e:
            self._cooldown = self.fail_cooldown
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            from nta_agent.execution.protection import REFUSED
            if ecode in REFUSED:
                self._protected().refuse(target)
                if self.on_event:
                    self.on_event("occupy_protected", {"target": target,
                                                       "target_xy": [target % 600, target // 600]})
                return
            # The server refused the WHOLE occupy: 500080 "in drill ground" (an army with a
            # leveling pawn) or 500081 "armies are enough" (more armies than the cell takes,
            # or others already marching there). Not a crash — back off — but REPORT it:
            # swallowed silently, every occupy failed for 6.5 h with nothing logged.
            if ecode in ("500080", "500081"):
                if self.on_event:
                    w = 600
                    self.on_event("occupy_refused", {
                        "ecode": ecode, "target": target, "target_xy": [target % w, target // w],
                        "armies": [str(a.get("name") or a.get("uid")) for a in armies]})
                return
            if self.on_event:  # capture what we actually sent, to debug rejections
                w = 600
                self.on_event("occupy_error", {
                    "ecode": ecode,
                    "target": target, "target_xy": [target % w, target // w],
                    "land_id": self._land_ref,
                    "starts": [[int(a.get("index", 0)) % w, int(a.get("index", 0)) // w]
                               for a in armies],
                    "uids": [str(a.get("uid")) for a in armies]})
            raise


def _unused_army_name(armys) -> str:
    """A "D<k>" army name not already taken (count-based naming collides when an
    army is dismissed or named differently — the duplicate-name bug)."""
    existing = {str(a.get("name", "")) for a in (armys or [])}
    k = 1
    while f"D{k}" in existing:
        k += 1
    return f"D{k}"


@dataclass
class Recruit:
    """Recruit an already-unlocked pawn into an army at the main city.

    A pawn must be *unlocked* (present in player.pawnSlots) before it can be
    drilled — drilling a locked pawn returns ecode.500017. We recruit into a city
    army that has room (<9 pawns); this rule never creates a new army.
    Unlocking new pawn types (StudySelect) is a separate concern left to strategy.
    """
    name: str = "recruit"
    barracks_id: int = 2004
    max_army_pawns: int = 9
    fail_cooldown: int = 10
    config: object = None
    profile: object = None    # Profile: fill armies toward army.composition
    locked_source: object = None  # callable -> army-uid set the ArmyComposer owns (skip them)
    pawn_cost_source: object = None  # callable -> {pawn_id: base cost} of THIS match
    reserve_source: object = None    # callable -> {"cereal": n} kept for the player's leveling order
    buffer_source: object = None     # callable -> uids of leveling-buffer armies (never topped up here)
    skip_source: object = None       # callable -> army uids whose free slot is kept for a pawn coming home
    _pending: object = None   # (build_uid, pawn_id, army_uid, army_name, pawn_count)
    _cooldown: int = 0
    # Armies the server rejected as full (ecode.500019), by uid -> pawn count when
    # rejected. The per-army cap is not in the data (it varies by army), so we learn
    # it: skip an army marked full until its pawn count changes.
    _full: dict = field(default_factory=dict)

    ARMY_FULL_ECODE = "ecode.500019"

    def _is_full(self, army: dict) -> bool:
        uid = str(army.get("uid"))
        if uid not in self._full:
            return False
        if self._full[uid] == len(army.get("pawns", [])):
            return True
        del self._full[uid]  # roster changed -> stale mark, re-evaluate
        return False

    def _cfg(self):
        if self.config is None:
            from nta_agent.data.config import GameConfig
            try:
                self.config = GameConfig.load()
            except FileNotFoundError:
                self.config = False
        return self.config or None

    def _unlocked_pawns(self, state: GameState) -> list[int]:
        slots = (state.raw or {}).get("player", {}).get("pawnSlots") or {}
        return [int(v["id"]) for v in slots.values() if isinstance(v, dict) and v.get("id")]

    def _reserve(self) -> int:
        """Cereal the generic top-up must leave alone: a leveling order the player gave is
        waiting for it (live 2026-10-01: 5800 cereal went into random top-ups while no pawn
        could be leveled at 346 each)."""
        if self.reserve_source is None:
            return 0
        try:
            return int((self.reserve_source() or {}).get("cereal", 0) or 0)
        except Exception:
            return 0

    def _affordable(self, state: GameState, pawn_id: int, reserve: int = 0) -> bool:
        cfg = self._cfg()
        if not cfg:
            return True  # can't check -> let the server decide
        cost = dict(cfg.pawn_recruit_cost(pawn_id))
        if "cereal" in cost and self.pawn_cost_source is not None:
            from nta_agent.execution.pawn_cost import cereal_cost
            try:   # this match's price (server pawnCostMap), not the config table's
                cost["cereal"] = cereal_cost(pawn_id, cost["cereal"], self.pawn_cost_source())
            except Exception:
                pass
        r = state.resources
        have = {"cereal": r.cereal, "timber": r.timber, "stone": r.stone, "iron": r.iron}
        return all(have.get(k, 0) >= v + (reserve if k == "cereal" else 0)
                   for k, v in cost.items())

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        bu = actions.building_uid(self.barracks_id)
        if not bu or not state.main_city_index:
            return False
        unlocked = self._unlocked_pawns(state)
        if not unlocked:
            return False  # nothing to recruit (needs StudySelect first)
        pawn = next((p for p in unlocked if self._affordable(state, p)), None)
        if pawn is None:
            return False
        # The barracks drill queue holds 6 (engine isDrillPawnQueueFull); a full one
        # is refused with ecode.500018 (258x before, 2026-09-27). Trust a recent view
        # only (a queue drains over time; a stale one must not block forever).
        import time as _time
        _p = (state.raw or {}).get("player") or {}
        _q = (_p.get("pawnDrillQueues") or {}).get(str(bu))
        if (isinstance(_q, list) and len(_q) >= 6
                and _time.time() - float(_p.get("_pawnDrillQueuesAt") or 0) < 600):
            return False
        armys = actions.get_area(state.main_city_index).get("data", {}).get("armys", []) or []
        # pawns per army follow the main city (lv4 = 5, not 9 — issue #83)
        from nta_agent.execution import caps as _caps
        cap = min(self.max_army_pawns, _caps.army_pawn_cap(state, self.config))
        # Skip armies the ArmyComposer is arranging (its lock): don't recruit into them
        # (it drives their composition) and don't compete for the drill queue on them.
        if self.locked_source is not None:
            try:
                locked = {str(u) for u in (self.locked_source() or ())}
            except Exception:
                locked = set()
            if locked:
                # A strike group is still being assembled: its recruits need the cereal
                # and the drill queue — don't compete (live: 6x ecode 500018 while this
                # rule filled other armies).
                return False
        # the rescue army and the armies a revived pawn is coming back to keep their slots
        try:
            held = {str(u) for u in (self.skip_source() if self.skip_source else ()) or ()}
        except Exception:
            held = set()
        # profile-driven: fill the biggest composition gap into its own army.
        if self.profile is not None:
            from nta_agent.execution.profile import active_formation, composition_target
            comp = active_formation(self.profile).get("composition")
            tgt = composition_target(self.profile, armys, unlocked, composition=comp)
            if tgt is not None:
                army_uid, pid = tgt
                army = next((a for a in armys if str(a.get("uid")) == army_uid), None)
                if (army is not None and army_uid not in held and not _is_rescue_army(army)
                        and self._affordable(state, pid)
                        and not army.get("state")
                        and not self._is_full(army)
                        and len(army.get("pawns", [])) < cap):
                    self._pending = (bu, pid, army_uid, "", len(army.get("pawns", [])))
                    return True
        # From here on it is the generic top-up: it must leave the cereal a pending leveling
        # order needs (the profile composition above is the player's own target: unaffected).
        reserve = self._reserve()
        if reserve:
            pawn = next((p for p in unlocked if self._affordable(state, p, reserve)), None)
            if pawn is None:
                return False
        # recruit into a non-marching city army that still has room — with THAT army's
        # own main troop type, so a refill never mixes it (live 2026-09-26: a tank army
        # got a Cường Nỏ, the first unlocked type). Its type locked/unaffordable -> skip it.
        room, fill = None, pawn
        try:
            buffers_ = {str(u) for u in (self.buffer_source() if self.buffer_source else ()) or ()}
        except Exception:
            buffers_ = set()
        for a in armys:
            if a.get("state") or self._is_full(a) or len(a.get("pawns", [])) >= cap:
                continue
            # a leveling buffer's contents belong to the buffer plan: topping it up with its
            # "main type" put Đao Khiên into the IMP buffer (live 2026-10-03)
            if str(a.get("uid")) in buffers_ or str(a.get("name", "")).startswith("Nâng Cấp"):
                continue
            if str(a.get("uid")) in held or _is_rescue_army(a):
                continue
            main = _main_pawn_type(a)
            if main is None:
                room, fill = a, pawn
                break
            if main in unlocked and self._affordable(state, main, reserve):
                room, fill = a, main
                break
        # Only armies that EXIST are topped up — never a new one (user 2026-12-20: an empty
        # 'D1' kept appearing). New armies come from the player's chat orders (strike goal,
        # pawn moves) or mechanisms that need one (leveling buffer), not from here.
        if not room:
            return False
        self._pending = (bu, fill, str(room["uid"]), "", len(room.get("pawns", [])))
        return True

    def act(self, actions: Actions) -> None:
        if not self._pending:
            return
        bu, pawn, au, name, count = self._pending
        self._pending = None
        try:
            actions.drill_pawn(bu, pawn, army_uid=au, army_name=name)
        except Exception as e:
            # "Army Soldier Full": our optimistic cap was wrong for this army.
            # Learn it and stop retrying this army — an expected condition, not an
            # error worth surfacing every cooldown.
            if au and self.ARMY_FULL_ECODE in str(e):
                self._full[str(au)] = count
                return
            self._cooldown = self.fail_cooldown
            raise


def _is_rescue_army(army: dict) -> bool:
    from nta_agent.execution.rescue import is_rescue
    return is_rescue(army)


def _main_pawn_type(army: dict) -> int | None:
    """The most common troop type in an army (None if its pawns carry no id)."""
    from collections import Counter
    ids = Counter(int(p.get("id")) for p in army.get("pawns") or []
                  if isinstance(p, dict) and p.get("id"))
    return ids.most_common(1)[0][0] if ids else None


@dataclass
class ClaimTreasures:
    """Open + claim treasures earned from occupying cells (deterministic).

    A pawn with a non-empty ``treasures`` field has a pending chest. Every chest is opened
    (that only reveals it); one that would fill storage up is claimed later — see
    ``chest_hold``. Capped at the current chest budget. Best-effort: a batch error (e.g.
    already-opened) never blocks the loop.
    """
    name: str = "claim_treasures"
    poll_every_s: float = 600.0   # look for chests even when the flag is off (a missed push)
    hold_every_s: float = 120.0   # ... and this often while chests wait for storage room
    clock: object = None
    config: object = None         # GameConfig (lazy); False = unavailable
    on_event: object = None
    _armies: object = None
    _state: object = None
    _last_poll: float = 0.0
    _held: list = field(default_factory=list)   # chests waiting for storage room
    _wait: bool = False           # chests were left in the bags at the last look
    _forced_at: float = 0.0       # when chests were last claimed at a loss (bags full)
    _together: dict = field(default_factory=dict)   # cell index -> armies standing there

    def bags_full(self, within_s: float = 1800.0) -> bool:
        """Storage AND the soldiers' bags were full a moment ago: chests went to waste."""
        import time as _time
        now = float((self.clock or _time.time)())
        return bool(self._forced_at) and now - self._forced_at < within_s

    @staticmethod
    def _pending(armies) -> list[dict]:
        out = []
        for a in armies or []:
            if any((p.get("treasures") or []) for p in (a.get("pawns") or [])):
                out.append({"index": int(a.get("index", 0)), "auid": str(a.get("uid"))})
        return out

    @staticmethod
    def _storage(state) -> tuple[dict, dict] | None:
        """``(have, caps)`` of the basic resources, None while the caps are unknown."""
        g, w = int(state.granary_cap or 0), int(state.warehouse_cap or 0)
        if not g or not w:
            return None
        r = state.resources
        return ({"cereal": r.cereal, "timber": r.timber, "stone": r.stone},
                {"cereal": g, "timber": w, "stone": w})

    def _bag_cap(self, pawn_id) -> int:
        if self.config is None:
            from nta_agent.data.config import GameConfig
            try:
                self.config = GameConfig.load()
            except Exception:
                self.config = False
        if not self.config:
            return 0
        return int((self.config.table("pawnBase").get(int(pawn_id or 0)) or {}).get("bag_cap") or 0)

    def applies(self, state: GameState, actions: Actions) -> bool:
        # Cheap gate: only fetch armies when the server flags a new treasure.
        import time as _time

        from nta_agent.execution.chest_hold import chests_of, fits
        player = (state.raw or {}).get("player", {}) or {}
        now = float((self.clock or _time.time)())
        storage = self._storage(state)
        if not player.get("hasNewTreasure"):
            # The flag is pushed (NEW_TREASURE), but a missed push must not strand a chest for
            # good: look at the armies every ``poll_every_s`` anyway (the first call only sets
            # the baseline, so a fresh start with no flag stays cheap).
            if not self._last_poll:
                self._last_poll = now
                return False
            if now - self._last_poll < self.poll_every_s:
                return False
        elif self._wait and now - self._last_poll < self.hold_every_s:
            # the flag stays on while chests wait: no fetch every tick, unless one fits now
            if not (storage and any(fits(c, *storage) for c in self._held)):
                return False
        self._last_poll = now
        try:
            armies = actions.get_player_armys()
        except Exception:
            return False
        from nta_agent.execution.treasure_model import chest_budget
        budget = chest_budget(state)
        targets = self._pending(armies)
        if budget < 10_000:
            targets = targets[:budget]
        uids = {t["auid"] for t in targets}
        self._armies = [a for a in armies or [] if str(a.get("uid")) in uids]
        self._together = {}
        for a in armies or []:
            i = int(a.get("index") or 0)
            self._together[i] = self._together.get(i, 0) + 1
        self._state = state
        if not targets:
            self._keep(actions, [], False)
            return False
        if storage and all(c.opened for c in chests_of(self._armies)):
            claim, hold, _ = self._split(self._armies, state, storage)
            if not claim:
                self._keep(actions, hold, True)
                return False
        return True

    def _split(self, armies, state, storage):
        from nta_agent.execution.chest_hold import split
        return split(armies, *storage, self._bag_cap, together=self._together,
                     more=state.unlimited_stamina or state.resources.stamina > 0)

    def _keep(self, actions, hold, wait) -> None:
        if len(hold) > len(self._held) and self.on_event:
            self.on_event("chests_held", {"count": len(hold)})
        self._held, self._wait = list(hold), wait
        actions.held_chests = list(hold)   # a dismissal claims these first (Actions)

    def act(self, actions: Actions) -> None:
        from nta_agent.execution.chest_hold import chests_of, merge_opened
        armies, self._armies = self._armies, None
        state, self._state = self._state, None
        targets = self._pending(armies)
        if not targets:
            return
        storage = self._storage(state)
        if storage is None:   # storage size unknown: nothing to compare with, claim everything
            try:
                actions.open_armys_treasure(targets)
                actions.claim_armys_treasure(targets)
            except Exception:
                pass  # best-effort; never block the loop
            return
        closed = {c.auid for c in chests_of(armies) if not c.opened}
        if closed:
            try:
                merge_opened(armies, actions.open_armys_treasure(
                    [t for t in targets if t["auid"] in closed]))
            except Exception:
                pass
        claim, hold, forced = self._split(armies, state, storage)
        if forced:
            import time as _time
            self._forced_at = float((self.clock or _time.time)())
        unread = {c.auid for c in chests_of(armies) if not c.opened}
        partial = {c.auid for c in hold} | unread
        whole = [t for t in targets if t["auid"] not in partial]
        failed = False
        try:
            if whole:
                actions.claim_armys_treasure(whole)
        except Exception:
            failed = True
        for c in claim:
            if c.auid not in partial:
                continue
            try:
                actions.claim_treasure(c.auid, c.puid, c.uid)
            except Exception:
                failed = True
        self._keep(actions, hold, bool(hold or unread or failed))


@dataclass
class ClaimTasks:
    """Claim completed task rewards (guide / other / today) — server-authoritative.

    The game's task tables give each task's target (``cond`` "type,id,count"), so a
    task whose ``progress`` reached it is claimed AT ONCE and first (live 2026-09-27:
    one attempt per sweep, restarted from the top whenever progress moved, kept
    retrying unfinished tasks and never reached the finished ones -> no iron). A task
    still short of its target is not tried (only re-checked now and then, in case
    progress is stale). Tasks without a known target (``show_progress`` 0 / not in
    the tables) are attempted once per sweep and retried when the task SET changes.

    Like the chests, a reward of only cereal / timber / stone that would overflow storage
    waits for room, but at most ``HOLD_S``: claiming it may open the next task. The
    wait is written down (``hold_path``) so that a restart does not begin it again.
    """
    HOLD_S: ClassVar[float] = 3600.0
    name: str = "claim_tasks"
    hold_path: object = None
    _held: object = None      # {"kind:id": when its reward first did not fit}
    sweep_every: int = 20     # ticks between attempts on tasks of unknown status
    recheck_s: float = 300.0   # also try "unfinished" tasks this often (stale progress)
    first_recheck_s: float = 60.0  # ... the first one this long after the agent starts
    config: object = None      # GameConfig (lazy); False = unavailable
    _seen: set = field(default_factory=set)   # (kind,id) already attempted this cycle
    _sig: tuple = ()          # task-SET signature; changes reset _seen
    _cooldown: int = 0
    _pending: object = None    # (kind, id)
    _last_recheck: float = 0.0
    _state_ref: object = None   # the state of this tick (client-computed progress)
    _recheck_queue: list = field(default_factory=list)  # (kind, id) still to try this re-check
    _refused: dict = field(default_factory=dict)  # (kind, id) -> why the last claim failed

    _KINDS = (("guideTasks", "guide"), ("otherTasks", "other"), ("todayTasks", "today"))
    _TABLE = (("guide", "guideTask"), ("other", "otherTask"), ("today", "todayTask"))

    @staticmethod
    def _tasks(state: GameState, key: str) -> list[dict]:
        return (state.raw or {}).get("player", {}).get(key) or []

    def _cfg(self):
        if self.config is None:
            try:
                from nta_agent.data.config import GameConfig
                self.config = GameConfig.load()
            except Exception:
                self.config = False
        return self.config or None

    def _client_progress(self, ctype: int, cid: int):
        """Progress the CLIENT computes from its own data (the server's ``progress`` of these
        task types stays 0 — and a protobuf 0 is not even sent): e.g. 'enact 1 policy' = the
        number of studied policy slots (engine ``checkTaskCondition``). None = unknown type."""
        st = self._state_ref
        player = ((getattr(st, "raw", None) or {}).get("player") or {}) if st else {}
        if ctype == 1022:   # STUDY_TYPE_APPOINT: 1 policy, 2 pawn, 3 equip, 4 exclusive equip
            key = {1: "policySlots", 2: "pawnSlots", 3: "equipSlots", 4: "equipSlots"}.get(cid)
            if key is None:
                return None
            slots = [v for v in (player.get(key) or {}).values() if isinstance(v, dict)]
            slots = [v for v in slots if int(v.get("id", 0) or 0) > 0]
            if cid == 4:
                cfg = self._cfg()
                try:
                    base = cfg.table("equipBase") if cfg else {}
                except Exception:
                    base = {}
                slots = [v for v in slots
                         if str((base.get(int(v["id"])) or {}).get("exclusive_pawn") or "")]
            return len(slots)
        if ctype in (1039, 1035, 1021):   # FORGE_EQUIP / FORGE_EXC_EQUIP / FORGE_EQUIP_APPOINT
            from nta_agent.execution.forge import equip_id
            equips = [e for e in (player.get("equips") or []) if isinstance(e, dict)]
            if ctype == 1039:
                return len(equips)                      # any crafted equip counts
            if ctype == 1021:
                return 1 if any(equip_id(e) == cid for e in equips) else 0
            cfg = self._cfg()
            try:
                base = cfg.table("equipBase") if cfg else {}
            except Exception:
                base = {}
            return sum(1 for e in equips
                       if str((base.get(equip_id(e)) or {}).get("exclusive_pawn") or ""))
        if ctype == 4 and st is not None:   # BUILD_LV: the highest level of that building
            return max((int(b.lv) for b in getattr(st, "builds", None) or []
                        if int(b.id) == cid), default=0)
        return None

    def _status(self, kind: str, task: dict) -> str:
        """"done" / "open" (short of target) / "unknown"."""
        cfg = self._cfg()
        if not cfg:
            return "unknown"
        try:
            row = cfg.table(dict(self._TABLE)[kind]).get(task.get("id")) or {}
        except Exception:
            row = {}
        parts = str(row.get("cond") or "").split(",")
        if not row.get("show_progress") or len(parts) < 3 or not parts[2].strip().isdigit():
            return "unknown"
        target = int(parts[2])
        progress = int(task.get("progress", 0) or 0)
        try:
            mine = self._client_progress(int(parts[0]), int(parts[1]))
        except (TypeError, ValueError):
            mine = None
        if mine is not None:
            progress = max(progress, mine)
        return "done" if progress >= target else "open"

    def applies(self, state: GameState, actions: Actions) -> bool:
        import time as _time
        self._state_ref = state
        sig = tuple(sorted((kind, t.get("id")) for key, kind in self._KINDS
                           for t in self._tasks(state, key)))
        if sig != self._sig:
            self._sig = sig
            self._seen.clear()
        tasks = [(kind, t) for key, kind in self._KINDS for t in self._tasks(state, key)
                 if t.get("id") is not None]
        now = _time.time()
        self._note_held(state, tasks, now)
        # 1) finished tasks: claim now, no throttle (one per tick)
        for kind, t in tasks:
            if ((kind, t["id"]) not in self._seen and self._status(kind, t) == "done"
                    and not self._waiting(kind, t, now)):
                self._pending = (kind, t["id"])
                return True
        # 1b) a re-check in progress: try EVERY unfinished task, one per tick (it used to try
        # only the first one — a task that can never complete, like 'conquer a Lv4 land', sat
        # first for ever and the finished ones behind it were never claimed)
        if self._next_recheck(tasks, now):
            return True
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        # 2) unknown status: one attempt per sweep, once per task set
        for kind, t in tasks:
            if ((kind, t["id"]) not in self._seen and self._status(kind, t) == "unknown"
                    and not self._waiting(kind, t, now)):
                self._pending = (kind, t["id"])
                return True
        # 3) "unfinished" ones now and then, in case our progress is stale
        if not self._last_recheck:
            # soon after (re)start, not a whole period later: the agent restarts often and a
            # 30-minute first wait meant a finished client-judged task was never tried
            self._last_recheck = now - self.recheck_s + self.first_recheck_s
        elif now - self._last_recheck >= self.recheck_s:
            self._last_recheck = now
            # a finished one still listed was refused or got no answer: step 1 tries it again
            self._seen -= {(k, t["id"]) for k, t in tasks if self._status(k, t) == "done"}
            opens = [(k, t) for k, t in tasks if self._status(k, t) == "open"]
            for kind, t in opens:
                self._seen.discard((kind, t["id"]))
            self._recheck_queue = [(k, t["id"]) for k, t in opens]
            return self._next_recheck(tasks, now)
        return False

    def _next_recheck(self, tasks, now: float) -> bool:
        while self._recheck_queue:
            kind, tid = self._recheck_queue.pop(0)
            t = next((t for k, t in tasks if k == kind and t["id"] == tid), None)
            if t is not None and not self._waiting(kind, t, now):
                self._pending = (kind, tid)
                return True
        return False

    # ---- a reward storage has no room for --------------------------------- #
    def _wasteful(self, state: GameState, kind: str, task: dict) -> bool:
        from nta_agent.execution.chest_hold import Chest, waste
        storage, cfg = ClaimTreasures._storage(state), self._cfg()
        if not storage or not cfg:
            return False
        try:
            row = cfg.table(dict(self._TABLE)[kind]).get(task.get("id")) or {}
            parts = [[int(x) for x in p.split(",")] for p in str(row.get("reward") or "").split("|")
                     if p]
        except Exception:
            return False
        names = {1: "cereal", 2: "timber", 3: "stone"}
        if not parts or any(len(p) < 3 or p[0] not in names for p in parts):
            return False                     # also holds iron, books, ...: never waits
        basic = {names[p[0]]: p[2] for p in parts}
        return waste(Chest(0, "", "", "", basic), *storage) > 0

    def _note_held(self, state: GameState, tasks, now: float) -> None:
        """Start the clock of each reward that does not fit; forget those that fit or are gone.
        A finished task has its own clock: waiting begins when it could be claimed."""
        if self._held is None:
            self._held = self._read_held()
        held = {}
        for kind, t in tasks:
            if self._wasteful(state, kind, t):
                key = self._hold_key(kind, t)
                held[key] = min(now, float(self._held.get(key) or now))
        if held != self._held:
            self._held = held
            if self.hold_path:
                try:
                    Path(self.hold_path).write_text(json.dumps(held), encoding="utf-8")
                except OSError:
                    pass

    def _read_held(self) -> dict:
        try:
            d = json.loads(Path(self.hold_path).read_text(encoding="utf-8"))
            return {str(k): float(v) for k, v in d.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _hold_key(self, kind: str, task: dict) -> str:
        return f"{kind}:{task.get('id')}:{self._status(kind, task)}"

    def _waiting(self, kind: str, task: dict, now: float) -> float:
        """When this reward is claimed at the latest, 0 = it need not wait."""
        since = (self._held or {}).get(self._hold_key(kind, task))
        return since + self.HOLD_S if since is not None and now - since < self.HOLD_S else 0

    def act(self, actions: Actions) -> None:
        if not self._pending:
            return
        kind, tid = self._pending
        self._pending = None
        self._seen.add((kind, tid))  # attempted once per cycle, win or lose
        claim = {"guide": actions.claim_task,
                 "other": actions.claim_other_task,
                 "today": actions.claim_today_task}[kind]
        self._cooldown = self.sweep_every
        try:
            claim(tid)
            self._refused.pop((kind, tid), None)
        except Exception as e:  # "not complete" is the expected case — stay quiet, retry later
            self._refused[(kind, tid)] = str(e)[:160]

    def view(self, state: GameState) -> list[dict]:
        """The tasks for the dashboard: what each asks, how far it is, why a claim failed."""
        import time as _time
        self._state_ref = state
        out = []
        for key, kind in self._KINDS:
            for t in self._tasks(state, key):
                done = self._status(kind, t) == "done"
                out.append({"kind": kind, "text": self._text(kind, t), "done": done,
                            "wait_until": self._waiting(kind, t, _time.time()) if done else 0,
                            "why": self._why(kind, t) if done else ""})
        return out

    def _why(self, kind: str, task: dict) -> str:
        from nta_agent.runtime.decision_service import ecode_reason
        err = self._refused.get((kind, task.get("id")), "")
        return ecode_reason(self._cfg(), err) or err

    def _text(self, kind: str, task: dict) -> str:
        cfg = self._cfg()
        if not cfg:
            return ""

        def say(ref: str) -> str:
            table, _, key = ref.partition(".")
            try:
                rows = cfg.table(table)
            except Exception:
                return ref
            row = rows.get(int(key) if key.isdigit() else key) or {}
            return row.get("vi") or row.get("en") or ""
        try:
            row = cfg.table(dict(self._TABLE)[kind]).get(task.get("id")) or {}
        except Exception:
            return ""
        text = say(str(row.get("desc") or ""))
        for i, p in enumerate(str(row.get("params") or "").split("|")):
            text = text.replace("{%d}" % i, say(p) if "." in p else p)
        return text


@dataclass
class HealRouting:
    """Route wounded armies to the nearest fort/city to heal (passive server-side).

    Best-effort: keeps farming armies healthy so the occupy loop never stalls on
    weakened troops. Heal itself is automatic while an army sits at a fort/city;
    this rule only does the routing.
    """
    name: str = "heal_routing"
    fort_capacity: int = 5      # armies a heal node holds (maxArmyCount; refine live)
    check_every: int = 4        # ticks between get_player_armys() sweeps
    max_route_per_tick: int = 1
    on_event: object = None
    locked_source: object = None  # callable -> army-uid set the ArmyComposer owns (skip them)
    forts_source: object = None   # callable -> built-fort cell indices (chunk decode)
    _cooldown: int = 0
    _pending: object = None

    def applies(self, state: GameState, actions: Actions) -> bool:
        if not state.main_city_index:
            return False
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        from nta_agent.execution.army_health import (
            army_is_wounded,
            army_wound_frac,
            is_idle,
            nearest_heal_node,
        )
        from nta_agent.execution.territory import build_territory
        armies = actions.get_player_armys()
        if self.locked_source is not None:  # don't route the composer's strike armies
            try:
                locked = {str(u) for u in (self.locked_source() or ())}
            except Exception:
                locked = set()
            if locked:
                armies = [a for a in armies if str(a.get("uid")) not in locked]
        self._cooldown = self.check_every
        terr = build_territory(state, forts=_forts_from(self.forts_source))
        nodes = {terr.main_city} | {f.index for f in terr.forts}
        occupancy: dict[int, int] = {}
        for a in armies:
            idx = int(a.get("index", 0) or 0)
            if idx in nodes:
                occupancy[idx] = occupancy.get(idx, 0) + 1
        # Only route IDLE wounded armies — a marching/fighting/recruiting/leveling
        # army can't be moved (server rejects: ecode.500020/500036/...).
        from nta_agent.execution.army_health import leveling_pawn_uids
        lving = leveling_pawn_uids(state)  # in the drill ground: can't move (500080)
        candidates = [a for a in armies
                      if army_is_wounded(a) and is_idle(a)
                      and int(a.get("index", 0) or 0) not in nodes
                      and not any(str(p.get("uid")) in lving for p in (a.get("pawns") or []))]
        candidates.sort(key=army_wound_frac, reverse=True)
        pending = []
        for a in candidates[: self.max_route_per_tick]:
            node = nearest_heal_node(int(a["index"]), terr, occupancy, self.fort_capacity)
            if node is None:
                continue
            occupancy[node] = occupancy.get(node, 0) + 1  # reserve the slot
            pending.append((a, node))
        self._pending = pending
        if pending and self.on_event:
            self.on_event("heal_routing", {"count": len(pending),
                                           "armies": [a.get("uid") for a, _ in pending]})
        return bool(pending)

    def act(self, actions: Actions) -> None:
        for army, node in self._pending or []:
            actions.move_cell_army([army], node)
        self._pending = None


@dataclass
class ReviveInjured:
    """Revive dead pawns (``player.injuryPawns``) into a home army (deterministic).

    Best-effort, cost-aware: reviving spends resources + a curing-queue slot +
    time, and the slot/free-count limits are policy-driven (not fixed), so we
    cap per tick, keep a resource floor, and let the server enforce limits —
    backing off on rejection instead of hard-coding them.
    """
    name: str = "revive_injured"
    max_per_tick: int = 1
    capacity_hint: int = 9      # per-army pawn cap hint; server (500019) is truth
    min_cereal: int = 200       # resource floor: don't drain the economy reviving
    fail_cooldown: int = 8
    full_cooldown: int = 60     # no revive room (armies + army cap full) -> wait longer
    on_event: object = None
    profile: object = None
    origin_source: object = None  # callable(pawn uid) -> the army uid the pawn died in (OriginBook)
    missing_skip_s: float = 3600.0  # a pawn the server says is gone (500017): leave it this long
    cost_source: object = None    # callable -> {pawn_id: base cost} of THIS match
    cereal_need: int = 0          # cereal of the next revive: every other cereal user leaves it
    _cooldown: int = 0
    _injured: object = None
    _skip: dict = field(default_factory=dict)   # pawn uid -> retry-after (epoch s)

    def _revive_cost(self, pawn) -> int:
        from nta_agent.execution.injury import revive_cereal
        costs, table = None, 0
        if self.cost_source is not None:
            try:
                costs = self.cost_source()
            except Exception:
                costs = None
        try:
            from nta_agent.data.config import GameConfig
            table = int(GameConfig.load().pawn_recruit_cost(int(pawn.get("id", 0) or 0))
                        .get("cereal", 0) or 0)
        except Exception:
            table = 0
        return revive_cereal(pawn, costs, table)

    def _enabled(self) -> bool:
        if self.profile is None:
            return True
        rev = getattr(self.profile, "revive", None) or {}
        return bool(rev.get("enabled", True))

    def applies(self, state: GameState, actions: Actions) -> bool:
        # Reviving comes first for cereal (user 2026-12-22): the next revive's price is
        # held back from leveling, the composer and recruiting — known every tick, even
        # while this rule backs off.
        from nta_agent.execution.injury import best_injured
        player = (state.raw or {}).get("player") or {}
        import time as _time
        now = _time.time()
        injured = [p for p in (player.get("injuryPawns") or [])
                   if self._skip.get(str(p.get("uid")), 0) <= now]
        on = bool(state.main_city_index) and self._enabled()
        nxt = best_injured(injured) if on else None
        self.cereal_need = self._revive_cost(nxt) if nxt else 0
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        if not on:
            return False
        if state.resources.cereal < max(self.min_cereal, self.cereal_need):
            return False                # wait for it quietly (no 500012 every few ticks)
        self._injured = injured
        return bool(self._injured)

    def act(self, actions: Actions) -> None:
        from nta_agent.execution.injury import best_injured, revive_target
        main = actions.main_city_index()
        armies = actions.get_player_armys()
        for _ in range(self.max_per_tick):
            pawn = best_injured(self._injured)
            if pawn is None:
                break
            origin = None
            if self.origin_source is not None:
                try:
                    origin = self.origin_source(str(pawn.get("uid")))
                except Exception:
                    origin = None
            army_uid, army_name = revive_target(armies, main, self.capacity_hint, origin=origin)
            try:
                try:
                    actions.cure_injury_pawn(main, army_uid, army_name, str(pawn.get("uid")))
                except Exception as e:
                    # the origin army is busy (leveling / curing reads as 'army not found'):
                    # the rescue army takes the pawn, the rescue service brings it home
                    if army_uid and "ecode.500011" in str(e):
                        army_uid, army_name = revive_target(
                            [a for a in armies if str(a.get("uid")) != army_uid], main,
                            self.capacity_hint)
                        actions.cure_injury_pawn(main, army_uid, army_name, str(pawn.get("uid")))
                    else:
                        raise
            except Exception as e:
                self._cooldown = self.fail_cooldown  # full army / no slot / cost -> back off
                # Can't create a new army to revive into: the army cap is reached
                # (500054) or the area is army-full (500037). Every city army being
                # full made revive_target fall back to "create new", which then can't.
                # Expected until an army frees up — back off quietly, don't spam.
                if any(c in str(e) for c in ("ecode.500054", "ecode.500037")):
                    self._cooldown = self.full_cooldown
                    return
                # 'pawn does not exist' for a pawn still listed as dead: it was the best pick
                # every time, so it blocked every other revive (live 2026-12-21, once a
                # minute). Set it aside and say which pawn it is.
                if "ecode.500017" in str(e):
                    import time as _time
                    self._skip[str(pawn.get("uid"))] = _time.time() + self.missing_skip_s
                    self._cooldown = 0
                    if self.on_event:
                        self.on_event("revive_skip", {
                            "pawn": pawn.get("uid"), "id": pawn.get("id"), "lv": pawn.get("lv"),
                            "dead_time": pawn.get("deadTime"), "into": army_name or army_uid})
                    return
                raise
            self._injured = [p for p in self._injured
                             if str(p.get("uid")) != str(pawn.get("uid"))]
            if self.on_event:
                self.on_event("revive_injured", {"pawn": pawn.get("uid"),
                                                 "id": pawn.get("id"), "into": army_name or army_uid})
            armies = actions.get_player_armys()  # refresh occupancy for the next revive


LVING_QUEUE = 6    # pawns the drill ground takes at once (engine isPawnLvingQueueFull)


@dataclass
class Leveling:
    """Run the exp-book leveling cycle over the FARM GROUP (profile.army.group,
    up to ~5 armies) + an agent-created LEVELING army (buffer). Best-effort.

    Inert until configured (enabled + target_lv). The agent pulls under-target
    pawns from the farm group into a new leveling army, levels them (PawnLving),
    and swaps ready pawns back into the farm group when it is home. Verified live:
    PawnLving costs exp_book + queues ~240s -> lv+1. (Create/dismiss army params
    to re-confirm live once a workable multi-army state exists.)"""
    name: str = "leveling"
    check_every: int = 4
    dig_live_source: object = None  # callable -> bool: a dig is on (leave its group alone)
    excluded_source: object = None  # callable -> uids a higher-priority owner holds (ArmyClaims)
    on_event: object = None
    profile: object = None
    trip: object = None             # LevelTrip: one farm army home to level a batch
    hold_source: object = None      # callable -> uids a group strike needs: nothing new queued
    cereal_hold_source: object = None  # callable -> cereal kept for a higher use (revive)
    _cooldown: int = 0
    _pending: object = None
    _trip_lv: int = 0

    def _cereal(self, state) -> int:
        """Cereal leveling may spend: what's left after the revive's hold."""
        have = int(state.resources.cereal or 0)
        if self.cereal_hold_source is not None:
            try:
                have -= int(self.cereal_hold_source() or 0)
            except Exception:
                pass
        return max(have, 0)

    def _held(self) -> set:
        try:
            return {str(u) for u in (self.hold_source() or ())} if self.hold_source else set()
        except Exception:
            return set()

    def _queue_uids(self, state) -> set:
        from nta_agent.execution.army_health import leveling_pawn_uids
        return leveling_pawn_uids(state)

    def _step_cost(self, pawn) -> dict:
        """Cereal + books for this pawn's next level ({} when unknown)."""
        if getattr(self, "_rows", None) is None:
            try:
                from nta_agent.data.config import GameConfig
                self._rows = GameConfig.load().table("pawnAttr")
            except Exception:
                self._rows = {}
        from nta_agent.execution.level_trip import step_cost
        cmap = self.trip.cost_map() if self.trip is not None else {}
        step = step_cost(self._rows, pawn, cmap)
        return {"lương": step["cereal"], "sách": step["books"]} if step else {}

    def _trip_step(self, state, actions, trip, armies, target) -> bool:
        """Drive the active leveling trip: march its army home, queue its batch one pawn
        a check, end the trip when the queued pawns have gone up a level."""
        from nta_agent.execution.army_health import is_idle
        from nta_agent.execution.level_trip import _under
        from nta_agent.execution.leveling import LevelAction
        uid = str(trip["uid"])
        army = next((a for a in armies if str(a.get("uid")) == uid), None)

        def end(why):
            self.trip.finish()
            if self.on_event:
                self.on_event("level_trip_done", {
                    "army": (army or {}).get("name") or uid, "why": why,
                    "leveled": len(trip.get("queued") or {})})
            return False
        if army is None:
            return end("đội không còn")
        if self.trip.expired():
            return end("quá giờ")
        queued = trip.get("queued") or {}
        lv_now = {str(p.get("uid")): int(p.get("lv", 0) or 0) for p in army.get("pawns") or []}
        finished = all(lv_now.get(u, 10 ** 6) > lv for u, lv in queued.items())
        q = self._queue_uids(state)
        todo = []
        if len(queued) < int(trip["k"]) and state.resources.exp_book > 0:
            todo = [p for p in _under(army, target)
                    if str(p.get("uid")) not in q and str(p.get("uid")) not in queued]
        if uid in self._held():            # the group needs it: only what is queued goes on
            todo = []
        if not todo and (not queued or finished):
            return end("xong" if queued else "không còn gì để nâng, hoặc nhóm đang cần đội này")
        if not todo or not is_idle(army):
            return False                   # leveling / marching: wait
        # the snapshot may lag what we queued: those not a level up yet are still in there
        if len(q | {u for u, lv in queued.items() if lv_now.get(u, 10 ** 6) <= lv}) >= LVING_QUEUE:
            return False                   # the drill ground is full: wait for a place
        main = actions.main_city_index()
        here = int(army.get("index", 0) or 0)
        if here != main:
            self._pending = LevelAction(kind="home", index=here, level_uid=uid)
            return True
        p = todo[0]
        need = self._step_cost(p)
        short = [k for k, have in (("lương", self._cereal(state)),
                                   ("sách", state.resources.exp_book))
                 if need.get(k, 0) > have]
        if short:                          # wait for it here (no refused call, no backoff)
            key = (str(p.get("uid")), tuple(short))
            if self.on_event and getattr(self, "_trip_wait_said", None) != key:
                self._trip_wait_said = key
                self.on_event("level_trip_wait", {
                    "army": army.get("name") or uid, "short": short,
                    "need": {k: need.get(k, 0) for k in short},
                    "have": {"lương": self._cereal(state),
                             "sách": state.resources.exp_book}})
            return False
        self._trip_lv = int(p.get("lv", 0) or 0)
        self._pending = LevelAction(kind="level", index=main, level_uid=uid,
                                    pawn_uid=str(p.get("uid")))
        if self.on_event:
            self.on_event("leveling", {"kind": "level", "pawn": str(p.get("uid")), "trip": True})
        return True

    def applies(self, state: GameState, actions: Actions) -> bool:
        cfg = getattr(self.profile, "leveling", None) or {}
        if not cfg.get("enabled"):
            return False
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        from nta_agent.execution.leveling import find_leveling_army, next_level_action
        from nta_agent.execution.profile import leveling_groups
        # only DIRECT groups (in-place leveling); buffer groups belong to BufferLeveling.
        # Legacy profiles (no groups) = one direct group = the active formation.
        direct = next((g for g in leveling_groups(self.profile) if g["mode"] == "direct"), None)
        if direct is None:
            return False  # no direct group designated
        target = int(direct.get("target_lv") or cfg.get("target_lv", 0) or 0)
        if not target:
            return False
        group = {str(u) for u in direct["armies"]}
        armies = actions.get_player_armys()
        self._cooldown = self.check_every
        trip = self.trip.active() if self.trip is not None else None
        if trip is not None:   # one army is home for a batch: only it levels now
            return self._trip_step(state, actions, trip, armies, target)
        excl = _held_elsewhere(self.excluded_source)
        farm_armies = [a for a in armies if str(a.get("uid")) in group
                       and str(a.get("uid")) not in excl]
        level_army = find_leveling_army(armies)
        if not farm_armies:
            return False
        main = actions.main_city_index()
        # Only IDLE farm armies AT the city can have pawns pulled/swapped —
        # ChangePawnArmy/ExchangePawnArmy reject a marching or fighting army
        # (ecode.500020 "Đang hành quân"). Operate on those, and let leveling
        # proceed whenever at least ONE farm army is idle at home (not only when
        # ALL are) — the farm armies are usually out farming, so requiring all
        # home meant leveling never ran.
        from nta_agent.execution.army_health import is_idle
        home_farm = [a for a in farm_armies
                     if is_idle(a) and int(a.get("index", 0) or 0) == main]
        # While a dig is on the farm group IS the dig group: don't pull, swap or
        # level-in-place its pawns (that parks an army in the drill ground and the
        # dig waits on it). Pawns already in the leveling army keep going.
        dig_live = False
        if self.dig_live_source is not None:
            try:
                dig_live = bool(self.dig_live_source())
            except Exception:
                dig_live = False
        if dig_live:
            home_farm = []
        held = self._held()
        home_farm = [a for a in home_farm if str(a.get("uid")) not in held]
        q = self._queue_uids(state)
        act = next_level_action(home_farm, level_army, target, farm_home=bool(home_farm),
                                queue_uids=q,   # full: nothing more to level, swaps go on
                                exp_book=state.resources.exp_book if len(q) < LVING_QUEUE else 0,
                                max_leveling=int(cfg.get("max_leveling", 1) or 1))
        if act is not None and act.kind == "level" and self.cereal_hold_source is not None:
            # in place too: the revive's cereal comes first
            pawn = next((p for a in home_farm + ([level_army] if level_army else [])
                         for p in a.get("pawns") or [] if str(p.get("uid")) == str(act.pawn_uid)),
                        None)
            need = self._step_cost(pawn).get("lương", 0) if pawn else 0
            if need and need > self._cereal(state):
                act = None
        self._pending = act
        if act and self.on_event:
            self.on_event("leveling", {"kind": act.kind,
                                       "pawn": act.pawn_uid or act.ready_uid})
        return act is not None

    fail_cooldown: int = 12
    quiet_cooldown: int = 24
    # Benign "already doing it / can't right now" ecodes: back off QUIETLY (no
    # error). 500079 = pawn already in the leveling queue (a PawnLving succeeded
    # but the queue/LVING state isn't synced into our snapshot yet — state
    # freshness, like the build queue); 500020 = the army started marching.
    # 500079 already-queued, 500020 army-marching, 500012 not-enough-resources
    # (exp-book ran out; a stale estimate let it try — wait, don't spam).
    # 500101 = the drill ground's queue is full.
    QUIET_ECODES = ("500079", "500020", "500012", "500101")
    res_cooldown: int = 120    # ~10min: exp-books won't appear soon

    def act(self, actions: Actions) -> None:
        a = self._pending
        self._pending = None
        if a is None:
            return
        in_trip = (self.trip is not None and self.trip.active() is not None
                   and str(self.trip.active()["uid"]) == str(a.level_uid))
        try:
            if a.kind == "home":
                actions.move_cell_army([{"uid": a.level_uid, "index": a.index}],
                                       actions.main_city_index())
                return
            if a.kind == "level":
                try:
                    actions.pawn_lving(a.index, a.level_uid, a.pawn_uid)
                except Exception as e:
                    if in_trip and "500079" in str(e):   # already queued: count it
                        self.trip.note_queued(a.pawn_uid, self._trip_lv)
                    raise
                if in_trip:
                    self.trip.note_queued(a.pawn_uid, self._trip_lv)
            elif a.kind == "swap":
                actions.exchange_pawn_army(a.index, a.farm_uid, a.low_uid, a.ready_uid,
                                           army_uid2=a.level_uid)
            elif a.kind == "pull":
                actions.change_pawn_army(a.index, a.src_uid, a.pawn_uid, a.level_uid,
                                         only_change=True)
            elif a.kind == "dismiss":
                actions.dismiss_army(a.index, a.level_uid, 0)
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            if in_trip and self.on_event:   # a trip that can't go on says why
                self.on_event("level_trip_wait", {"army": a.level_uid, "ecode": ecode,
                                                  "msg": str(e)[:80]})
            if ecode in self.QUIET_ECODES:
                # expected transient — already leveling / marching / out of books.
                # Out-of-resources waits longer (books are slow to arrive).
                self._cooldown = self.res_cooldown if ecode == "500012" else self.quiet_cooldown
                if ecode == "500012":
                    _record_res_block(self, "exp_book")
                return
            # a real rejection — back off and surface it instead of spamming.
            self._cooldown = self.fail_cooldown
            if self.on_event:
                self.on_event("leveling_error", {
                    "kind": a.kind, "ecode": ecode, "msg": str(e)[:80]})
            raise


@dataclass
class BufferLeveling:
    """Leveling via buffer armies (groups in mode ``buffer``).

    Proposal (``buffer_plan.propose``) -> the player approves on the dashboard ->
    setup (merge/rename/recruit/dismiss exactly as approved, one action a tick) ->
    continuous leveling of the buffers at the main city (queue kept at 6). Spec:
    docs/superpowers/specs/2026-09-25-buffer-leveling-design.md.
    """
    name: str = "buffer_leveling"
    profile: object = None
    state_path: object = None      # buffers.json (runner sets cfg.buffers_path)
    rows: object = None            # pawnAttr table (tests inject; else GameConfig)
    on_event: object = None
    check_every: int = 2
    fail_cooldown: int = 12
    queue_cap: int = LVING_QUEUE
    # books out, marching, drill ground, already queued, queue full, cell in battle, cell full
    QUIET_ECODES = ("500012", "500020", "500080", "500079", "500101", "500036", "500037")
    territory_source: object = None  # callable -> (owned cells, centers) (runner)
    ally_source: object = None       # callable -> ally cells an army may also stand on (runner)
    excluded_source: object = None   # callable -> uids a higher-priority owner holds (ArmyClaims)
    dig_group_source: object = None  # callable -> the armies ONLY a dig holds (idle at the city they stay swap targets)
    _group_all: object = None        # every member of the levelled group (weak pawns count even while held)
    cereal_hold_source: object = None  # callable -> cereal the composer's next recruit keeps
    _excl: set = field(default_factory=set)
    _cooldown: int = 0
    _pending: object = None        # (label, callable)
    _away: set = field(default_factory=set)
    cereal_reserve: int = 0   # cereal the next level-up waits for (Recruit leaves it alone)
    _judged: bool = False     # this rule has run once: cereal_reserve is then authoritative
    group_reserve: int = 0    # cereal the group's weak pawns still to reach the buffers will take
    _last_trade: dict = field(default_factory=dict)  # buffer uid -> (pawn out, pawn in): no undoing
    pawn_cost_source: object = None  # callable -> {pawn_id: base cost} of THIS match
    _buffers: set = field(default_factory=set)
    _setup_reserved: set = field(default_factory=set)
    _sent: dict = field(default_factory=dict)  # pawn uid -> (sent at, lv, lv_time s)
    _full_at: dict = field(default_factory=dict)  # buffer name -> pawns+training when the server said 'full'

    # ---- helpers --------------------------------------------------------------
    def _rows(self):
        if self.rows is None:
            try:
                from nta_agent.data.config import GameConfig
                self.rows = GameConfig.load().table("pawnAttr")
            except Exception:
                self.rows = {}
        return self.rows

    @staticmethod
    def _barracks_lv(state) -> int:
        return max((int(b.lv) for b in (state.builds or []) if int(b.id) == 2004), default=0)

    def _group(self):
        if self.profile is None:
            return None
        from nta_agent.execution.profile import leveling_groups
        return next((g for g in leveling_groups(self.profile) if g["mode"] == "buffer"), None)

    def _emit(self, kind, detail):
        if self.on_event:
            self.on_event(kind, detail)

    @staticmethod
    def _setup_steps(proposal) -> list[tuple]:
        steps: list[tuple] = [("dismiss", uid) for uid in (proposal.get("dismiss") or [])]
        for b in proposal.get("buffers") or []:
            for m in b.get("merge") or []:
                steps.append(("merge", b["base_uid"], m["from_uid"], m["pawn_uid"],
                              m.get("swap_out")))
            if b.get("base_uid"):
                steps.append(("rename", b["base_uid"], b["name"]))
            for ptype, n in (b.get("recruit") or {}).items():
                steps += [("recruit", b["name"], int(ptype), k) for k in range(int(n))]
        return steps

    # ---- rule -----------------------------------------------------------------
    def applies(self, state: GameState, actions: Actions) -> bool:
        ok = self._applies(state, actions)
        self._remember_reserve()
        return ok

    def _remember_reserve(self) -> None:
        """Keep the reserve on disk: after a restart Recruit runs BEFORE this rule's first check
        and must already know it (live 2026-10-15: the very first tick opened a new army D2)."""
        if not self._judged or self.state_path is None:
            return
        try:
            from nta_agent.runtime import buffers as bstate
            st = bstate.load(self.state_path)
            kept = self.reserve_now()
            if int(st.get("cereal_reserve") or 0) != kept:
                st["cereal_reserve"] = kept
                bstate.save(self.state_path, st)
        except Exception:
            pass

    def _applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        grp = self._group()
        if grp is None or self.state_path is None or not state.main_city_index:
            self.cereal_reserve = 0
            self.group_reserve = 0
            return False
        self._cooldown = self.check_every
        self._judged = True
        from nta_agent.execution import buffer_plan as bp
        from nta_agent.runtime import buffers as bstate
        armies = actions.get_player_armys()
        main = int(state.main_city_index)
        st = bstate.load(self.state_path)
        # chat pawn moves / a dig / the composer outrank buffer swaps (ArmyClaims): their armies
        # are neither swap targets nor donors
        self._excl = _held_elsewhere(self.excluded_source)
        members = {str(u) for u in grp["armies"]}
        # The dig holds its group for HOURS: its weak pawns must still count (else nothing is
        # levelled the whole time) and an army the dig only holds, standing idle at the city
        # (a heal trip), is a fine swap target. The chat's / composer's armies stay untouchable.
        from nta_agent.execution.army_health import is_idle as _idle
        group_all = [a for a in armies if str(a.get("uid")) in members]
        dig_only = _held_elsewhere(self.dig_group_source)
        for a in group_all:
            u = str(a.get("uid"))
            if (u in dig_only and u in self._excl and _idle(a)
                    and int(a.get("index", 0) or 0) == main):
                self._excl.discard(u)
        group_armies = [a for a in group_all if str(a.get("uid")) not in self._excl]
        self._group_all = group_all

        self.group_reserve = (self._group_need(state, st.get("proposal") or {}, armies, group_all,
                                               grp["target_lv"]) if st["approved"] else 0)
        if not st["approved"]:
            spares = [a for a in armies if str(a.get("uid")) not in members
                      and not str(a.get("name", "")).startswith("Nâng Cấp")]
            prop = bp.propose(group_all, spares, grp["target_lv"], rows=self._rows(),
                              barracks_lv=self._barracks_lv(state),
                              exp_book=int(state.resources.exp_book or 0),
                              army_count=len(armies), army_cap=len(armies),
                              buffer_size=_army_pawn_cap(state))
            old = st.get("proposal") or {}
            if ({k: v for k, v in prop.items() if k != "books_have"}
                    != {k: v for k, v in old.items() if k != "books_have"}):
                bstate.set_proposal(self.state_path, prop)
            return False  # nothing happens before the player approves
        proposal = st.get("proposal") or {}
        by_uid = {str(a.get("uid")): a for a in armies}
        # While setting up, hold the armies the approved plan uses (base, merge
        # sources, dismissals) — live 2026-09-26 expansion sent D1/D5 out mid-setup.
        self._setup_reserved = set() if st["setup_done"] else {
            str(u) for u in ([b.get("base_uid") for b in proposal.get("buffers") or []]
                             + [m.get("from_uid") for b in proposal.get("buffers") or []
                                for m in b.get("merge") or []]
                             + list(proposal.get("dismiss") or []))
            if u}
        if st["setup_done"]:
            self._reopen_short(state, proposal, by_uid, st)
        if not st["setup_done"]:
            done = set(st.get("done") or [])
            self._setup_cereal(proposal, done)
            for step in self._setup_steps(proposal):
                sid = ":".join(str(x) for x in step)
                if sid not in done:
                    if step[0] == "recruit" and not self._recruit_is_moot(step, proposal, by_uid):
                        price = self._recruit_price(int(step[2]))
                        if price and int(state.resources.cereal or 0) < price:
                            return False   # can't pay yet: wait quietly (no 500012 every check)
                    return self._plan_setup(step, sid, by_uid, main, actions, st)
            st["setup_done"] = True
            bstate.save(self.state_path, st)
            self._setup_reserved = set()
            self._emit("buffer_setup", {"done": True})
        if self._plan_travel(state, proposal, armies, group_armies, main, grp["target_lv"],
                             actions, st):
            return True
        return self._plan_level(state, proposal, armies, group_armies, main,
                                grp["target_lv"], actions)

    def away_uids(self) -> set[str]:
        """Main armies currently stepping over to / swapping with a buffer. Also read from
        buffers.json so it holds right after a restart (OccupyCell runs before this rule)."""
        out = set(self._away)
        if self.state_path is not None:
            from nta_agent.runtime import buffers as bstate
            for r in (bstate.load(self.state_path).get("buffers") or {}).values():
                if r.get("phase") == "swap" and r.get("target"):
                    out.add(str(r["target"]))
        return out

    def buffer_uids(self) -> set[str]:
        """Armies occupy must leave alone: the buffers, and — during setup — the
        armies the approved plan draws from. Also read from buffers.json so it holds
        right after a restart (OccupyCell runs before this rule in a tick)."""
        out = set(self._buffers) | set(self._setup_reserved)
        if self.state_path is not None:
            from nta_agent.runtime import buffers as bstate
            st = bstate.load(self.state_path)
            if st.get("approved"):
                out |= {str(b.get("base_uid")) for b in (st.get("proposal") or {}).get("buffers") or []
                        if b.get("base_uid")}
                out |= {str(u) for u in (st.get("buffers") or {})}
        return out

    def _group_order(self) -> dict:
        """{army uid: position} in the player's saved group order (a stable tie-break)."""
        grp = self._group()
        return {str(u): i for i, u in enumerate((grp or {}).get("armies") or [])}

    def _plan_travel(self, state, proposal, armies, group_armies, main, target, actions, st):
        """Per buffer: leveling -> travel (to an owned cell next to its target main
        army, re-aimed whenever that army moves) -> swap (the main army steps over;
        one same-type exchange a tick) -> home (back to the city) -> leveling."""
        from nta_agent.execution import buffer_plan as bp
        from nta_agent.execution.army_health import is_idle, leveling_pawn_uids
        from nta_agent.runtime import buffers as bstate
        group_all = self._group_all if self._group_all is not None else group_armies
        weak_types = set(bp.demand(group_all, target))
        names = {b["name"]: weak_types | {int(t) for t in (b.get("types") or {})}
                 for b in proposal.get("buffers") or []}
        by_uid = {str(a.get("uid")): a for a in armies}
        bufs = [a for a in armies if str(a.get("name", "")) in names]
        members = {str(a.get("uid")) for a in group_all}
        spares_home = [a for a in armies
                       if str(a.get("uid")) not in members and str(a.get("name", "")) not in names
                       and str(a.get("uid")) not in self._excl
                       and int(a.get("index", 0) or 0) == main and is_idle(a)]
        # only as many pawns per type as the group has weak ones are worth leveling
        worth, _started = bp.levelable(bufs, group_all, target, names,
                                       in_progress=leveling_pawn_uids(state))
        self._buffers = {str(a["uid"]) for a in bufs}
        recs = st.setdefault("buffers", {})
        if st.get("hero_homes"):   # a hero that is gone (died / dismissed) has no home to keep
            alive = {str(p.get("uid")) for a in armies for p in a.get("pawns") or []}
            st["hero_homes"] = {k: v for k, v in st["hero_homes"].items() if k in alive}
        queued = leveling_pawn_uids(state)
        owned = set()
        if self.territory_source is not None:
            try:
                owned = set(self.territory_source()[0])
            except Exception:
                owned = set()
        ally: set = set()
        if self.ally_source is not None:
            try:
                ally = set(self.ally_source())
            except Exception:
                ally = set()
        occupancy: dict[int, int] = {}
        for a in armies:
            occupancy[int(a.get("index", 0) or 0)] = occupancy.get(int(a.get("index", 0) or 0), 0) + 1
        books = int(state.resources.exp_book or 0)
        barracks = self._barracks_lv(state)
        planned = None
        for buf in bufs:
            uid = str(buf["uid"])
            rec = recs.setdefault(uid, {"name": buf.get("name"), "phase": "leveling",
                                        "target": None, "cell": None})
            bidx = int(buf.get("index", 0) or 0)
            if rec["phase"] == "leveling":
                if bidx != main or not is_idle(buf) or any(
                        str(p["uid"]) in queued for p in buf.get("pawns") or []):
                    continue
                # shape THIS buffer for ITS OWN stable target (designated types, the player's
                # group order) and never undo the trade it just made: the old shared
                # `weakest` flipped with the server's army order and the buffers swapped
                # pawns with a spare back and forth for hours
                des = next((b.get("types") or {} for b in proposal.get("buffers") or []
                            if b.get("name") == buf.get("name")), {})
                own = bp.own_target(group_all, des, target, self._group_order())
                trades = (bp.reshape(buf, own, spares_home, target)
                          if own is not None and spares_home else [])
                last = self._last_trade.get(uid)
                if last:
                    trades = [t for t in trades if not (t[0] == last[1] and t[2] == last[0])]
                if trades and planned is None:  # fit the buffer's types first (P2)
                    out_uid, spare_uid, in_uid = trades[0]

                    def trade(o=out_uid, s=spare_uid, i=in_uid, b=uid):
                        actions.exchange_pawn_army(main, b, o, i, army_uid2=s)
                        self._last_trade[b] = (o, i)
                        self._emit("buffer_reshape", {"buffer": b, "out": o, "spare": s, "in": i})
                    planned = ("reshape", trade)
                    continue
                todo = [p for p in buf.get("pawns") or []
                        if int(p["id"]) in names[buf["name"]] and int(p.get("lv", 0) or 0) < target
                        and str(p["uid"]) in worth
                        and (bp.level_step(self._rows(), int(p["id"]), int(p.get("lv", 0) or 0))
                             or {"books": 1e9})["books"] <= books
                        and (bp.level_step(self._rows(), int(p["id"]), int(p.get("lv", 0) or 0))
                             or {"barracks_lv": 1e9})["barracks_lv"] <= barracks]
                tgt = None if todo else bp.pick_target(group_armies, buf, target, st.get("hero_homes"))
                if tgt is None:
                    continue
                rec.update(phase="travel", target=tgt, cell=None)
                self._emit("buffer_travel", {"buffer": uid, "target": tgt})
            mainarmy = by_uid.get(str(rec.get("target")))
            if rec["phase"] in ("travel", "swap") and (
                    mainarmy is None or str(rec.get("target")) in self._excl):
                # gone, or a higher-priority owner (chat move / dig / composer) took it
                rec.update(phase="home", target=None, cell=None)
                mainarmy = None
            if rec["phase"] == "travel":
                midx = int(mainarmy.get("index", 0) or 0)
                if bidx == midx:
                    rec.update(phase="swap", cell=midx)
                else:
                    cell = midx if midx == main else bp.meeting_cell(midx, owned, occupancy)
                    if cell is None and midx in owned | ally and occupancy.get(midx, 0) < 5:
                        cell = midx   # no owned neighbour: meet on the army's own cell
                    if cell is None and ally:   # the client lets armies stand on ally land too
                        cell = bp.meeting_cell(midx, ally, occupancy)
                    rec["cell"] = cell
                    if cell is None:
                        # this army can't be met at all (live 2026-10-02: 22 h stuck): aim at
                        # another one the buffer would improve instead of waiting for ever
                        others = [a for a in group_armies if str(a.get("uid")) != str(rec["target"])]
                        alt = bp.pick_target(others, buf, target, st.get("hero_homes"))
                        if alt is not None:
                            rec["target"] = alt
                            self._emit("buffer_travel", {"buffer": uid, "target": alt,
                                                         "note": "đội đích không hội quân được"})
                        continue
                    if bidx != cell:
                        if is_idle(buf) and planned is None:
                            moves = [{"uid": uid, "index": bidx}]
                            planned = ("move", lambda m=moves, c=cell: actions.move_cell_army(m, c))
                        continue
                    if is_idle(mainarmy) and planned is None:
                        rec["phase"] = "swap"
                        moves = [{"uid": str(mainarmy["uid"]), "index": midx}]
                        planned = ("move", lambda m=moves, c=cell: actions.move_cell_army(m, c))
                    continue
            if rec["phase"] == "swap":
                cell = rec.get("cell")
                midx = int(mainarmy.get("index", 0) or 0)
                if midx != cell:
                    if is_idle(mainarmy) and planned is None:  # (re)send it over
                        moves = [{"uid": str(mainarmy["uid"]), "index": midx}]
                        planned = ("move", lambda m=moves, c=cell: actions.move_cell_army(m, c))
                    continue
                if bidx != cell:
                    # the buffer left the meeting cell (live: 97x ecode.500011 over
                    # 3.5 h swapping into a cell without it) -> plan the meeting again
                    rec.update(phase="travel", cell=None)
                    continue
                if not (is_idle(mainarmy) and is_idle(buf)):
                    continue
                pairs = bp.swap_pairs(mainarmy, buf, target, st.get("hero_homes"))
                if pairs and planned is None:
                    weak, ready = pairs[0]
                    m_uid = str(mainarmy["uid"])
                    # a hero leaving its army is remembered (the pawn that takes its slot + the
                    # slot), and forgotten once it is back: a hero's position is locked except
                    # while it is being levelled, and it returns to EXACTLY where it was
                    out_home = bp.home_of_swap(mainarmy, weak, ready)
                    back = (st.get("hero_homes") or {}).get(ready)

                    def run(c=cell, m=m_uid, w=weak, r=ready, b=uid, oh=out_home, bk=back):
                        actions.exchange_pawn_army(c, m, w, r, army_uid2=b)
                        if oh or bk:
                            cur = bstate.load(self.state_path)
                            homes = dict(cur.get("hero_homes") or {})
                            if oh:
                                homes[w] = oh
                            if bk:
                                homes.pop(r, None)
                            cur["hero_homes"] = homes
                            bstate.save(self.state_path, cur)
                        self._emit("buffer_swap", {"cell": c, "main": m, "weak": w, "ready": r,
                                                   **({"hero": "out" if oh else "home"} if oh or bk else {})})
                    planned = ("swap", run)
                    continue
                if not pairs:
                    rec.update(phase="home", target=None, cell=None)
            if rec["phase"] == "home":
                if bidx == main:
                    rec.update(phase="leveling")
                elif is_idle(buf) and planned is None:
                    moves = [{"uid": uid, "index": bidx}]
                    planned = ("move", lambda m=moves: actions.move_cell_army(m, main))
        self._away = {str(r["target"]) for r in recs.values()
                      if r.get("phase") == "swap" and r.get("target")}
        bstate.save(self.state_path, st)
        if planned is not None:
            self._pending = planned
            return True
        return False

    def _reopen_short(self, state, proposal, by_uid, st) -> None:
        """A buffer that holds fewer pawns of its planned type than planned, and has room, gets
        its recruit steps back — the setup marked them all done while strays clogged the army
        (live 2026-10-03: the IMP buffer sat at 2/9 after the strays were dismissed). Pawns
        still in training count (``drillPawns`` = their type ids), so a full army isn't asked."""
        from nta_agent.execution.army_health import is_idle
        from nta_agent.runtime import buffers as bstate
        cap = _army_pawn_cap(state)
        for b in proposal.get("buffers") or []:
            rec = b.get("recruit") or {}
            buf = next((a for a in by_uid.values() if a.get("name") == b.get("name")), None)
            if not rec or buf is None or not is_idle(buf):
                continue
            training = [int(x) for x in (buf.get("drillPawns") or []) if str(x).lstrip("-").isdigit()]
            total = len(buf.get("pawns") or []) + len(training)
            if total >= cap or total >= self._full_at.get(str(b.get("name")), 10 ** 9):
                continue    # (the server already called it full at this size: wait for room)
            types = b.get("types") or {}
            for ptype in rec:
                want = int(types.get(str(ptype), types.get(ptype, 0)) or 0)
                have = (sum(1 for p in buf.get("pawns") or [] if int(p.get("id", 0) or 0) == int(ptype))
                        + training.count(int(ptype)))
                if have >= want:
                    continue
                ids = {f"recruit:{b['name']}:{int(ptype)}:{k}" for k in range(int(rec[ptype]))}
                st["done"] = [d for d in (st.get("done") or []) if d not in ids]
                st["setup_done"] = False
                bstate.save(self.state_path, st)
                self._emit("buffer_setup", {"step": f"refill:{b['name']}",
                                            "note": f"đội đệm mới có {have}/{want} lính loại {ptype} — tuyển tiếp"})

    def _setup_cereal(self, proposal, done) -> None:
        """Cereal the setup's remaining recruit steps still need: the generic top-up leaves it
        (leveling comes before it in the player's order — the buffer plan was starved by it)."""
        self.cereal_reserve = sum(
            self._recruit_price(int(step[2])) for step in self._setup_steps(proposal)
            if step[0] == "recruit" and ":".join(str(x) for x in step) not in done)

    @staticmethod
    def _recruit_is_moot(step, proposal, by_uid) -> bool:
        """The buffer already holds (or has in training) the planned pawns of this type: the
        step is moot and ``_plan_setup`` just marks it done — no price to wait for."""
        _, name, ptype, _k = step
        buf = next((a for a in by_uid.values() if a.get("name") == name), None)
        prop = next((b for b in proposal.get("buffers") or [] if b.get("name") == name), {})
        types = prop.get("types") or {}
        want = int(types.get(str(ptype), types.get(ptype, 0)) or 0)
        if not buf or not want:
            return False
        have = (sum(1 for p in buf.get("pawns") or [] if int(p.get("id", 0) or 0) == int(ptype))
                + sum(1 for x in buf.get("drillPawns") or []
                      if str(x).lstrip("-").isdigit() and int(x) == int(ptype)))
        return have >= want

    def reserve_now(self) -> int:
        """The cereal this rule keeps, also on the very first tick after a restart (Recruit runs
        before it): until it has judged once, the unfinished approved setup's recruits count."""
        if self._judged or self.state_path is None:
            return max(int(self.cereal_reserve or 0), int(self.group_reserve or 0))
        try:
            from nta_agent.runtime import buffers as bstate
            st = bstate.load(self.state_path)
            if not st.get("approved"):
                return 0
            kept = int(st.get("cereal_reserve") or 0)   # what the last check kept
            if st.get("setup_done"):
                return kept
            proposal = st.get("proposal") or {}
            done = set(st.get("done") or [])
            return max(kept, sum(self._recruit_price(int(step[2])) for step in self._setup_steps(proposal)
                                 if step[0] == "recruit" and ":".join(str(x) for x in step) not in done))
        except Exception:
            return 0

    def _group_need(self, state, proposal, armies, group_all, target) -> int:
        """Cereal the group's weak pawns will still take. A weak pawn is levelled once it is in a
        buffer, so what is left is, per type, ``weak in the group - ready - under way`` level-ups
        (the same budget ``levelable`` uses) — NOT only the pawns the buffers hold right now: once
        they are all at the target the old reserve fell to 0 while 27 weak pawns still waited for
        the swap trip, and the generic top-up spent that time's cereal on a new army (live
        2026-10-15, 10:45–11:57)."""
        try:
            from nta_agent.execution.army_health import leveling_pawn_uids
            from nta_agent.execution.buffer_plan import demand, level_step
            from nta_agent.execution.pawn_cost import cereal_cost
            weak = demand(group_all, target)
            designated = {int(t) for b in proposal.get("buffers") or [] for t in (b.get("types") or {})}
            names = {str(b.get("name")) for b in proposal.get("buffers") or []}
            queued = leveling_pawn_uids(state) | set(self._sent)
            bufs = [a for a in armies if str(a.get("name", "")) in names]
            try:
                costs = self.pawn_cost_source() if self.pawn_cost_source is not None else None
            except Exception:
                costs = None
            barracks = self._barracks_lv(state)
            total = 0
            for ptype in set(weak) | designated:
                mine = weak.get(ptype, [])
                if not mine:
                    continue
                held = [p for a in bufs for p in a.get("pawns") or [] if int(p.get("id", 0) or 0) == ptype]
                ready = sum(1 for p in held if int(p.get("lv", 0) or 0) >= target)
                under_way = sum(1 for p in held if int(p.get("lv", 0) or 0) < target
                                and str(p["uid"]) in queued)
                ops = len(mine) - ready - under_way
                if ops <= 0:
                    continue
                prices = []
                for w in mine:
                    price = 0
                    for lv in range(int(w["lv"]), target):
                        step = level_step(self._rows(), ptype, lv)
                        if step is None or step["barracks_lv"] > barracks:
                            break
                        price += cereal_cost(ptype, int(step.get("cereal", 0)), costs, lv)
                    prices.append(price)
                total += sum(sorted(prices, reverse=True)[:ops])
            return total
        except Exception:
            return int(self.group_reserve or 0)   # keep what the last check knew

    def _recruit_price(self, pid: int) -> int:
        """Cereal one recruit of ``pid`` costs (this match's price list, else the config table)."""
        from nta_agent.execution.pawn_cost import cereal_cost
        costs = None
        if self.pawn_cost_source is not None:
            try:
                costs = self.pawn_cost_source()
            except Exception:
                costs = None
        table = 0
        try:
            from nta_agent.data.config import GameConfig
            table = int(GameConfig.load().pawn_recruit_cost(pid).get("cereal", 0))
        except Exception:
            pass
        return int(cereal_cost(pid, table, costs))

    def _plan_setup(self, step, sid, by_uid, main, actions, st) -> bool:
        from nta_agent.execution.army_health import is_idle
        from nta_agent.runtime import buffers as bstate
        kind = step[0]
        # (built per kind: a literal holding every kind eagerly read step[2] of a 2-tuple
        # dismiss step -> IndexError on every check, the setup never moved)
        need = ([step[2], step[1]] if kind == "merge"
                else [step[1]] if kind in ("dismiss", "rename") else [])
        if kind == "recruit":
            # the pawn is drilled at the barracks in the city: an army standing anywhere else
            # is "not found" for the server (ecode 500011, looped for 8 h on 2026-10-14) —
            # bring the buffer home first; busy -> wait
            buf0 = next((a for a in by_uid.values() if a.get("name") == step[1]), None)
            if buf0 is not None and int(buf0.get("index", 0) or 0) != main:
                if not is_idle(buf0):
                    return False
                moves0 = [{"uid": str(buf0["uid"]), "index": int(buf0["index"])}]
                self._pending = ("move", lambda: actions.move_cell_army(moves0, main))
                return True
        present = [by_uid[u] for u in need if u in by_uid]
        if len(present) < len(need):  # an army vanished: skip the step, say so
            self._emit("buffer_error", {"stage": kind, "step": sid, "msg": "army not found"})
            st.setdefault("done", []).append(sid)
            bstate.save(self.state_path, st)
            return False
        if any(not is_idle(a) for a in present):
            return False  # busy: wait
        away = [a for a in present if int(a.get("index", 0) or 0) != main]
        if away:
            moves = [{"uid": str(a["uid"]), "index": int(a["index"])} for a in away]
            self._pending = ("move", lambda: actions.move_cell_army(moves, main))
            return True

        def run():
            if kind == "dismiss":
                # an army with no pawns has nothing to dismiss (the server says 500017) —
                # usually a fresh one whose recruit is still in training: leave it, move on
                empty = not (by_uid.get(step[1]) or {}).get("pawns")
                try:
                    if not empty:
                        actions.dismiss_army(main, step[1], 0)
                except Exception as e:
                    if "ecode.500017" not in str(e):
                        raise
                    empty = True
                if empty:
                    self._emit("buffer_setup", {"step": sid,
                                                "note": "đội rỗng (đang chiêu mộ?) — bỏ qua giải tán"})
            elif kind == "merge":
                _, base, src, pawn, swap_out = step
                if swap_out:
                    actions.exchange_pawn_army(main, src, pawn, swap_out, army_uid2=base)
                else:
                    actions.change_pawn_army(main, src, pawn, base)
            elif kind == "rename":
                actions.rename_army(main, step[1], step[2])
            elif kind == "recruit":
                _, name, ptype, _k = step
                buf = next((a for a in by_uid.values() if a.get("name") == name), None)
                prop = next((b for b in (st.get("proposal") or {}).get("buffers") or []
                             if b.get("name") == name), {})

                def _both(d):   # JSON keys are strings, a fresh proposal's are ints
                    return int(d.get(str(ptype), d.get(ptype, 0)) or 0)

                def _recruit_moot(why):
                    # the buffer holds / is full of this type already: the remaining
                    # recruit steps for it can't (or needn't) run — without this the setup
                    # retried a full army every minute for hours and leveling never began
                    for k in range(max(_both(prop.get("recruit") or {}), int(_k) + 1)):
                        st.setdefault("done", []).append(f"recruit:{name}:{ptype}:{k}")
                    bstate.save(self.state_path, st)
                    self._emit("buffer_setup", {"step": sid, "note": why})
                have = (sum(1 for p in (buf or {}).get("pawns") or []
                            if int(p.get("id", 0) or 0) == int(ptype))
                        + sum(1 for x in (buf or {}).get("drillPawns") or []
                              if str(x).lstrip("-").isdigit() and int(x) == int(ptype)))
                want = _both(prop.get("types") or {})
                if buf and want and have >= want:
                    _recruit_moot("đội đệm đã đủ lính loại này")
                    return
                if buf is None:
                    # at the army cap a NEW army can't be made: an empty one (a husk left when
                    # its last pawn was dismissed) is a ready-made base — rename it, recruit in
                    # (NOT one whose recruits are still in training: they would land in it)
                    husk = next((a for a in by_uid.values() if not a.get("pawns")
                                 and not a.get("drillPawns") and not a.get("curingPawns")
                                 and is_idle(a) and int(a.get("index", 0) or 0) == main), None)
                    if husk is not None:
                        try:
                            actions.rename_army(main, str(husk["uid"]), name)
                            buf = husk
                        except Exception:
                            buf = None
                try:
                    actions.drill_pawn(actions.building_uid(2004), ptype,
                                       army_uid=str(buf["uid"]) if buf else "",
                                       army_name="" if buf else name)
                except Exception as e:
                    if "ecode.500054" in str(e) and not buf:
                        # army cap and no empty army to reuse: say so, retry much later
                        self._emit("buffer_error", {"stage": "recruit", "ecode": "500054",
                                                    "msg": "đã đạt giới hạn số đội — giải tán "
                                                           "1 đội để tạo đội đệm"})
                        self._cooldown = 60
                        return
                    if "ecode.500019" not in str(e):
                        raise
                    self._full_at[name] = (len((buf or {}).get("pawns") or [])
                                           + len((buf or {}).get("drillPawns") or []))
                    _recruit_moot("đội đệm đã đầy (500019)")
                    return
            st.setdefault("done", []).append(sid)
            bstate.save(self.state_path, st)
            self._emit("buffer_setup", {"step": sid})
        self._pending = (kind, run)
        return True

    def _plan_level(self, state, proposal, armies, group_armies, main, target, actions) -> bool:
        import time as _time
        self.cereal_reserve = 0

        from nta_agent.execution.army_health import leveling_pawn_uids
        from nta_agent.execution.buffer_plan import demand, level_step
        queued = leveling_pawn_uids(state)  # finished entries aged out (sequential queue)
        queue = [q for q in (((state.raw or {}).get("player") or {})
                             .get("pawnLevelingQueues") or [])
                 if isinstance(q, dict) and int(q.get("index", 0) or 0) == main
                 and str(q.get("puid")) in queued]
        # The queue in state lags a PawnLving reply: remember what we sent (until its
        # level-up time passes) so it isn't picked again (ecode.500079 + back-off).
        now = _time.time()
        lv_of = {str(p["uid"]): int(p.get("lv", 0) or 0)
                 for a in armies for p in a.get("pawns") or []}
        self._sent = {u: v for u, v in self._sent.items()
                      if now - v[0] < v[2] + 60 and lv_of.get(u, v[1]) <= v[1]}
        in_flight = set(self._sent) - queued
        free = max(self.queue_cap - len(queue) - len(in_flight), 0)
        queued = queued | set(self._sent)
        books = int(state.resources.exp_book or 0)
        cereal = int(state.resources.cereal or 0)
        if self.cereal_hold_source is not None:   # the composer's recruit comes before a level-up
            try:
                cereal = max(cereal - int(self.cereal_hold_source() or 0), 0)
            except Exception:
                pass
        waiting_cereal = 0   # cheapest level-up that only lacks cereal (the Recruit rule keeps it)
        costs = None
        if self.pawn_cost_source is not None:
            try:
                costs = self.pawn_cost_source()
            except Exception:
                costs = None
        barracks = self._barracks_lv(state)
        group_all = self._group_all if self._group_all is not None else group_armies
        weak_types = set(demand(group_all, target))
        types = {b["name"]: weak_types | {int(t) for t in (b.get("types") or {})}
                 for b in proposal.get("buffers") or []}
        from nta_agent.execution.buffer_plan import levelable
        bufs_all = [a for a in armies if str(a.get("name", "")) in types]
        worth, started = levelable(bufs_all, group_all, target, types,
                                   in_progress=queued)
        cands = []
        all_need = 0   # cereal EVERY pawn still to level will take (the generic top-up leaves it all)
        for a in armies:
            name = str(a.get("name", ""))
            if (name not in types or int(a.get("index", 0) or 0) != main
                    or int(a.get("state", 0) or 0) == 1):  # 1 = marching
                continue
            for p in a.get("pawns") or []:
                lv = int(p.get("lv", 0) or 0)
                if int(p["id"]) not in types[name] or lv >= target or str(p["uid"]) in queued:
                    continue
                if str(p["uid"]) not in worth:
                    continue   # the group has no more weak pawns of this type than are covered
                step = level_step(self._rows(), int(p["id"]), lv)
                if step is None or step["barracks_lv"] > barracks:
                    continue
                # the client's getPawnCost: PAWN_COST_LV_LIST[lv] x THIS match's base price
                # replaces the table's cereal (live: 3305 lv1 costs ~624, the table says 346)
                from nta_agent.execution.pawn_cost import cereal_cost
                need = cereal_cost(int(p["id"]), int(step.get("cereal", 0)), costs, lv)
                all_need += need
                if step["books"] > books:
                    continue
                if need > cereal:
                    waiting_cereal = need if not waiting_cereal else min(waiting_cereal, need)
                    continue
                cands.append((lv, str(p["uid"]), str(a["uid"]), step["time_s"], need))
        if not cands:
            self.cereal_reserve = max(waiting_cereal, all_need)
            return False
        # finish the ones under way (most advanced first) before starting a new pawn (lowest first)
        order = sorted(cands, key=lambda c: (0, -c[0], c[1]) if c[1] in started else (1, c[0], c[1]))
        # One level-up goes out per check, so the cereal of the NEXT ones stays reserved (the
        # generic recruit top-up ran in between and spent it — live 2026-10-02); a full queue
        # keeps the next one's cereal for when it drains.
        nxt = order if free == 0 else order[1:]
        keep = nxt[:max(free - 1, 1)] if free == 0 else nxt[:free - 1]
        # Leveling comes before the generic top-up: ALL the cereal the weak pawns still need is
        # kept, not just the next ones' (live 2026-10-15: 3949 cereal, 45 pawns to level, and
        # the top-up opened a new army D2 and spent ~950 on it).
        self.cereal_reserve = max(sum(c[4] for c in keep), all_need)
        if free == 0:
            return False
        lv0, pawn, army, secs, _need = order[0]

        def run():
            try:
                actions.pawn_lving(main, army, pawn)
            except Exception as e:
                if "500079" in str(e):  # already queued: remember it, then report
                    self._sent[pawn] = (_time.time(), lv0, secs)
                raise
            self._sent[pawn] = (_time.time(), lv0, secs)
            self._emit("buffer_level", {"army": army, "pawn": pawn})
        self._pending = ("level", run)
        return True

    def act(self, actions: Actions) -> None:
        pend, self._pending = self._pending, None
        if pend is None:
            return
        label, fn = pend
        try:
            fn()
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            self._cooldown = self.fail_cooldown
            self._emit("buffer_error", {"stage": label, "ecode": ecode, "msg": str(e)[:120]})
            if ecode not in self.QUIET_ECODES:
                raise


@dataclass
class SpareArmies:
    """The spare armies (outside the farm group, buffers and locked ones): gather
    them at the main city, sort their pawns into pure single-type armies (mixed only
    when armies run out — user 2026-09-26), then let OccupyCell use them. If even
    together no attack order wins a frontier cell within ``max_loss``, write a
    warning (``advice_path``) for the dashboard + brain, once per composition.
    """
    name: str = "spare_armies"
    profile: object = None
    advice_path: object = None      # spare_advice.json (runner: cfg.spare_advice_path)
    predict: object = None          # (state, armies) -> {"target", "loss"} | None
    excluded_source: object = None  # callable -> uids owned by other features
    on_event: object = None
    check_every: int = 3
    eval_every: int = 40            # ticks between "can they win anything?" checks
    stuck_after_s: float = 1800.0   # warn only after the spares went unused this long
    fail_cooldown: int = 12
    _cooldown: int = 0
    _pending: object = None
    _reserved: set = field(default_factory=set)
    _since_eval: int = 10**9
    _last_sig: object = None
    _last_used: float = field(default_factory=lambda: __import__("time").time())

    def reserved_uids(self) -> set[str]:
        """Spares being gathered/sorted — occupy must not send them off mid-way."""
        return set(self._reserved)

    def _spares(self, armies) -> list[dict]:
        grp: set[str] = set()
        if self.profile is not None:
            try:
                from nta_agent.execution.profile import active_formation
                grp = {str(u) for u in (active_formation(self.profile).get("group") or [])}
            except Exception:
                grp = set()
        excl: set[str] = set()
        if self.excluded_source is not None:
            try:
                excl = {str(u) for u in (self.excluded_source() or ())}
            except Exception:
                excl = set()
        return [a for a in armies if (a.get("pawns") or [])
                and str(a.get("uid")) not in grp and str(a.get("uid")) not in excl
                and not str(a.get("name", "")).startswith("Nâng Cấp")]

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        if not state.main_city_index:
            return False
        self._cooldown = self.check_every
        self._since_eval += self.check_every
        from nta_agent.execution.army_health import is_idle
        from nta_agent.execution.spare_plan import purity_ops
        main = int(state.main_city_index)
        spares = self._spares(actions.get_player_armys())
        self._reserved = set()
        if len(spares) == 0:
            return False
        import time as _time
        now = _time.time()
        if any(not is_idle(a) for a in spares):  # marching/fighting: they ARE being used
            self._last_used = now
        spots = {int(a.get("index", 0) or 0) for a in spares}
        # scattered -> gather at the city; standing together (e.g. on the cell they
        # just took) -> sort/attack right there, no walk home and back
        spot = main if len(spots) > 1 else next(iter(spots))
        away = [a for a in spares if int(a.get("index", 0) or 0) != spot]
        home = [a for a in spares if int(a.get("index", 0) or 0) == spot and is_idle(a)]
        if away and not purity_ops(spares, _army_pawn_cap(state)):
            # nothing to sort: pure spares fight from where they stand (live 2026-12-21:
            # 48 walks home a day, CT and D1 pulled back after every solo win or rally)
            return False
        if away:
            self._reserved = {str(a["uid"]) for a in spares}
            walk = [{"uid": str(a["uid"]), "index": int(a["index"])} for a in away if is_idle(a)]
            if walk:
                self._pending = ("gather", lambda: actions.move_cell_army(walk, main))
                self._emit("spare_gather", {"armies": [a.get("name") for a in away if is_idle(a)]})
                return True
            return False  # the rest are still marching home
        ops = purity_ops(home, _army_pawn_cap(state)) if len(home) == len(spares) else []
        if ops:
            self._reserved = {str(a["uid"]) for a in spares}
            op = ops[0]
            if op[0] == "move":
                _, src, pawn, dst = op
                self._pending = ("sort", lambda: actions.change_pawn_army(spot, src, pawn, dst))
            else:
                _, a, pa, b, pb = op
                self._pending = ("sort", lambda: actions.exchange_pawn_army(spot, a, pa, pb,
                                                                            army_uid2=b))
            return True
        if len(home) < len(spares):
            return False
        sig = tuple(sorted((str(a["uid"]), tuple(sorted(int(p["id"]) for p in a["pawns"])))
                           for a in spares))
        if sig == self._last_sig and self._since_eval < self.eval_every:
            return False
        self._since_eval = 0
        found = self.predict(state, home) if self.predict is not None else None
        names = [a.get("name") or a.get("uid") for a in spares]
        used_recently = now - self._last_used < self.stuck_after_s
        if found or used_recently:
            # the screen uses generated defenders; OccupyCell (real ones) may still find
            # wins — spares seen marching/fighting recently are clearly not stuck
            self._write({"status": "ok", "armies": names, "target": (found or {}).get("target"),
                         "loss": (found or {}).get("loss"), "used_recently": used_recently})
            self._last_sig = None if not found else sig
            return False
        elif sig != self._last_sig:
            comp = {}
            for a in spares:
                for p in a["pawns"]:
                    k = f"{int(p['id'])}@lv{int(p.get('lv', 0) or 0)}"
                    comp[k] = comp.get(k, 0) + 1
            self._write({"status": "stuck", "armies": names, "composition": comp,
                         "reason": "gộp lại vẫn không đánh sạch được ô biên nào theo mọi thứ tự"})
            self._emit("spare_stuck", {"armies": names})
        self._last_sig = sig
        return False

    def _write(self, data: dict) -> None:
        if self.advice_path is None:
            return
        import json as _json
        import time as _time
        from pathlib import Path as _Path
        p = _Path(self.advice_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(_json.dumps({**data, "at": _time.time()}, ensure_ascii=False),
                       encoding="utf-8")
        swap_in(tmp, p)

    def _emit(self, kind, detail):
        if self.on_event:
            self.on_event(kind, detail)

    def act(self, actions: Actions) -> None:
        pend, self._pending = self._pending, None
        if pend is None:
            return
        label, fn = pend
        try:
            fn()
        except Exception as e:
            ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
            self._cooldown = self.fail_cooldown
            self._emit("spare_error", {"stage": label, "ecode": ecode, "msg": str(e)[:120]})
            if ecode not in ("500020", "500080", "500036", "500037", "500017"):
                raise


@dataclass
class Logistics:
    """Consolidate under-strength field armies + bring them home to recruit, then
    let the brain redeploy the topped-up ones (profile.logistics.redeploy).

    Fills armies the way the player does when the pawn cap rises: pack high-hp
    pawns into a co-located keeper, march the short army home for ``Recruit`` to
    fill, and hand full+idle city armies to the brain. Opt-in (disabled by
    default); never touches fort/excluded armies. See
    docs/superpowers/specs/2026-09-19-army-logistics-design.md.
    """
    name: str = "logistics"
    check_every: int = 4
    fail_cooldown: int = 8
    profile: object = None
    on_event: object = None
    locked_source: object = None  # callable -> army-uid set the ArmyComposer owns (skip them)
    owned_source: object = None   # callable -> owned cell-index set (drop off-territory redeploys)
    forts_source: object = None   # callable -> built-fort cell indices (chunk decode)
    _cooldown: int = 0
    _pending: object = None   # ("plan", LogisticsAction) | ("redeploy", army, target)

    # ecodes that mean "this exact move can't happen now" — back off, don't spam.
    # 500039 = target isn't our land (a stale/off-territory redeploy) — drop quietly.
    BUSY_ECODES = ("ecode.500019", "ecode.500036", "ecode.500037",
                   "ecode.500020", "ecode.500039")

    def _cfg(self) -> dict | None:
        lg = getattr(self.profile, "logistics", None) if self.profile else None
        return lg if isinstance(lg, dict) and lg.get("enabled") else None

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        lg = self._cfg()
        if not lg or not state.main_city_index:
            return False
        from nta_agent.execution.logistics import plan_logistics, ready_armies
        from nta_agent.execution.territory import build_territory
        terr = build_territory(state, forts=_forts_from(self.forts_source))
        armies = actions.get_player_armys()
        # Never touch armies the ArmyComposer is arranging (its lock) — don't
        # consolidate or redeploy a strike army out from under the composer.
        if self.locked_source is not None:
            try:
                locked = {str(u) for u in (self.locked_source() or ())}
            except Exception:
                locked = set()
            if locked:
                armies = [a for a in armies if str(a.get("uid")) not in locked]
        self._cooldown = self.check_every
        main = terr.main_city
        # B: the brain assigned a topped-up army a destination -> send it out.
        redeploy = lg.get("redeploy") or {}
        if redeploy:
            owned = set()
            if self.owned_source is not None:
                try:
                    owned = {int(x) for x in (self.owned_source() or ())}
                except Exception:
                    owned = set()
            ready = {str(a.get("uid")): a for a in ready_armies(
                armies, main, target=int(lg.get("target", 9)))}
            live = {str(a.get("uid")) for a in armies}
            for uid, target in list(redeploy.items()):
                uid, target = str(uid), int(target)
                if uid not in live:
                    redeploy.pop(uid, None)          # army gone -> drop stale order
                    continue
                if owned and target not in owned:
                    redeploy.pop(uid, None)          # off-territory (500039) -> drop
                    continue
                army = ready.get(uid)
                if army is None:
                    continue                         # not full/idle yet -> wait
                if target == int(army.get("index", 0) or 0):
                    redeploy.pop(uid, None)          # already there -> drop no-op
                    continue
                self._pending = ("redeploy", army, target)
                return True
        # A: consolidate / bring under-strength field armies home.
        act = plan_logistics(armies, main, [f.index for f in terr.forts],
                             target=int(lg.get("target", 9)),
                             heal_skip_frac=float(lg.get("heal_skip_frac", 0.2)),
                             exclude=lg.get("exclude") or [],
                             min_shortfall=int(lg.get("min_shortfall", 1)))
        if act is None:
            return False
        self._pending = ("plan", act)
        if self.on_event:
            self.on_event("logistics", {"kind": act.kind, "index": act.index})
        return True

    def act(self, actions: Actions) -> None:
        pending, self._pending = self._pending, None
        if not pending:
            return
        try:
            if pending[0] == "redeploy":
                _, army, target = pending
                lg = self._cfg()
                if lg:  # consume BEFORE the call so a bad order never respams
                    (lg.get("redeploy") or {}).pop(str(army.get("uid")), None)
                actions.move_cell_army([army], target)
                return
            act = pending[1]
            if act.kind == "consolidate":
                for puid in act.pawn_uids:
                    actions.change_pawn_army(act.index, act.from_uid, puid,
                                             act.to_uid, only_change=True)
            elif act.kind == "bring_home":
                actions.move_cell_army([act.army], actions.main_city_index())
        except Exception as e:
            if any(code in str(e) for code in self.BUSY_ECODES):
                self._cooldown = self.fail_cooldown
                return
            self._cooldown = self.fail_cooldown
            raise


@dataclass
class Forge:
    """Craft unlocked COMMON equipment, then RECAST user-targeted equips.

    1. Craft: a StudySelect-chosen equip sits in ``player.equipSlots`` as ``{id,
       lv}`` but is unusable until FORGED — forging uid ``"<id>_<lv>"`` (engine
       EquipSlotObj.uid) crafts it into ``player.equips``.
    2. Recast: for equips the user targeted on the dashboard (``targets_source`` ->
       ``{uid: {threshold, budget}}``), re-forge until the EFFECT rolls reach the
       threshold or the item's IRON budget runs out (``spend_fn`` debits it). No
       RestoreForge. Specialized (pawn-locked) equips are never touched.
    One forge at a time (server: ecode.500058; ``currForgeEquip`` = busy).
    """
    name: str = "forge"
    fail_cooldown: int = 8
    forge_cooldown: int = 48   # ~4min: a forge takes time; don't poll it every tick
    res_cooldown: int = 120    # ~10min: not enough iron — wait, don't spam
    config: object = None
    profile: object = None
    on_event: object = None
    targets_source: object = None  # callable -> {equip_uid: {threshold, budget}}
    spend_fn: object = None        # spend_fn(uid, iron, fixator=0): debit the item's budgets
    pools_source: object = None    # callable -> {exclusive equipId: [effectType]} (per match)
    _held: set = field(default_factory=set)  # exclusive uids halted (fixator cost mismatch)
    # crafts of unlocked equips still short of resources: [{uid, id, missing}] — shown
    # on the dashboard and read by BuildOrder, which yields to them (2026-09-27)
    craft_waiting: list = field(default_factory=list)
    _cooldown: int = 0
    _pending: str = ""   # equip uid to forge
    _recast: object = None  # RecastDecision when _pending is a recast
    _recast_held: bool = False  # recasting paused: an unlocked equip still waits for its craft

    _RECAST_RES = frozenset({"cereal", "timber", "stone", "iron"})
    FORGE_BUSY_ECODE = "ecode.500058"  # a forge is already running
    LOW_RES_ECODE = "ecode.500012"     # not enough resources (iron) yet

    def _cfg(self):
        if self.config is None:
            from nta_agent.data.config import GameConfig
            try:
                self.config = GameConfig.load()
            except FileNotFoundError:
                self.config = False
        return self.config or None

    def _enabled(self) -> bool:
        fg = getattr(self.profile, "forge", None) if self.profile else None
        return True if fg is None else bool(fg.get("enabled", True))

    def applies(self, state: GameState, actions: Actions) -> bool:
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        cfg = self._cfg()
        if not cfg or not self._enabled():
            return False
        player = (state.raw or {}).get("player") or {}
        if player.get("currForgeEquip"):
            return False  # a forge is already running
        if player.get("currSmeltEquip"):
            return False  # smelting blocks forging (ecode.500237)
        from nta_agent.execution.forge import affordable, craft_candidates, equip_id
        equips = player.get("equips") or []
        # live EquipInfo may omit `id` -> derive from uid, or a crafted equip looks
        # un-crafted and gets "crafted" again (= an unwanted, paid recast)
        crafted = {equip_id(e) for e in equips if isinstance(e, dict)}
        cands = craft_candidates(
            player.get("equipSlots") or {},
            lambda i: cfg.table("equipBase").get(i),
            crafted, exclusive=True)  # an exclusive in a slot = the player's choice  # normal forge_cost: room_type 1 is NOT the engine's isNoviceMode
                      # (the tutorial sandbox) — live craft took forge_time 349s, not 200s
        res = {"cereal": state.resources.cereal, "timber": state.resources.timber,
               "stone": state.resources.stone, "iron": state.resources.iron,
               "gold": state.resources.gold,
               "fixator": int(getattr(state.resources, "fixator", 0) or 0)}
        waiting = []
        for c in cands:
            if affordable(c["cost"], res):
                self._pending, self._recast = c["uid"], None
                self.craft_waiting = []
                if self.on_event:
                    self.on_event("forge", {"uid": c["uid"], "id": c["id"], "cost": c["cost"]})
                return True
            missing = {k: int(v) - int(res.get(k, 0) or 0)
                       for k, v in c["cost"].items() if int(v) > int(res.get(k, 0) or 0)}
            waiting.append({"uid": c["uid"], "id": c["id"], "missing": missing,
                            "yield_builds": _holds_builds(missing)})
        self.craft_waiting = waiting
        # A craft that waits for cereal/timber/stone/iron comes BEFORE the recast loop: a
        # recast spends those same resources (forge_cost), so recasting on would keep the
        # newly unlocked equip waiting for ever (user 2026-10-01). Gold-only waits don't clash.
        if any(set(w["missing"]) & self._RECAST_RES for w in waiting):
            if not self._recast_held and self.on_event:
                self.on_event("forge_recast_hold", {"waiting": [w["uid"] for w in waiting]})
            self._recast_held = True
            return False
        self._recast_held = False
        # 2) recast user-targeted equips toward their effect-quality threshold
        if self.targets_source is None:
            return False
        try:
            targets = self.targets_source() or {}
        except Exception:
            targets = {}
        targets = {u: t for u, t in targets.items() if str(u) not in self._held}
        pools = {}
        if self.pools_source is not None:
            try:
                pools = self.pools_source() or {}
            except Exception:
                pools = {}
        from nta_agent.execution.forge import next_recast
        d = next_recast(equips, lambda i: cfg.table("equipBase").get(i),
                        lambda t: cfg.table("equipEffect").get(t), targets, res, pools=pools)
        if d is None:
            return False
        self._pending, self._recast = d.uid, d
        if self.on_event:
            if d.kind == "lock":
                self.on_event("forge_lock", {"uid": d.uid, "effect": d.lock_effect,
                                             "unmet": d.unmet})
            else:
                self.on_event("forge_recast", {"uid": d.uid, "quality": round(d.quality, 3),
                                               "unmet": d.unmet, "iron": d.iron, "free": d.free,
                                               "fixator": d.fixator})
        return True

    @staticmethod
    def _fixators_paid(reply) -> int | None:
        """Fixators a ForgeEquip reply says were charged (CType 14), None if unknown."""
        cost = (reply or {}).get("cost")
        if not isinstance(cost, list):
            return None
        return sum(int(c.get("count", 0) or 0) for c in cost
                   if isinstance(c, dict) and int(c.get("type", 0) or 0) == 14)

    def act(self, actions: Actions) -> None:
        uid, self._pending = self._pending, ""
        recast, self._recast = self._recast, None
        if not uid:
            return
        try:
            if recast is not None and recast.kind == "lock":
                # a setting, no cost: from now on recasts keep this line (+1 fixator each)
                actions.lock_equip_effect(uid, recast.lock_effect)
                return
            reply = actions.forge_equip(uid)
            if recast is not None and (recast.iron or recast.fixator) and self.spend_fn is not None:
                if recast.fixator:
                    self.spend_fn(uid, recast.iron, recast.fixator)  # debit iron + fixators
                else:
                    self.spend_fn(uid, recast.iron)                  # debit this item's iron
            paid = self._fixators_paid(reply) if recast is not None else None
            if recast is not None and paid is not None and paid != recast.fixator:
                # our fixator estimate (client formula) disagrees with the server: stop
                # recasting this equip and say so, rather than burn fixators blindly
                self._held.add(uid)
                if self.on_event:
                    self.on_event("forge_fixator_mismatch", {"uid": uid, "expected": recast.fixator,
                                                             "paid": paid})
            # A forge takes time and its in-progress state isn't synced to us, so
            # wait it out instead of re-forging (which would hit ecode.500058).
            self._cooldown = self.forge_cooldown
        except Exception as e:
            # 500058 = a forge is already running (state didn't reflect it): expected,
            # back off quietly for the forge duration rather than surfacing an error.
            if self.FORGE_BUSY_ECODE in str(e):
                self._cooldown = self.forge_cooldown
                return
            if self.LOW_RES_ECODE in str(e):
                # not enough iron (a stale estimate let it try) — wait quietly.
                self._cooldown = self.res_cooldown
                _record_res_block(self, "iron")
                return
            self._cooldown = self.fail_cooldown
            raise


@dataclass
class ArmyComposer:
    """Reconcile armies toward the brain's strike-group target (army.strike_target),
    e.g. 1 army of rìu khiên (3206) + 4 armies of IMP (3305). Each tick it asks the
    pure planner for the next batch (rally scattered armies to the city, pull the right
    pawns from the pool, recruit the deficit) and applies it. It LOCKS the armies it is
    arranging (``locked_uids``) so occupy/logistics leave them alone, and persists the
    strike-army assignment across ticks. Reorg only pulls from non-reserved armies and
    never touches the farm group; heroes aren't fungible (handled in the planner).

    When the target is infeasible (a pawn type isn't unlocked, or it exceeds the army
    cap) it emits ``composition_blocked`` with the issues so the brain can tell the user.
    """
    name: str = "army_composer"
    barracks_id: int = 2004
    profile: object = None
    on_event: object = None          # on_event(kind, detail) -> surface to log/brain
    status_sink: object = None       # status_sink(dict) -> persist status for the brain advice loop
    target_sink: object = None       # target_sink() -> persist "goal met, clear strike_target"
    fail_cooldown: int = 10
    res_cooldown: int = 60           # back off when short on resources / recruit queue (pacing)
    blocked_cooldown: int = 60
    _cooldown: int = 0
    _city: int = 0
    _strike_uids: list = field(default_factory=list)  # persisted assignment
    locked_uids: set = field(default_factory=set)     # armies occupy/logistics must skip
    _plan: object = None
    _blocked_notified: bool = False
    _cap_notified: bool = False
    _armycap_notified: bool = False   # 500054 reported once per goal (not every retry)
    _main_lv: int = 0
    _wait_notified: bool = False
    status_extra: dict = field(default_factory=dict)   # {"waiting": {...}} while short of cereal
    wait_cooldown: int = 12          # ~1 min between affordability re-checks
    config: object = None            # GameConfig (lazy) for table prices
    pawn_cost_source: object = None  # callable -> {pawn_id: base cost} of THIS match
    excluded_source: object = None   # callable -> uids a higher-priority owner holds (ArmyClaims)
    cereal_need: int = 0             # cereal of the next recruit: leveling leaves it alone
    cereal_hold_source: object = None  # callable -> cereal kept for a revive (it comes first)
    origin_source: object = None     # callable(pawn uid) -> the army a dead pawn belongs to
    gone_source: object = None       # callable -> dead pawns the server refuses to revive
    _assembling: object = None       # None = not judged yet (first tick): follows 'a goal exists'
    rename_retry_ticks: int = 12      # after a failed rename (e.g. 500036 in battle)
    _rename_wait: dict = field(default_factory=dict)  # uid -> applies() calls to skip

    def restore_strike(self, uids) -> None:
        """Reload the strike armies chosen before a restart (composition_status.json);
        only when nothing is assigned yet — a live assignment always wins."""
        if not self._strike_uids and uids:
            self._strike_uids = [str(u) for u in uids]

    @property
    def assembling(self) -> bool:
        """A strike goal is being built (even with no army locked): Recruit stands down.
        Before this rule has judged the goal once (Recruit runs BEFORE it, so on the first
        tick after a restart) any goal counts — that gap spawned a stray army (2026-10-03)."""
        if self._assembling is None:
            return bool(self._target())
        return bool(self._assembling)

    @assembling.setter
    def assembling(self, value) -> None:
        self._assembling = bool(value)

    def _target(self):
        if self.profile is None:
            return None
        return list((getattr(self.profile, "army", None) or {}).get("strike_target") or [])

    def _cfg(self):
        if self.config is None:
            try:
                from nta_agent.data.config import GameConfig
                self.config = GameConfig.load()
            except Exception:
                self.config = False
        return self.config or None

    @staticmethod
    def _unlocked(state) -> set:
        slots = (getattr(state, "raw", None) or {}).get("player", {}).get("pawnSlots") or {}
        return {int(v["id"]) for v in slots.values() if isinstance(v, dict) and v.get("id")}

    def _reserved(self, state) -> set:
        if self.profile is None:
            return set()
        from nta_agent.execution.profile import active_formation
        return ({str(u) for u in (active_formation(self.profile).get("group") or [])}
                | _held_elsewhere(self.excluded_source))

    def _coming_back(self, state, armies) -> tuple[dict, dict]:
        """Pawns being revived, per army they return to (see ``rescue.coming_back``)."""
        if self.origin_source is None:
            return {}, {}
        from nta_agent.execution.rescue import coming_back
        rev = getattr(self.profile, "revive", None) or {}
        dead = []
        if rev.get("enabled", True):   # revive switched off: nobody comes back, recruit
            player = (getattr(state, "raw", None) or {}).get("player") or {}
            try:
                gone = {str(u) for u in (self.gone_source() if self.gone_source else ()) or ()}
            except Exception:
                gone = set()
            dead = [p for p in player.get("injuryPawns") or [] if str(p.get("uid")) not in gone]
        return coming_back(armies, dead, self.origin_source)

    def applies(self, state: GameState, actions: Actions) -> bool:
        for u in list(self._rename_wait):
            self._rename_wait[u] -= 1
            if self._rename_wait[u] <= 0:
                del self._rename_wait[u]
        target = self._target()
        if not target:  # no goal -> release any lock and stand down — even mid-cooldown
            self.locked_uids = set()   # (a cleared blocked goal kept 5 armies locked ~5 min)
            self._strike_uids = []
            self._armycap_notified = False
            self.cereal_need = 0
            self.assembling = False
            self._cooldown = 0
            self._status({"active": False})
            return False
        if self._cooldown > 0:
            self._cooldown -= 1
            return False
        city = int(getattr(state, "main_city_index", 0) or 0)
        if not city:
            return False
        self.cereal_need = 0     # set again below when the plan's next step is a recruit
        self.assembling = False  # set again below once the goal is neither blocked, capped nor done
        try:
            armies = actions.get_player_armys() or []
        except Exception:
            return False
        from nta_agent.execution import caps as _caps
        from nta_agent.execution.composition_plan import plan_composition_step
        # pawns per army follow the main city (lv4 = 5): a bigger size can't be met
        # yet -> plan to the cap now, keep the goal for later (issue #83)
        cap = _caps.army_pawn_cap(state)
        self._main_lv = _caps.main_city_lv(state)
        capped = [t for t in target if int(t.get("size", 9) or 9) > cap]
        plan_target = [{**t, "size": min(int(t.get("size", 9) or 9), cap)} for t in target]
        returning, homeless = self._coming_back(state, armies)
        plan = plan_composition_step(plan_target, armies, city, self._strike_uids,
                                     self._reserved(state), self._unlocked(state), army_cap=0,
                                     pawn_cap=cap, returning=returning, homeless=homeless)
        self._plan = plan
        self._city = city
        self._strike_uids = [a["uid"] for a in plan["assign"]]
        # Lock only the strike armies still being ASSEMBLED (short of target). A
        # completed one is released so occupy can send it farming — it earns loot
        # (funding the remaining recruits) and stays intact at max_loss=0; the group
        # regroups later. (User: "đội mộ xong đi farm, đội còn lại mộ tiếp rồi hội quân".)
        by_uid = {str(a.get("uid")): a for a in armies}
        incomplete = set()
        for a in plan["assign"]:
            u = a["uid"]
            army = by_uid.get(u) if u else None
            have = sum(1 for p in (army.get("pawns") or [])
                       if int(p.get("id", 0) or 0) == a["pawn_id"]) if army else 0
            # one that only waits for its own dead to be revived keeps farming meanwhile
            if u and have + (returning.get(str(u)) or {}).get(a["pawn_id"], 0) < a["size"]:
                incomplete.add(u)
        self.locked_uids = incomplete
        # name each assigned army AS SOON AS it holds a pawn of its row's type (player
        # 2026-10-14): "Đội 1..5" appearing is the first sign the command is being worked on —
        # hours before the group is complete. A placeholder with only a wrong-type pawn (kept
        # so the army survives) waits for its first right pawn: the name comes with it.
        typed = {str(a["uid"]) for a in plan["assign"]
                 if a.get("uid") and by_uid.get(str(a["uid"]))
                 and any(int(p.get("id", 0) or 0) == int(a["pawn_id"])
                         for p in by_uid[str(a["uid"])].get("pawns") or [])}
        if not plan["done"] and typed:
            self._name_group(actions, target, plan["assign"], by_uid, only=typed)
        issues = list(plan["report"].issues)
        if plan["blocked"]:
            self._status({"active": True, "blocked": True, "done": False,
                          "issues": issues, "strike": self._strike_uids})
            if self.on_event and not self._blocked_notified:
                self.on_event("composition_blocked", {"issues": issues})
                self._blocked_notified = True
            self._cooldown = self.blocked_cooldown
            return False
        self._blocked_notified = False
        if plan["done"] and capped:
            # assembled up to what the main city allows: release the armies (they farm
            # meanwhile) and wait for a bigger cap instead of drilling into full armies
            self.locked_uids = set()
            msg = self._cap_message(state, cap)
            self._status({"active": False, "blocked": False, "done": False, "waiting_cap": True,
                          "issues": [msg], "strike": self._strike_uids})
            if self.on_event and not self._cap_notified:
                self.on_event("composition_capped", {"cap": cap, "message": msg})
                self._cap_notified = True
            self._cooldown = self.blocked_cooldown
            return False
        self._cap_notified = False
        if plan["done"]:
            # ONE-SHOT goal (user 2026-09-23): the group is assembled -> clear the
            # target so the composer stands down instead of re-activating (and
            # competing with occupy) every time the group later runs short.
            self._status({"active": False, "blocked": False, "done": True,
                          "issues": issues, "strike": self._strike_uids})
            if self.on_event:
                self.on_event("composition_done", {"strike": self._strike_uids})
            self._name_group(actions, target, plan["assign"], by_uid)
            self.profile.army["strike_target"] = []
            if self.target_sink is not None:
                try:
                    self.target_sink()
                except Exception:
                    pass
            self.locked_uids = set()
            self._strike_uids = []
            return False
        if not plan["actions"] and plan.get("awaiting") and not incomplete:
            # every missing pawn is being revived: nothing to recruit, nothing to hold back
            self.status_extra = {}
            self._status({"active": True, "blocked": False, "done": False,
                          "issues": [f"chờ {plan['awaiting']} lính hồi sinh trở về đội"],
                          "strike": self._strike_uids})
            self._cooldown = self.wait_cooldown
            return False
        self.assembling = True
        wait = self._waiting_for_resources(state, plan)
        self.status_extra = {"waiting": wait} if wait else {}
        if wait:
            # The next recruit is unaffordable: don't ask the server, and let OccupyCell
            # farm with the armies meanwhile (loot is what funds the rest) — Recruit and
            # the others still stand down (locked_uids) so the cereal is kept for this
            # group. Re-check in ~1 min. (2026-10-01: an unaffordable target froze all.)
            self._status({"active": True, "blocked": False, "done": False, "waiting": wait,
                          "issues": issues + [wait["text"]], "strike": self._strike_uids})
            if self.on_event and not self._wait_notified:
                self.on_event("composition_waiting", wait)
                self._wait_notified = True
            self._cooldown = self.wait_cooldown
            return False
        self._wait_notified = False
        self._status({"active": True, "blocked": False, "done": False,
                      "issues": issues, "strike": self._strike_uids})
        return bool(plan["actions"])

    @property
    def busy_uids(self) -> set:
        """Armies the composer is actively working on — OccupyCell skips these. While it
        only WAITS for resources they are free to farm (locked_uids still holds them
        back from Recruit and friends)."""
        return set() if self.status_extra.get("waiting") else set(self.locked_uids)

    def _waiting_for_resources(self, state, plan) -> dict | None:
        """{pawn_id, need, have, eta_min, text} when the plan's next step is a recruit the
        player can't pay for yet (price = this match's, else the config table)."""
        acts = plan.get("actions") or []
        ops = {a.get("op") for a in acts}
        if not acts or not ops <= {"recruit", "rally"}:
            return None    # moving/dismissing pawns costs no cereal: it can still progress
        res = getattr(state, "resources", None)
        rec = next((a for a in acts if a.get("op") == "recruit"), None)
        if rec is not None:
            pid = int(rec.get("pawn_id", 0) or 0)
        else:   # rally only: the recruit comes after it — find the type still short
            short = [t for t in (getattr(plan.get("report"), "targets", None) or [])
                     if getattr(t, "deficit", 0) > 0 and getattr(t, "unlocked", False)]
            pid = int(getattr(short[0], "pawn_id", 0) or 0) if short else 0
        if res is None or not pid:
            return None
        cfg = self._cfg()
        try:
            table = int(cfg.pawn_recruit_cost(pid).get("cereal", 0)) if cfg else 0
        except Exception:
            table = 0
        from nta_agent.execution.pawn_cost import cereal_cost
        costs = None
        if self.pawn_cost_source is not None:
            try:
                costs = self.pawn_cost_source()
            except Exception:
                costs = None
        need = cereal_cost(pid, table, costs)
        self.cereal_need = int(need or 0)     # held for the composer whether or not it is short
        have = int(getattr(res, "cereal", 0) or 0)
        if self.cereal_hold_source is not None:   # a revive comes first
            try:
                have = max(have - int(self.cereal_hold_source() or 0), 0)
            except Exception:
                pass
        if not need or have >= need:
            return None
        prod = int((getattr(state, "production", None) or {}).get("cereal", 0) or 0)
        eta = round((need - have) / prod * 60) if prod > 0 else None
        text = (f"chờ lương để chiêu mộ: cần {need}, đang có {have}"
                + (f" (~{eta} phút)" if eta is not None else ""))
        return {"pawn_id": pid, "need": need, "have": have, "eta_min": eta, "text": text}

    @staticmethod
    def _cap_message(state, cap: int) -> str:
        from nta_agent.execution import caps as _caps
        lv = _caps.main_city_lv(state)
        msg = f"Thành Chính lv{lv}: tối đa {cap} lính/đội — nhóm đã đủ ở mức này"
        try:
            from nta_agent.data.config import GameConfig
            nxt = _caps.next_cap_level(GameConfig.load(), lv, cap)
        except Exception:
            nxt = None
        if nxt:
            msg += f"; nâng Thành Chính lên lv{nxt[0]} để được {nxt[1]} lính/đội"
        return msg

    def _army_count_message(self, have: int) -> str:
        from nta_agent.execution import caps as _caps
        lv = int(getattr(self, "_main_lv", 0) or 0)
        msg = f"đã đủ {have} đội" + (f" — tối đa của Thành Chính lv{lv}" if lv else "")
        cfg = self._cfg()
        nxt = _caps.next_army_count_level(cfg, lv, have) if (cfg and lv) else None
        if nxt:
            msg += f"; nâng Thành Chính lên lv{nxt[0]} để có {nxt[1]} đội"
        return msg + ", hoặc gộp/giải tán một đội để có chỗ cho đội mới"

    def _name_group(self, actions, target, assign, by_uid, only=None) -> None:
        """Give strike armies the names the player chose. Names are matched per pawn
        type in target order: the i-th army assigned to a type gets that type's i-th
        name (``assign`` keeps entry order; unassigned rows are dropped from its END
        of each entry, so per-type order stays aligned). ``only``: rename just these
        uids (the COMPLETE ones while the group is still assembling — the player
        should see 'Đội 2..5' as soon as those armies are ready). Best-effort."""
        names_by_pid: dict = {}
        for t in target:
            names = list(t.get("names") or [])
            names_by_pid.setdefault(int(t["pawn_id"]), []).extend(
                names[i] if i < len(names) else None for i in range(int(t["armies"])))
        # Stable: an army already carrying one of its type's group names keeps it; the
        # still-free names go, in order, to the armies without one (live 11:53: the
        # planner's order changed and 'Đội 4' became 'Đội 5', others hit ecode 500061).
        wanted = []
        free_by_pid = {pid: [n for n in pool if n] for pid, pool in names_by_pid.items()}
        keep = set()
        for row in assign:
            army = by_uid.get(str(row.get("uid"))) if row.get("uid") else None
            pid = int(row.get("pawn_id", 0) or 0)
            cur = (army or {}).get("name")
            if cur and cur in free_by_pid.get(pid, []):
                free_by_pid[pid].remove(cur)
                keep.add(str(row.get("uid")))
        for row in assign:
            pid = int(row.get("pawn_id", 0) or 0)
            if str(row.get("uid")) in keep:
                continue
            pool = free_by_pid.get(pid, [])
            wanted.append((row, pool.pop(0) if pool else None))
        done, failed = [], []
        for row, name in wanted:
            army = by_uid.get(str(row.get("uid"))) if row.get("uid") else None
            if not name or army is None or army.get("name") == name:
                continue
            if only is not None and str(army.get("uid")) not in only:
                continue
            if self._rename_wait.get(str(army.get("uid")), 0) > 0:
                continue  # a recent attempt failed — don't hammer the server
            try:
                actions.rename_army(int(army.get("index", 0) or 0), str(army["uid"]), name)
                done.append({"uid": str(army["uid"]), "name": name})
            except Exception as e:
                failed.append({"uid": str(army["uid"]), "name": name, "err": str(e)[:80]})
                self._rename_wait[str(army["uid"])] = self.rename_retry_ticks
        if (done or failed) and self.on_event:
            self.on_event("composition_named", {"renamed": done, "failed": failed})

    def _status(self, s: dict) -> None:
        if self.status_sink is not None:
            try:
                self.status_sink(s)
            except Exception:
                pass

    def act(self, actions: Actions) -> None:
        plan = self._plan
        self._plan = None
        if not plan:
            return
        try:
            armies = {str(a.get("uid")): a for a in (actions.get_player_armys() or [])}
        except Exception:
            armies = {}
        city = self._city
        for a in plan["actions"]:
            op = a["op"]
            try:
                if op == "rally":
                    # Only idle armies can move: one still fighting answers 500036, which
                    # used to abort the whole batch every minute (26x in an hour).
                    from nta_agent.execution.army_health import is_idle
                    mv = [{"uid": u, "index": int(armies.get(u, {}).get("index", city) or city)}
                          for u in a["uids"] if u in armies and is_idle(armies[u])]
                    if mv:
                        actions.move_cell_army(mv, a["to"])
                elif op == "move_pawn":
                    actions.change_pawn_army(city, a["from"], a["pawn"], a["to"])
                elif op == "dismiss_pawn":
                    actions.dismiss_pawn(city, a["army"], a["pawn"])
                elif op == "recruit":
                    bu = actions.building_uid(self.barracks_id)
                    if bu:  # drill ONE pawn/tick into the short army; the queue paces the rest
                        au = a.get("army") or ""
                        # No strike army of this type has room -> drill into a NEW army,
                        # which needs a real name: an empty one is rejected with
                        # ecode.500070 "special characters" (the composer then could
                        # never create strike armies and deadlocked).
                        name = "" if au else _unused_army_name(list(armies.values()))
                        actions.drill_pawn(bu, a["pawn_id"], army_uid=au, army_name=name)
            except Exception as e:
                ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
                # Not enough resources (500012) / recruit-queue full (500018): can't make
                # progress this tick — back off quietly for a while (recruiting the group
                # is resource-paced) instead of hammering the API every tick.
                if ecode in ("500012", "500018"):
                    self._cooldown = self.res_cooldown
                    if ecode == "500012":
                        _record_res_block(self, "cereal")  # recruit is cereal-paced
                    return
                # A NEW army past the player's army cap (500054) was skipped in silence
                # every tick (live 2026-12-11: 8/8 armies, the player saw nothing): a
                # blocked goal, with why and what to do.
                if op == "recruit" and ecode == "500054" and not a.get("army"):
                    msg = self._army_count_message(len(armies))
                    self._cooldown = self.blocked_cooldown
                    self._status({"active": True, "blocked": True, "done": False,
                                  "issues": [msg], "strike": self._strike_uids})
                    if self.on_event and not self._armycap_notified:
                        self.on_event("composition_blocked", {"issues": [msg]})
                        self._armycap_notified = True
                    return
                # Recruiting into a FULL army (500019) is not a benign skip: it looped
                # every tick for 3 h (#83). Say so and back off.
                if op == "recruit" and ecode == "500019":
                    self._cooldown = self.res_cooldown
                    if self.on_event:
                        self.on_event("composition_error", {"op": op, "ecode": ecode,
                                                            "army": a.get("army")})
                    return
                # Other expected mid-reorg conditions — skip THIS action, continue the
                # batch (a benign failure must not abort the tick / block the recruit):
                # army full/busy/not-found, army-cap, duplicate-march (500080/81).
                if ecode in ("500019", "500020", "500011", "500017", "500036", "500054",
                             "500080", "500081"):
                    continue
                # unexpected -> surface once and stop this tick's batch, back off.
                self._cooldown = self.fail_cooldown
                if self.on_event:
                    self.on_event("composition_error", {"op": op, "ecode": ecode})
                return


@dataclass
class RuleEngine:
    rules: list[Rule]
    on_error: object = None  # optional on_error(rule_name, exc): full error sink (ErrorLog)
    current: str = ""        # the rule at work right now ("" between ticks), for the dashboard

    def tick(self, state: GameState, actions: Actions) -> list[str]:
        """Run every applicable rule once; return the names that fired."""
        fired: list[str] = []
        try:
            self._run(state, actions, fired)
        finally:
            self.current = ""
        return fired

    def _run(self, state: GameState, actions: Actions, fired: list[str]) -> None:
        for rule in self.rules:
            self.current = rule.name
            try:
                if rule.applies(state, actions):
                    rule.act(actions)
                    fired.append(rule.name)
            except CaptchaRequired:
                raise
            except Exception as e:  # a failing rule must not kill the loop
                if ANTI_CHEAT_ECODE in str(e):
                    raise CaptchaRequired(str(e)) from e
                from nta_agent.io.api.client import is_session_error
                if is_session_error(e):
                    raise  # session down -> let the agent loop reconnect, don't swallow
                detail = str(e).split(":")[-1].strip() or type(e).__name__
                fired.append(f"{rule.name}!ERR:{detail}")
                if self.on_error is not None:
                    try:
                        self.on_error(rule.name, e)
                    except Exception:
                        pass  # error logging must never break the loop

    @classmethod
    def default(cls, profile: object = None) -> RuleEngine:
        return cls(rules=[CollectCityOutput(), FortBuild(), ResourceBuild(),
                          BuildOrder(profile=profile),
                          Recruit(profile=profile),
                          ArmyComposer(profile=profile),
                          HealRouting(),
                          OccupyCell(use_sim=True, profile=profile, radius=4),
                          ClaimTreasures(), ReviveInjured(profile=profile),
                          Leveling(profile=profile), BufferLeveling(profile=profile),
                          SpareArmies(profile=profile),
                          Forge(profile=profile),
                          Logistics(profile=profile), ClaimTasks()])
