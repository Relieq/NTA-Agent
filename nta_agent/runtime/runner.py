"""Wire config + bootstrap + session + Agent into a runnable, observable spine."""
from __future__ import annotations

import json
import sys

from nta_agent.data.config import GameConfig
from nta_agent.execution.agent import LOGIN_SECURITY, VERSION_REJECTED, Agent, GameDataUpdated
from nta_agent.execution.captcha import CaptchaSolver
from nta_agent.execution.heuristics import RuleEngine
from nta_agent.io.adb import DeviceManager
from nta_agent.io.api import gate
from nta_agent.io.api.client import ApiError, ServerConfig
from nta_agent.io.api.session import GameSession
from nta_agent.io.bootstrap import make_token_refresher
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.runtime.control import read_mode
from nta_agent.runtime.decision_service import DecisionService
from nta_agent.runtime.eventlog import EventLog
from nta_agent.runtime.snapshot import write_snapshot


def run_services(state, cfg, service, brain, forts, safe, observer=None) -> bool:
    """Run the acting services unless paused. Returns True if it acted."""
    if read_mode(cfg.control_path) == "pause":
        return False  # observe only while paused
    if service is not None:
        safe(service.tick, state)
    if observer is not None:
        safe(observer.tick, state)  # record real losses BEFORE the brain reads them
    safe(brain.tick, state)
    safe(forts.tick, state)
    return True


def _safe_once(fn) -> None:
    try:
        fn()
    except Exception as e:
        sys.stderr.write(f"[runtime] {getattr(fn, '__name__', fn)}: {e}\n")


class OtherAccountBanned(gate.ServerStop):
    """Another account of this PC was suspended: stop and let the player decide."""


def server_stop(cfg, why, log, **watch_kw) -> None:
    """The server sent us out (or would not let us in). Say why and, for a maintenance, tell
    the player when it is over. Never logs in again: starting is the player's choice."""
    if isinstance(why, gate.AccountBanned):
        log.append("account_banned", why.info)
        return
    if isinstance(why, gate.LoggedInElsewhere):
        log.append("login_elsewhere")
        return
    if isinstance(why, OtherAccountBanned):
        log.append("other_banned", str(why))
        return
    if not isinstance(why, gate.Maintenance):
        log.append("server_kicked", str(why))
        return
    log.append("maintenance", {"why": why.why, "starts": why.starts, "until": why.until})
    if gate.watch(cfg.host, why, stopped=lambda: read_mode(cfg.control_path) == "stop",
                  **watch_kw):
        log.append("maintenance_over")


def build_session(cfg: RuntimeConfig) -> GameSession:
    ban = gate.read_ban(cfg.ban_path)
    if ban is not None:
        raise gate.AccountBanned(ban)
    dm = DeviceManager.connect()
    # when the token chain breaks, the emulator is started for the refresh (and stopped again)
    # instead of waiting for the player to open it; one already running is never touched
    from nta_agent import paths
    from nta_agent.io.appupdate import ensure_app_current
    from nta_agent.io.emulator import default_power
    power = default_power(dm.settings.adb_path, dm.serial)
    from nta_agent.io.filelock import emulator_lock
    log = EventLog(cfg.event_log_path)
    refresher = make_token_refresher(
        dm, cfg.token_path, power=power, user=getattr(cfg, "android_user", 0),
        lock=emulator_lock(),
        on_wait=lambda waiting: log.append("emulator_busy" if waiting else "emulator_free"),
        before_oauth=lambda d: ensure_app_current(d, paths.data_dir() / "gameupdate"))
    session = GameSession(server=ServerConfig(host=cfg.host),
                          token_path=cfg.token_path, token_refresher=refresher,
                          ban_path=cfg.ban_path)
    session.connect(timeout=15)
    session.login(distinct_id=cfg.distinct_id)
    session.enter_game(distinct_id=cfg.distinct_id)
    return session


_data_stamp = None   # the game data this run was started on (see _game_updater)


def _stamp():
    from nta_agent import gameupdate
    meta = gameupdate.read_meta(gameupdate.default_targets().meta)
    return meta.get("extracted_at"), meta.get("scripts_version")


def _game_updater() -> dict:
    """Agent.version_updater: fetch + extract the published game data if it is newer. All
    accounts share that data: when another agent has already replaced it since this run
    started, starting over on it is all there is to do."""
    from nta_agent import gameupdate
    from nta_agent.io.filelock import gamedata_lock
    with gamedata_lock():
        if _data_stamp is not None and _stamp() != _data_stamp:
            return {"ok": True, "detail": "dữ liệu game mới đã có sẵn"}
        return gameupdate.update_if_newer()


