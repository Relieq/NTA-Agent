"""Bridge to the headless battle-simulator sidecar (Node) over JSON-RPC/stdio.

Spawns ``node tools/battlesim/server.js`` once and reuses it. Every failure mode
(no Node, spawn error, timeout, protocol error) surfaces as :class:`SimUnavailable`
so callers can fall back to the cheap stats predictor without crashing the loop.
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import subprocess
import threading
import time
from collections import OrderedDict
from pathlib import Path

from nta_agent import paths

_DEFAULT_SERVER = paths.app_dir() / "tools" / "battlesim" / "server.js"


# Forecasts remembered per bridge. Kept in memory only, bounded, and not for ever.
CACHE_MAX = 4000
CACHE_TTL_S = 6 * 3600.0


class SimUnavailable(Exception):
    """The simulator sidecar could not be reached (spawn/timeout/protocol/error)."""


class SimBridge:
    """A persistent JSON-RPC client for the battle-forecast sidecar."""

    def __init__(
        self,
        *,
        node: str = "node",
        server_js: str | Path = _DEFAULT_SERVER,
        env: dict | None = None,
        timeout: float = 15.0,
        failure_log: str | Path | None = None,
    ) -> None:
        self.node = node
        self.server_js = str(server_js)
        self.env = env
        self.timeout = timeout
        self.before_forecast = None     # called before each forecast (the march router)
        self.failure_log = failure_log  # jsonl of failed calls + their input (diagnosis)
        self._proc: subprocess.Popen | None = None
        self._q: queue.Queue[str] = queue.Queue()
        self._reader: threading.Thread | None = None
        self._next_id = 0
        self._lock = threading.Lock()
        self._cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self._cache_lock = threading.Lock()

    # ---- lifecycle ------------------------------------------------------ #
    def _spawn(self) -> None:
        with self._cache_lock:        # a new sidecar may hold a new engine / new config
            self._cache.clear()
        try:
            self._proc = subprocess.Popen(
                [self.node, self.server_js],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self.env,
                text=True,
                # Node speaks UTF-8; the Windows locale (cp1258) choked on names
                # like "Đội" in replay output and killed the reader thread
                encoding="utf-8",
                errors="replace",
                bufsize=1,
            )
        except (OSError, ValueError) as e:
            self._proc = None
            raise SimUnavailable(f"cannot spawn sidecar: {e}") from e
        self._q = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        proc = self._proc
        if not proc or not proc.stdout:
            return
        for line in proc.stdout:
            line = line.strip()
            if line:
                self._q.put(line)

    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin:
                    self._proc.stdin.close()
                self._proc.terminate()
            except OSError:
                pass
            self._proc = None

    # ---- rpc ------------------------------------------------------------ #
    def _send(self, method: str, params: dict) -> dict:
        if not self._alive():
            self._spawn()
        proc = self._proc
        assert proc is not None and proc.stdin is not None
        with self._lock:
            self._next_id += 1
            mid = self._next_id
            try:
                proc.stdin.write(json.dumps({"id": mid, "method": method, "params": params}) + "\n")
                proc.stdin.flush()
            except (OSError, ValueError) as e:
                self.close()
                raise SimUnavailable(f"sidecar write failed: {e}") from e
        # Read until we see our id (responses are in order, but stay robust).
        t0 = time.monotonic()
        while True:
            try:
                line = self._q.get(timeout=self.timeout)
            except queue.Empty as e:
                self.close()
                self._log_failure(method, params, "sidecar timed out", [], t0)
                raise SimUnavailable("sidecar timed out") from e
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") != mid:
                continue
            if msg.get("error"):
                err = msg["error"]
                text = str(err.get("message", err)) if isinstance(err, dict) else str(err)
                stack = (err.get("stack") or []) if isinstance(err, dict) else []
                self._log_failure(method, params, text, stack, t0)
                raise SimUnavailable(text)
            return msg.get("result")

    def _log_failure(self, method: str, params: dict, error: str, stack: list,
                     t0: float) -> None:
        """Append a failed call (with its input) to ``failure_log`` for diagnosis.
        Best-effort; the file is reset once it passes ~5 MB."""
        path = self.failure_log
        if path is None:
            return
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists() and path.stat().st_size > 5_000_000:
                path.write_text("", encoding="utf-8")
            if method == "forecast":
                detail = params
            else:  # replay/counterfactual carry a whole battle record: keep it small
                rec = (params or {}).get("record") or {}
                detail = {"record_uid": rec.get("uid"), "index": rec.get("index"),
                          "orders": (params or {}).get("orders")}
            row = {"ts": time.time(), "method": method, "error": error, "stack": stack,
                   "elapsed_s": round(time.monotonic() - t0, 2), "params": detail}
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        except (OSError, TypeError, ValueError):
            pass

    def available(self) -> bool:
        """True if the sidecar spawns and answers a ping."""
        try:
            return self._send("ping", {}) == "pong"
        except SimUnavailable:
            return False

    def forecast(self, forecast_input: dict) -> dict:
        """Run one headless forecast; raises :class:`SimUnavailable` on any failure.

        The engine is deterministic, so the very same input gets the remembered result
        (marked ``cached``). The key is the WHOLE input: any change of hp, level, equip,
        origin, target, order, guardians or buffs runs a new battle (live 2026-12-23: 232
        of 238 forecasts of a sweep had exactly the input of the sweep before)."""
        if self.before_forecast is not None:
            try:
                self.before_forecast()
            except Exception:      # an errand on the side must not cost the forecast
                pass
        try:
            key = hashlib.sha1(json.dumps(forecast_input, sort_keys=True).encode()).hexdigest()
        except (TypeError, ValueError):
            key = None
        now = time.monotonic()
        if key is not None and self._alive():
            with self._cache_lock:
                hit = self._cache.get(key)
                if hit is not None and now - hit[0] < CACHE_TTL_S:
                    self._cache.move_to_end(key)
                    return {**json.loads(hit[1]), "cached": True}
        result = self._send("forecast", forecast_input)
        if not isinstance(result, dict):
            raise SimUnavailable("sidecar returned no result")
        if key is not None and not result.get("timedOut"):
            with self._cache_lock:
                self._cache[key] = (now, json.dumps(result))
                self._cache.move_to_end(key)
                while len(self._cache) > CACHE_MAX:
                    self._cache.popitem(last=False)
        return result

    def replay(self, record: dict) -> dict:
        """Replay a real battle record → {summary, hits, enemy_ids, self_ids, ...}."""
        result = self._send("replay", {"record": record})
        if not isinstance(result, dict):
            raise SimUnavailable("sidecar returned no result")
        return result

    def counterfactual(self, record: dict, orders: list[str]) -> dict:
        """Re-forecast a lost battle with alternate army orders → {by_order:{...}}."""
        result = self._send("counterfactual", {"record": record, "orders": list(orders)})
        if not isinstance(result, dict):
            raise SimUnavailable("sidecar returned no result")
        return result


_bridge: SimBridge | None = None


def get_bridge() -> SimBridge:
    """Process-wide singleton bridge."""
    global _bridge
    if _bridge is None:
        # Engine + config tables live outside the app folder once packaged.
        env = {**os.environ, "NTA_ENGINE_JS": str(paths.engine_js()),
               "NTA_CONFIG_DIR": str(paths.config_dir())}
        _bridge = SimBridge(node=paths.node_exe(), env=env,
                            failure_log=paths.run_dir() / "sim_errors.jsonl")
    return _bridge


def reset_bridge() -> None:
    """Close the singleton so the next :func:`get_bridge` spawns on the CURRENT engine/config
    files (after a game-data update the running sidecar still holds the old engine)."""
    global _bridge
    if _bridge is not None:
        try:
            _bridge.close()
        finally:
            _bridge = None


def forecast(forecast_input: dict) -> dict:
    """Convenience: forecast via the singleton bridge."""
    return get_bridge().forecast(forecast_input)
