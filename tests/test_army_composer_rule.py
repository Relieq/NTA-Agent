"""ArmyComposer rule: drives the composition planner against live-ish Actions."""

from types import SimpleNamespace

from nta_agent.execution.heuristics import ArmyComposer
from nta_agent.execution.profile import load_profile

CITY = 100
TARGET = [{"pawn_id": 3206, "armies": 1, "size": 3},
          {"pawn_id": 3305, "armies": 2, "size": 3}]


def _profile(target):
    p = load_profile("nonexistent")   # defaults
    p.army["strike_target"] = target
    return p


def _army(uid, ids, index=CITY):
    return {"uid": uid, "index": index, "state": 0,
            "pawns": [{"uid": f"{uid}p{i}", "id": x, "lv": 1} for i, x in enumerate(ids)]}


def _state(unlocked=(3206, 3305)):
    slots = {str(i): {"id": pid} for i, pid in enumerate(unlocked, 1)}
    return SimpleNamespace(main_city_index=CITY, raw={"player": {"pawnSlots": slots}})


class FakeActions:
    def __init__(self, armies):
        self._armies = armies
        self.calls = []

    def get_player_armys(self):
        return self._armies

    def building_uid(self, bid):
        return "barracks1"

    def move_cell_army(self, armies, to):
        self.calls.append(("rally", sorted(a["uid"] for a in armies), to))

    def change_pawn_army(self, index, army_uid, pawn_uid, new_army_uid, **kw):
        self.calls.append(("move", army_uid, pawn_uid, new_army_uid))

    def dismiss_pawn(self, index, army_uid, pawn_uid):
        self.calls.append(("dismiss", army_uid, pawn_uid))

    def drill_pawn(self, bu, pid, army_uid="", army_name="", **kw):
        self.calls.append(("recruit", pid, army_uid or army_name))


def test_no_target_stands_down_and_unlocks():
    r = ArmyComposer(profile=_profile([]))
    r.locked_uids = {"x"}
    assert r.applies(_state(), FakeActions([_army("a", [3206] * 3)])) is False
    assert r.locked_uids == set()


def test_rallies_scattered_and_locks_only_incomplete():
    # imp1 is short (incomplete) -> locked; tank & imp2 are complete -> RELEASED so
    # occupy can farm them. A scattered donor holding 3305 is rallied to the city.
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305]),
              _army("imp2", [3305, 3305, 3305]), _army("donor", [3305, 3305, 3305], index=250)]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = FakeActions(armies)
    assert r.applies(_state(), acts) is True
    r.act(acts)
    assert any(c[0] == "rally" and "donor" in c[1] for c in acts.calls)
    assert r.locked_uids == {"imp1"}                   # only the incomplete army is locked
    assert "tank" not in r.locked_uids and "imp2" not in r.locked_uids   # completed -> released


def test_completed_armies_all_released():
    # every strike army complete -> none locked (all free to farm; group regroups later).
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305, 3305, 3305])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    r.applies(_state(), FakeActions(armies))
    assert r.locked_uids == set()


def test_moves_pawns_from_donor_when_colocated():
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305]),
              _army("imp2", [3305, 3305, 3305]), _army("donor", [3305, 3305, 3101])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = FakeActions(armies)
    assert r.applies(_state(), acts) is True
    r.act(acts)
    moves = [c for c in acts.calls if c[0] == "move"]
    assert moves and all(c[1] == "donor" and c[3] == "imp1" for c in moves)


