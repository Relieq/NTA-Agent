"""fort_value: a fort is worth its slot where it opens a direction with rich land."""
import inspect

from nta_agent.execution.fort_value import SPACING, advise, side

W = 600


def i(x, y):
    return y * W + x


MAIN = i(300, 300)
STRIP = [i(x, 300) for x in range(260, 341)]
EAST = {i(345, 300 + k): (3, 7.0) for k in range(3)}
WEST = {i(255, 300 + k): (3, 7.0) for k in range(4)}


def test_side_has_north_up():
    assert side(MAIN, i(300, 330)) == "Bắc" and side(MAIN, i(300, 270)) == "Nam"
    assert side(MAIN, i(340, 300)) == "Đông" and side(MAIN, i(270, 271)) == "Tây Nam"


def test_one_site_per_direction_best_first():
    sites = advise(MAIN, STRIP, [], EAST | WEST)["sites"]
    assert [s["side"] for s in sites] == ["Tây", "Đông"]
    assert [len(s["rich"]) for s in sites] == [4, 3] and sites[0]["levels"] == {"3": 4}


def test_no_rich_land_no_fort():
    assert advise(MAIN, STRIP, [], {})["sites"] == []
    two = dict(list(EAST.items())[:2])
    a = advise(MAIN, STRIP, [], two)
    assert a["sites"] == [] and a["serves"][i(340, 300)] == 2      # still told to the player


def test_a_direction_with_a_fort_near_its_rich_land_needs_no_other():
    assert [s["side"] for s in advise(MAIN, STRIP, [i(338, 300)], EAST | WEST)["sites"]] == ["Tây"]


def test_spacing_from_city_and_forts():
    fort = i(320, 300)
    for s in advise(MAIN, STRIP, [fort], EAST | WEST)["sites"]:
        assert s["gap"] >= SPACING and abs(s["x"] - 320) + abs(s["y"] - 300) >= SPACING


def test_richer_land_goes_first():
    rich = {i(345, 300 + k): (5, 14.0) for k in range(3)} | {i(255, 300 + k): (3, 7.0) for k in range(3)}
    assert advise(MAIN, STRIP, [], rich)["sites"][0]["side"] == "Đông"


def test_never_beside_an_enemy():
    s = advise(MAIN, STRIP, [], EAST, enemy=[i(342, 300)])["sites"][0]
    assert abs(s["x"] - 342) + abs(s["y"] - 300) >= 4


def test_slots():
    assert advise(MAIN, STRIP, [], EAST | WEST, slots=0)["sites"] == []
    assert len(advise(MAIN, STRIP, [], EAST | WEST, slots=1)["sites"]) == 1


def test_where_we_fought_is_no_argument():
    # it would send every fort to the side that already has one (user 2026-12-23)
    assert "fights" not in inspect.signature(advise).parameters
