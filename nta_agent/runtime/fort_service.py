"""Throttled territory scan → where a fort is worth it, written to forts.json.

Runs each tick but does real work only when ``player.landCount`` changes or the
periodic threat rescan is due (``rescan_every_s``), so most ticks cost zero
requests. A scan decodes the owned cells (Tier B chunks), computes deterministic
fort recommendations + threat/approach warnings, then writes ``forts.json`` for
the dashboard and the brain. Never blocks or kills the loop.
"""
from __future__ import annotations

import json
import sys
import time

from nta_agent.execution.fort_advisor import fort_zone
from nta_agent.execution.fort_value import advise
from nta_agent.execution.territory import scan_map
from nta_agent.execution.threat import approach_summary, detect_incursions

FORT_BUILD_ID = 2102  # Cứ Điểm


class FortService:
    def __init__(self, cfg, actions, on_event=None, scan=None,
                 max_count_fn=None, world=None, pending=None, map_width=600, radius=0,
                 rescan_every_s: float = 180.0, approach_radius: int = 8, clock=None):
        self.cfg = cfg
        self.actions = actions
        self._on_event = on_event or (lambda *a: None)
        self._scan = scan or scan_map
        self._world = world                        # () -> WorldMap; default: the shared one
        self.outlook = None      # land ahead (execution/outlook), also read by OccupyCell
        self._advice_key = self._advice = None
        self._pending = pending or (list)    # forts the player queued
        self._max_count_fn = max_count_fn
        self.map_width = map_width
        # 0 = any empty cell of ours may carry a fort: the game asks no more, and leaving out
        # the 6 cells around the city also shut out the border while the land is small (user
        # 2026-12-29). The suggestions keep their own spacing (``fort_value.SPACING``).
        self.radius = radius
        # Rescan on a landCount change OR every rescan_every_s: threat detection must
        # never go blind while territory is static (the 2026-09-23 capital siege went
        # unseen for 4h because only a landCount change triggered a rescan).
        self.rescan_every_s = rescan_every_s
        self.approach_radius = approach_radius
        self._clock = clock or time.time
        self._last_land = None
        self._last_scan = None
        self._prev_approach = None

    def _max_forts(self) -> int:
        if self._max_count_fn is not None:
            return int(self._max_count_fn(FORT_BUILD_ID))
        try:
            from nta_agent.data.config import GameConfig
            return int(GameConfig.load().max_count(FORT_BUILD_ID))
        except Exception:
            return 1

    def _advise(self, main, owned, forts, zone, enemy, ally, cap) -> dict:
        """The land ahead and the sites worth a fort; worked out again only when the land,
        the neighbours or the forts changed."""
        key = tuple(map(frozenset, (owned, forts, zone, enemy, ally))) + (main, cap)
        if key == self._advice_key:
            return self._advice
        from nta_agent.execution.outlook import look_ahead
        self.outlook, rich = None, {}
        try:
            if self._world is None:
                from nta_agent.execution.worldmap import shared_world
                self._world = shared_world
            world = self._world()
            # a map that does not explain our own cells is another server's
            if world.match_ratio(owned) >= 0.9 or (world.detect(owned)
                                                   and world.match_ratio(owned) >= 0.9):
                self.outlook = look_ahead(owned, enemy | ally, world)
                rich = self.outlook.rich
        except Exception as e:      # no map data: no advice, everything else goes on
            sys.stderr.write(f"[fort] land ahead unknown: {e}\n")
        self._advice = advise(main, zone, forts, rich, enemy=enemy, slots=max(0, cap - len(forts)))
        self._advice_key = key
        return self._advice

    def rescan(self) -> None:
        """Something was built or cancelled: read our land again on the next tick."""
        self._last_scan = None

    def _resource_view(self, state, zone, owned, cities, building) -> dict:
        """Farms / sawmills / quarries: where one may stand and what it adds, how many there
        are, and what the game asks for one."""
        from nta_agent.data.config import GameConfig
        from nta_agent.execution import resource_city as rc
        from nta_agent.execution.caps import CITY_COUNT_EFFECT, policy_effect
        try:
            config = self._config = getattr(self, "_config", None) or GameConfig.load()
            byte = {int(r["byte_id"]): int(i) for i, r in config.table("city").items()}
            count = {str(b): 0 for b in rc.RESOURCE_CITIES}
            for b in [byte.get(int(t)) for t in cities.values()] + [q["id"] for q in building]:
                if str(b) in count:
                    count[str(b)] += 1
            sites = []
            world = self._world() if self.outlook is not None else None
            if self.outlook is not None:      # the map was recognised (see _advise)
                for c in zone:
                    land = world.land(c)
                    b = rc.for_land(config, land.get("type"), land.get("lv"))
                    if b:
                        sites.append([c % self.map_width, c // self.map_width, b,
                                      rc.gain(config, b, land)])
            return {"res_count": count, "res_sites": sites, "res_building": building,
                    "res_kinds": rc.kinds(config, policy_effect(state, config, CITY_COUNT_EFFECT))}
        except Exception as e:      # optional: the rest of the scan goes on
            sys.stderr.write(f"[fort] resource buildings unknown: {e}\n")
            return {}

    def rich_steps(self) -> dict:
        """{cell: steps to the nearest rich cell ahead}; empty until the first scan."""
        return self.outlook.steps if self.outlook is not None else {}

    def tick(self, state) -> None:
        try:
            player = (getattr(state, "raw", None) or {}).get("player", {}) or {}
            land = player.get("landCount")
            now = self._clock()
            due = self._last_scan is None or now - self._last_scan >= self.rescan_every_s
            if land is not None and land == self._last_land and not due:
                return  # no new territory and not due for a threat rescan -> no fetch
            self._last_land = land
            self._last_scan = now

            main = int(state.main_city_index or player.get("mainCityIndex", 0) or 0)
            uid = str(getattr(getattr(state, "user", None), "uid", "") or "")
            if not main or not uid:
                return

            from nta_agent.execution.alliance import ally_uids
            allies = ally_uids(self.actions, state)  # alliance members: not enemies
            m = self._scan(self.actions, main, uid, map_width=self.map_width,
                           **({"allies": allies} if allies else {}))
            owned = m["owned"]

            # Detect built forts from the AUTHORITATIVE map-chunk city decode:
            # our cities map is {index: cityType} with cityType 1 = main city,
            # 2 = Cứ Điểm (fort). fortAutoSupports only lists forts with the
            # auto-support toggle registered (empty for a freshly built fort), so
            # relying on it left forts invisible. Union the two to be safe.
            cities = m.get("cities") or {}
            from nta_agent.execution.mapchunk import CITY_FORT
            # ONLY byte 2 is a Cứ Điểm; 3/4/5 are resource buildings (live 2026-09-27
            # they were counted and drawn as forts)
            fort_set = {int(i) for i, t in cities.items()
                        if int(t) == CITY_FORT and int(i) != main}
            fort_set.update(int(f.get("index", 0)) for f in
                            (player.get("fortAutoSupports") or []) if isinstance(f, dict))
            fort_indices = sorted(fort_set)
            # Forts under construction: sent (so no longer in pending_forts) but not a
            # city yet — without this the dashboard showed nothing for ~30 min.
            building, res_building = [], []
            getq = getattr(self.actions, "get_bt_city_queues", None)
            if callable(getq):
                try:
                    for q in getq() or []:
                        i = int(q.get("index", 0) or 0)
                        bid = int(q.get("id", 0) or 0)      # 0 = being pulled down
                        if bid and i in owned and i not in fort_set:
                            to = building if bid == FORT_BUILD_ID else res_building
                            to.append({"x": i % self.map_width, "y": i // self.map_width,
                                             "index": i, "id": bid,
                                             "surplus_s": int(q.get("surplusTime", 0) or 0) // 1000,
                                             "need_s": int(q.get("needTime", 0) or 0) // 1000})
                except Exception as e:  # optional: never block the scan
                    sys.stderr.write(f"[fort] build queue read failed: {e}\n")
            enemy = set(m.get("enemy_cells", ())) | set((m.get("enemy_cities") or {}).keys())
            mw = self.map_width
            cells = sorted([c % mw, c // mw] for c in owned)
            enemy_cells = sorted([i % mw, i // mw] for i in m.get("enemy_cells", ()))
            enemy_cities = [{"x": i % mw, "y": i // mw, "type": t}
                            for i, t in (m.get("enemy_cities") or {}).items()]
            frontier = sorted([i % mw, i // mw] for i in
                              set(m.get("frontier", ())) | set(m.get("frontier_ally", ())))
            ally_cells = sorted([i % mw, i // mw] for i in m.get("ally_cells", ()))
            ally_cities = [{"x": i % mw, "y": i // mw, "type": t}
                           for i, t in (m.get("ally_cities") or {}).items()]
            # Every cell a fort may stand on, and the few worth a slot (rich land ahead).
            cap = self._max_forts()
            planned = {int(b["index"]) for b in building} | {int(i) for i in self._pending() or ()}
            taken = ({int(i) for i in cities} | set(fort_indices) | planned
                     | {b["index"] for b in res_building})
            zone = fort_zone(main, owned, taken, map_width=mw, radius=self.radius)
            ally = set(m.get("ally_cells", ())) | set((m.get("ally_cities") or {}).keys())
            value = self._advise(main, owned, set(fort_indices) | planned, zone, enemy, ally, cap)
            recs = value["sites"]
            zone_coords = [[c % mw, c // mw] for c in zone]
            # P3: detect enemy touching/penetrating our convex-hull territory.
            threat = detect_incursions(owned, m.get("enemy_cells", ()),
                                       m.get("enemy_cities") or {}, main, mw)
            # P1b: enemy massing NEAR the capital (before it touches our hull).
            approach = approach_summary(m.get("enemy_cells", ()), m.get("enemy_cities") or {},
                                        main, mw, radius=self.approach_radius,
                                        prev=self._prev_approach)
            self._prev_approach = approach
            threat["summary"]["approaching"] = approach["approaching"]
            threat["summary"]["near_count"] = approach["near_count"]
            fort_coords = sorted([i % mw, i // mw] for i in fort_indices)
            payload = {"owned_count": len(owned), "owned_cells": cells,
                       "enemy_cells": enemy_cells, "enemy_cities": enemy_cities,
                       "frontier": frontier, "recommendations": recs,
                       "ally_cells": ally_cells, "ally_cities": ally_cities,
                       "fort_zone": zone_coords,
                       # rich cells a fort there would bring nearer, one per fort_zone cell
                       "fort_rich": [value["serves"].get(c, 0) for c in zone],
                       "fort_count": len(fort_indices) + len(building),  # building counts to the cap
                       "building": building,
                       **self._resource_view(state, zone, owned, cities, res_building),
                       "forts": fort_coords, "fort_cap": cap,
                       # every building of ours on the map with its city byte (1 main,
                       # 2 fort, 3-5 farm/mill/quarry) — shown on the map, never a fort
                       "own_buildings": sorted([i % mw, i // mw, int(t)]
                                               for i, t in cities.items() if int(i) != main),
                       "threats": threat["threats"][:50],
                       "threat_summary": threat["summary"],
                       "approach": approach, "scanned_at": now}
            path = self.cfg.forts_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            self._on_event("fort_scan", {"owned": len(owned), "recs": len(recs)})
            if threat["summary"]["count"]:  # P3: surface a defensive alert
                self._on_event("threat_alert", {"kind": "incursion", **threat["summary"]})
            if approach["approaching"]:     # P3b: enemy closing in on the capital
                self._on_event("threat_alert", {"kind": "approach", **approach})
        except Exception as e:  # never kill the loop
            sys.stderr.write(f"[fort] tick failed: {e}\n")