def test_dismisses_low_level_leftover_pawn():
    # imp1 clogged with a lv1 3101 and no donor room -> dismiss_pawn dispatched.
    armies = [_army("tank", [3206, 3206, 3206]),
              {"uid": "imp1", "index": CITY, "state": 0,
               "pawns": [{"uid": "k0", "id": 3305, "lv": 1}, {"uid": "k1", "id": 3101, "lv": 1}]},
              _army("imp2", [3305, 3305, 3305])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = FakeActions(armies)
    assert r.applies(_state(), acts) is True
    r.act(acts)
    assert ("dismiss", "imp1", "k1") in acts.calls


def test_act_continues_past_benign_action_failure():
    # a benign per-action failure (e.g. 500017) must NOT abort the batch — the recruit
    # at the end still runs (the live-run bug: act() returned on the first failure).
    class Acts(FakeActions):
        def change_pawn_army(self, index, army_uid, pawn_uid, new_army_uid, **kw):
            raise RuntimeError("game/HD_ChangePawnArmy: ecode.500017")
    acts = Acts([_army("imp1", [3305])])
    r = ArmyComposer(profile=_profile(TARGET))
    r._city = CITY
    r._plan = {"actions": [
        {"op": "move_pawn", "from": "d", "pawn": "p", "to": "imp1"},   # fails benign
        {"op": "recruit", "pawn_id": 3305, "army": "imp1", "count": 5}]}
    r.act(acts)
    assert any(c[0] == "recruit" for c in acts.calls)   # recruit still executed


def test_recruit_into_new_army_passes_valid_name():
    """When no strike army of the type has room, the plan's recruit targets a NEW army
    (army=None). drill_pawn must then get a non-empty army_name — an empty name is
    rejected by the server with ecode.500070 "special characters" (live soak bug:
    the composer could never create strike armies and deadlocked)."""
    seen = []

    class Acts(FakeActions):
        def drill_pawn(self, bu, pid, army_uid="", army_name="", **kw):
            seen.append((army_uid, army_name))

    acts = Acts([{**_army("a1", [3101]), "name": "D1"}])   # an existing army named "D1"
    r = ArmyComposer(profile=_profile(TARGET))
    r._city = CITY
    r._plan = {"actions": [{"op": "recruit", "pawn_id": 3305, "army": None, "count": 9}]}
    r.act(acts)
    assert seen, "recruit must still be attempted"
    uid, name = seen[0]
    assert uid == "" and name                  # new army, WITH a name
    assert name != "D1"                        # not colliding with an existing army


def test_act_treats_queue_full_500018_as_benign():
    class Acts(FakeActions):
        def drill_pawn(self, bu, pid, army_uid="", army_name="", **kw):
            raise RuntimeError("game/HD_DrillPawn: ecode.500018")   # recruit queue full
    events = []
    acts = Acts([_army("imp1", [3305])])
    r = ArmyComposer(profile=_profile(TARGET), on_event=lambda k, d: events.append((k, d)))
    r._city = CITY
    r._plan = {"actions": [{"op": "recruit", "pawn_id": 3305, "army": "imp1", "count": 5}]}
    r.act(acts)
    assert not any(k == "composition_error" for k, _ in events)   # benign, not surfaced


def test_recruits_deficit():
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305]), _army("imp2", [])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = FakeActions(armies)
    assert r.applies(_state(), acts) is True
    r.act(acts)
    assert any(c[0] == "recruit" and c[1] == 3305 for c in acts.calls)


def test_blocked_emits_event_and_backs_off():
    armies = [_army("imp1", [3305])]
    events = []
    status = []
    r = ArmyComposer(profile=_profile(TARGET), on_event=lambda k, d: events.append((k, d)),
                     status_sink=status.append)
    # 3305 locked (not in unlocked) and short -> infeasible
    assert r.applies(_state(unlocked=(3206,)), FakeActions(armies)) is False
    assert any(k == "composition_blocked" for k, _ in events)
    assert r._cooldown > 0
    # status persisted for the brain advice loop: blocked + issues
    assert status and status[-1]["blocked"] is True and status[-1]["issues"]


def test_status_active_false_when_no_target():
    status = []
    r = ArmyComposer(profile=_profile([]), status_sink=status.append)
    r.applies(_state(), FakeActions([_army("a", [3206] * 3)]))
    assert status[-1] == {"active": False}


def test_done_when_target_met():
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305, 3305, 3305])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    assert r.applies(_state(), FakeActions(armies)) is False   # nothing to do


