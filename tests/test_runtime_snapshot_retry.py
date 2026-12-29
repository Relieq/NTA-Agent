"""write_snapshot survives a brief Windows file lock (WinError 5 seen live)."""
import os
import re
from pathlib import Path

import pytest

from nta_agent import fileswap
from nta_agent.runtime import snapshot
from nta_agent.state.schema import GameState


def test_replace_is_retried_on_a_transient_lock(tmp_path, monkeypatch):
    calls = {"n": 0}
    real = os.replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)
    monkeypatch.setattr(fileswap.os, "replace", flaky)
    monkeypatch.setattr(fileswap.time, "sleep", lambda s: None)
    snapshot.write_snapshot(GameState(source="api"), tmp_path / "state.json")
    assert (tmp_path / "state.json").exists() and calls["n"] == 3


def test_a_lasting_lock_is_reported(tmp_path, monkeypatch):
    def locked(src, dst):
        raise PermissionError(5, "Access is denied")
    monkeypatch.setattr(fileswap.os, "replace", locked)
    monkeypatch.setattr(fileswap.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        fileswap.swap_in(tmp_path / "a", tmp_path / "b")


def test_every_file_is_put_in_place_through_the_retry():
    """The updater has its own, longer retry; gamedata writes files nobody has open."""
    root = Path(fileswap.__file__).parent
    direct = {p.name for p in root.rglob("*.py")
              if re.search(r"os\.replace\(|tmp\.replace\(", p.read_text(encoding="utf-8"))}
    assert direct == {"fileswap.py", "updater.py", "gamedata.py"}
