"""Config parsing + loader (uses the extracted tables when present)."""

import pytest

from nta_agent.data.config import GameConfig, parse_cost, parse_effects


def test_parse_cost():
    assert parse_cost("2,0,178|3,0,178") == {"timber": 178, "stone": 178}
    assert parse_cost("1,0,113") == {"cereal": 113}
    assert parse_cost("") == {}


def test_parse_effects():
    assert parse_effects("11,2|63,3") == [(11, 2), (63, 3)]
    assert parse_effects("") == []


_HAS_CONFIG = (GameConfig().config_dir / "buildAttr.json").exists()


@pytest.mark.skipif(not _HAS_CONFIG, reason="config tables not extracted")
def test_build_upgrade_is_priced_by_the_level_it_leaves():
    gc = GameConfig.load()
    up = gc.build_upgrade(2001, 2)
    assert up.cost == {"timber": 178, "stone": 178}   # row 2001001
    assert (63, 5) in up.effects                      # what level 2 itself gives
    # live build queues 2026-12: main hall -> 16 took 8660 s, barracks -> 10 took 1800 s
    assert gc.build_upgrade(2001, 16).time == 8660
    assert gc.build_upgrade(2004, 10).time == 1800
    assert gc.build_upgrade(2016, 1).cost == {"timber": 154, "stone": 126}   # a new one: row 0
    assert gc.build_upgrade(2001, 20).cost and gc.build_upgrade(2001, 21) is None


@pytest.mark.skipif(not _HAS_CONFIG, reason="config tables not extracted")
def test_pawn_recruit_cost():
    gc = GameConfig.load()
    cost = gc.pawn_recruit_cost(3101)
    assert cost == {"cereal": 113}


def test_table_mixed_int_and_str_keys(tmp_path):
    """Numeric tables key by int id; text tables keep string ids like name_3101."""
    import json
    (tmp_path / "pawnAttr.json").write_text(json.dumps([{"id": 3101001, "hp": 135}]), encoding="utf-8")
    (tmp_path / "pawnText.json").write_text(json.dumps([{"id": "name_3101", "vi": "Lính"}]), encoding="utf-8")
    cfg = GameConfig(config_dir=tmp_path)
    assert cfg.table("pawnAttr")[3101001]["hp"] == 135          # int-keyed
    assert cfg.table("pawnText")["name_3101"]["vi"] == "Lính"    # str-keyed (no crash)
