"""Token bootstrap over ADB — the one thing the API path can't do alone.

The game's ``accountToken`` is minted by an OAuth login (Google/Facebook/…) that
the standalone API client cannot perform. This module drives the app over ADB
to (re)mint a token and hand it to the API session:

* :func:`read_account_token` — read the current token from the app's localStorage
  (jsb.sqlite) via root; no app interaction.
* :func:`refresh_token_via_app` — force a fresh login: restart the app, tap the
  OAuth button, wait for the token to change, then freeze the app so it won't
  spend the token. Returns the new token (also written to ``token_path``).

These require a rooted emulator (LDPlayer). Coordinates default to LDPlayer's
900x1600 login screen; override per device.
"""
from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path

from nta_agent.io.adb import DeviceManager
from nta_agent.io.profiles import data_path, game_in_front, start_profile

PACKAGE = "twgame.global.acers"
TOKEN_KEY = "slg_account_token"
GOOGLE_BUTTON_XY = (450, 1200)  # LDPlayer 900x1600 login screen
# the login screen's three buttons (Facebook / Apple / Google), sampled on 4.5.2 (900x1600)
_LOGIN_PROBES = (((300, 973), (99, 150, 231)), ((600, 973), (99, 150, 231)),
                 ((300, 1087), (0, 0, 0)), ((600, 1087), (0, 0, 0)),
                 ((300, 1200), (74, 105, 189)), ((600, 1200), (74, 105, 189)))


def login_screen_visible(img, tol: int = 30) -> bool:
    """True when the screenshot shows the login screen (the OAuth buttons are up)."""
    try:
        if img.size != (900, 1600):
            return False
        rgb = img.convert("RGB")
        return all(all(abs(a - b) <= tol for a, b in zip(rgb.getpixel(xy), want))
                   for xy, want in _LOGIN_PROBES)
    except Exception:
        return False


def read_account_token(dm: DeviceManager, package: str = PACKAGE, user: int = 0) -> str:
    """Read slg_account_token from the app's localStorage (jsb.sqlite) as root. ``user`` =
    the Android profile the game lives in (nta_agent.io.profiles)."""
    tag = f"_{int(user)}" if user else ""      # two accounts never share the copied file
    remote_db = f"{data_path(user, package)}/databases/jsb.sqlite"
    staged = f"/sdcard/nta_boot{tag}.sqlite"
    dm.su(f"cp {remote_db} {staged} && chmod 644 {staged}")
    local = str(Path(tempfile.gettempdir()) / f"nta_boot{tag}.sqlite")
    dm.pull(staged, local)
    try:
        con = sqlite3.connect(local)
        row = con.execute("SELECT value FROM data WHERE key=?", (TOKEN_KEY,)).fetchone()
        return (row[0].strip() if row and row[0] else "")
    finally:
        try:
            con.close()
        except Exception:
            pass


def refresh_token_via_app(
    dm: DeviceManager,
    token_path: Path,
    *,
    package: str = PACKAGE,
    google_xy: tuple[int, int] = GOOGLE_BUTTON_XY,
    boot_wait: float = 90.0,
    login_wait: float = 22.0,
    freeze: bool = True,
    user: int = 0,
) -> str:
    """Restart the app, OAuth-login, capture the fresh token, freeze the app.

    Returns the new token and writes it to ``token_path``. Raises RuntimeError if
    no fresh token appears.
    """
    before = ""
    try:
        before = _token_of(dm, package, user)
    except Exception:
        pass

    stop = f"am force-stop{f' --user {int(user)}' if user else ''} {package}"
    dm.shell(stop)
    if user:
        dm.launch_game(user)
    else:
        dm.launch_game()
    # A spent token drops the app to the login screen; tap the OAuth button once it is
    # up rather than after a fixed wait (a cold emulator can be slow). Never seen within
    # ``boot_wait``: tap anyway, as before.
    end = time.time() + boot_wait
    while time.time() < end:
        time.sleep(2)
        try:
            if login_screen_visible(dm.screencap()):
                time.sleep(1)  # let the buttons settle
                break
        except Exception:
            pass
    dm.tap(*google_xy)

    deadline = time.time() + login_wait
    token = ""
    while time.time() < deadline:
        time.sleep(3)
        try:
            token = _token_of(dm, package, user)
        except Exception:
            token = ""
        if token and token != before and len(token) >= 32:
            break

    if freeze:
        dm.shell(stop)  # keep the app from spending the token
    if not (token and len(token) >= 32):
        raise RuntimeError("token refresh failed: no fresh token after OAuth")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token)
    return token


def _token_of(dm, package: str, user: int) -> str:
    return read_account_token(dm, package, user=user) if user else read_account_token(dm, package)


WAIT_SCREEN_S = 60.0     # how often to look whether the player is done with the screen


def _say(msg: str) -> None:
    import sys
    print(f"[token] {msg}", file=sys.stderr, flush=True)


