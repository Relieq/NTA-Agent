"""Runtime configuration for the operational spine (env NTA_* -> RuntimeConfig)."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from nta_agent import accounts, paths, settings


class ConfigError(Exception):
    """A required runtime configuration value is missing or invalid."""


def brain_auto() -> bool:
    return str(settings.get("brain_auto") or "0").strip().lower() in ("1", "true", "yes", "on")


@dataclass
class RuntimeConfig:
    distinct_id: str
    host: str = "nine-hk.twomiles.cn"
    token_path: Path = field(default_factory=lambda: paths.token_path())
    interval: float = 5.0
    max_backoff: float = 60.0
    log_dir: Path = field(default_factory=lambda: paths.run_dir())
    brain_every_ticks: int = 60
    brain_max_calls: int = 50
    res_pressure_window_s: float = 3600.0
    ledger_cap: int = 100
    lessons_cap: int = 50
    stale_after: float = 90.0   # F1: seconds of silence before a health probe
    march_poll_every: int = 6   # ticks between HD_GetMarchs resyncs (siege early warning)
    keep_awake: bool = True     # hold the PC awake while the agent runs (Windows)
    account: str = accounts.MAIN   # which of this PC's accounts (nta_agent.accounts)
    android_user: int = 0          # the emulator profile its game lives in
    brain_auto: bool = False       # the brain also runs by itself, not only when asked

    @property
    def snapshot_path(self) -> Path:
        return self.log_dir / "state.json"

    @property
    def event_log_path(self) -> Path:
        return self.log_dir / "events.jsonl"

    @property
    def decisions_path(self) -> Path:
        return self.log_dir / "decisions.json"

    @property
    def commands_path(self) -> Path:
        return self.log_dir / "commands.jsonl"

    @property
    def brain_advice_path(self) -> Path:
        return self.log_dir / "brain_advice.json"

    @property
    def composition_status_path(self) -> Path:
        return self.log_dir / "composition_status.json"

    @property
    def failures_path(self) -> Path:
        return self.log_dir / "failures.json"

    @property
    def lessons_path(self) -> Path:
        return self.log_dir / "lessons.json"

    @property
    def ban_path(self) -> Path:
        return self.log_dir / "ban.json"        # the account is suspended: no login

    @property
    def health_path(self) -> Path:
        return self.log_dir / "health.json"

    @property
    def alerts_path(self) -> Path:
        return self.log_dir / "alerts.json"

    @property
    def forge_targets_path(self) -> Path:
        return self.log_dir / "forge_targets.json"   # {equip_uid: {threshold, budget}}

    @property
    def forge_view_path(self) -> Path:
        return self.log_dir / "forge.json"           # recast panel rows (dashboard)

    @property
    def pending_forts_path(self) -> Path:
        return self.log_dir / "pending_forts.json"

    @property
    def pending_cities_path(self) -> Path:
        return self.log_dir / "pending_buildings.json"   # farms / sawmills / quarries ordered

    @property
    def held_builds_path(self) -> Path:
        return self.log_dir / "held_builds.json"   # building ids the player cancelled

    @property
    def errors_path(self) -> Path:
        return self.log_dir / "errors.jsonl"

    @property
    def commands_done_path(self) -> Path:
        return self.log_dir / "commands.done"

    @property
    def equipment_path(self) -> Path:
        return self.log_dir / "equipment.json"

    @property
    def talk_path(self) -> Path:
        return self.log_dir / "talk.json"             # agent -> dashboard: player chats

    @property
    def talk_commands_path(self) -> Path:
        return self.log_dir / "talk_commands.jsonl"   # dashboard -> agent: what the player wrote

    @property
    def talk_done_path(self) -> Path:
        return self.log_dir / "talk_commands.done"

    @property
    def talk_read_path(self) -> Path:
        return self.log_dir / "talk_read.json"        # channel -> when the player last looked

    @property
    def talk_settings_path(self) -> Path:
        return self.log_dir / "talk_settings.json"    # {"alliance": false} = alliance chat off

    @property
    def poor_hold_path(self) -> Path:
        return self.log_dir / "poor_hold.json"        # how long poor cells waited today

    @property
    def task_hold_path(self) -> Path:
        return self.log_dir / "task_hold.json"        # since when a task reward waits for room

    @property
    def mail_path(self) -> Path:
        return self.log_dir / "mail.json"               # agent -> dashboard: the game's mailbox

    @property
    def mail_commands_path(self) -> Path:
        return self.log_dir / "mail_commands.jsonl"

    @property
    def mail_done_path(self) -> Path:
        return self.log_dir / "mail_commands.done"

    @property
    def market_path(self) -> Path:
        return self.log_dir / "market.json"           # agent -> dashboard: the game's market

    @property
    def market_commands_path(self) -> Path:
        return self.log_dir / "market_commands.jsonl"

    @property
    def market_done_path(self) -> Path:
        return self.log_dir / "market_commands.done"

    @property
    def heroes_path(self) -> Path:
        return self.log_dir / "heroes.json"

    @property
    def armies_path(self) -> Path:
        return self.log_dir / "armies.json"

    @property
    def activity_path(self) -> Path:
        return self.log_dir / "activity.json"         # agent -> dashboard: what each army is doing

    @property
    def profile_path(self) -> Path:
        return self.log_dir / "profile.json"

    @property
    def forts_path(self) -> Path:
        return self.log_dir / "forts.json"

    @property
    def control_path(self) -> Path:
        return self.log_dir / "control.json"

    @property
    def agent_pid_path(self) -> Path:
        return self.log_dir / "agent.pid"

    @property
    def pending_renames_path(self) -> Path:
        return self.log_dir / "pending_renames.json"   # renames waiting for an idle army

    @property
    def lobby_path(self) -> Path:
        return self.log_dir / "lobby.json"            # agent -> dashboard: waiting for a match

    @property
    def lobby_request_path(self) -> Path:
        return self.log_dir / "lobby_request.json"    # dashboard -> agent: apply to a match

    @property
    def dig_request_path(self) -> Path:
        return self.log_dir / "dig_request.json"      # dashboard -> agent (request/confirm/cancel)

    @property
    def dig_state_path(self) -> Path:
        return self.log_dir / "dig.json"              # agent -> dashboard (preview/active/...)

    @property
    def free_rewards_path(self) -> Path:
        return self.log_dir / "free_rewards.json"     # free wheel / gold / tokens schedule

    @property
    def smelt_view_path(self) -> Path:
        return self.log_dir / "smelt.json"            # smelting tab (agent -> dashboard)

    @property
    def world_random_path(self) -> Path:
        return self.log_dir / "world_random.json"     # per-match exclusive effect pools

    @property
    def spare_advice_path(self) -> Path:
        return self.log_dir / "spare_advice.json"     # spare armies: ok / stuck warning

    @property
    def injury_origins_path(self) -> Path:
        return self.log_dir / "injury_origins.json"   # pawn uid -> the army it stood in (rescue)

    @property
    def buffers_path(self) -> Path:
        return self.log_dir / "buffers.json"          # buffer-leveling proposal + phases

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None,
                 require_distinct: bool = True, account: str | None = None) -> RuntimeConfig:
        """Env first, then the user's settings.json (packaged app). The dashboard
        passes ``require_distinct=False`` so it can run the first-time Setup.

        ``account`` defaults to ``NTA_ACCOUNT``. The variables that say who we are and where
        our files go belong to ``main``: another account never takes them."""
        env = os.environ if env is None else env
        acc_id = account or env.get("NTA_ACCOUNT", "").strip() or accounts.MAIN
        try:
            acc = accounts.get(acc_id)
        except accounts.UnknownAccount as e:
            raise ConfigError(str(e)) from e
        own = env if acc.is_main else {}
        distinct = acc.distinct_id
        if acc.is_main:
            distinct = (env.get("NTA_DISTINCT_ID", "").strip()
                        or (settings.get("distinct_id") or "").strip())
        if not distinct and require_distinct:
            raise ConfigError("NTA_DISTINCT_ID is required")
        return cls(
            distinct_id=distinct,
            host=env.get("NTA_SERVER_HOST", "nine-hk.twomiles.cn"),
            token_path=Path(own.get("NTA_TOKEN_PATH") or paths.token_path(acc.id)),
            interval=float(env.get("NTA_TICK_INTERVAL", "5.0")),
            max_backoff=float(env.get("NTA_MAX_BACKOFF", "60.0")),
            log_dir=Path(own.get("NTA_LOG_DIR") or paths.run_dir(acc.id)),
            brain_every_ticks=int(env.get("NTA_BRAIN_EVERY", "60")),
            brain_max_calls=int(env.get("NTA_BRAIN_MAX_CALLS")
                                or settings.get("brain_max_calls") or 50),
            keep_awake=str(env.get("NTA_KEEP_AWAKE") or settings.get("keep_awake") or "1")
            .strip().lower() not in ("0", "false", "no", "off", "tắt", "tat"),
            account=acc.id, android_user=acc.android_user,
            brain_auto=brain_auto(),
        )
