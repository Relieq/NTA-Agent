"""FortService: throttled scan on landCount change; writes forts.json."""
import json

from nta_agent.runtime.fort_service import FortService
from nta_agent.state.schema import GameState, User


def _state(land_count, main=100 * 600 + 100, uid="u1", forts=None):
    st = GameState(source="api")
    st.user = User(uid=uid)
    st.main_city_index = main
    st.raw = {"player": {
        "mainCityIndex": main,
        "landCount": land_count,
        "fortAutoSupports": forts or [],
    }}
    return st


class Cfg:
    forts_path = None


def _make(tmp_path, **kw):
    cfg = Cfg()
    cfg.forts_path = tmp_path / "forts.json"
    kw.setdefault("world", lambda: _World([]))       # not the real game map
    return cfg, FortService(cfg=cfg, actions=object(), **kw)


def test_detects_forts_from_city_decode(tmp_path):
    """A built Cứ Điểm shows up in the map-chunk city decode as cityType==2
    (main city = 1). fort_service must detect forts from THERE — not from
    player.fortAutoSupports (which is empty for a freshly built fort) — and write
    a `forts` coord list + accurate fort_count so the dashboard can mark them.
    """
    main = 100 * 600 + 100
    fort = 105 * 600 + 103        # a built fort cell (73,552)-style
    owned = {main, fort, 100 * 600 + 101}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned),
                "cities": {main: 1, fort: 2},   # main=1, fort=2
                "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3)
    # fortAutoSupports empty -> old code would report 0 forts
    svc.tick(_state(land_count=3, main=main, forts=[]))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["fort_count"] == 1
    assert [103, 105] in data["forts"]          # fort coord written for the map
    assert [100, 100] not in data["forts"]      # main city is NOT a fort


def test_scans_and_writes_on_first_tick(tmp_path):
    owned = {100 * 600 + 100, 120 * 600 + 100}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {}, "enemy_cells": {120 * 600 + 130},
                "enemy_cities": {120 * 600 + 130: 1}, "frontier": {100 * 600 + 101}}

    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2)
    svc.tick(_state(land_count=2))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["owned_count"] == 2
    assert data["fort_zone"] == [[100, 120]]
    # owned cells written as [x, y] pairs for the dashboard map
    assert [100, 100] in data["owned_cells"]
    assert [100, 120] in data["owned_cells"]
    assert len(data["owned_cells"]) == 2
    # enemy + frontier layers written too
    assert [130, 120] in data["enemy_cells"]
    assert {"x": 130, "y": 120, "type": 1} in data["enemy_cities"]
    assert [101, 100] in data["frontier"]


def test_skips_when_land_count_unchanged(tmp_path):
    calls = []

    def scan(actions, main, uid, map_width=600, focus=None):
        calls.append(1)
        return {"owned": {100 * 600 + 100}, "cities": {}, "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    _cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2)
    st = _state(land_count=5)
    svc.tick(st)
    svc.tick(st)  # same landCount -> no re-scan
    assert len(calls) == 1


def test_rescans_when_land_count_changes(tmp_path):
    calls = []

    def scan(actions, main, uid, map_width=600, focus=None):
        calls.append(1)
        return {"owned": {100 * 600 + 100}, "cities": {}, "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    _cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2)
    svc.tick(_state(land_count=5))
    svc.tick(_state(land_count=6))
    assert len(calls) == 2


def _line(main, n):      # a strip of land running east from the city, the border at its end
    return {main} | {main + k for k in range(1, n)}


class _World:
    """Open land everywhere on row 95-105, with rich cells east of the strip."""
    calls = 0

    def __init__(self, rich, fits=True):
        self.rich, self.fits = set(rich), fits

    def match_ratio(self, owned):
        type(self).calls += 1
        return 1.0 if self.fits else 0.2

    def detect(self, owned):
        return "m"

    def passable(self, c):
        return 95 <= c // 600 <= 105

    def land(self, c):
        return {"lv": 4, "cereal": 10} if c in self.rich else {"lv": 1, "cereal": 3}


def _strip_service(tmp_path, world, **kw):
    main = 100 * 600 + 100
    own = _line(main, 30)

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(own), "cities": {main: 1}, "enemy_cells": set(),
                "enemy_cities": {}, "frontier": {main + 30}}
    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3, world=lambda: world, **kw)
    return main, cfg, svc


def test_a_site_is_named_with_the_rich_land_it_opens(tmp_path):
    main = 100 * 600 + 100
    main, cfg, svc = _strip_service(tmp_path, _World([main + 31, main + 32, main + 33]))
    assert svc.rich_steps() == {}
    svc.tick(_state(land_count=30, main=main))
    d = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    r = d["recommendations"][0]
    assert [r["x"], r["y"]] == [129, 100] and r["side"] == "Đông" and r["levels"] == {"4": 3}
    assert "3 ô giàu" in r["reason"] and len(d["fort_rich"]) == len(d["fort_zone"])
    assert svc.rich_steps()[main + 30] == 1


