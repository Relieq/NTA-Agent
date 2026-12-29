"""RescueService: tracks origins, and hands 'rescued pawn -> its army' to the pawn-move queue."""
from types import SimpleNamespace

from nta_agent.execution.injury import NEW_ARMY_NAME
from nta_agent.runtime.pawn_move_queue import PawnMoveQueue
from nta_agent.runtime.rescue_service import RescueService

W = 600
CITY = 100 * W + 100
FIELD = 110 * W + 100


def A(uid, name, index=CITY, n=9, pid=3305):
    return {"uid": uid, "name": name, "index": index, "state": 0,
            "pawns": [{"uid": f"{uid}-{k}", "id": pid, "lv": 2} for k in range(n)]}


class Acts:
    def __init__(self, armies):
        self.armies = armies

    def get_player_armys(self):
        return self.armies


def _state(injured=()):
    return SimpleNamespace(main_city_index=CITY,
                           raw={"player": {"injuryPawns": [{"uid": u} for u in injured]}})


def _svc(tmp_path, armies, **kw):
    from nta_agent.execution.rescue import OriginBook
    q = PawnMoveQueue(tmp_path / "q.json")
    events = []
    s = RescueService(Acts(armies), q, OriginBook(tmp_path / "o.json"),
                      profile=SimpleNamespace(army={"group": ["H"], "presets": {}, "active": ""}),
                      territory_source=lambda: ({FIELD, CITY, FIELD + 1}, []),
                      on_event=lambda k, d: events.append((k, d)), every=1, **kw)
    return s, q, events


def _rescued(armies):
    r = A("R", NEW_ARMY_NAME, n=0)
    r["pawns"] = [{"uid": "H-0", "id": 3305, "lv": 2}]
    return armies + [r]


def test_a_rescued_pawn_is_sent_home_with_a_gather_job(tmp_path):
    home = A("H", "Đội 2", index=FIELD, n=8)
    s, q, ev = _svc(tmp_path, [home])
    s.tick(_state())                                    # the pawn is alive in H: origin recorded
    home["pawns"].pop(0)                                # it dies ...
    s.tick(_state(injured=["H-0"]))
    s.actions.armies = _rescued([home])                 # ... and is revived into the rescue army
    s.tick(_state())
    job = next(iter(q.pending().values()))
    assert (job["op"], job["from"], job["to"], job["pawn_uids"]) == ("move", "R", "H", ["H-0"])
    assert job["gather"] is True and job["meet"] == FIELD     # the rescue walks to the home army
    assert {"R", "H"} <= q.army_uids()
    assert s.rescue_uids() == {"R"}
    assert any(k == "rescue_return" for k, _ in ev)


def test_no_second_job_while_the_first_is_pending(tmp_path):
    home = A("H", "Đội 2", index=FIELD, n=8)
    s, q, _ = _svc(tmp_path, [home])
    s.tick(_state())
    s.actions.armies = _rescued([home])
    s.tick(_state())
    s.tick(_state())
    assert len(q.pending()) == 1


def test_same_cell_means_no_gather(tmp_path):
    home = A("H", "Đội 2", index=CITY, n=8)
    s, q, _ = _svc(tmp_path, [home])
    s.tick(_state())
    s.actions.armies = _rescued([home])
    s.tick(_state())
    job = next(iter(q.pending().values()))
    assert job["gather"] is False and job["meet"] is None


def test_the_slot_stays_reserved_while_the_pawn_is_dead_or_waiting(tmp_path):
    home = A("H", "Đội 2", index=FIELD, n=8)
    s, _q, _ = _svc(tmp_path, [home])
    s.tick(_state())
    home["pawns"].pop(0)
    s.tick(_state(injured=["H-0"]))
    assert s.vacancy_uids() == {"H"}                    # dead in the infirmary: no recruit takes the slot
    s.actions.armies = _rescued([home])
    s.tick(_state())
    assert "H" in s.vacancy_uids()


def test_a_home_army_off_our_land_meets_the_rescue_at_the_main_city(tmp_path):
    home = A("H", "Đội 2", index=FIELD + 50, n=8)       # standing where no owned cell is near
    s, q, _ = _svc(tmp_path, [home])
    s.territory_source = lambda: (set(), [])
    s.tick(_state())
    s.actions.armies = _rescued([home])
    s.tick(_state())
    job = next(iter(q.pending().values()))
    assert job["gather"] is True and job["meet"] == CITY


def test_the_job_is_queued_even_while_the_home_army_is_fighting(tmp_path):
    """Farm armies are almost never idle on the same tick as the rescue army: waiting for that
    would never bring the pawn home. The queue holds both armies and acts when they are idle."""
    home = A("H", "Đội 2", index=FIELD, n=8)
    s, q, _ = _svc(tmp_path, [home])
    s.tick(_state())
    home["state"] = 2                                   # fighting
    s.actions.armies = _rescued([home])
    s.tick(_state())
    assert len(q.pending()) == 1


def test_the_slot_stays_reserved_while_the_pawn_is_being_revived_in_the_rescue_army(tmp_path):
    # live 2026-12-21: a pawn curing into "Cứu Hộ" sits in its curingPawns — neither dead nor
    # in an army's pawns — and its home army's slot was refilled by recruit meanwhile
    home = A("H", "Đội 2", index=FIELD, n=8)
    s, _q, _ = _svc(tmp_path, [home])
    s.tick(_state())
    home["pawns"].pop(0)
    r = A("R", NEW_ARMY_NAME, n=0)
    r["curingPawns"] = [{"uid": "H-0", "id": 3305, "lv": 2}]
    s.actions.armies = [home, r]
    s.tick(_state())
    assert "H" in s.vacancy_uids()


def test_a_pawn_whose_home_is_full_keeps_a_slot_in_a_group_army_of_its_type(tmp_path):
    # its home army was refilled: the group army missing that troop type must not be topped up
    # by recruit — the rescued pawn goes there instead
    home = A("H", "Đội 2", index=FIELD, n=9)
    other = A("O", "Đội 3", index=FIELD, n=8)
    s, _q, _ = _svc(tmp_path, [home, other])
    s.profile.army["group"] = ["H", "O"]
    s.tick(_state())
    s.book.set("X-1", "H")
    r = A("R", NEW_ARMY_NAME, n=0)
    r["pawns"] = [{"uid": "X-1", "id": 3305, "lv": 2}]
    s.actions.armies = [home, other, r]
    s.tick(_state())
    assert "O" in s.vacancy_uids()


def test_a_pawn_that_just_died_holds_its_slot_before_the_service_ran(tmp_path):
    """First tick after a restart / between two refreshes: Recruit asks before the service has
    looked, and used to fill the slot (2026-12-29)."""
    svc = _svc(tmp_path, [A("home", "Đội 1", n=8)])[0]
    svc.book.set("dead1", "home")
    svc.actions._state = _state(["dead1"])
    assert svc.vacancy_uids() == {"home"}


def test_coming_back_counts_dead_curing_and_rescued_pawns_once():
    from nta_agent.execution.rescue import coming_back
    home = {**A("home", "Đội 1", n=5), "curingPawns": [{"uid": "c", "id": 3305}]}
    resc = {**A("r", NEW_ARMY_NAME, n=0), "pawns": [{"uid": "x", "id": 3305}],
            "curingPawns": [{"uid": "y", "id": 3206}]}
    origin = {"x": "home", "y": "gone", "d": "home"}.get
    by_army, homeless = coming_back([home, resc], [{"uid": "d", "id": 3305}, {"uid": "x", "id": 3305}],
                                    origin)
    assert by_army == {"home": {3305: 3}} and homeless == {3206: 1}