def _reset_sim() -> None:
    try:
        from nta_agent.execution.predictors.sim_bridge import reset_bridge
        reset_bridge()
    except Exception:
        pass


def _update_after_rejection(err, log, updater=None) -> bool:
    """A login refused with ecode 500060 before the loop started: try the update once.
    True when the new data is in place (the caller starts over)."""
    if VERSION_REJECTED not in str(err):
        return False
    try:
        res = (updater or _game_updater)() or {}
    except Exception as e:
        res = {"ok": False, "detail": f"cập nhật dữ liệu game lỗi: {e}"}
    log.append("game_update", res)
    if res.get("ok"):
        _reset_sim()
        log.append("game_updated", res)
        return True
    return False


def run(cfg: RuntimeConfig, *, ticks: int = 0, session=None, engine=None) -> None:
    global _data_stamp
    _data_stamp = _stamp()
    log = EventLog(cfg.event_log_path)
    if session is None:
        # between matches the account has no server: wait for the one it applied to
        from nta_agent.runtime.lobby import wait_for_match
        try:
            session = wait_for_match(cfg, build_session, on_event=log.append)
        except gate.ServerStop as e:
            server_stop(cfg, e, log)
            return None
        except ApiError as e:
            # the game updated before this start: update the data, then start over on it
            if _update_after_rejection(e, log):
                return True
            if LOGIN_SECURITY in str(e):
                log.append("login_security_required", str(e))
            raise
        log.append("started", {"host": cfg.host})
    from nta_agent.execution.profile import load_profile
    profile = load_profile(cfg.profile_path)  # shared by the rules and the brain
    if engine is None:
        engine = RuleEngine.default(profile=profile)
    from nta_agent.execution.health import HealthMonitor
    health = HealthMonitor(stale_after=getattr(cfg, "stale_after", 90.0))
    agent = Agent(session, engine, max_backoff=cfg.max_backoff, on_event=log.append,
                  health=health, version_updater=_game_updater)

    try:
        config = GameConfig.load()
    except FileNotFoundError:
        config = None
        log.append("config_missing")

    # Structured error log for unattended runs (morning post-mortem).
    from nta_agent.runtime.errorlog import ErrorLog
    errlog = ErrorLog(cfg.errors_path, config)
    import time as _time
    run_started = _time.time()  # the end-of-run roll-up counts THIS run's errors only
    _ERROR_KINDS = {"connection_lost", "recover_retry", "captcha_failed",
                    "captcha_detected", "config_missing", "interrupted",
                    "captured"}  # main city fell: the player must decide (re-create/settle)

    def on_event(kind, detail=None):
        log.append(kind, detail)
        if kind in _ERROR_KINDS:
            errlog.log("agent", kind, detail)

    agent.on_event = on_event
    engine.on_error = errlog.rule_error  # full rule errors (traceback + ecode + reason)
    if config is None:
        errlog.log("runtime", "config_missing", "GameConfig not found")

    service = None
    if config is not None:
        service = DecisionService(agent.actions, config, cfg, on_event=on_event,
                                  profile=profile)
        agent.captcha = CaptchaSolver(agent.actions, config)
    talk, errands = None, []
    if config is not None:                 # the player's chats, sent only when they press send
        from nta_agent.runtime.talk_service import TalkService
        talk = TalkService(agent.actions, config, cfg, session)
        from nta_agent.runtime.mail_service import MailService
        from nta_agent.runtime.market_service import MarketService
        errands = [MailService(agent.actions, config, cfg, session),
                   MarketService(agent.actions, config, cfg, session)]
    from nta_agent.runtime.brain_service import BrainService
    brain = BrainService(profile, cfg, on_event=on_event, actions=agent.actions)
    if not brain.auto:
        _safe_once(brain.retire)
    from nta_agent.runtime import fort_queue as _fort_queue
    from nta_agent.runtime.fort_service import FortService
    forts = FortService(cfg, agent.actions, on_event=on_event,
                        pending=lambda: _fort_queue.load(cfg.pending_forts_path))
    if service is not None:
        service.map_changed = forts.rescan
    # free extras: lucky wheel, free gold / war token, newbie pack days (never buys anything)
    from nta_agent.runtime.free_rewards import FreeRewards
    free_rewards = FreeRewards(agent.actions, cfg.free_rewards_path, on_event=on_event)
    # Dig a path to a player-picked cell (dashboard request -> preview -> confirm).
    from nta_agent.runtime.dig_service import (
        DigService,
        make_predict_factory,
        make_stamina_fn,
    )
    dig = DigService(cfg, agent.actions, profile=profile, on_event=on_event,
                     predict_factory=make_predict_factory(agent.actions, profile))
    dig._stamina_fn = make_stamina_fn(
        config, dig.world, lambda: int(getattr(session.state, "main_city_index", 0) or 0))
    # Early warning (capture / incoming hostile marches / approach) -> alerts.json.
    from nta_agent.runtime.alert_service import AlertService
    alerts = AlertService(cfg, agent.actions, on_event=on_event,
                          poll_every=getattr(cfg, "march_poll_every", 6))
    # F2/brain: hands-side failure ledger + loss observer (Cách A — brain only reads).
    from nta_agent.execution.ledger import FailureLedger
    from nta_agent.execution.loss_observer import LossObserver
    from nta_agent.execution.predictors.sim_bridge import get_bridge
    ledger = FailureLedger(cfg.failures_path, cap=cfg.ledger_cap)
    observer = LossObserver(agent.actions, ledger, get_bridge(),
                            player_uid=getattr(session.state.user, "uid", ""),
                            on_event=on_event)

    def _active_lessons():  # Inc 3: occupy reads active lessons for contextual recall
        if not brain.auto:
            return []           # nothing it learned acts while it is switched off
        try:
            from nta_agent.brain.lessons import LessonStore
            return LessonStore(cfg.lessons_path).active()
        except Exception:
            return []
    def _enemy_from_forts():
        # P2: enemy cell indices from the (throttled) FortService output — no request.
        try:
            data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
        except Exception:
            return set()
        return {int(y) * 600 + int(x) for x, y in (data.get("enemy_cells") or [])}

    def _forts_from_json():
        # Built-fort cell indices from the (throttled) FortService output — detected
        # from the map-chunk city decode (cityType==2), no extra request.
        try:
            data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        return [int(y) * 600 + int(x) for x, y in (data.get("forts") or [])]

    def _territory_from_forts():
        # (owned cell indices, speed-zone centers = main-city block + built forts)
        # for bridging — from the throttled FortService output, no extra request.
        try:
            data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
        except Exception:
            return set(), []
        owned = {int(y) * 600 + int(x) for x, y in (data.get("owned_cells") or [])}
        forts = _forts_from_json()
        main = int(getattr(session.state, "main_city_index", 0) or 0)
        centers = ([main, main + 1, main + 600, main + 601] if main else []) + forts
        return owned, centers

    _terrain_cache = {"key": None, "val": None}

    def _route_terrain():
        # the march router's view: main city, forts, owned cells (stops must be ours) —
        # rebuilt only when FortService rewrites forts.json or the main city changes
        from nta_agent.execution.routing import Terrain
        main = int(getattr(session.state, "main_city_index", 0) or 0)
        try:
            key = (cfg.forts_path.stat().st_mtime, main)
        except OSError:
            key = (None, main)
        if key != _terrain_cache["key"]:
            owned, _centers = _territory_from_forts()
            _terrain_cache["key"] = key
            _terrain_cache["val"] = Terrain(main=main, forts=frozenset(_forts_from_json()),
                                            owned=frozenset(owned))
        return _terrain_cache["val"]

    from nta_agent.execution.routing import Router
    router = Router(_route_terrain, on_event=on_event)
    agent.actions.router = router   # every move/occupy takes the fastest route
    router.paused = lambda: read_mode(cfg.control_path) == "pause"
    router.policy = service.policy if service is not None else None
    # choosing a cell can take minutes of forecasts: armies due at a stop go on meanwhile
    from nta_agent.execution.predictors.sim_bridge import get_bridge

    def _between_steps():
        router.pump(agent.actions)
        if agent.actions.progress is not None:
            agent.actions.progress()
    get_bridge().before_forecast = _between_steps

    def _ally_cells():
        # ally land an army may stand on (the client's move button works on `isOneAlliance` cells)
        try:
            data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
        except Exception:
            return set()
        return {int(y) * 600 + int(x) for x, y in (data.get("ally_cells") or [])}

    dig._forts_source = _forts_from_json

    # Revived pawns go back to the army they died in (rescue army "Cứu Hộ" -> pawn-move queue);
    # the rescue armies and the armies with a slot reserved are kept away from the other rules.
    rescue = None
    if service is not None:
        from nta_agent.execution.rescue import OriginBook
        from nta_agent.runtime.rescue_service import RescueService
        rescue = RescueService(agent.actions, service.pawn_moves, OriginBook(cfg.injury_origins_path),
                               profile=profile, territory_source=_territory_from_forts,
                               on_event=on_event)

    def _clear_strike_target():
        from nta_agent.execution.profile import clear_strike_target
        clear_strike_target(cfg.profile_path)
        log.append("composition_target_cleared", {})

    _rules = getattr(agent.engine, "rules", [])
    _composer = next((r for r in _rules if getattr(r, "name", "") == "army_composer"), None)

    def _pawn_move_uids():   # armies a confirmed swap/move is gathering: nobody else sends them off
        try:
            return set(service.pawn_moves.army_uids()) if service is not None else set()
        except Exception:
            return set()
    def _held_uids():   # + the rescue armies: nobody sends them off, reshapes or merges them
        return _pawn_move_uids() | (rescue.rescue_uids() if rescue is not None else set())
    _buffers = next((r for r in _rules if getattr(r, "name", "") == "buffer_leveling"), None)
    _spares = next((r for r in _rules if getattr(r, "name", "") == "spare_armies"), None)

    def _make_comp_status_sink():  # defined out of the loop (no loop-var capture)
        state = {"was": False}

        def sink(s):  # persist for the brain advice loop / dashboard + stuck_goal ledger
            try:
                p = cfg.composition_status_path
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            blocked = bool(isinstance(s, dict) and s.get("blocked"))
            if blocked and not state["was"]:  # record once, on transition into blocked
                try:
                    ledger.record("stuck_goal", {"goal": "composition",
                                                 "detail": (s or {}).get("issues") or []})
                except Exception:
                    pass
            state["was"] = blocked
        return sink


    from nta_agent.execution.level_trip import LevelTrip
    from nta_agent.runtime import world_random as _lt_wr
    _level_trip = LevelTrip(path=cfg.log_dir / "level_trip.json",
                            cost_source=lambda: _lt_wr.load_pawn_costs(cfg.world_random_path))
    # Surface the occupy planner's reasoning (chosen army + predicted loss) to the log.
    for rule in _rules:
        # F2/brain: rules that back off on insufficient resources report it (res_depletion).
        if getattr(rule, "name", "") in ("leveling", "forge", "army_composer"):
            rule.ledger = ledger
        if getattr(rule, "name", "") == "claim_treasures":
            rule.on_event = log.append   # chests_held
        if getattr(rule, "name", "") == "leveling":
            rule.dig_live_source = dig.is_live  # the dig group isn't leveled mid-dig
            rule.trip = _level_trip
            rule.hold_source = lambda: _occupy_rule.leveling_hold() if _occupy_rule else ()
            rule.on_event = log.append   # its trips / waits show on the dashboard
        if getattr(rule, "name", "") == "spare_armies":
            from nta_agent.runtime.spare_predict import make_spare_predict
            rule.advice_path = cfg.spare_advice_path
            rule.on_event = log.append
            rule.predict = make_spare_predict(cfg, profile)

            def _spare_excluded():  # armies other features own right now
                out = set(getattr(_composer, "locked_uids", set()) if _composer else set())
                out |= _held_uids()
                if _buffers is not None:
                    out |= _buffers.buffer_uids() | _buffers.away_uids()
                return out
            rule.excluded_source = _spare_excluded
        if getattr(rule, "name", "") == "buffer_leveling":
            rule.state_path = cfg.buffers_path  # proposal/approval/phases (dashboard reads it)
            rule.on_event = log.append
            rule.territory_source = _territory_from_forts  # owned cells for the meeting cell
            rule.ally_source = _ally_cells
        if getattr(rule, "name", "") == "occupy_cell":
            rule.on_event = log.append
            rule.threats_source = _enemy_from_forts  # defend contested border cells (P2)
            rule.territory_source = _territory_from_forts  # heal / dig staging cells
            rule.route_terrain = _route_terrain            # rank targets by routed march time
            rule.rich_steps = forts.rich_steps             # of equal cells: the way to rich land
            rule.lessons_source = _active_lessons  # Inc 3: contextual lesson recall
            rule.dig_source = dig.next_target      # dig the planned path (after confirm)
            rule.dig_hard_sink = dig.report_hard
            rule.dig_live_source = dig.is_live     # reserve the group while waiting too

            rule.group_state_path = cfg.log_dir / "group_strike.json"
            rule.level_trip = _level_trip
            if _buffers is not None:  # buffer leveling: never occupy with buffers / swappers
                rule.away_source = _buffers.away_uids
                rule.buffer_source = _buffers.buffer_uids
            if _spares is not None:  # spares being gathered/sorted aren't sent out
                rule.spare_reserved_source = _spares.reserved_uids
            if _composer is not None:  # skip armies the composer is WORKING on (free while it waits for cereal)
                rule.locked_source = lambda: (set(getattr(_composer, "busy_uids", set()))
                                              | _held_uids())
            else:
                rule.locked_source = _held_uids
        elif getattr(rule, "name", "") in ("recruit", "logistics", "heal_routing"):
            # every rule that moves/fills armies must skip the ones the composer owns
            if _composer is not None:
                if getattr(rule, "name", "") == "recruit":
                    rule.locked_source = lambda: recruit_locked(_composer, _pawn_move_uids())
                else:
                    rule.locked_source = lambda: (set(getattr(_composer, "locked_uids", set()))
                                                  | _held_uids())
            else:   # (recruit stands down for ANY non-empty lock: queue jobs only, never the rescue armies)
                rule.locked_source = (_pawn_move_uids if getattr(rule, "name", "") == "recruit"
                                      else _held_uids)
            if getattr(rule, "name", "") == "recruit" and _buffers is not None:
                rule.buffer_source = lambda: _buffers.buffer_uids() | _buffers.away_uids()
            if getattr(rule, "name", "") == "recruit" and rescue is not None:
                rule.skip_source = rescue.vacancy_uids   # a slot a revived pawn is coming back to
            if getattr(rule, "name", "") == "recruit":
                # the player's leveling order comes before the generic top-up of armies
                rule.reserve_source = lambda: {
                    "cereal": int(_buffers.reserve_now() or 0)} if _buffers else {}
            if getattr(rule, "name", "") == "logistics" and _buffers is not None:
                # Logistics packs/moves pawns between armies: keep it off the buffers,
                # the armies a buffer setup draws from and a main army away swapping
                rule.locked_source = lambda: (
                    set(getattr(_composer, "locked_uids", set()) if _composer else set())
                    | _buffers.buffer_uids() | _buffers.away_uids() | _held_uids())
            if getattr(rule, "name", "") in ("logistics", "heal_routing"):
                # treat built forts as heal/relay nodes (fortAutoSupports is empty
                # for a freshly built fort; detect them from the chunk city decode)
                rule.forts_source = _forts_from_json
            if getattr(rule, "name", "") == "logistics":
                # drop redeploys to off-territory cells (ecode.500039)
                rule.owned_source = lambda: _territory_from_forts()[0]
        elif getattr(rule, "name", "") == "army_composer":
            rule.on_event = log.append
            # restore the strike armies of an unfinished goal (they were in memory only,
            # so a restart re-picked — wrongly — among idle armies)
            try:
                prev = json.loads(cfg.composition_status_path.read_text(encoding="utf-8"))
                if isinstance(prev, dict) and prev.get("active"):
                    rule.restore_strike(prev.get("strike") or [])
            except (OSError, ValueError):
                pass
            rule.status_sink = _make_comp_status_sink()
            rule.target_sink = _clear_strike_target  # one-shot goal: persist the clear
        elif getattr(rule, "name", "") == "fort_build":
            from nta_agent.runtime import fort_queue
            rule.pending_source = lambda: fort_queue.load(cfg.pending_forts_path)
            rule.remove_fn = lambda i: fort_queue.remove(cfg.pending_forts_path, i)
            rule.on_event = log.append
        elif getattr(rule, "name", "") == "resource_build":
            from nta_agent.runtime import city_queue as _cq
            rule.config = config
            rule.pending_source = lambda: _cq.load(cfg.pending_cities_path)
            rule.forts_source = lambda: _fort_queue.load(cfg.pending_forts_path)
            rule.remove_fn = lambda i: _cq.remove(cfg.pending_cities_path, i)
            rule.changed_fn = forts.rescan
            rule.on_event = log.append
        elif getattr(rule, "name", "") == "forge":
            from nta_agent.runtime import forge_targets as _ft
            rule.on_event = log.append
            rule.targets_source = lambda: _ft.load(cfg.forge_targets_path)
            rule.spend_fn = lambda uid, iron, fixator=0: _ft.spend(cfg.forge_targets_path, uid,
                                                                   iron, fixator=fixator)
            from nta_agent.runtime import world_random as _wrm
            rule.pools_source = lambda: _wrm.load(cfg.world_random_path)
        elif getattr(rule, "name", "") == "build_order":
            from nta_agent.runtime import city_queue as _cq
            from nta_agent.runtime import fort_queue as _fq
            rule.pending_forts_source = lambda: _fq.load(cfg.pending_forts_path)
            rule.cities_source = lambda: _cq.load(cfg.pending_cities_path)
            rule.held_source = lambda: _cq.held(cfg.held_builds_path)
            rule.cells_source = lambda: json.loads(
                cfg.forts_path.read_text(encoding="utf-8")).get("owned_count")
            rule.on_event = log.append   # build_rejected (#82)
    # who may touch which army: one priority list (chat > dig > composer > buffers > spares > ...)
    from nta_agent.execution.claims import ArmyClaims
    from nta_agent.execution.profile import active_formation as _active_formation
    from nta_agent.runtime.claims_wiring import recruit_locked, wire_claims

    _builder = next((r for r in _rules if getattr(r, "name", "") == "build_order"), None)
    _occupy_rule = next((r for r in _rules if getattr(r, "name", "") == "occupy_cell"), None)
    if hasattr(_occupy_rule, "poor_hold_path"):
        _occupy_rule.poor_hold_path = cfg.poor_hold_path
    _task_rule = next((r for r in _rules if getattr(r, "name", "") == "claim_tasks"), None)
    if _task_rule is not None:
        _task_rule.hold_path = cfg.task_hold_path

    def _dig_group_uids():   # the farm group IS the dig group while a confirmed dig is on
        try:                 # ...and while it gathers for a group strike (an automatic dig):
            # a brain redeploy pulled a member off the stage twice, so the group never met
            striking = getattr(_occupy_rule, "_group_target", None) is not None
            if not (striking or dig.is_live()):
                return set()
            return {str(u) for u in (_active_formation(profile).get("group") or [])}
        except Exception:
            return set()
    claims = ArmyClaims()
    claims.register("pawn_moves", _held_uids)
    claims.register("dig", _dig_group_uids)
    claims.register("level_trip", _level_trip.uids)
    if _composer is not None:
        claims.register("composer", lambda: set(getattr(_composer, "locked_uids", set())))
    if _buffers is not None:
        claims.register("buffers", lambda: _buffers.buffer_uids() | _buffers.away_uids())
    if _spares is not None:
        claims.register("spares", _spares.reserved_uids)
    wire_claims(_rules, claims, composer=_composer)
    for _r in _rules:
        if rescue is not None and getattr(_r, "name", "") == "revive_injured":
            _r.origin_source = rescue.origin_of
        if rescue is not None and getattr(_r, "name", "") == "army_composer":
            # an army short of a dead pawn stays in the goal (it counts as on its way back);
            # reserving it made the composer recruit a whole new army for its slot
            _blocked_for_composer = _r.excluded_source
            _r.excluded_source = lambda b=_blocked_for_composer: (
                set(b() if b else ()) | rescue.rescue_uids())
            _r.origin_source = rescue.origin_of
            rescue.strike_source = lambda c=_r: list(getattr(c, "_strike_uids", None) or [])
    for _r in _rules:
        if getattr(_r, "name", "") in ("recruit", "army_composer", "buffer_leveling"):  # per-match price
            from nta_agent.runtime import world_random as _wr_cost
            _r.pawn_cost_source = lambda: _wr_cost.load_pawn_costs(cfg.world_random_path)
    # Cereal: a revive comes first (user 2026-12-22) — the next revive's price is held back
    # from leveling (in place, trips), the composer, the buffers' leveling and recruiting.
    _revive = next((r for r in _rules if getattr(r, "name", "") == "revive_injured"), None)
    if _revive is not None:
        from nta_agent.runtime import world_random as _wr_rev
        _revive.cost_source = lambda: _wr_rev.load_pawn_costs(cfg.world_random_path)
        if _composer is not None:
            _composer.gone_source = lambda r=_revive: [
                u for u, until in dict(getattr(r, "_skip", {})).items() if until > _time.time()]

        def _revive_hold(r=_revive):
            return int(getattr(r, "cereal_need", 0) or 0)
        for _r in _rules:
            _n = getattr(_r, "name", "")
            if _n in ("leveling", "occupy_cell", "army_composer"):
                _r.cereal_hold_source = _revive_hold
            elif _n == "buffer_leveling":
                _prev_hold = _r.cereal_hold_source
                _r.cereal_hold_source = lambda h=_prev_hold: (
                    int(h() if h else 0) + _revive_hold())
            elif _n == "recruit":
                _prev_res = _r.reserve_source
                _r.reserve_source = lambda h=_prev_res: {"cereal": int(
                    ((h() if h else None) or {}).get("cereal", 0) or 0) + _revive_hold()}
    _chests = next((r for r in _rules if getattr(r, "name", "") == "claim_treasures"), None)
    for _r in _rules:   # storage is raised as a last resort, while chests go to waste
        if getattr(_r, "name", "") == "build_order" and _chests is not None:
            from nta_agent.runtime import world_random as _wr_relief
            _r.bags_full_source = _chests.bags_full
            _r.pawn_cost_source = lambda: _wr_relief.load_pawn_costs(cfg.world_random_path)
            _r.cereal_wanted_source = lambda: sum(
                int(getattr(x, "cereal_need", 0) or 0) for x in (_revive, _composer) if x)
    _forge_rule = next((r for r in _rules if getattr(r, "name", "") == "forge"), None)
    if _forge_rule is not None:
        for _r in _rules:
            if getattr(_r, "name", "") == "build_order":
                # builds yield to an unlocked equip waiting to be crafted (2026-09-27)
                _r.craft_pending_source = lambda: list(_forge_rule.craft_waiting)

    def _safe(fn, *a):
        try:
            fn(*a)
        except Exception as e:  # observability must not kill the loop
            sys.stderr.write(f"[spine] {fn.__name__} failed: {e}\n")
            errlog.log(getattr(fn, "__name__", "service"), "service_error", e)

    from nta_agent.execution.profile import reload_into
    from nta_agent.runtime import world_random as _wr
    from nta_agent.runtime.new_game import check_new_game
    _wr_state = {"fetched": False}

    def _refresh_world_random():
        _wr.refresh(agent.actions, cfg.world_random_path,
                    every_s=0 if not _wr_state["fetched"] else 6 * 3600)
        _wr_state["fetched"] = True

    def _write_forge_view(state):  # recast panel rows for the dashboard
        if config is None:
            return
        from nta_agent.execution.forge import busy_craft as _busy_craft
        from nta_agent.execution.forge import forge_view
        from nta_agent.runtime import forge_targets as _ft
        text = config.table("equipText")
        player = (state.raw or {}).get("player") or {}

        def _vi(key):
            row = text.get(key) or {}
            return row.get("vi") or row.get("en")
        rows = forge_view(player.get("equips") or [],
                          lambda i: config.table("equipBase").get(i),
                          lambda t: config.table("equipEffect").get(t),
                          _ft.load(cfg.forge_targets_path),
                          name_of=lambda i: _vi(f"name_{i}"),
                          effect_text=lambda t: _vi(f"effect_{t}"),
                          pools=_wr.load(cfg.world_random_path))
        ptext = config.table("pawnText")
        for r in rows:  # exclusive: which troop it is for (readable on the dashboard)
            if r.get("pawn_id"):
                row = ptext.get(f"name_{r['pawn_id']}") or {}
                r["pawn_name"] = row.get("vi") or row.get("en") or str(r["pawn_id"])
        waiting = [{**w, "name": _vi(f"name_{w['id']}") or f"#{w['id']}"}
                   for w in (getattr(_forge_rule, "craft_waiting", None) or [])]
        out = {"equips": rows, "busy": player.get("currForgeEquip") or None,
               "craft_waiting": waiting,
               "recast_held": bool(getattr(_forge_rule, "_recast_held", False)),
               **_busy_craft(player.get("currForgeEquip"), {r["uid"] for r in rows},
                             lambda i: _vi(f"name_{i}")),
               "smelting": player.get("currSmeltEquip") or None,
               "iron": state.resources.iron,
               "fixator": int(getattr(state.resources, "fixator", 0) or 0)}
        p = cfg.forge_view_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

    def _write_smelt_view(state):  # smelting tab: the player picks, the agent only sends
        if config is None:
            return
        from nta_agent.execution.exclusive import SMITHY_ID, smelt_view
        text = config.table("equipText")
        ptext = config.table("pawnText")
        player = (state.raw or {}).get("player") or {}

        def _vi(tbl, key):
            row = tbl.get(key) or {}
            return row.get("vi") or row.get("en")
        smithy = max((int(b.lv) for b in (state.builds or []) if int(b.id) == SMITHY_ID), default=0)
        out = smelt_view(player, smithy, lambda i: config.table("equipBase").get(i),
                         name_of=lambda i: _vi(text, f"name_{i}"),
                         effect_text=lambda t: _vi(text, f"effect_{t}"),
                         effect_row=lambda t: config.table("equipEffect").get(t),
                         pools=_wr.load(cfg.world_random_path),
                         pawn_name=lambda p: _vi(ptext, f"name_{p}"))
        out["fixator"] = int(getattr(state.resources, "fixator", 0) or 0)
        p = cfg.smelt_view_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

    def _write_health():  # F1: connection-health telemetry for the dashboard
        p = cfg.health_path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(health.status(session.last_activity), ensure_ascii=False),
                     encoding="utf-8")

    def _write_activity(state, busy=None):   # army activity, marches, rally, cell verdicts
        import json as _json

        from nta_agent.runtime.activity import build_activity, write_activity
        armies = _json.loads(cfg.armies_path.read_text(encoding="utf-8"))
        write_activity(cfg.activity_path, build_activity(
            state, armies, router=router, occupy=_occupy_rule, trip=_level_trip.active(),
            busy=busy))

    def _snapshot(state):   # "how old" counts from the last word of the server, push or answer
        state.updated_at = max(state.updated_at, float(getattr(session, "last_activity", 0) or 0))
        write_snapshot(state, cfg.snapshot_path, {
            "storage": getattr(_builder, "storage_status", None),
            "tasks": _task_rule.view(state) if _task_rule else [],
            "chest_saving": getattr(_occupy_rule, "chest_saving", None)})

    def _write_progress(since):   # in the middle of a long choice
        session.sync()
        if service is not None:
            _safe(service.refresh_armies)
        if talk is not None:
            _safe(talk.tick)
        for errand in errands:
            _safe(errand.tick)
        _snapshot(session.state)
        _write_health()
        _write_activity(session.state, {"what": getattr(engine, "current", ""), "since": since})

    from nta_agent.runtime.progress import Progress
    progress = agent.actions.progress = Progress(_write_progress)

    last_stamina = {}

    def _note_stamina(state):
        """Say when the stamina changes, and how we know (login, server, refill, spent)."""
        now, was = int(state.resources.stamina or 0), last_stamina.get("n")
        login = last_stamina.get("state") is not state
        last_stamina.update(n=now, state=state)
        if now != was and not state.unlimited_stamina:
            why = "login" if login else getattr(state, "_stamina_why", "server")
            log.append("stamina", {"was": was, "now": now, "why": why})

    def on_tick(i, fired, state):
        # FIRST: a new match drops the old armies / dig / buffers state before anything acts on it
        # (dig.tick used to run first and, on the previous match's dig, blocked the loop for minutes)
        _safe(lambda: check_new_game(profile, cfg, state, on_event, services=[dig, service]))
        _safe(_snapshot, state)
        _safe(_note_stamina, state)
        _safe(log.tick, i, fired, state)
        _safe(_write_health)
        if talk is not None:
            _safe(talk.tick)
        for errand in errands:
            _safe(errand.tick)
        _safe(alerts.tick, state)  # observe-only: runs even when paused/captured
        # dig: previews only read map chunks; the digging itself is OccupyCell's
        _safe(dig.tick, state)
        # this match's exclusive effect pools: fetched on the first tick of every run
        # (a new match after a restart), then every 6 h
        _safe(_refresh_world_random)
        _safe(_write_forge_view, state)
        _safe(_write_smelt_view, state)
        # pick up dashboard edits + stop the brain from clobbering them (shared obj)
        _safe(reload_into, profile, cfg.profile_path)
        if read_mode(cfg.control_path) != "pause":
            _safe(router.tick, agent.actions)   # next leg for armies that reached a stop
        if rescue is not None and read_mode(cfg.control_path) != "pause":
            _safe(rescue.tick, state)
        run_services(state, cfg, service, brain, forts, _safe, observer=observer)
        _safe(_write_activity, state)
        if read_mode(cfg.control_path) != "pause":
            _safe(free_rewards.tick, state)
        progress.tick_done()

    from nta_agent.runtime.keepawake import KeepAwake
    _awake = KeepAwake(enabled=bool(getattr(cfg, "keep_awake", True)))
    if _awake.start():
        log.append("keep_awake", "on")   # the PC will not idle-sleep while the agent runs
    from nta_agent.io.api.session import NoMatchError
    match_over = False
    sent_out = None
    def control() -> str:
        name = gate.other_banned(getattr(cfg, "account", "main"), run_started)
        if name:
            raise OtherAccountBanned(name)
        return read_mode(cfg.control_path)

    try:
        agent.run(ticks=ticks, interval=cfg.interval, on_tick=on_tick, control=control)
    except NoMatchError:
        # the match ended under us (season over): start over — wait for the next match
        match_over = True
        log.append("match_over")
    except GameDataUpdated as e:
        # ecode 500060 -> the newer game data is in place: start over so config, protocol
        # schema and battle engine are reloaded and the login declares the new version
        match_over = True
        _reset_sim()
        log.append("game_updated", e.result)
    except gate.ServerStop as e:
        sent_out = e
    except KeyboardInterrupt:
        log.append("interrupted")
    except Exception as e:  # last-resort: record why the loop died before re-raising
        errlog.log("runtime", "loop_fatal", e)
        log.append("loop_fatal", str(e))
        raise
    finally:
        _awake.stop()
        _safe(_snapshot, session.state)
        log.append("error_summary", errlog.summary(since=run_started))  # this run's roll-up
        session.close()
    if sent_out is not None:
        server_stop(cfg, sent_out, log)
    return match_over