def test_the_advice_is_worked_out_again_only_when_something_changed(tmp_path):
    main = 100 * 600 + 100
    main, _cfg, svc = _strip_service(tmp_path, _World([main + 31, main + 32, main + 33]))
    _World.calls = 0
    for n in (30, 31, 32):                       # rescans, same land
        svc.tick(_state(land_count=n, main=main))
    assert _World.calls == 1


def test_another_servers_map_gives_no_advice(tmp_path):
    main = 100 * 600 + 100
    main, cfg, svc = _strip_service(tmp_path, _World([main + 31, main + 32, main + 33], fits=False))
    svc.tick(_state(land_count=30, main=main))
    assert json.loads(cfg.forts_path.read_text(encoding="utf-8"))["recommendations"] == []
    assert svc.rich_steps() == {}


def test_a_queued_fort_already_counts_as_there(tmp_path):
    main = 100 * 600 + 100
    main, cfg, svc = _strip_service(tmp_path, _World([main + 31, main + 32, main + 33]),
                                    pending=lambda: [main + 29])
    svc.tick(_state(land_count=30, main=main))
    d = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert d["recommendations"] == [] and [129, 100] not in d["fort_zone"]


def test_fort_cap_limits_recommendations(tmp_path):
    owned = {120 * 600 + 100, 100 * 600 + 120, 80 * 600 + 100}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {}, "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    # cap 2102 = 1, one fort already exists -> 0 slots -> no recs
    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 1)
    st = _state(land_count=3, forts=[{"index": 200 * 600 + 200, "val": 1}])
    svc.tick(st)
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["recommendations"] == []


def test_writes_threats_and_alerts_on_incursion(tmp_path):
    # 2x2 owned block; an enemy cell adjacent to the east edge -> incursion.
    owned = {100 * 600 + 100, 100 * 600 + 101, 101 * 600 + 100, 101 * 600 + 101}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {}, "enemy_cells": {100 * 600 + 102},
                "enemy_cities": {}, "frontier": set()}

    events = []
    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2,
                     on_event=lambda k, d: events.append((k, d)))
    svc.tick(_state(land_count=4, main=100 * 600 + 100))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["threat_summary"]["count"] >= 1
    assert data["threats"][0]["adjacent"] is True
    assert any(k == "threat_alert" for k, d in events)


def test_rescans_periodically_even_if_land_unchanged(tmp_path):
    """Threat detection must not go blind while territory is static: rescan every
    `rescan_every_s` regardless of landCount (the 2026-09-23 siege went unseen for
    4h because fort_service only rescanned on a landCount change)."""
    calls = []

    def scan(actions, main, uid, map_width=600, focus=None):
        calls.append(1)
        return {"owned": {100 * 600 + 100}, "cities": {}, "enemy_cells": set(),
                "enemy_cities": {}, "frontier": set()}

    clock = {"t": 1000.0}
    _cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2,
                      rescan_every_s=180, clock=lambda: clock["t"])
    st = _state(land_count=1)
    svc.tick(st)
    clock["t"] += 60
    svc.tick(st)                 # same land, too soon -> no rescan
    assert len(calls) == 1
    clock["t"] += 130
    svc.tick(st)                 # same land but 190s elapsed -> rescan
    assert len(calls) == 2


def test_approach_alert_written_and_emitted(tmp_path):
    events = []
    main = 100 * 600 + 100

    def scan(actions, main_, uid, map_width=600, focus=None):
        return {"owned": {main}, "cities": {main: 1},
                "enemy_cells": {104 * 600 + 100}, "enemy_cities": {}, "frontier": set()}

    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 2,
                     on_event=lambda k, d: events.append((k, d)))
    svc.tick(_state(land_count=1, main=main))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["approach"]["near_count"] == 1
    assert data["threat_summary"]["approaching"] is True     # brain _urgent keys off this
    assert any(k == "threat_alert" and d.get("kind") == "approach" for k, d in events)


def test_forts_under_construction_are_listed(tmp_path):
    """A queued fort vanished from the dashboard once create_city was sent: it isn't
    in pending_forts any more and not yet a built city. HD_GetBTCityQueues lists it."""
    main = 100 * 600 + 100
    site = 110 * 600 + 104
    owned = {main, site}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {main: 1},
                "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    class Acts:
        def get_bt_city_queues(self):
            return [{"index": site, "id": 2102, "needTime": 1800000, "surplusTime": 900000},
                    {"index": 999999, "id": 2102, "needTime": 1, "surplusTime": 1}]  # not ours

    cfg = Cfg()
    cfg.forts_path = tmp_path / "forts.json"
    svc = FortService(cfg=cfg, actions=Acts(), scan=scan, max_count_fn=lambda bid: 20)
    svc.tick(_state(land_count=2, main=main))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["building"] == [{"x": 104, "y": 110, "index": site, "id": 2102,
                                 "surplus_s": 900, "need_s": 1800}]
    assert data["fort_count"] == 1          # counts toward the cap while it builds