def make_token_refresher(dm: DeviceManager, token_path: Path, power=None, before_oauth=None,
                         user: int = 0, lock=None, on_wait=None, sleep=time.sleep, **kwargs):
    """Return a zero-arg callable for GameSession.token_refresher.

    Cheapest first (user 2026-09-27): if the game in the emulator holds a token we
    have not tried yet (the player logged in there, then quit), take it — no app
    restart, no tap. Otherwise (or when that one was spent too) run the OAuth flow.

    ``power`` (an :class:`~nta_agent.io.emulator.EmulatorPower`) starts the emulator when it
    is not running; one the player already runs is left alone. It stays up between the tries
    of one login and is closed by ``release()`` (the session calls it when the login is over):
    closing it after each try booted it twice whenever the game's own token was spent, the
    first time cut off while still loading (live 2026-12-23/24).
    ``before_oauth(dm)`` runs just before the OAuth flow (e.g. bring the app up to date).

    Several accounts share the emulator: ``user`` is the Android profile of this one, ``lock``
    (a FileLock) is held from the first use until ``release()`` has closed the emulator. While
    the game of ANOTHER profile is on the screen the player is using it, so the OAuth flow —
    which takes the screen — waits: ``on_wait(True)`` when that begins, ``on_wait(False)`` when
    it is over; the lock is not held meanwhile."""
    tried: set[str] = set()

    def _screen_taken() -> bool:
        try:
            front = game_in_front(dm)
        except Exception:
            return False
        return front is not None and front != user

    def _wait_for_screen() -> bool:
        """True if we had to wait (the emulator may have been closed since)."""
        if not _screen_taken():
            return False
        _say("another account's game is on the screen — waiting until it is closed")
        if on_wait is not None:
            on_wait(True)
        while True:
            if lock is not None:
                lock.release()
            sleep(WAIT_SCREEN_S)
            if lock is not None:
                lock.acquire()
            if not _screen_taken():
                break
        if on_wait is not None:
            on_wait(False)
        return True

    def _offline(e) -> bool:
        return "offline" in str(e).lower()

    def _back_online() -> bool:
        """adb said 'device offline' (adbd restarting right after boot): reconnect and wait
        until the device is steady again before the next step."""
        _say("adb offline — reconnecting and waiting for the device")
        try:
            dm.reconnect_offline()
        except Exception:
            pass
        if power is not None:
            try:
                return bool(power.recover(dm))
            except Exception:
                return False
        import time as _t
        end = _t.monotonic() + 60
        while _t.monotonic() < end:
            try:
                if dm.serial in dm.devices():
                    return True
            except Exception:
                pass
            _t.sleep(3)
        return False

    def _refresh() -> bool:
        if lock is not None:
            settle = getattr(power, "_settle", None)
            if settle is not None:
                settle()        # a shutdown of ours still going on frees the lock when it ends
            try:
                lock.acquire()
            except TimeoutError:
                _say("the emulator is still in use by another account — giving up for now")
                return False
        if power is not None:
            try:
                power.ensure_up(dm)
            except Exception as e:
                _say(f"emulator start failed: {e}")
                return False
        try:
            current = token_path.read_text().strip() if token_path.exists() else ""
        except OSError:
            current = ""
        tried.add(current)
        def read() -> str:
            if user:
                start_profile(dm, user)
            return _token_of(dm, PACKAGE, user)

        try:
            game = read()
        except Exception as e:
            game = ""
            if _offline(e) and _back_online():
                try:
                    game = read()
                except Exception:
                    game = ""
        if game and len(game) >= 32 and game not in tried:
            tried.add(game)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(game)
            return True
        if _wait_for_screen() and power is not None:
            try:
                power.ensure_up(dm)      # the player may have closed the emulator too
            except Exception as e:
                _say(f"emulator start failed: {e}")
                return False
        if user:
            kwargs["user"] = user
            try:
                start_profile(dm, user)
            except Exception as e:
                _say(f"starting Android profile {user} failed: {e}")
        if before_oauth is not None:
            try:
                before_oauth(dm)
            except Exception as e:
                _say(f"app update before login failed (going on): {e}")
                if _offline(e) and _back_online():
                    try:
                        before_oauth(dm)
                    except Exception as e2:
                        _say(f"app update before login failed again (going on): {e2}")
        # a freshly booted emulator can open the game slower than the waits allow:
        # one more try (2026-12-20); an 'offline' device is waited for first and
        # doesn't use a try up (2026-12-22)
        attempt, recoveries = 0, 0
        while attempt < 2:
            attempt += 1
            try:
                refresh_token_via_app(dm, token_path, **kwargs)
                tried.clear()
                return True
            except Exception as e:
                _say(f"OAuth token refresh, try {attempt}/2: {e}")
                if _offline(e) and recoveries < 2:
                    recoveries += 1
                    if _back_online():
                        attempt -= 1
        return False

    def release(background: bool = True) -> None:
        # only stops an emulator WE launched (at the start or while recovering)
        free = lock.release if lock is not None else None
        if power is None:
            if free is not None:
                free()
        elif free is None:
            power.shutdown(dm, background=background)
        else:
            power.shutdown(dm, background=background, then=free, keep=_screen_taken)

    _refresh.release = release
    return _refresh
