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

An army may stop only in the main city, at a fort, or ON THE EDGE of the main city's zone
(ring 6), never halfway (user 2026-12-21: armies were seen parked between the city and the
edge — the formula rewards hopping inside the zone, but it is not a real tactic). The number
of stops is not limited (user 2026-12-23; the old limit of three also ruled out
edge -> city -> fort, live: Đội 5 walked 15 cells home at plain speed). Each stop costs the
time to notice the arrival and send the next leg.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from heapq import heappop, heappush

MAP_WIDTH = 600
RING_MUL = {1: 4.0, 2: 3.5, 3: 3.0, 4: 2.5, 5: 2.0, 6: 1.5}   # MAIN_CITY_MARCH_SPEED
RING = max(RING_MUL)
CITY_MUL = 3.0                                                # UP_MARCH_SPEED_MUL
DEFAULT_SPEED = 62        # march_speed of the current armies (live 2026-12-20)
STOP_COST_S = 18.0        # mean wait at a stop (807 stops in the live log, 2026-12-23)
PUMP_EVERY_S = 3.0        # how often a busy agent looks for armies due at a stop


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

    def __post_init__(self):          # hashable: the stop graph is remembered per terrain
        object.__setattr__(self, "forts", frozenset(self.forts))
        object.__setattr__(self, "owned", frozenset(self.owned))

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


@lru_cache(maxsize=8)
def _stop_graph(terrain: Terrain, speed: int):
    """(allowed stops, {stop: {other stop: seconds}}): every place an army may stop — the
    main city, a fort, an owned cell on the edge of the zone — and the moves between them.
    Kept per terrain: it changes only when the land, the forts or the city do."""
    t = terrain
    edge = sorted(c for c in t.owned if t.ring(c) == RING and not t.is_hub(c))
    nodes = ([t.main] if t.main else []) + sorted(t.forts) + edge
    return nodes, {a: {b: t.leg_s(a, b, move=True, speed=speed) for b in nodes if b != a}
                   for a in nodes}


def plan(start: int, dest: int, terrain: Terrain, *, attack: bool,
         speed: int = DEFAULT_SPEED, stop_s: float = STOP_COST_S) -> tuple[list[int], float]:
    """(stops, seconds): the fastest route from ``start`` to ``dest``. ``stops`` are the
    cells to stop at on the way (empty = go straight); the last leg is an attack when
    ``attack`` (no city-to-city x3 on it), else a move.

    Shortest path over the allowed stops, as many as pay for themselves (user 2026-12-23:
    limit WHERE an army may stop, not how many times). Ties go to fewer stops."""
    if start == dest:
        return [], 0.0
    t = terrain
    nodes, legs = _stop_graph(t, speed)
    best = (t.leg_s(start, dest, move=not attack, speed=speed), 0, None)
    reach = {start: (0.0, 0)}
    came: dict[int, int] = {}
    heap = [(0.0, 0, start)]
    done = set()
    while heap:
        secs, n, a = heappop(heap)
        if a in done:
            continue
        if secs >= best[0]:
            break
        done.add(a)
        if a != start:
            total = (secs + t.leg_s(a, dest, move=not attack, speed=speed), n, a)
            if total[:2] < best[:2]:
                best = total
        out = legs.get(a)
        for c in nodes:
            if c in done or c == dest:
                continue
            leg = out[c] if out is not None else t.leg_s(a, c, move=True, speed=speed)
            new = (secs + leg + stop_s, n + 1)
            if new < reach.get(c, (float("inf"), 0)):
                reach[c], came[c] = new, a
                heappush(heap, (*new, c))
    stops, cell = [], best[2]
    while cell is not None and cell != start:
        stops.append(cell)
        cell = came[cell]
    return stops[::-1], best[0]


