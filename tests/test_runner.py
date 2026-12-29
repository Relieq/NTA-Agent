import json

from nta_agent.execution.heuristics import RuleEngine
from nta_agent.paths import config_dir
from nta_agent.runtime import runner
from nta_agent.runtime.config import RuntimeConfig
from nta_agent.state.schema import GameState


class FakeSession:
    def __init__(self):
        self.state = GameState(source="api")
        self.state.resources.cereal = 100
        self.closed = False
        self.synced = 0

    def sync(self):
        self.synced += 1
        self.state.resources.cereal += 1

    def close(self):
        self.closed = True


def _cfg(tmp_path):
    return RuntimeConfig.from_env({"NTA_DISTINCT_ID": "x",
                                   "NTA_LOG_DIR": str(tmp_path / "run"),
                                   "NTA_TICK_INTERVAL": "0"})


def test_run_writes_snapshot_and_events_and_closes(tmp_path):
    cfg = _cfg(tmp_path)
    sess = FakeSession()
    runner.run(cfg, ticks=3, session=sess, engine=RuleEngine(rules=[]))
    snap = json.loads(cfg.snapshot_path.read_text())
    assert snap["resources"]["cereal"] >= 103
    rows = [json.loads(x) for x in cfg.event_log_path.read_text().splitlines() if x.strip()]
    assert sum(1 for r in rows if r["kind"] == "tick") == 3
    assert sess.closed is True


def test_the_real_rules_are_wired_and_their_status_reaches_the_dashboard(tmp_path):
    """With the default rules (not an empty list): the sources a rule reads must answer, and
    what the rules say about themselves must be in the snapshot."""
    from nta_agent.execution.profile import load_profile

    class Rules(RuleEngine):
        def tick(self, state, actions):       # wiring only: nothing is decided or sent
            return []

    cfg, sess = _cfg(tmp_path), FakeSession()
    engine = Rules(rules=RuleEngine.default(profile=load_profile("nonexistent")).rules)
    by = {r.name: r for r in engine.rules}
    by["build_order"].storage_status = {"at": 1, "stores": []}
    by["occupy_cell"].chest_saving = {"cells": 3}
    runner.run(cfg, ticks=1, session=sess, engine=engine)
    build = by["build_order"]
    assert build.bags_full_source() is False
    assert build.cereal_wanted_source() == 0
    assert isinstance(build.pawn_cost_source(), dict)
    composer = by["army_composer"]
    assert list(composer.gone_source()) == []
    by["revive_injured"]._skip["p1"] = 9e12          # the server refused this one
    assert list(composer.gone_source()) == ["p1"]
    snap = json.loads(cfg.snapshot_path.read_text(encoding="utf-8"))
    assert snap["storage"] == {"at": 1, "stores": []} and snap["chest_saving"] == {"cells": 3}
    if config_dir().exists():                        # the services need the game tables
        assert composer.origin_source("nobody") is None or composer.origin_source("nobody") == ""
        assert composer.excluded_source() == set()
