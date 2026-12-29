"""Chests that would overflow storage stay in the bags until there is room (user 2026-12-29)."""
from types import SimpleNamespace

from nta_agent.execution.actions import Actions
from nta_agent.execution.chest_hold import chests_of, split
from nta_agent.execution.heuristics import ClaimTreasures
from nta_agent.state.schema import GameState

CAPS = {"cereal": 1000, "timber": 1000, "stone": 1000}
FULL = dict(CAPS)


def _chest(uid, *rewards):
    return {"uid": uid, "id": 303, "rewards": [{"type": t, "count": n} for t, n in rewards]}


def _army(*chests, uid="A", pawns=9):
    ps = [{"uid": f"{uid}{i}", "id": 3206, "treasures": []} for i in range(pawns)]
    for i, c in enumerate(chests):
        ps[i % pawns]["treasures"].append(c)
    return {"uid": uid, "index": 5, "pawns": ps}


def _split(army, have):
    claim, hold, _ = split([army], have, CAPS, lambda _id: 3)
    return [c.uid for c in claim], [c.uid for c in hold]


def test_only_the_chest_whose_resource_is_full_waits():
    a = _army(_chest("food", (1, 400)), _chest("wood", (2, 400)))
    assert _split(a, {"cereal": 1000, "timber": 100, "stone": 0}) == (["wood"], ["food"])


def test_chests_are_counted_together_not_each_alone():
    a = _army(*[_chest(f"c{i}", (1, 400)) for i in range(4)])
    claim, hold = _split(a, {"cereal": 50, "timber": 0, "stone": 0})
    assert len(claim) == 2 and len(hold) == 2


def test_a_chest_without_basic_resources_is_always_claimed():
    assert _split(_army(_chest("iron", (9, 5))), FULL) == (["iron"], [])


def test_chests_never_fill_storage_up():
    # user 2026-12-29: with bag places left, nothing may be lost and production needs room too
    a = _army(_chest("c", (1, 400)))
    assert _split(a, {"cereal": 500, "timber": 0, "stone": 0})[0] == ["c"]      # up to 90%
    assert _split(a, {"cereal": 501, "timber": 0, "stone": 0})[1] == ["c"]


def test_a_chest_of_two_resources_waits_until_both_fit():
    a = _army(_chest("c", (1, 100), (2, 300)))
    assert _split(a, {"cereal": 0, "timber": 700, "stone": 0})[1] == ["c"]
    assert _split(a, {"cereal": 950, "timber": 0, "stone": 0})[1] == ["c"]
    assert _split(a, {"cereal": 0, "timber": 0, "stone": 1000})[0] == ["c"]     # stone: not in it


def test_no_place_is_freed_when_no_chest_can_be_won():
    a = _army(*[_chest(f"c{i}", (1, 400)) for i in range(6)], pawns=2)          # bags full
    claim, hold, forced = split([a], FULL, CAPS, lambda _id: 3, more=False)
    assert claim == [] and len(hold) == 6 and forced == 0
    assert split([a], FULL, CAPS, lambda _id: 3)[2] == 2


def test_armies_fighting_together_share_the_next_chests():
    # 27 places, 20 chests: alone 9 must be free, in a group of five 4 are enough
    a = _army(*[_chest(f"c{i}", (1, 400)) for i in range(20)])
    assert split([a], FULL, CAPS, lambda _id: 3)[2] == 2
    assert split([a], FULL, CAPS, lambda _id: 3, together={5: 5})[2] == 0


def test_the_rule_frees_no_place_without_stamina():
    chests = [_chest(f"c{i}", (1, 400)) for i in range(27)]
    for stamina, free, claimed in ((0, False, 0), (5, False, 9), (0, True, 9)):
        act, st = _Acts(_army(*chests)), _state()
        st.resources.stamina, st.unlimited_stamina = stamina, free
        rule = _rule([1000.0])
        if rule.applies(st, act):
            rule.act(act)
        assert len(act.calls) == claimed and rule.bags_full() == bool(claimed)


