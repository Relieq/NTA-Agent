"""Pure reconciliation planner for the army-composition strike group.

plan_composition_step returns the NEXT batch of actions (rally / move_pawn /
recruit / dismiss_pawn) to move current armies toward the target, plus the stable
strike-army assignment, a done flag, and a blocked flag (infeasible -> brain responds).
"""

from nta_agent.execution.composition_plan import plan_composition_step


def _army(uid, ids, index=100, state=0, name=None):
    pawns = []
    for i, x in enumerate(ids):
        d = {"id": x, "lv": 1} if not isinstance(x, dict) else dict(x)
        d.setdefault("uid", f"{uid}p{i}")
        pawns.append(d)
    return {"uid": uid, "index": index, "state": state,
            "name": name or uid, "pawns": pawns}


CITY = 100
TARGET = [{"pawn_id": 3206, "armies": 1, "size": 3},   # small sizes for readable tests
          {"pawn_id": 3305, "armies": 2, "size": 3}]    # 3 strike armies total


def test_blocked_when_locked_type_short():
    armies = [_army("a", [3305])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=[], reserved_uids=set(),
                              unlocked_ids=set(), army_cap=9)
    assert r["blocked"] is True
    assert r["done"] is False
    assert r["report"].feasible is False


def test_assigns_stable_strike_armies_by_type_affinity():
    # 3 idle armies at city; assign 1 to 3206, 2 to 3305. Prefer armies already
    # holding the most of their assigned type.
    armies = [_army("tank", [3206, 3206, 3101]),
              _army("imp1", [3305, 3305, 3101]),
              _army("imp2", [3305, 3101, 3101]),
              _army("junk", [3101, 3101])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=[], reserved_uids=set(),
                              unlocked_ids={3206, 3305}, army_cap=9)
    assign = {a["uid"]: a["pawn_id"] for a in r["assign"]}
    assert assign.get("tank") == 3206
    assert assign.get("imp1") == 3305 and assign.get("imp2") == 3305
    assert "junk" not in assign            # not a strike army (donor/pool)


def test_rally_when_a_strike_or_donor_army_is_scattered():
    # a donor holding target pawns sits at another cell -> must rally to city first.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305, 3305]),                     # short -> donor needed
              _army("donor", [3305, 3305, 3305], index=250)]   # far
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    rallies = [a for a in r["actions"] if a["op"] == "rally"]
    assert rallies and 250 not in (CITY,) and "donor" in rallies[0]["uids"]


def test_moves_consolidate_target_type_into_strike_army():
    # imp1 has 1 IMP + room; a co-located donor has spare IMP -> move into imp1.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305]),
              _army("imp2", [3305, 3305, 3305]),
              _army("donor", [3305, 3305, 3101])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    moves = [a for a in r["actions"] if a["op"] == "move_pawn"]
    # at least one IMP pawn moved from donor into imp1 (the short strike army)
    assert any(m["to"] == "imp1" for m in moves)
    assert all(m["from"] == "donor" for m in moves)   # pulled from the pool, not imp2


def test_recruit_when_owned_short_and_unlocked():
    # only 1 IMP total but 2x3=6 needed -> recruit the deficit into the IMP strike armies.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305]),
              _army("imp2", [])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    recruits = [a for a in r["actions"] if a["op"] == "recruit"]
    assert recruits and all(x["pawn_id"] == 3305 for x in recruits)


def test_recruit_targets_a_non_full_strike_army():
    # imp1 is already FULL (3 of 3305); imp2 is short. The recruit must target imp2,
    # not the full imp1 (else it loops on 500019 and imp2 never fills).
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, 3305, 3305]),   # full for size 3
              _army("imp2", [3305])]                # short
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    rec = [a for a in r["actions"] if a["op"] == "recruit" and a["pawn_id"] == 3305]
    assert rec and rec[0]["army"] == "imp2"      # not the full imp1


def test_done_when_all_strike_armies_match_target():
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305, 3305, 3305])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    assert r["done"] is True
    assert r["actions"] == []


def test_purge_dismisses_lowest_level_non_target_when_no_donor_room():
    # imp1 (strike for 3305) is clogged with two 3101; no donor -> dismiss them,
    # lowest level first. It keeps its 3305 (target) so it never empties.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, {"id": 3101, "lv": 5}, {"id": 3101, "lv": 2}]),
              _army("imp2", [3305, 3305, 3305])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    dis = [a for a in r["actions"] if a["op"] == "dismiss_pawn" and a["army"] == "imp1"]
    assert [a["pawn"] for a in dis] == ["imp1p2", "imp1p1"]   # lv2 pawn before lv5


def test_purge_prefers_moving_non_target_to_a_donor_with_room():
    # a co-located donor has room -> the non-target pawn is moved (preserved), not dismissed.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, {"id": 3101, "lv": 5}]),
              _army("imp2", [3305, 3305, 3305]),
              _army("donor", [3305])]                 # room for more
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    assert not any(a["op"] == "dismiss_pawn" for a in r["actions"])
    assert any(a["op"] == "move_pawn" and a["pawn"] == "imp1p1" and a["to"] == "donor"
               for a in r["actions"])