def test_reserved_farm_group_not_pulled():
    p = _profile(TARGET)
    p.army["group"] = ["farm"]       # farm is the active group -> reserved
    armies = [_army("farm", [3305, 3305, 3305]), _army("tank", [3206, 3206, 3206]),
              _army("imp1", [3305]), _army("imp2", [3305, 3305, 3305])]
    r = ArmyComposer(profile=p)
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = FakeActions(armies)
    r.applies(_state(), acts)
    r.act(acts)
    assert all(c[1] != "farm" for c in acts.calls if c[0] == "move")


def test_done_clears_target_one_shot():
    """strike_target is a ONE-SHOT goal: once the group is assembled the composer
    clears it (in memory + via target_sink, which persists it to disk) and stands
    down — it must not keep re-activating and fighting occupy for the armies."""
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305, 3305, 3305]),
              _army("imp2", [3305, 3305, 3305])]
    prof = _profile(TARGET)
    sunk, events = [], []
    r = ArmyComposer(profile=prof, target_sink=lambda: sunk.append(1),
                     on_event=lambda k, d: events.append(k))
    r._strike_uids = ["tank", "imp1", "imp2"]
    assert r.applies(_state(), FakeActions(armies)) is False
    assert sunk == [1]
    assert prof.army["strike_target"] == []
    assert "composition_done" in events
    # next tick: no goal -> stands down, releases every lock, sink not called again
    assert r.applies(_state(), FakeActions(armies)) is False
    assert sunk == [1] and r.locked_uids == set()


class NamingActions(FakeActions):
    def rename_army(self, index, army_uid, name):
        self.calls.append(("rename", army_uid, name, index))


def test_done_names_the_group_in_target_order():
    """The names the player gave ('Đội 1'..'Đội 5') are applied once assembled."""
    target = [{"pawn_id": 3206, "armies": 1, "size": 3, "names": ["Đội 1"]},
              {"pawn_id": 3305, "armies": 2, "size": 3, "names": ["Đội 2", "Đội 3"]}]
    armies = [_army("tank", [3206] * 3), _army("imp1", [3305] * 3), _army("imp2", [3305] * 3)]
    r = ArmyComposer(profile=_profile(target))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = NamingActions(armies)
    assert r.applies(_state(), acts) is False
    assert [c[1:3] for c in acts.calls if c[0] == "rename"] == \
        [("tank", "Đội 1"), ("imp1", "Đội 2"), ("imp2", "Đội 3")]


def test_done_skips_armies_already_named_and_entries_without_names():
    target = [{"pawn_id": 3206, "armies": 1, "size": 3},
              {"pawn_id": 3305, "armies": 2, "size": 3, "names": ["Đội 2"]}]
    armies = [_army("tank", [3206] * 3), _army("imp1", [3305] * 3), _army("imp2", [3305] * 3)]
    armies[1]["name"] = "Đội 2"
    r = ArmyComposer(profile=_profile(target))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = NamingActions(armies)
    r.applies(_state(), acts)
    assert [c for c in acts.calls if c[0] == "rename"] == []


def test_cleared_goal_releases_armies_even_during_blocked_cooldown():
    """2026-09-25: clearing a blocked goal left 5 armies locked ~5 min (cooldown)."""
    r = ArmyComposer(profile=_profile(TARGET))
    r.locked_uids = {"a", "b"}
    r._cooldown = 60
    r.profile.army["strike_target"] = []
    assert r.applies(_state(), FakeActions([])) is False
    assert r.locked_uids == set() and r._cooldown == 0


