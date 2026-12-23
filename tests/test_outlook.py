"""outlook: the rich land our territory can still grow into, and the way there."""
from nta_agent.execution.outlook import look_ahead
from nta_agent.execution.worldmap import WorldMap

W = 600
LAND = [{"id": 1, "type": 3, "lv": 1, "occupy": 1, "cereal": 3},
        {"id": 3, "type": 4, "lv": 3, "occupy": 1, "timber": 7},
        {"id": 9, "type": 1, "lv": 0, "occupy": 0}]


def i(x, y):
    return y * W + x


def world(walls=(), rich=()):
    cells = [9] * (W * 30)
    for x in range(30):
        for y in range(8, 13):
            cells[i(x, y)] = 1
    for c in rich:
        cells[c] = 3
    for c in walls:
        cells[c] = 9
    w = WorldMap({"m": cells}, LAND)
    w.detect([i(5, 10)])
    return w


def test_rich_cells_within_the_layers_and_steps_to_them():
    o = look_ahead({i(5, 10)}, (), world(rich=[i(9, 10), i(20, 10)]))
    assert o.rich == {i(9, 10): (3, 7.0)}              # 4 layers out; the other is 15 away
    assert o.steps[i(9, 10)] == 0 and o.steps[i(6, 10)] == 3
    assert o.steps[i(4, 10)] == 7                      # around our own cell, not through it


def test_other_players_and_mountains_are_in_the_way():
    wall = [i(7, y) for y in range(8, 13)]
    assert look_ahead({i(5, 10)}, (), world(walls=wall, rich=[i(9, 10)])).rich == {}
    assert look_ahead({i(5, 10)}, wall, world(rich=[i(9, 10)])).rich == {}


def test_the_map_edge_does_not_wrap():
    o = look_ahead({i(0, 10)}, (), world(), layers=1)
    assert set(o.steps) == set() and o.rich == {}
    assert i(599, 9) not in look_ahead({i(0, 10)}, (), world(rich=[i(599, 9)])).rich
