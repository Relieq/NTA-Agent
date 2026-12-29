"""Start the emulator only while a token refresh needs it.

The account token is minted by Google sign-in INSIDE the game app, so the emulator is still
needed when the token chain breaks (the player logged in elsewhere). Until now the player had
to start it by hand. This module starts it through LDPlayer's console (``ldconsole``), waits
until adb sees it and the system has booted, and quits it again afterwards — but ONLY if it
started it: an emulator that is already running (the player is using it) is never touched.
"""
from __future__ import annotations

import re
import subprocess
import threading
import time
from pathlib import Path


def index_from_serial(serial: str) -> int:
    """LDPlayer instance index from the adb serial (emulator-5554 / 127.0.0.1:5555 = 0)."""
    m = re.fullmatch(r"emulator-(\d+)", serial or "")
    if m:
        return max(0, (int(m.group(1)) - 5554) // 2)
    m = re.fullmatch(r"[\d.]+:(\d+)", serial or "")
    if m:
        return max(0, (int(m.group(1)) - 5555) // 2)
    return 0


def find_console(adb_path: str) -> str | None:
    """``ldconsole.exe`` (LDPlayer 9/14) or ``dnconsole.exe`` next to adb.exe."""
    from nta_agent import settings
    override = settings.get("ldconsole_path")
    if override and Path(override).is_file():
        return str(override)
    folder = Path(str(adb_path or "")).parent
    for name in ("ldconsole.exe", "dnconsole.exe"):
        if (folder / name).is_file():
            return str(folder / name)
    return None


def _run_console(console: str):
    def run(args, timeout: float = 60) -> str:
        proc = subprocess.run([console, *args], capture_output=True, timeout=timeout,
                              cwd=str(Path(console).parent))
        return proc.stdout.decode("utf-8", "ignore")
    return run


class Emulator:
    def __init__(self, console: str, index: int = 0, runner=None, sleep=time.sleep,
                 clock=time.monotonic, ready_timeout: float = 240.0, poll: float = 3.0,
                 settle_polls: int = 4):
        self.console, self.index = console, int(index)
        self._run = runner or _run_console(console)
        self._sleep, self._clock = sleep, clock
        self.ready_timeout, self.poll = ready_timeout, poll
        self.settle_polls = max(int(settle_polls), 1)

    def _ld(self, *args, timeout: float = 60) -> str:
        return self._run(list(args), timeout=timeout)

    def is_running(self) -> bool:
        return self._ld("isrunning", "--index", str(self.index)).strip().lower() == "running"

    def launch(self) -> None:
        self._ld("launch", "--index", str(self.index))

    def quit(self) -> None:
        self._ld("quit", "--index", str(self.index))

    def vm_running(self) -> bool:
        """Is Android itself running? The LDPlayer window can outlive it. ``list2`` ends with
        ...,player pid,vm pid,width,height,dpi and the vm pid is -1 once the machine is off.
        True when that cannot be read."""
        try:
            for line in self._ld("list2").splitlines():
                f = line.strip().split(",")
                if f[0] == str(self.index) and len(f) >= 7:
                    return f[6].strip() != "-1"
        except Exception:
            pass
        return True

    def power_off(self, dm=None, timeout: float = 30.0) -> None:
        """Let Android shut itself down, then close the window. ``quit`` alone cuts the
        machine's power (VBox log 2026-12-24: RUNNING -> POWERING_OFF at once), nothing gets
        written back and LDPlayer asks for a repair later. ``quit`` is still what closes the
        window, and the fallback when Android does not answer or takes too long."""
        if dm is not None:
            try:
                dm.shell("sync; svc power shutdown", timeout=15)
                end = self._clock() + timeout
                while self._clock() < end and self.vm_running():
                    self._sleep(1.0)
            except Exception:
                pass
        self.quit()

    def wait_ready(self, dm, timeout: float | None = None) -> bool:
        """adb lists the device AND the system finished booting — several polls in a row.
        Right after boot the rooted LDPlayer restarts adbd once and adb goes 'offline' for
        a few seconds; a single good poll let the token refresh run into that and fail
        every try (live 2026-12-22: the first start of the day crashed, the second worked)."""
        end = self._clock() + (self.ready_timeout if timeout is None else timeout)
        good = 0
        while True:
            try:
                ok = (dm.serial in dm.devices()
                      and dm.shell("getprop sys.boot_completed").strip() == "1")
            except Exception:
                ok = False
            good = good + 1 if ok else 0
            if good >= self.settle_polls:
                return True
            if self._clock() >= end:
                return False
            self._sleep(self.poll)


class EmulatorPower:
    """Bring the emulator up for a token refresh and put it back as it was."""

    def __init__(self, emulator: Emulator):
        self.emu = emulator
        self._started = False
        self._closing: threading.Thread | None = None

    def _settle(self) -> None:
        """A shutdown of ours still going on: let it end before touching the emulator."""
        t, self._closing = self._closing, None
        if t is not None:
            t.join()

    def _only_a_window(self) -> bool:
        """The window is there but Android stays off (the agent was stopped half-way through
        a shutdown): it would never become ready."""
        for _ in range(5):
            if self.emu.vm_running():
                return False
            self.emu._sleep(2.0)
        return True

    def ensure_up(self, dm) -> bool:
        """True when WE started it (so ``shutdown`` will stop it), False when it was already
        up. Raises RuntimeError when it does not come up in time."""
        self._settle()
        if self._started:            # ours, kept up since the last refresh of this login
            if self.emu.is_running() and self.emu.wait_ready(dm):
                return True
            self._started = False
        try:
            if dm.serial in dm.devices():
                return False
        except Exception:
            pass
        started = False
        running = self.emu.is_running()
        if running and self._only_a_window():
            self.emu.quit()
            self.emu._sleep(3.0)
            running = False
        if not running:
            self.emu.launch()
            started = True
        self._started = started
        if not self.emu.wait_ready(dm):
            self.shutdown(dm)
            raise RuntimeError("giả lập không sẵn sàng (adb chưa thấy thiết bị) — thôi")
        return started

    def recover(self, dm, timeout: float = 60.0) -> bool:
        """adb said 'device offline'. If the emulator is not running any more (closed while
        we were starting — live 2026-12-22, the agent then waited ~12 min for a device that
        was never coming back), launch it again and stop it afterwards; otherwise wait a
        short while for adb to settle."""
        try:
            running = self.emu.is_running()
        except Exception:
            running = True
        if not running:
            try:
                self.emu.launch()
            except Exception:
                return False
            self._started = True
            return bool(self.emu.wait_ready(dm))
        return bool(self.emu.wait_ready(dm, timeout=timeout))

    def shutdown(self, dm=None, background: bool = False, then=None, keep=None) -> None:
        """Close the emulator if WE started it. ``background``: the agent plays on meanwhile.
        ``then()`` runs once it is off (or was not ours to close); ``keep()`` true = somebody
        plays in it now, leave it on."""
        if not self._started:
            if then is not None:
                then()
            return
        self._started = False

        def close():
            try:
                if keep is None or not keep():
                    self.emu.power_off(dm)
            except Exception:
                pass
            finally:
                if then is not None:
                    then()
        if not background:
            close()
            return
        self._closing = threading.Thread(target=close, name="emulator-off")   # not a daemon:
        self._closing.start()                  # an agent that ends now still closes it cleanly


def default_power(adb_path: str, serial: str) -> EmulatorPower | None:
    """The launcher the agent uses, or None when switched off (Settings ``auto_emulator``=0)
    or when LDPlayer's console cannot be found."""
    from nta_agent import settings
    if str(settings.get("auto_emulator") or "1").strip().lower() in ("0", "false", "no", "off", "tắt"):
        return None
    return power_for(adb_path, serial)


def power_for(adb_path: str, serial: str) -> EmulatorPower | None:
    """The same, for something the player asked for (``auto_emulator`` does not matter)."""
    from nta_agent import settings
    console = find_console(adb_path)
    if not console:
        return None
    index = settings.get("ldplayer_index")
    idx = int(index) if str(index or "").isdigit() else index_from_serial(serial)
    return EmulatorPower(Emulator(console, idx))
