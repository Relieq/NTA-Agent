"""One-at-a-time across processes: a lock on a file, freed by the OS when its holder dies."""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Self


class LockTimeout(TimeoutError):
    """Another process kept the lock for too long."""


class FileLock:
    """Not re-entrant across objects; ``acquire`` on one that is already held does nothing.
    May be released from another thread than the one that took it."""

    def __init__(self, path, *, sleep=time.sleep, clock=time.monotonic, poll: float = 1.0):
        self.path = Path(path)
        self._f = None
        self._sleep, self._clock, self._poll = sleep, clock, poll

    @property
    def held(self) -> bool:
        return self._f is not None

    def try_acquire(self) -> bool:
        if self._f is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        f = open(self.path, "a+b")  # noqa: SIM115 — kept open while the lock is held
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._f = f
        return True

    def acquire(self, timeout: float = 600.0) -> None:
        end = self._clock() + timeout
        while not self.try_acquire():
            if self._clock() >= end:
                raise LockTimeout(str(self.path))
            self._sleep(self._poll)

    def release(self) -> None:
        f, self._f = self._f, None
        if f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        finally:
            f.close()

    def __enter__(self) -> Self:
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def emulator_lock() -> FileLock:
    """Held by whoever uses the emulator, from before it is started until it is off again."""
    from nta_agent import paths
    return FileLock(paths.data_dir() / "emulator.lock")


def gamedata_lock() -> FileLock:
    from nta_agent import paths
    return FileLock(paths.data_dir() / "gamedata.lock")
