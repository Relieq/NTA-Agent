"""The agent loop: observe -> decide -> act, over a live :class:`GameSession`.

This is the deterministic "hands" runtime. Each tick it keeps :class:`GameState`
current from server pushes, then lets the :class:`RuleEngine` act. It is built to
run unattended: transient connection drops trigger ``session.recover()`` with
backoff; only a broken token chain with no refresher is fatal. The LLM brain is
not wired here yet; it will sit between observe and the rules.
"""
from __future__ import annotations

import random
import time
from dataclasses import dataclass, field

from nta_agent.execution.actions import Actions
from nta_agent.execution.captcha import CaptchaRequired
from nta_agent.execution.heuristics import RuleEngine
from nta_agent.io.api.client import ApiError, NotConnected, is_session_error
from nta_agent.io.api.session import GameSession, TokenChainBroken

# Errors that mean "connection/session is stale" — recoverable by reconnecting.
_TRANSIENT = (NotConnected, TimeoutError, ConnectionError, OSError)

# The server refuses the client version we declare ("version too old"): the game updated.
VERSION_REJECTED = "ecode.500060"
# "Login verification failed": since 4.6.1 HD_TryLogin has optional secure-login fields
# (securePayload / Yidun anti-bot token). If the server starts requiring them, logins fail
# with this — the player must decide what to do; the agent only reports it.
LOGIN_SECURITY = "ecode.500114"


class GameDataUpdated(Exception):
    """The game data was updated after a version refusal: restart the run so the config,
    protocol schema and battle engine are reloaded and the login declares the new version."""

    def __init__(self, result: dict):
        super().__init__(result.get("detail") or "game data updated")
        self.result = result


