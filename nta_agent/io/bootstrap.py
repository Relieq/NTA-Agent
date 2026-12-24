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


def read_account_token(dm: DeviceManager, package: str = PACKAGE) -> str:
    """Read slg_account_token from the app's localStorage (jsb.sqlite) as root."""
    remote_db = f"/data/data/{package}/databases/jsb.sqlite"
    staged = "/sdcard/nta_boot.sqlite"
    dm.su(f"cp {remote_db} {staged} && chmod 644 {staged}")
    local = str(Path(tempfile.gettempdir()) / "nta_boot.sqlite")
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
) -> str:
    """Restart the app, OAuth-login, capture the fresh token, freeze the app.

    Returns the new token and writes it to ``token_path``. Raises RuntimeError if
    no fresh token appears.
    """
    before = ""
    try:
        before = read_account_token(dm, package)
    except Exception:
        pass

    dm.shell(f"am force-stop {package}")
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
            token = read_account_token(dm, package)
        except Exception:
            token = ""
        if token and token != before and len(token) >= 32:
            break

    if freeze:
        dm.shell(f"am force-stop {package}")  # keep the app from spending the token
    if not (token and len(token) >= 32):
        raise RuntimeError("token refresh failed: no fresh token after OAuth")
    token_path.parent.mkdir(parents=True, exist_ok=True)
    token_path.write_text(token)
    return token


def _say(msg: str) -> None:
    import sys
    print(f"[token] {msg}", file=sys.stderr, flush=True)


def make_token_refresher(dm: DeviceManager, token_path: Path, power=None, before_oauth=None, **kwargs):
    """Return a zero-arg callable for GameSession.token_refresher.

    Cheapest first (user 2026-09-27): if the game in the emulator holds a token we
    have not tried yet (the player logged in there, then quit), take it — no app
    restart, no tap. Otherwise (or when that one was spent too) run the OAuth flow.

    ``power`` (an :class:`~nta_agent.io.emulator.EmulatorPower`) starts the emulator when it
    is not running; one the player already runs is left alone. It stays up between the tries
    of one login and is closed by ``release()`` (the session calls it when the login is over):
    closing it after each try booted it twice whenever the game's own token was spent, the
    first time cut off while still loading (live 2026-12-23/24).
    ``before_oauth(dm)`` runs just before the OAuth flow (e.g. bring the app up to date)."""
    tried: set[str] = set()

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
        try:
            game = read_account_token(dm)
        except Exception as e:
            game = ""
            if _offline(e) and _back_online():
                try:
                    game = read_account_token(dm)
                except Exception:
                    game = ""
        if game and len(game) >= 32 and game not in tried:
            tried.add(game)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(game)
            return True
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
        if power is not None:
            power.shutdown(dm, background=background)

    _refresh.release = release
    return _refresh