def test_assigned_armies_are_named_at_once_while_the_group_is_still_assembling():
    """2026-09-25: armies kept 'D2'/'D1' until the whole group was done; 2026-10-14 the player
    wants the names FIRST (even for armies still short of pawns): the first sign that the
    command is being worked on."""
    target = [{"pawn_id": 3206, "armies": 1, "size": 3, "names": ["Đội 1"]},
              {"pawn_id": 3305, "armies": 2, "size": 3, "names": ["Đội 2", "Đội 3"]}]
    armies = [_army("tank", [3206]), _army("imp1", [3305] * 3), _army("imp2", [3305] * 3)]
    r = ArmyComposer(profile=_profile(target))
    r._strike_uids = ["tank", "imp1", "imp2"]
    acts = NamingActions(armies)
    r.applies(_state(), acts)
    renamed = [c[1:3] for c in acts.calls if c[0] == "rename"]
    assert ("imp1", "Đội 2") in renamed and ("imp2", "Đội 3") in renamed
    assert ("tank", "Đội 1") in renamed                  # incomplete too: named right away


def test_failed_rename_backs_off_instead_of_retrying_every_tick():
    class Busy(NamingActions):
        def rename_army(self, index, army_uid, name):
            self.calls.append(("rename", army_uid, name, index))
            raise RuntimeError("ecode.500036")
    target = [{"pawn_id": 3305, "armies": 1, "size": 3, "names": ["Đội 2"]},
              {"pawn_id": 3206, "armies": 1, "size": 3}]
    armies = [_army("imp1", [3305] * 3), _army("tank", [3206])]
    r = ArmyComposer(profile=_profile(target), rename_retry_ticks=3)
    r._strike_uids = ["imp1", "tank"]
    acts = Busy(armies)
    for _ in range(3):
        r._cooldown = 0
        r.applies(_state(), acts)
    assert sum(1 for c in acts.calls if c[0] == "rename") == 1


def test_group_names_are_stable_when_the_assignment_order_changes():
    """2026-09-25 11:53: the planner's order changed and 'Đội 4' became 'Đội 5' while
    'Đội 2'/'Đội 3' were re-assigned (ecode 500061). A name the group already gave an
    army sticks; only armies without a group name get the free ones."""
    target = [{"pawn_id": 3305, "armies": 3, "size": 3, "names": ["Đội 2", "Đội 3", "Đội 4"]}]
    armies = [_army("new", [3305] * 3), _army("a", [3305] * 3), _army("b", [3305] * 3)]
    armies[1]["name"], armies[2]["name"] = "Đội 2", "Đội 4"
    r = ArmyComposer(profile=_profile(target))
    acts = NamingActions(armies)
    r._name_group(acts, target, [{"uid": "new", "pawn_id": 3305}, {"uid": "a", "pawn_id": 3305},
                                 {"uid": "b", "pawn_id": 3305}], {x["uid"]: x for x in armies})
    assert [c[1:3] for c in acts.calls if c[0] == "rename"] == [("new", "Đội 3")]


def test_rally_skips_armies_in_battle_and_the_batch_continues():
    """500036 (in battle) on a rally aborted the whole batch ~every minute (26x)."""
    target = [{"pawn_id": 3305, "armies": 1, "size": 3}]
    far = _army("far", [3305], index=999)
    far["state"] = 2                                   # fighting
    r = ArmyComposer(profile=_profile(target))
    r._city = CITY
    r._plan = {"actions": [{"op": "rally", "uids": ["far"], "to": CITY},
                           {"op": "move_pawn", "from": "d", "pawn": "p", "to": "far"}]}
    acts = NamingActions([far])
    r.act(acts)
    assert not any(c[0] == "rally" for c in acts.calls)
    assert any(c[0] == "move" for c in acts.calls)


def test_strike_armies_are_restored_after_a_restart():
    r = ArmyComposer(profile=_profile(TARGET))
    r.restore_strike(["tank", "imp1"])
    assert r._strike_uids == ["tank", "imp1"]
    r.restore_strike(["other"])            # only once: a live assignment wins
    assert r._strike_uids == ["tank", "imp1"]


# ---- issue #83: pawns per army follow the main city level ----------------------
def _capped_state(cap_lv=4, unlocked=(3202,)):
    from nta_agent.state.schema import Building
    st = _state(unlocked)
    st.builds = [Building(index=CITY, id=2001, lv=cap_lv, uid="m")]
    return st


