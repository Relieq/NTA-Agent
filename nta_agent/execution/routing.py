"""March routing: the fastest way for an army to reach a cell, from the engine's own
march-time formula (decrypted client, ``getMarchTime`` + its callers, 2026-12-20).

A march of ``dis`` cells (Manhattan between the nearest points of the two cells; the
main city is a 2x2 block) takes ``dis * 3600 / march_speed`` seconds, divided by a
multiplier that is the SUM of:

- city-to-city (``UP_MARCH_SPEED_MUL`` = 3): a MOVE (not an attack) whose two ends are
  both a main city or a fort (``isCanUpSpeedMarchCity``);
- around the main city (``MAIN_CITY_MARCH_SPEED``): when BOTH ends lie within 6 cells of
  the main city, by the farther end: 1 cell x4, 2 x3.5, 3 x3, 4 x2.5, 5 x2, 6 x1.5.

With no multiplier the march runs at plain speed; with one it never drops under 1 s.
There is NO speed zone around a fort: a fort only speeds a move that starts AND ends at
a city/fort cell (the old bridge treated 6 cells around every fort as a zone: 618 of its
716 stops that match gained nothing).

A route has at most three meaningful stops (user 2026-12-20): an ENTRY into the main
city's zone near the start, a HUB (main city / fort) when the x3 pays, and an EXIT from
the zone near the target. Entry and exit are cells ON THE EDGE of the zone (ring 6), and
only when the start / target lies outside it: an army stops in the city, at a fort or on
the edge, never halfway (user 2026-12-21: armies were seen parked between the city and
the edge — the formula rewards hopping inside the zone, but it is not a real tactic). Each stop costs one agent
tick (the time to notice the arrival and send the next leg).
"""
from __future__ import annotations

from dataclasses import dataclass

MAP_WIDTH = 600
RING_MUL = {1: 4.0, 2: 3.5, 3: 3.0, 4: 2.5, 5: 2.0, 6: 1.5}   # MAIN_CITY_MARCH_SPEED
RING = max(RING_MUL)
CITY_MUL = 3.0                                                # UP_MARCH_SPEED_MUL
DEFAULT_SPEED = 62        # march_speed of the current armies (live 2026-12-20)
STOP_COST_S = 5.0         # median agent tick (live 2026-12-20: 5.2 s)
NEAR = 12                 # entry/exit candidates: the edge cells nearest the start/target


def _xy(i: int) -> tuple[int, int]:
    return i % MAP_WIDTH, i // MAP_WIDTH


def block(main: int) -> tuple[int, int, int, int]:
    return (main, main + 1, main + MAP_WIDTH, main + MAP_WIDTH + 1)


