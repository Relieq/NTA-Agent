import pytest

from nta_agent import settings


@pytest.fixture(autouse=True)
def _isolate_user_settings(monkeypatch, tmp_path):
    """Tests never see the developer's settings.json or a leaked .env (some tests
    call entry points that load .env into os.environ)."""
    monkeypatch.setattr(settings, "_path", lambda: tmp_path / "_settings.json")
    for env in settings.KEYS.values():
        monkeypatch.delenv(env, raising=False)


@pytest.fixture(autouse=True)
def _never_ask_the_real_server(monkeypatch, tmp_path):
    """Every login asks the game's server whether it is open: in tests it always is, and a
    suspended account on this PC is not seen."""
    from nta_agent.io.api import gate
    monkeypatch.setattr(gate, "fetch_server_info", lambda host, timeout=5.0: {})
    monkeypatch.setattr(gate, "default_ban_path", lambda: tmp_path / "_ban.json")


@pytest.fixture(autouse=True)
def _own_accounts_and_locks(monkeypatch, tmp_path):
    """The accounts of this PC, and the locks its running agents hold, are not the tests'."""
    from nta_agent import accounts
    from nta_agent.io import filelock
    monkeypatch.setattr(accounts, "_file", lambda: tmp_path / "_accounts.json")
    monkeypatch.setattr(filelock, "emulator_lock",
                        lambda: filelock.FileLock(tmp_path / "_emulator.lock"))
    monkeypatch.setattr(filelock, "gamedata_lock",
                        lambda: filelock.FileLock(tmp_path / "_gamedata.lock"))