class _Cfg:
    def table(self, name):
        return {2001004: {"effects": "11,4|63,5"}, 2001005: {"effects": "11,4|63,7"}} \
            if name == "buildAttr" else {}


def test_target_bigger_than_the_cap_waits_instead_of_looping(monkeypatch):
    # live: size 9, main city lv4 -> cap 5; D1 held 5 and every tick drilled into it
    # (ecode.500019, swallowed), kept D1 locked and starved Recruit/Occupy for 3 h
    from nta_agent.execution import caps
    monkeypatch.setattr(caps, "pawn_cap_at", lambda cfg, lv: {4: 5, 5: 7}.get(lv, 9))
    events = []
    target = [{"pawn_id": 3202, "armies": 1, "size": 9}]
    prof = _profile(target)
    r = ArmyComposer(profile=prof, on_event=lambda k, d: events.append((k, d)))
    r._strike_uids = ["D1"]
    acts = FakeActions([_army("D1", [3202] * 5)])
    assert r.applies(_capped_state(), acts) is False       # nothing to do at this cap
    assert r.locked_uids == set()                          # D1 released for occupy/recruit
    assert acts.calls == []
    assert prof.army["strike_target"] == target            # the goal is kept (grows later)
    assert any(k == "composition_capped" for k, _ in events)


def test_recruit_army_full_is_reported_and_backs_off():
    from nta_agent.io.api.client import ApiError

    class Full(FakeActions):
        def drill_pawn(self, *a, **k):
            raise ApiError("game/HD_DrillPawn: ecode.500019")
    events = []
    r = ArmyComposer(profile=_profile([{"pawn_id": 3202, "armies": 1, "size": 3}]),
                     on_event=lambda k, d: events.append((k, d)))
    r._strike_uids = ["D1"]
    acts = Full([_army("D1", [3202] * 2)])
    assert r.applies(_state((3202,)), acts) is True
    r.act(acts)
    assert r._cooldown > 0 and any(k == "composition_error" for k, _ in events)


# ---- 2026-10-01: a strike target nobody can afford froze the whole agent --------------
def _poor_state(cereal, production=114):
    from types import SimpleNamespace as NS
    st = _state((3201,))
    st.resources = NS(cereal=cereal, timber=900, stone=900, iron=0, gold=0)
    st.production = {"cereal": production}
    return st


class _PriceCfg:
    def pawn_recruit_cost(self, pawn_id):
        return {"cereal": 216}


def _composer(events):
    target = [{"pawn_id": 3201, "armies": 1, "size": 9}]
    r = ArmyComposer(profile=_profile(target), config=_PriceCfg(),
                     pawn_cost_source=lambda: {3201: 294},
                     on_event=lambda k, d: events.append((k, d)))
    r._strike_uids = ["A"]
    return r


def test_unaffordable_recruit_releases_the_armies_but_keeps_recruit_standing_down():
    events = []
    r = _composer(events)
    acts = FakeActions([_army("A", [3201] * 7)])
    # price this match 294 > cereal 275: nothing to recruit now, don't ask the server
    assert r.applies(_poor_state(275), acts) is False
    assert acts.calls == []
    assert r.locked_uids == {"A"}            # Recruit & co. still leave its cereal alone
    assert r.busy_uids == set()              # ...but OccupyCell may farm with the army meanwhile
    kinds = [k for k, _ in events]
    assert "composition_waiting" in kinds
    assert r.status_extra["waiting"]["need"] == 294 and r.status_extra["waiting"]["have"] == 275


def test_affordable_recruit_locks_the_armies_again():
    r = _composer([])
    acts = FakeActions([_army("A", [3201] * 7)])
    assert r.applies(_poor_state(275), acts) is False and r.busy_uids == set()
    r._cooldown = 0
    assert r.applies(_poor_state(400), acts) is True        # now 400 >= 294
    assert r.busy_uids == {"A"} == r.locked_uids