@dataclass
class Route:
    uids: list            # the armies (str uids), marching together
    stops: list           # remaining stops (cells), the first is where they're heading now
    dest: int
    attack: bool
    same_speed: bool
    started: float
    policy: tuple = ()    # battle policies the attack was forecast with
    due: float = 0.0      # when the current leg ends (server's time); 0 = unknown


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
        self.orders: dict[int, list] = {}   # {attacked cell: army uids in attack order}
        self.policy = None       # runtime/policy_hold: policies in force when armies arrive
        self.paused = lambda: False      # the runner: no orders while the player pauses
        self._working = False            # inside send/tick: pump must not cut in
        self._looked = 0.0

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

    def eta(self, army, dest: int) -> float:
        """Seconds until ``army`` would reach ``dest`` attacking, stops included."""
        terrain = self._terrain()
        start = int(army.get("index", 0) or 0)
        if terrain is None or not terrain.main or start == int(dest):
            return 0.0
        speed = int(army.get("march_speed", 0) or 0) or DEFAULT_SPEED
        try:
            return plan(start, int(dest), terrain, attack=True, speed=speed)[1]
        except Exception:
            return 0.0

    def _policy_mark(self, secs: float) -> tuple:
        try:
            return tuple(self.policy.mark(self._clock() + secs)) if self.policy else ()
        except Exception:
            return ()

    def _policy_ok(self, armies, r, terrain) -> bool:
        """Before the last leg: did a policy chosen since make this battle worse?"""
        if self.policy is None or terrain is None:
            return True
        speed = min(int(a.get("march_speed", 0) or a.get("marchSpeed", 0) or 0)
                    or DEFAULT_SPEED for a in armies)
        try:
            secs = terrain.leg_s(int(armies[0].get("index", 0) or 0), int(r.dest),
                                 move=False, speed=speed)
            return self.policy.still_good(armies, r.dest, r.policy, self._clock() + secs)
        except Exception:
            return True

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
        was, self._working = self._working, True
        try:
            return self._send(actions, armies, dest, attack=attack, same_speed=same_speed)
        finally:
            self._working = was

    def _send(self, actions, armies, dest: int, *, attack: bool, same_speed: bool):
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
            stops, _secs = [], 0.0
            self._due = 0.0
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
                                         attack, same_speed, self._clock(),
                                         self._policy_mark(_secs) if attack else (), self._due))
                self._emit("route", {"from": start, "dest": dest, "attack": attack,
                                     "stops_xy": [list(_xy(s)) for s in stops],
                                     "dest_xy": list(_xy(dest)),
                                     "armies": [str(a.get("name") or a["uid"]) for a in grp]})
        return reply

    def _leg(self, actions, grp, cell, *, final, attack, same_speed):
        moves = [{"uid": str(a["uid"]), "index": int(a.get("index", 0) or 0)} for a in grp]
        if final and attack:
            reply = actions.occupy_cell(cell, moves, same_speed=same_speed, direct=True)
            self.orders[int(cell)] = [m["uid"] for m in moves]
            while len(self.orders) > 50:
                self.orders.pop(next(iter(self.orders)))
        else:
            reply = actions.move_cell_army(moves, cell, same_speed=same_speed, direct=True)
        self._due = 0.0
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
        left = max(int(m.get("surplusTime", 0) or 0) for m in got) / 1000.0
        self._due = self._clock() + left
        speed = min(int(a.get("march_speed", 0) or a.get("marchSpeed", 0) or 0)
                    or DEFAULT_SPEED for a in grp)
        self._emit("route_leg", {
            "from_xy": list(_xy(start)), "to_xy": list(_xy(cell)), "move": move,
            "dist": terrain.dist(start, cell), "mul": terrain.multiplier(start, cell, move=move),
            "speed": speed, "predicted_s": round(terrain.leg_s(start, cell, move=move, speed=speed), 1),
            "game_s": round(left, 1)})

    # ---- continuing --------------------------------------------------------- #
    def pump(self, actions) -> None:
        """Called between the steps of long work (battle forecasts, reading cells): send
        the next leg of armies whose leg is over instead of leaving them standing until the
        work ends (live 2026-12-23: 22 s median wait then, 3 s when the agent was idle).
        Asks the server nothing until a leg is due. Only touches armies on a route, which
        every rule already treats as busy."""
        now = self._clock()
        if self._working or now - self._looked < PUMP_EVERY_S:
            return
        if not any(r.due <= now for r in self.routes) or self.paused():
            return
        self.tick(actions)

    def tick(self, actions, armies=None) -> None:
        if not self.routes:
            return
        self._looked = self._clock()
        was, self._working = self._working, True
        try:
            self._tick(actions, armies)
        finally:
            self._working = was

    def _tick(self, actions, armies) -> None:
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
                if not self._policy_ok(mine, r, terrain):
                    self._emit("route_dropped", {"why": "policy",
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
                r.due = self._due
                keep.append(r)
        self.routes = keep

    def _emit(self, kind, detail):
        if self.on_event:
            try:
                self.on_event(kind, detail)
            except Exception:
                pass
