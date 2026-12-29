"""Which chests to claim now and which to keep in the soldiers' bags (pure, no I/O).

RE (engine): opening a chest only REVEALS its rewards; the resources enter storage when it
is CLAIMED, and what passes the cap is lost (client ``checkRewardFull`` warns about it). So
every chest is opened, and one that would mostly overflow waits until storage has room —
unless it also holds iron, books, scrolls or fixators: those are worth more than the
overflow (user 2026-12-29).
Waiting is not free: a soldier carries ``pawnBase.bag_cap`` chests, a full bag loses the
chests of the next cell. An army short of room therefore claims its least wasteful ones.
"""
from __future__ import annotations

from dataclasses import dataclass, field

MAX_WASTE = 0.25     # claim while at most this share of the chest's basic resources is lost
MIN_FREE_BAG = 1 / 3  # an army keeps this share of its bag places free for new chests

_BASIC = {1: "cereal", 2: "timber", 3: "stone"}  # CType; the rest has no storage cap


@dataclass(frozen=True)
class Chest:
    index: int
    auid: str
    puid: str
    uid: str
    basic: dict = field(hash=False)   # {"cereal": n, ...}
    special: bool = False             # also holds iron / books / scrolls / fixators
    opened: bool = True


def chests_of(armies) -> list[Chest]:
    out = []
    for a in armies or []:
        for p in a.get("pawns") or []:
            for t in p.get("treasures") or []:
                basic, special = {}, False
                rewards = t.get("rewards") or []
                for r in rewards:
                    kind, n = int(r.get("type") or 0), int(r.get("count") or 0)
                    if kind in _BASIC:
                        basic[_BASIC[kind]] = basic.get(_BASIC[kind], 0) + n
                    else:
                        special = True
                out.append(Chest(int(a.get("index") or 0), str(a.get("uid")),
                                 str(p.get("uid")), str(t.get("uid")), basic, special,
                                 bool(rewards)))
    return out


def merge_opened(armies, reply) -> None:
    """Put the contents an OpenArmysTreasure reply revealed into ``armies``."""
    pawns = {(str(a.get("uid")), str(p.get("uid"))): p
             for a in armies or [] for p in a.get("pawns") or []}
    for res in (reply or {}).get("results") or []:
        for pt in res.get("pawnTreasures") or []:
            p = pawns.get((str(res.get("armyUid")), str(pt.get("uid"))))
            if p is not None:
                p["treasures"] = pt.get("treasures") or []


def waste(chest: Chest, have: dict, caps: dict) -> float:
    """Share (0..1) of the chest's basic resources that would not fit in storage; 0 for a
    chest with special goods (never held back)."""
    total = sum(chest.basic.values())
    if not total or chest.special:
        return 0.0
    return sum(min(n, max(0, have.get(k, 0) + n - caps[k]))
               for k, n in chest.basic.items()) / total


def split(armies, have: dict, caps: dict, bag_cap) -> tuple[list[Chest], list[Chest], int]:
    """``(claim, hold, forced)`` over the opened chests. ``have``/``caps`` per basic resource;
    ``bag_cap(pawn_id)`` = places in that soldier's bag. Unopened chests are in neither.
    ``forced`` = chests claimed at a loss because the bags were nearly full."""
    have = dict(have)
    chests = chests_of(armies)
    hold = [c for c in chests if c.opened]
    claim: list[Chest] = []

    def take(c):
        hold.remove(c)
        claim.append(c)
        for k, n in c.basic.items():
            have[k] = min(caps[k], have.get(k, 0) + n) if have.get(k, 0) < caps[k] else have[k]

    def best(pool):  # least wasteful; the plain ones first, they need the room most
        return min(pool, key=lambda c: (waste(c, have, caps), c.special))

    while hold and waste(best(hold), have, caps) <= MAX_WASTE:
        take(best(hold))
    forced = 0
    for a in armies or []:
        uid = str(a.get("uid"))
        places = sum(int(bag_cap(p.get("id")) or 0) for p in a.get("pawns") or [])
        carried = sum(1 for c in chests if c.auid == uid) - sum(1 for c in claim if c.auid == uid)
        while places and places - carried < places * MIN_FREE_BAG:
            pool = [c for c in hold if c.auid == uid]
            if not pool:
                break
            take(best(pool))
            carried -= 1
            forced += 1
    return claim, hold, forced