def test_no_rally_while_waiting_for_cereal_farming_armies_stay_out():
    # live 2026-10-01: Đội 1 went out to occupy; the composer (plan = rally only, the
    # recruit step comes after it) called it home each time it was idle -> ping-pong
    r = _composer([])
    away = _army("A", [3201] * 7, index=555)             # out on the map, idle after a win
    acts = FakeActions([away])
    assert r.applies(_poor_state(12), acts) is False
    assert acts.calls == [] and r.busy_uids == set()     # no rally, armies stay free
    r._cooldown = 0
    assert r.applies(_poor_state(400), acts) is True     # affordable -> it calls them home
    r.act(acts)
    assert acts.calls and acts.calls[0][0] == "rally"


def test_free_progress_still_happens_while_broke():
    # pulling existing pawns costs no cereal: only rally/recruit-only plans wait
    r = _composer([])
    donors = _army("D", [3201, 3201, 3201])
    short = _army("A", [3201] * 2)
    acts = FakeActions([short, donors])
    r.applies(_poor_state(12), acts)
    assert r.status_extra.get("waiting") is None          # a move_pawn op exists


def test_composer_never_pulls_pawns_from_or_picks_an_army_another_owner_holds():
    # the chat's pawn moves outrank the composer: its donor army is left alone
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305]),
              _army("imp2", [3305, 3305, 3305]), _army("donor", [3305, 3305, 3305], index=250)]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    r.excluded_source = lambda: {"donor"}
    acts = FakeActions(armies)
    r.applies(_state(), acts)
    r.act(acts)
    assert not any("donor" in str(c) for c in acts.calls)


def test_composer_tells_how_much_cereal_its_next_recruit_needs():
    armies = [_army("tank", [3206, 3206, 3206]), _army("imp1", [3305]),
              _army("imp2", [3305, 3305, 3305])]
    r = ArmyComposer(profile=_profile(TARGET))
    r._strike_uids = ["tank", "imp1", "imp2"]
    r.pawn_cost_source = lambda: {3305: 300}
    st = _state()
    st.resources = SimpleNamespace(cereal=10_000)
    r.applies(st, FakeActions(armies))
    assert r.cereal_need > 0                      # the recruit is affordable, but still its cereal
    r._strike_uids, r.locked_uids = [], set()
    r.profile.army["strike_target"] = []
    r.applies(st, FakeActions(armies))
    assert r.cereal_need == 0                     # no goal -> nothing held back for it


# ---- 2026-10-03: the lock only covers strike armies still short of their size. With the
# existing armies all complete and the composer WAITING for cereal to recruit into a NEW
# army, nothing was locked -> the generic Recruit spent that cereal on lone pawns that
# became stray 'D1'/'D2' armies. The composer also says it is still assembling.
def test_assembling_is_true_while_it_waits_even_if_no_army_is_locked():
    target = [{"pawn_id": 3201, "armies": 2, "size": 9}]
    r = ArmyComposer(profile=_profile(target), config=_PriceCfg(),
                     pawn_cost_source=lambda: {3201: 294})
    acts = FakeActions([_army("A", [3201] * 9)])       # one army done, the 2nd must be recruited
    assert r.applies(_poor_state(12), acts) is False
    assert r.locked_uids == set() and r.status_extra.get("waiting")
    assert r.assembling is True


def test_assembling_is_false_without_a_goal_and_once_done():
    r = ArmyComposer(profile=_profile([]))
    r.assembling = True
    r.applies(_state(), FakeActions([]))
    assert r.assembling is False
    target = [{"pawn_id": 3201, "armies": 1, "size": 3}]
    r2 = ArmyComposer(profile=_profile(target))
    r2.applies(_state((3201,)), FakeActions([_army("A", [3201] * 3)]))
    assert r2.assembling is False                       # goal met -> cleared