def test_a_chest_with_iron_or_books_is_claimed_even_when_storage_is_full():
    a = _army(_chest("iron", (1, 400), (9, 1)), _chest("book", (2, 400), (7, 1)),
              _chest("plain", (1, 400)))
    claim, hold = _split(a, FULL)
    assert sorted(claim) == ["book", "iron"] and hold == ["plain"]


def test_nearly_full_bags_free_places():
    # 2 soldiers x 3 places, 5 chests: 2 places must be free -> one is claimed at a loss
    a = _army(*[_chest(f"c{i}", (1, 400)) for i in range(5)], pawns=2)
    claim, hold = _split(a, FULL)
    assert len(claim) == 1 and len(hold) == 4


class _Acts:
    def __init__(self, army, reveal=None):
        self.army, self.reveal, self.calls, self.fetched = army, reveal, [], 0

    def get_player_armys(self):
        self.fetched += 1
        return [self.army]

    def open_armys_treasure(self, targets):
        self.calls.append("open")
        return {"results": [{"armyUid": "A", "pawnTreasures": self.reveal}]}

    def claim_armys_treasure(self, targets):
        self.calls.append("claim_all")

    def claim_treasure(self, auid, puid, uid):
        self.calls.append(uid)


def _state(cereal=1000):
    st = GameState(source="api")
    st.raw = {"player": {"hasNewTreasure": True}}
    st.granary_cap = st.warehouse_cap = 1000
    st.resources.cereal = cereal
    return st


def _rule(clock, events=None):
    cfg = SimpleNamespace(table=lambda _n: {3206: {"bag_cap": 3}})
    return ClaimTreasures(clock=lambda: clock[0], config=cfg,
                          on_event=lambda k, d: (events if events is not None else []).append((k, d)))


def test_opens_first_then_claims_only_what_fits():
    army = _army({"uid": "food", "id": 303}, {"uid": "wood", "id": 303})
    act = _Acts(army, [{"uid": "A0", "treasures": [_chest("food", (1, 400))]},
                       {"uid": "A1", "treasures": [_chest("wood", (2, 400))]}])
    events, rule = [], _rule([1000.0])
    rule.on_event = lambda k, d: events.append((k, d))
    assert rule.applies(_state(), act)
    rule.act(act)
    assert act.calls == ["open", "wood"]
    assert events == [("chests_held", {"count": 1})]


def test_everything_fits_uses_the_batch_claim():
    act = _Acts(_army(_chest("food", (1, 400))))
    rule = _rule([1000.0])
    assert rule.applies(_state(cereal=0), act)
    rule.act(act)
    assert act.calls == ["claim_all"]


def test_waiting_chests_do_not_cost_a_request_every_tick_and_go_when_room_appears():
    act, t = _Acts(_army(_chest("food", (1, 400)))), [1000.0]
    rule, st = _rule(t), _state()
    assert not rule.applies(st, act) and act.fetched == 1       # held
    t[0] += 5
    assert not rule.applies(st, act) and act.fetched == 1       # quiet
    st.resources.cereal = 300                                   # something was bought
    t[0] += 5
    assert rule.applies(st, act)
    rule.act(act)
    assert act.calls == ["claim_all"]


def test_dismissing_a_soldier_claims_its_waiting_chests_first():
    sent = []
    ses = SimpleNamespace(state=GameState(source="api"),
                          request=lambda route, params: sent.append(route) or {})
    acts = Actions(ses)
    acts.held_chests = chests_of([_army(_chest("a", (1, 400)), _chest("b", (1, 400)))])
    acts.dismiss_pawn(5, "A", "A0")
    assert sent == ["game/HD_ClaimTreasure", "game/HD_DismissPawn"]
    assert [c.uid for c in acts.held_chests] == ["b"]
