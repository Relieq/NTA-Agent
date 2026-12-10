from nta_agent.state.schema import GameState
from nta_agent.state.store import accrue_output, apply_update_output


def _state(stone=0, cereal=0, timber=0, cap=7400):
    st = GameState(source="api")
    st.resources.stone = stone; st.resources.cereal = cereal; st.resources.timber = timber
    st.production = {"cereal": 360, "timber": 360, "stone": 720}  # per hour
    st.granary_cap = cap; st.warehouse_cap = cap
    return st


def test_accrue_grows_stock_by_production():
    st = _state(stone=0, cereal=100)
    accrue_output(st, now=1000.0)          # first call sets the base, no growth
    accrue_output(st, now=1000.0 + 3600)   # +1 hour
    assert st.resources.stone == 720       # 0 + 720/hr * 1h
    assert st.resources.cereal == 460      # 100 + 360


def test_accrue_caps_at_storage():
    st = _state(stone=7300, cap=7400)
    accrue_output(st, now=0.0)
    accrue_output(st, now=3600.0)          # would add 720 -> capped at 7400
    assert st.resources.stone == 7400


def test_accrue_no_growth_without_elapsed_or_rate():
    st = _state(stone=50); st.production = {}
    accrue_output(st, now=0.0); accrue_output(st, now=3600.0)
    assert st.resources.stone == 50        # no opHour -> no growth


def test_push_resets_accrual_base_no_double_count():
    st = _state(stone=0)
    accrue_output(st, now=0.0)
    # a server push arrives at t=1800 with the authoritative value
    apply_update_output(st, {"stone": {"value": 5000, "opHour": 720}})
    # the push set _output_at to ~now; accruing at that same instant adds nothing
    accrue_output(st, now=st._output_at)
    assert st.resources.stone == 5000


def test_accrue_carries_fraction_across_small_ticks():
    """Sub-1-unit per-tick production must not be truncated away each tick."""
    st = _state(stone=0)
    st.production = {"stone": 720}          # 0.2 / sec
    accrue_output(st, now=0.0)             # base
    for k in range(1, 19):                  # 18 ticks of 5s = 90s
        accrue_output(st, now=k * 5.0)
    # 720/hr * 90s/3600 = 18 units accrued (not 0 from per-tick truncation)
    assert st.resources.stone == 18


def test_a_push_for_one_resource_does_not_freeze_the_others(monkeypatch):
    """The server pushes stone alone (~every 20 s). Each push used to wipe EVERY resource's
    fractional accrual: timber at 178/h gains ~0.25 per 5 s tick, so it never reached a
    whole unit and sat at 83 for 5 hours while the real stock grew (live 2026-12-10)."""
    import time as _t
    st = _state(timber=83, stone=1000)
    st.production = {"cereal": 0, "timber": 178, "stone": 222}
    now = [10_000.0]
    monkeypatch.setattr(_t, "time", lambda: now[0])
    accrue_output(st, now=now[0])
    for tick in range(120):                 # 10 minutes of 5 s ticks
        now[0] += 5
        if tick % 4 == 3:                   # a stone-only push every 20 s
            apply_update_output(st, {"flags": [5], "stone": {"value": st.resources.stone,
                                                              "opHour": 222}})
        accrue_output(st, now=now[0])
    assert st.resources.timber >= 83 + 29 - 1      # 178/h * 10 min = 29.7


def test_negative_production_drains_to_zero():
    """Cereal upkeep: opHour < 0 lowers the stock (engine OutputObj does), never below 0."""
    st = _state(cereal=10)
    st.production = {"cereal": -3600}       # -1 per second
    accrue_output(st, now=0.0)
    accrue_output(st, now=4.0)
    assert st.resources.cereal == 6
    accrue_output(st, now=100.0)
    assert st.resources.cereal == 0