def test_a_fresh_composer_already_counts_a_goal_as_assembling():
    # Recruit runs BEFORE the composer in a tick: on the first tick after a restart the
    # composer has not judged anything yet, but the goal exists -> Recruit must stand down
    r = ArmyComposer(profile=_profile([{"pawn_id": 3201, "armies": 1, "size": 9}]))
    assert r.assembling is True
    assert ArmyComposer(profile=_profile([])).assembling is False


def test_an_army_without_a_single_pawn_of_its_rows_type_keeps_its_name():
    # 2026-10-14: a lone Đao Khiên standing in for a Cường Nỏ row was renamed 'Đội 3' — it only
    # holds the place until its first Cường Nỏ arrives; the name comes with the right pawn
    target = [{"pawn_id": 3206, "armies": 1, "size": 3, "names": ["Đội 1"]},
              {"pawn_id": 3305, "armies": 2, "size": 3, "names": ["Đội 2", "Đội 3"]}]
    armies = [_army("tank", [3206] * 3), _army("imp1", [3305] * 2), _army("stray", [3206])]
    r = ArmyComposer(profile=_profile(target))
    r._strike_uids = ["tank", "imp1", "stray"]
    acts = NamingActions(armies)
    r.applies(_state(), acts)
    renamed = {c[1]: c[2] for c in acts.calls if c[0] == "rename"}
    assert renamed.get("tank") == "Đội 1" and renamed.get("imp1") == "Đội 2"
    assert "stray" not in renamed                      # no Cường Nỏ in it yet
    armies[2]["pawns"].append({"uid": "s9", "id": 3305, "lv": 1})   # its first Cường Nỏ arrives
    acts.calls.clear()
    r.applies(_state(), acts)
    assert {c[1]: c[2] for c in acts.calls if c[0] == "rename"}.get("stray") == "Đội 3"


def test_army_count_cap_is_reported_not_retried_silently():
    """Live 2026-12-11: 8/8 armies (main city lv12); drilling into a NEW army answered
    ecode.500054 every tick and the composer skipped it in silence — the player saw
    nothing at all. It is now a blocked goal that says why and what to do."""
    from nta_agent.io.api.client import ApiError

    class Full(FakeActions):
        def drill_pawn(self, *a, **k):
            raise ApiError("game/HD_DrillPawn: ecode.500054")
    events, status = [], []
    r = ArmyComposer(profile=_profile([{"pawn_id": 3202, "armies": 1, "size": 3}]),
                     on_event=lambda k, d: events.append((k, d)), status_sink=status.append)
    r._city, r._main_lv = CITY, 12
    r._plan = {"actions": [{"op": "recruit", "pawn_id": 3202, "army": None, "count": 3}]}
    acts = Full([_army(f"a{i}", [3101]) for i in range(8)])
    r.act(acts)
    assert r._cooldown > 0
    (_, d), = [e for e in events if e[0] == "composition_blocked"]
    assert "8 đội" in d["issues"][0] and "lv12" in d["issues"][0]
    assert status[-1]["blocked"] is True


def test_a_dead_pawn_is_waited_for_and_its_army_keeps_farming():
    target = [{"pawn_id": 3305, "armies": 2, "size": 3}]
    armies = [_army("a", [3305] * 2, index=555), _army("b", [3305] * 3)]
    st = _state()
    st.raw["player"]["injuryPawns"] = [{"uid": "dead1", "id": 3305, "lv": 3}]
    prof, act, status = _profile(target), FakeActions(armies), []
    r = ArmyComposer(profile=prof, origin_source={"dead1": "a"}.get, status_sink=status.append)
    assert r.applies(st, act) is False
    assert act.calls == [] and r.locked_uids == set() and r.assembling is False
    assert "hồi sinh" in status[-1]["issues"][0]
    # the server says that pawn is gone, or the player switched reviving off: recruit after all
    r = ArmyComposer(profile=prof, origin_source={"dead1": "a"}.get, gone_source=lambda: ["dead1"])
    assert r.applies(st, act) is True
    prof.revive = {"enabled": False}
    assert ArmyComposer(profile=prof, origin_source={"dead1": "a"}.get).applies(st, act) is True