def test_purge_never_empties_an_unfilled_strike_army():
    # a strike army holding ONLY non-target pawns (no 3305 yet) must keep >=1 pawn
    # so its uid survives until target pawns arrive.
    armies = [_army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [{"id": 3101, "lv": 1}])]      # only junk, no target
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    dis = [a for a in r["actions"] if a["op"] == "dismiss_pawn" and a["army"] == "imp2"]
    assert dis == []                                        # last pawn kept


def test_reserved_armies_are_never_strike_or_donor():
    # 'farm' is reserved -> not chosen as strike, and its pawns are never pulled.
    armies = [_army("farm", [3305, 3305, 3305]),
              _army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305])]
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids={"farm"}, unlocked_ids={3206, 3305}, army_cap=9)
    assert all(a["uid"] != "farm" for a in r["assign"])
    moves = [a for a in r["actions"] if a["op"] == "move_pawn"]
    assert all(m["from"] != "farm" for m in moves)   # never pull from a reserved army


def test_pulls_from_mixed_donors_before_pure_ones():
    """User rule (2026-09-25): take IMP out of MIXED armies (IMP + Đao Khiên) to fill a
    short strike army; don't break up a pure IMP army (it moved 8 of a full 9-IMP one)."""
    armies = [_army("tank", [3206] * 3), _army("imp1", [3305]), _army("imp2", [3305] * 3),
              _army("mixed", [3305, 3305, 3201, 3201, 3201]),    # mixed donor (listed FIRST:
              _army("pure", [3305, 3305, 3305])]                 # list order must not decide)
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["tank", "imp1", "imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    froms = [m["from"] for m in r["actions"] if m["op"] == "move_pawn" and m["to"] == "imp1"]
    assert froms == ["mixed", "mixed"]


def _full_group_away():
    return [_army("tank", [3206] * 3, index=500, state=1),
            _army("imp1", [3305] * 3, index=501, state=2),
            _army("imp2", [3305] * 3, index=502, state=1),
            _army("idle_mixed", [3305, 3201, 3201, 3201])]      # the only idle army


def test_restart_picks_the_real_group_even_while_it_is_out():
    """2026-09-25: after a restart the composer forgot its armies and chose among
    IDLE ones only — the finished group was out farming, so it grabbed a mixed army."""
    r = plan_composition_step(TARGET, _full_group_away(), CITY, strike_uids=[],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    assert {a["uid"] for a in r["assign"]} == {"tank", "imp1", "imp2"}


def test_a_complete_group_is_done_wherever_it_is():
    """No rallying a finished group back from the map just to call it done."""
    r = plan_composition_step(TARGET, _full_group_away(), CITY,
                              strike_uids=["tank", "imp1", "imp2"], reserved_uids=set(),
                              unlocked_ids={3206, 3305}, army_cap=9)
    assert r["done"] is True and r["actions"] == []


def test_persisted_armies_keep_their_slots_and_gaps_fill_from_all_armies():
    armies = _full_group_away()
    r = plan_composition_step(TARGET, armies, CITY, strike_uids=["imp2"],
                              reserved_uids=set(), unlocked_ids={3206, 3305}, army_cap=9)
    assert {a["uid"] for a in r["assign"]} == {"tank", "imp1", "imp2"}


# ---- 2026-10-01: a leftover pawn was DISMISSED although its own strike army needed it ----
def _ar(uid, ids, index=100):
    return {"uid": uid, "name": uid, "index": index, "state": 0,
            "pawns": [{"uid": f"{uid}p{i}", "id": x, "lv": 1} for i, x in enumerate(ids)]}


def test_purged_pawn_goes_to_the_short_strike_army_of_its_own_type():
    # target: 1 army of 3201 + 2 of 3305. D2 just got its first 3305 and still holds a
    # lone 3201 (294 cereal each); Đội 1 (3201) is short by 2 -> MOVE it there, don't dismiss
    from nta_agent.execution.composition_plan import plan_composition_step
    target = [{"pawn_id": 3201, "armies": 1, "size": 9}, {"pawn_id": 3305, "armies": 2, "size": 9}]
    armies = [_ar("A", [3201] * 7), _ar("D2", [3201, 3305]), _ar("D3", [3201])]
    plan = plan_composition_step(target, armies, 100, ["A", "D2", "D3"], set(), {3201, 3305},
                                 army_cap=0, pawn_cap=9)
    ops = [(a["op"], a.get("from") or a.get("army"), a.get("to")) for a in plan["actions"]
           if a["op"] in ("move_pawn", "dismiss_pawn")]
    assert ("move_pawn", "D2", "A") in ops
    assert not any(op == "dismiss_pawn" for op, _, _ in ops)


def test_leftover_is_dismissed_only_when_nobody_needs_it():
    from nta_agent.execution.composition_plan import plan_composition_step
    target = [{"pawn_id": 3201, "armies": 1, "size": 9}, {"pawn_id": 3305, "armies": 2, "size": 9}]
    armies = [_ar("A", [3201] * 9), _ar("D2", [3201, 3305])]   # A is full, no donor has room
    plan = plan_composition_step(target, armies, 100, ["A", "D2"], set(), {3201, 3305},
                                 army_cap=0, pawn_cap=9)
    assert any(a["op"] == "dismiss_pawn" and a["army"] == "D2" for a in plan["actions"])


def test_an_army_with_none_of_the_type_is_not_converted():
    """Live 2026-12-11: the only Song Thương army sat in the formation group (reserved), so
    the goal '1 đội Song Thương' took D1 — 9 Đao Khiên, 0 Song Thương — and planned to
    DISMISS 8 of them to make room. A slot no army holds any of its type is a NEW army."""
    dk = [{"uid": f"k{i}", "id": 3201, "lv": 1} for i in range(9)]
    armies = [{"uid": "D1", "index": 7, "pawns": dk},
              {"uid": "G", "index": 7, "pawns": [{"uid": f"s{i}", "id": 3106} for i in range(4)]}]
    plan = plan_composition_step([{"pawn_id": 3106, "armies": 1, "size": 9}], armies, 7,
                                 [], {"G"}, {3106, 3201}, army_cap=0)
    assert not any(a["op"] == "dismiss_pawn" for a in plan["actions"])
    assert plan["assign"] == []
    assert plan["actions"] == [{"op": "recruit", "pawn_id": 3106, "army": None, "count": 9}]


def test_a_full_army_held_by_the_formation_group_still_counts():
    """Live 2026-12-11: 'tạo thêm 1 đội Song Thương' = 2 armies; the existing full 'Đội 2'
    sat in the formation group (reserved), so the planner wanted TWO new armies (18
    pawns). An army that already MEETS a slot fills it as-is — nothing moved, no rally."""
    full = [{"uid": f"s{i}", "id": 3106} for i in range(9)]
    armies = [{"uid": "G", "index": 55, "pawns": full},
              {"uid": "D1", "index": 7, "pawns": [{"uid": f"k{i}", "id": 3201} for i in range(9)]}]
    plan = plan_composition_step([{"pawn_id": 3106, "armies": 2, "size": 9}], armies, 7,
                                 [], {"G"}, {3106, 3201}, army_cap=0)
    assert [a["uid"] for a in plan["assign"]] == ["G"]
    assert plan["actions"] == [{"op": "recruit", "pawn_id": 3106, "army": None, "count": 9}]


# ---- a dead pawn comes back: its slot is not recruited into (user 2026-12-29) -------------
FIVE = [{"pawn_id": 3305, "armies": 2, "size": 9}]


def _plan(armies, reserved=(), strike=("a", "b"), **kw):
    return plan_composition_step(FIVE, armies, CITY, strike_uids=list(strike),
                                 reserved_uids=set(reserved), unlocked_ids={3305}, army_cap=0, **kw)


def test_no_recruit_for_a_pawn_being_revived():
    armies = [_army("a", [3305] * 8, index=500), _army("b", [3305] * 9)]
    assert _plan(armies)["actions"][0]["op"] == "rally"            # before: called home, refilled
    r = _plan(armies, returning={"a": {3305: 1}})
    assert r["actions"] == [] and r["done"] is False and r["awaiting"] == 1


def test_only_the_real_gap_is_recruited():
    armies = [_army("a", [3305] * 6), _army("b", [3305] * 9)]
    r = _plan(armies, returning={"a": {3305: 2}})
    assert r["actions"] == [{"op": "recruit", "pawn_id": 3305, "army": "a", "count": 1}]
    armies[0]["drillPawns"] = [3305]                               # that one is in training now
    assert _plan(armies, returning={"a": {3305: 2}})["actions"] == []


def test_a_group_army_short_of_its_dead_pawn_still_fills_its_slot():
    # it is held by the farm group: at 8 + 1 dead it used to be replaced by a NEW army
    armies = [_army("a", [3305] * 8, index=500), _army("b", [3305] * 9)]
    r = _plan(armies, reserved={"a"}, strike=["b"], returning={"a": {3305: 1}})
    assert {x["uid"] for x in r["assign"]} == {"a", "b"} and r["actions"] == []


def test_a_wiped_out_army_is_founded_anew_with_one_recruit():
    r = _plan([_army("b", [3305] * 9)], strike=["b"], homeless={3305: 9})
    assert r["actions"] == [{"op": "recruit", "pawn_id": 3305, "army": None, "count": 1}]
    founded = {**_army("n", []), "drillPawns": [3305]}
    r = _plan([_army("b", [3305] * 9), founded], strike=["b"], homeless={3305: 8})
    assert r["actions"] == []                                      # the eight others walk in


def test_a_donor_waiting_for_its_dead_pawn_is_left_alone():
    armies = [_army("a", [3305] * 8), _army("b", [3305] * 9), _army("c", [3305] * 3)]
    r = _plan(armies, returning={"c": {3305: 1}})
    assert all(x["op"] != "move_pawn" for x in r["actions"])
