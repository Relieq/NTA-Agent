import os

from nta_agent.runtime.proc import pid_alive, read_pid


def test_pid_alive_true_for_self():
    assert pid_alive(os.getpid()) is True


def test_pid_alive_false_for_unused():
    assert pid_alive(2_000_000_000) is False


def test_pid_alive_false_for_nonpositive():
    assert pid_alive(0) is False and pid_alive(-1) is False


def test_read_pid_both_formats(tmp_path):
    f = tmp_path / "x.pid"
    f.write_text("1234 1797770000", encoding="utf-8")      # nta_agent.app
    assert read_pid(f) == 1234
    f.write_text('{"pid": 5678, "started_at": 1.0}', encoding="utf-8")  # launch_detached
    assert read_pid(f) == 5678
    f.write_text("junk", encoding="utf-8")
    assert read_pid(f) is None
    assert read_pid(tmp_path / "missing.pid") is None
