"""Cross-platform process liveness + force-kill (no third-party deps)."""
from __future__ import annotations

import os
import signal
import subprocess

_STILL_ACTIVE = 259


def pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        PROCESS_QUERY_LIMITED = 0x1000
        k = ctypes.windll.kernel32
        h = k.OpenProcess(PROCESS_QUERY_LIMITED, False, int(pid))
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            if not k.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == _STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def hard_kill(pid: int) -> None:
    if not pid or pid <= 0:
        return
    if os.name == "nt":
        # /T: a venv python.exe is only a launcher — the real process (holding the
        # port, the game session) is its CHILD and outlived a plain kill
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(int(pid))],
                       capture_output=True, check=False)
        return
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def read_pid(path) -> int | None:
    """The pid in a pidfile, whichever writer made it: the launcher (``nta_agent.app``)
    writes ``"<pid> <ts>"``, ``tools/launch_detached.py`` JSON ``{"pid": ...}``. Each
    used to read only its own format, so one tool saw 'no dashboard' and started a
    second on the same port (2026-12-20). None if missing or unreadable."""
    import json
    from pathlib import Path
    try:
        text = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None
    try:
        data = json.loads(text)
        pid = data.get("pid") if isinstance(data, dict) else data
        return int(pid) if pid else None
    except (ValueError, TypeError):
        pass
    try:
        return int(text.split()[0])
    except (ValueError, IndexError):
        return None