def test_construction_list_is_optional(tmp_path):
    main = 100 * 600 + 100

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": {main}, "cities": {main: 1}, "enemy_cells": set(),
                "enemy_cities": {}, "frontier": set()}
    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3)   # actions=object()
    svc.tick(_state(land_count=1, main=main))
    assert json.loads(cfg.forts_path.read_text(encoding="utf-8"))["building"] == []


def test_allied_cells_are_listed_apart_and_not_threats(tmp_path):
    main = 100 * 600 + 100
    ally_cell = 100 * 600 + 102            # right next to us
    seen = {}

    def scan(actions, main, uid, map_width=600, focus=None, allies=None):
        seen["allies"] = allies
        return {"owned": {main, main + 1}, "cities": {main: 1}, "enemy_cells": set(),
                "enemy_cities": {}, "frontier": set(), "ally_cells": {ally_cell},
                "ally_cities": {}}

    class Acts:
        def get_alliance(self, uid):
            return {"members": [{"uid": "u1"}, {"uid": "friend"}]}

    cfg = Cfg()
    cfg.forts_path = tmp_path / "forts.json"
    svc = FortService(cfg=cfg, actions=Acts(), scan=scan, max_count_fn=lambda b: 5)
    st = _state(land_count=2, main=main)
    st.raw["player"]["allianceUid"] = "ALLI"
    svc.tick(st)
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert seen["allies"] == {"friend"}
    assert data["ally_cells"] == [[102, 100]] and data["enemy_cells"] == []
    assert data["threat_summary"]["count"] == 0


def test_resource_buildings_are_not_forts(tmp_path):
    # map-chunk city byte = city.byte_id: 1 main (1001), 2 Cứ Điểm (2102),
    # 3/4/5 farm/timber/quarry (2201/2202/2203). Live 2026-09-27: resource
    # buildings were counted and drawn as forts (every type != 1 was a "fort").
    main = 100 * 600 + 100
    fort = 105 * 600 + 103
    farm, mill, quarry = 101 * 600 + 101, 102 * 600 + 102, 103 * 600 + 103
    owned = {main, fort, farm, mill, quarry}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {main: 1, fort: 2, farm: 3, mill: 4, quarry: 5},
                "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3)
    svc.tick(_state(land_count=5, main=main, forts=[]))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["fort_count"] == 1 and data["forts"] == [[103, 105]]


def test_own_buildings_listed_with_their_type(tmp_path):
    main = 100 * 600 + 100
    fort, farm = 105 * 600 + 103, 101 * 600 + 101
    owned = {main, fort, farm}

    def scan(actions, main, uid, map_width=600, focus=None):
        return {"owned": set(owned), "cities": {main: 1, fort: 2, farm: 3},
                "enemy_cells": set(), "enemy_cities": {}, "frontier": set()}

    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3)
    svc.tick(_state(land_count=3, main=main, forts=[]))
    data = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert data["own_buildings"] == [[101, 101, 3], [103, 105, 2]]


def test_forts_view_passes_own_buildings(tmp_path):
    from nta_agent.dashboard.server import read_forts_view
    from nta_agent.runtime.config import RuntimeConfig
    cfg = RuntimeConfig(distinct_id="x", log_dir=tmp_path)
    cfg.forts_path.write_text(json.dumps({"own_buildings": [[575, 115, 4]]}), encoding="utf-8")
    assert read_forts_view(cfg)["own_buildings"] == [[575, 115, 4]]


def test_the_border_of_a_small_territory_may_carry_a_fort(tmp_path):
    """Everything within 6 cells of the city used to be shut out, the border included while the
    land is small (user 2026-12-29). The city block and built-on cells stay out."""
    main = 100 * 600 + 100
    block = {main, main + 1, main + 600, main + 601}
    farm, border = main + 3, main + 5

    def scan(actions, m, uid, map_width=600, focus=None):
        return {"owned": block | {main + 2, farm, main + 4, border},
                "cities": {main: 1, farm: 3}, "enemy_cells": set(), "enemy_cities": {},
                "frontier": set()}
    cfg, svc = _make(tmp_path, scan=scan, max_count_fn=lambda bid: 3)
    svc.tick(_state(land_count=8, main=main))
    d = json.loads(cfg.forts_path.read_text(encoding="utf-8"))
    assert d["fort_zone"] == [[102, 100], [104, 100], [105, 100]]
    assert d["recommendations"] == []          # allowed, but the agent does not suggest it