@dataclass(frozen=True)
class Terrain:
    """What a route needs: the main city (top-left index of its 2x2 block), the forts and
    the owned cells (stops must be our own land)."""
    main: int
    forts: frozenset = frozenset()
    owned: frozenset = frozenset()

    def points(self, i: int):
        return block(self.main) if self.main and i in block(self.main) else (i,)

    def dist(self, a: int, b: int) -> int:
        return min(abs(p % MAP_WIDTH - q % MAP_WIDTH) + abs(p // MAP_WIDTH - q // MAP_WIDTH)
                   for p in self.points(a) for q in self.points(b))

    def ring(self, i: int) -> int:
        """Distance from the main city block (0 on it)."""
        if not self.main:
            return 10 ** 6
        return self.dist(i, self.main)

    def is_hub(self, i: int) -> bool:
        return (bool(self.main) and i in block(self.main)) or i in self.forts

    def multiplier(self, a: int, b: int, *, move: bool) -> float:
        mul = 0.0
        if move and self.is_hub(a) and self.is_hub(b):
            mul += CITY_MUL
        ra, rb = self.ring(a), self.ring(b)
        if ra <= RING and rb <= RING:
            mul += RING_MUL.get(max(ra, rb), 0.0)
        return mul

    def leg_s(self, a: int, b: int, *, move: bool, speed: int = DEFAULT_SPEED) -> float:
        t = self.dist(a, b) * 3600.0 / max(1, speed)
        mul = self.multiplier(a, b, move=move)
        return max(t / mul, 1.0) if mul > 0 else t


def plan(start: int, dest: int, terrain: Terrain, *, attack: bool,
         speed: int = DEFAULT_SPEED, stop_s: float = STOP_COST_S) -> tuple[list[int], float]:
    """(stops, seconds): the fastest route from ``start`` to ``dest``. ``stops`` are the
    cells to stop at on the way (empty = go straight); the last leg is an attack when
    ``attack`` (no city-to-city x3 on it), else a move."""
    if start == dest:
        return [], 0.0
    t = terrain
    hubs = [h for h in ([t.main] if t.main else []) + sorted(t.forts) if h != start]
    edge = [c for c in t.owned if t.ring(c) == RING and not t.is_hub(c)]

    def nearest(cell):
        if t.ring(cell) <= RING:        # already inside the zone: no entry / exit
            return []
        return sorted(edge, key=lambda c: (t.dist(c, cell), c))[:NEAR]

    entries = [c for c in nearest(start) if c not in (start, dest)] + hubs
    exits = [c for c in nearest(dest) if c not in (start, dest)] + hubs

    def leg(a, b, last=False):
        return t.leg_s(a, b, move=not (last and attack), speed=speed)

    best = (leg(start, dest, last=True), [])
    # 1 stop: entry, hub or exit (from inside the zone there is no entry, but the
    # exit alone still pays — live 2026-12-22: city -> (303,578) went straight)
    first = {e: leg(start, e) + stop_s for e in entries if e != dest}
    for e, te in first.items():
        best = min(best, (te + leg(e, dest, last=True), [e]))
    for x in exits:
        if x not in first and x not in (start, dest):
            best = min(best, (leg(start, x) + stop_s + leg(x, dest, last=True), [x]))
    # 2 stops: entry -> hub, or entry -> exit
    second: dict = {}
    for e, te in first.items():
        for x in exits:
            if x in (e, dest):
                continue
            tt = te + leg(e, x) + stop_s
            if tt < second.get(x, (float("inf"),))[0]:
                second[x] = (tt, [e, x])
    for x, (tx, path) in second.items():
        best = min(best, (tx + leg(x, dest, last=True), path))
    # 3 stops: entry -> hub -> exit
    for h, (th, path) in second.items():
        if not t.is_hub(h) or len(path) != 2:
            continue
        for x in exits:
            if x in path or x == dest or t.is_hub(x):
                continue
            tt = th + leg(h, x) + stop_s + leg(x, dest, last=True)
            if tt < best[0]:
                best = (tt, path + [x])
    secs, stops = best
    return stops, secs


@dataclass
class Route:
    uids: list            # the armies (str uids), marching together
    stops: list           # remaining stops (cells), the first is where they're heading now
    dest: int
    attack: bool
    same_speed: bool
    started: float


class Router:
    """Sends armies along ``plan``'s route, one leg at a time.

    ``send`` issues the first leg at once; ``tick`` (every agent tick) issues the next
    leg when the whole group stands idle at its stop, and the final leg (the attack, or
    the move home) last. Armies on a route are reported busy to every rule (see
    ``mark_busy``) so nothing grabs them at a stop. A route is dropped when an army
    disappears, turns up idle somewhere else, or a leg is refused — the rules re-plan.
    """

    def __init__(self, terrain_source, on_event=None, *, max_age_s: float = 4 * 3600,
                 clock=None):
        import time as _time
        self.terrain_source = terrain_source      # () -> Terrain | None
        self.on_event = on_event
        self.max_age_s = max_age_s
        self.measure = True       # log predicted vs the server's march time per leg
        self._clock = clock or _time.time
        self.routes: list[Route] = []

    # ---- queries ---------------------------------------------------------- #
    def busy_uids(self) -> set:
        return {u for r in self.routes for u in r.uids}

    def claimed_dests(self) -> set:
        """Cells an army is on its way to attack: no other army should be sent there
        (live 2026-12-21: 29 second armies reached a cell the first had already taken)."""
        return {int(r.dest) for r in self.routes if r.attack}

    def mark_busy(self, armies):
        """Copies of ``armies`` where a routed army reads as marching (state 1): it is
        between two legs, not free."""
        busy = self.busy_uids()
        if not busy:
            return armies
        out = []
        for a in armies or []:
            if str(a.get("uid")) in busy and int(a.get("state", 0) or 0) == 0:
                a = {**a, "state": 1, "routing": True}
            out.append(a)
        return out

    # ---- sending ---------------------------------------------------------- #
    def _terrain(self):
        try:
            return self.terrain_source()
        except Exception:
            return None

    def heals_on_way(self, start: int, dest: int, *, speed: int = DEFAULT_SPEED,
                     attack: bool = True) -> bool:
        """True when the route to ``dest`` stops in the main city or at a fort: the army
        is healed to full there, so the battle sees it at full hp (live 2026-12-22: Đội 2
        was forecast with its hero at 260/467 -> clean win, healed on the way, fought at
        467 -> all nine dead; the same engine agrees with both)."""
        start, dest = int(start), int(dest)
        terrain = self._terrain()
        if terrain is None or not terrain.main or start == dest:
            return False
        try:
            stops, _secs = plan(start, dest, terrain, attack=attack, speed=speed)
        except Exception:
            return False
        return any(terrain.is_hub(c) for c in stops)

    def launch_cell(self, start: int, dest: int, *, speed: int = DEFAULT_SPEED,
                    attack: bool = True) -> int:
        """The cell the last leg to ``dest`` will leave from: the route's last stop, else
        ``start``. A battle's entry side depends on where the attackers come from, so a
        forecast has to start from here (live 2026-12-21: forecast from the city 0 deaths,
        attacked from the last stop 1 death, the record agrees with the latter)."""
        start, dest = int(start), int(dest)
        terrain = self._terrain()
        if terrain is None or not terrain.main or start == dest:
            return start
        try:
            stops, _secs = plan(start, dest, terrain, attack=attack, speed=speed)
        except Exception:
            return start
        return int(stops[-1]) if stops else start

    def send(self, actions, armies, dest: int, *, attack: bool, same_speed: bool = False):
        """Route ``armies`` to ``dest``. Armies standing on different cells are routed
        separately (each group from its own cell). Returns the first reply."""
        dest = int(dest)
        sent = {str(a.get("uid")) for a in armies}
        # a new order wins — for the armies it names only: the others on that route go on
        # (live 2026-12-21: sending one army home stranded the two it marched with)
        kept = []
        for r in self.routes:
            if sent & set(r.uids):
                r.uids = [u for u in r.uids if u not in sent]
            if r.uids:
                kept.append(r)
        self.routes = kept
        terrain = self._terrain()
        groups: dict = {}
        for a in armies:
            groups.setdefault(int(a.get("index", 0) or 0), []).append(a)
        reply = None
        for start, grp in groups.items():
            stops = []
            if terrain is not None and terrain.main:
                speed = min(int(a.get("march_speed", 0) or 0) or DEFAULT_SPEED for a in grp)
                try:
                    stops, _secs = plan(start, dest, terrain, attack=attack, speed=speed)
                except Exception:
                    stops = []
            if stops:
                try:
                    r = self._leg(actions, grp, stops[0], final=False, attack=attack,
                                  same_speed=same_speed)
                except Exception as e:  # the stop refused them (full cell, ...): go straight
                    ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
                    self._emit("route_leg_failed", {"ecode": ecode, "to_xy": list(_xy(stops[0])),
                                                    "dest_xy": list(_xy(dest)), "first": True})
                    stops = []
            if not stops:
                r = self._leg(actions, grp, dest, final=True, attack=attack,
                              same_speed=same_speed)
            reply = reply if reply is not None else r
            if stops:
                self.routes.append(Route([str(a["uid"]) for a in grp], list(stops), dest,
                                         attack, same_speed, self._clock()))
                self._emit("route", {"from": start, "dest": dest, "attack": attack,
                                     "stops_xy": [list(_xy(s)) for s in stops],
                                     "dest_xy": list(_xy(dest)),
                                     "armies": [str(a.get("name") or a["uid"]) for a in grp]})
        return reply

    def _leg(self, actions, grp, cell, *, final, attack, same_speed):
        moves = [{"uid": str(a["uid"]), "index": int(a.get("index", 0) or 0)} for a in grp]
        if final and attack:
            reply = actions.occupy_cell(cell, moves, same_speed=same_speed, direct=True)
        else:
            reply = actions.move_cell_army(moves, cell, same_speed=same_speed, direct=True)
        self._measure(actions, grp, moves[0]["index"], int(cell), move=not (final and attack))
        return reply

    def _measure(self, actions, grp, start, cell, *, move):
        """Ground truth for the formula: the server's own march time for the leg just
        sent (``HD_GetMarchs`` surplusTime, ms) next to what we predicted."""
        if not self.measure or self.on_event is None:
            return
        terrain = self._terrain()
        if terrain is None or not terrain.main:
            return
        try:
            marches = (actions.get_marches() or {}).get("list") or []
        except Exception:
            return
        got = [m for m in marches if int(m.get("startIndex", -1)) == start
               and int(m.get("targetIndex", -1)) == cell]
        if not got:
            return
        speed = min(int(a.get("march_speed", 0) or a.get("marchSpeed", 0) or 0)
                    or DEFAULT_SPEED for a in grp)
        self._emit("route_leg", {
            "from_xy": list(_xy(start)), "to_xy": list(_xy(cell)), "move": move,
            "dist": terrain.dist(start, cell), "mul": terrain.multiplier(start, cell, move=move),
            "speed": speed, "predicted_s": round(terrain.leg_s(start, cell, move=move, speed=speed), 1),
            "game_s": round(max(int(m.get("surplusTime", 0) or 0) for m in got) / 1000.0, 1)})

    # ---- continuing --------------------------------------------------------- #
    def tick(self, actions, armies=None) -> None:
        if not self.routes:
            return
        if armies is None:
            try:
                armies = actions.get_player_armys(raw=True)
            except Exception:
                return
        by_uid = {str(a.get("uid")): a for a in armies or []}
        keep: list[Route] = []
        for r in self.routes:
            mine = [by_uid.get(u) for u in r.uids]
            if any(a is None or not (a.get("pawns") or []) for a in mine):
                self._emit("route_dropped", {"why": "army_gone", "dest_xy": list(_xy(r.dest))})
                continue
            if self._clock() - r.started > self.max_age_s:
                self._emit("route_dropped", {"why": "too_old", "dest_xy": list(_xy(r.dest))})
                continue
            if any(int(a.get("state", 0) or 0) != 0 for a in mine):
                keep.append(r)        # still marching (or fighting) toward the stop
                continue
            here = {int(a.get("index", 0) or 0) for a in mine}
            if here != {r.stops[0]}:
                self._emit("route_dropped", {"why": "moved_elsewhere",
                                             "dest_xy": list(_xy(r.dest))})
                continue
            r.stops.pop(0)
            nxt = r.stops[0] if r.stops else r.dest
            if not r.stops and r.attack:
                terrain = self._terrain()
                if terrain is not None and int(r.dest) in terrain.owned:
                    self._emit("route_dropped", {"why": "already_ours",
                                                 "dest_xy": list(_xy(r.dest))})
                    continue
            try:
                self._leg(actions, mine, nxt, final=not r.stops, attack=r.attack,
                          same_speed=r.same_speed)
            except Exception as e:
                ecode = str(e).split("ecode.")[-1][:6] if "ecode." in str(e) else ""
                self._emit("route_leg_failed", {"ecode": ecode, "to_xy": list(_xy(nxt)),
                                                "dest_xy": list(_xy(r.dest)),
                                                "final": not r.stops, "attack": r.attack})
                continue              # dropped: the rules re-plan from where they stand
            if r.stops:
                keep.append(r)
        self.routes = keep

    def _emit(self, kind, detail):
        if self.on_event:
            try:
                self.on_event(kind, detail)
            except Exception:
                pass
