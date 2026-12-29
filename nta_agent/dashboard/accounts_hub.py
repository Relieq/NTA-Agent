"""All accounts of this PC behind one dashboard: each has its own files, agent and chat."""
from __future__ import annotations

import threading

from nta_agent import accounts
from nta_agent.dashboard.supervisor import AgentSupervisor
from nta_agent.runtime.config import RuntimeConfig


class Slot:
    def __init__(self, cfg):
        self.cfg = cfg
        self.supervisor = AgentSupervisor(cfg)
        self.chat_history: list = []

    @property
    def running(self) -> bool:
        return bool(self.supervisor.status().get("pid"))


class AccountHub:
    def __init__(self, main_cfg, emulator=None):
        self._slots = {accounts.MAIN: Slot(main_cfg)}
        self._lock = threading.Lock()
        self._emulator = emulator or _emulator      # () -> (device manager, power or None)
        self._job: dict = {}
        self._thread = None
        self._found: dict = {}      # Android user -> what the last scan saw (tokens stay here)

    # ---- the accounts ------------------------------------------------------- #
    @property
    def main(self) -> Slot:
        return self._slots[accounts.MAIN]

    def slot(self, account_id: str | None) -> Slot:
        account_id = account_id or accounts.MAIN
        acc = accounts.get(account_id)              # raises UnknownAccount
        with self._lock:
            s = self._slots.get(account_id)
            if s is None:
                s = Slot(RuntimeConfig.from_env(require_distinct=False, account=acc.id))
                self._slots[account_id] = s
            return s

    def slots(self) -> list[Slot]:
        return [self.slot(a.id) for a in accounts.load()]

    def any_running(self) -> bool:
        return any(s.running for s in self.slots())

    def stop_all(self) -> None:
        """Every agent at once: each may need ten seconds to end its turn."""
        ts = [threading.Thread(target=s.supervisor.stop) for s in self.slots()]
        for t in ts:
            t.start()
        for t in ts:
            t.join()

    def view(self, alerts) -> dict:
        rows = []
        for a in accounts.load():
            s = self.slot(a.id)
            engine = s.supervisor.status().get("engine")
            al = alerts(s.cfg) or {}
            block = (al.get("login_block") or {}).get("reason")
            trouble = ("crashed" if engine == "CRASHED" else
                       al["level"] if al.get("level") in ("captured", "danger") and engine == "RUNNING"
                       else block or "")
            rows.append({"id": a.id, **accounts.who(a.id, s.cfg.log_dir), "custom": bool(a.name),
                         "profile": a.profile, "android_user": a.android_user,
                         "engine": engine, "trouble": trouble})
        return {"accounts": rows, "job": dict(self._job),
                "found": [{"android_user": p.user, "name": p.name, "logged_in": p.logged_in}
                          for p in self._found.values()
                          if accounts.id_for(p.user) not in {r["id"] for r in rows}]}

    # ---- changing the list --------------------------------------------------- #
    def add(self, android_user: int) -> accounts.Account:
        from nta_agent.account_data import seed
        p = self._found.get(int(android_user))
        if p is None or not p.logged_in or not p.user:
            raise ValueError("chưa tìm thấy tài khoản này, hãy bấm Tìm tài khoản")
        acc = accounts.Account(accounts.id_for(p.user), p.user, "", p.distinct_id,
                               p.name or str(p.user))
        accounts.put(acc)
        with self._lock:
            self._slots.pop(acc.id, None)
        s = self.slot(acc.id)
        s.cfg.token_path.parent.mkdir(parents=True, exist_ok=True)
        s.cfg.token_path.write_text(p.token, encoding="utf-8")
        seed(s.cfg, self.main.cfg)
        return acc

    def remove(self, account_id: str) -> None:
        if self.slot(account_id).running:
            raise ValueError("dừng agent của tài khoản này trước")
        accounts.remove(account_id)
        with self._lock:
            self._slots.pop(account_id, None)

    # ---- jobs that need the emulator ------------------------------------------ #
    def _start(self, kind: str, work) -> bool:
        """Run ``work()`` in the background; False while another job is running."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._job = {"kind": kind, "state": "running", "error": ""}

            def run():
                from nta_agent.io.filelock import emulator_lock
                error = ""
                lock = emulator_lock()
                try:
                    lock.acquire()
                    work()
                except TimeoutError:
                    error = "LDPlayer đang bận quá lâu, thử lại sau."
                except Exception as e:
                    error = str(e)[:300] or type(e).__name__
                finally:
                    lock.release()
                self._job = {"kind": kind, "state": "error" if error else "done", "error": error}
            self._thread = threading.Thread(target=run, name=f"accounts-{kind}", daemon=True)
            self._thread.start()
            return True

    def join(self, timeout: float = 10.0) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def scan(self) -> bool:
        from nta_agent.io import profiles

        def work():
            dm, power = self._emulator()
            if power is not None:
                power.ensure_up(dm)
            try:
                self._found = {p.user: p for p in profiles.find_games(dm)}
            finally:
                if power is not None:
                    power.shutdown(dm)
        return self._start("scan", work)

    def open_game(self, account_id: str) -> bool:
        from nta_agent.io import profiles
        user = accounts.get(account_id).android_user

        def work():
            dm, power = self._emulator()
            if power is not None:
                power.ensure_up(dm)     # and it stays on: the player is going to play
            profiles.open_game(dm, user)
        return self._start("open", work)


def _emulator():
    from nta_agent.io.adb import DeviceManager
    from nta_agent.io.emulator import power_for
    dm = DeviceManager.connect()
    return dm, power_for(dm.settings.adb_path, dm.serial)