@dataclass
class Agent:
    session: GameSession
    engine: RuleEngine = field(default_factory=RuleEngine.default)
    actions: Actions = field(init=False)
    max_backoff: float = 60.0
    on_event: callable | None = None  # on_event(kind, detail) for logging
    captcha: object = None  # a CaptchaSolver (or None): solves ANTI_CHEAT challenges
    health: object = None   # a HealthMonitor (or None): F1 proactive staleness recovery
    _captured: bool = False  # safe mode latch: main city captured -> act on nothing
    # version_updater() -> {"ok": bool, ...}: fetch + extract the newer game data after an
    # ecode 500060 refusal. Tried at most once per ``update_retry_s`` (a download page that
    # still has our version would otherwise be re-checked on every login retry).
    version_updater: callable | None = None
    update_retry_s: float = 1800.0
    clock: callable = time.time
    _last_update_try: float | None = None

    def __post_init__(self):
        self.actions = Actions(self.session)

    def _emit(self, kind: str, detail: object = "") -> None:
        if self.on_event:
            self.on_event(kind, detail)

    def tick(self) -> list[str]:
        """One observe->decide->act cycle. Returns the rules that fired."""
        self.session.sync()  # apply pending pushes into state
        # Main city captured: every action is futile or harmful (no barracks, armies
        # gone) and the next move — re-create / settle / wait — is the PLAYER's. Stay
        # synced, surface it once, and act on nothing until it clears.
        from nta_agent.execution.alerts import capture_info
        cap = capture_info(self.session.state)
        if cap is not None:
            if not self._captured:
                self._captured = True
                self._emit("captured", {"attacker": str(cap.get("uid", "")),
                                        "time": cap.get("time", 0)})
            return ["captured"]
        if self._captured:
            self._captured = False
            self._emit("capture_cleared")
        try:
            return self.engine.tick(self.session.state, self.actions)
        except CaptchaRequired as e:
            if self.captcha is not None:
                res = self.captcha.solve()
                self._emit("captcha_solved" if res.get("rst") else "captcha_failed", res)
                return ["captcha_solved"]
            self._emit("captcha_detected", str(e))
            return ["captcha_detected"]

    def _recover(self) -> None:
        """Reconnect with exponential backoff (+jitter) until the session is live."""
        delay = 2.0
        while True:
            try:
                self.session.recover()
                if self.health is not None:
                    self.health.note_recover_ok()
                self._emit("recovered")
                return
            except TokenChainBroken:
                raise  # unrecoverable without a fresh token — let run() surface it
            except _TRANSIENT + (ApiError,) as e:
                if self.health is not None:
                    self.health.note_recover_fail()
                self._emit("recover_retry", e)
                if VERSION_REJECTED in str(e):
                    self._try_game_update()  # raises GameDataUpdated when it worked
                elif LOGIN_SECURITY in str(e):
                    self._emit("login_security_required", str(e))
                time.sleep(delay + random.uniform(0, delay * 0.1))  # jitter
                delay = min(delay * 2, self.max_backoff)

    def _try_game_update(self) -> None:
        """After a version refusal: update the game data (rate-limited). Success raises
        :class:`GameDataUpdated` so the runner restarts on the new data."""
        if self.version_updater is None:
            return
        now = self.clock()
        if self._last_update_try is not None and now - self._last_update_try < self.update_retry_s:
            return
        self._last_update_try = now
        try:
            res = self.version_updater() or {}
        except Exception as e:  # the update must never kill the recovery loop
            res = {"ok": False, "detail": f"cập nhật dữ liệu game lỗi: {e}"}
        self._emit("game_update", res)
        if res.get("ok"):
            raise GameDataUpdated(res)

    def _leave_if_told(self) -> None:
        """Maintenance, kick or suspension: end the run (raises ``gate.ServerStop``). Rules
        swallow their errors, so the loop asks the session itself."""
        why = getattr(self.session, "halted", None)
        if why is not None:
            raise why

    def _probe(self) -> bool:
        """Actively test the connection with a cheap read. True if it answered."""
        try:
            self.actions.get_marches()  # a successful request touches last_activity
            return True
        except Exception:
            return False

    def _health_check(self) -> bool:
        """F1: catch a silent half-open connection. If the session looks stale, probe
        it; on a failed probe, recover. Returns True if a recovery ran (re-loop)."""
        last = getattr(self.session, "last_activity", None)
        if self.health is None or last is None or not self.health.is_stale(last):
            return False
        if self._probe():
            return False  # probe answered -> connection is alive, activity refreshed
        self._emit("stale_recover",
                   round(self.health.status(last).get("last_activity_age", 0), 1))
        self._recover()
        return True

    def run(self, ticks: int = 0, interval: float = 5.0, on_tick=None, control=None) -> None:
        """Run the loop. ``ticks=0`` means forever; ``interval`` seconds between ticks.

        ``control`` is an optional zero-arg callable returning "run", "pause", or
        "stop": pause keeps the session synced but skips acting; stop ends the loop.

        Raises :class:`TokenChainBroken` if the token chain breaks and no
        ``token_refresher`` is configured on the session.
        """
        i = 0
        while ticks == 0 or i < ticks:
            mode = control() if control else "run"
            if mode == "stop":
                break
            self._leave_if_told()
            if self._health_check():
                continue  # a silent half-open connection was detected + recovered
            try:
                if mode == "pause":
                    self.session.sync()  # keep state fresh + session alive; do not act
                    fired = []
                else:
                    fired = self.tick()
            except _TRANSIENT as e:
                self._leave_if_told()
                self._emit("connection_lost", e)
                self._recover()
                continue  # retry the tick immediately after recovery
            except ApiError as e:
                # A session-down ApiError (e.g. "Service(type:game) not found",
                # re-raised from a rule) is recoverable; a real ecode is not.
                self._leave_if_told()
                if is_session_error(e):
                    self._emit("connection_lost", e)
                    self._recover()
                    continue
                raise
            if on_tick:
                on_tick(i, fired, self.session.state)
            i += 1
            if ticks and i >= ticks:
                break
            time.sleep(interval)
