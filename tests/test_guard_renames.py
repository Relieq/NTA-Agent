from nta_agent.brain.guard import sanitize_renames

VALID = {"a1", "a2", "a3"}


def test_keeps_valid_renames():
    out = sanitize_renames({"army_renames": [{"uid": "a1", "name": "Đội 1"},
                                             {"uid": "a2", "name": "Đội 2"}]}, VALID)
    assert out == [{"uid": "a1", "name": "Đội 1"}, {"uid": "a2", "name": "Đội 2"}]


def test_drops_unknown_uid():
    out = sanitize_renames({"army_renames": [{"uid": "ghost", "name": "X"},
                                             {"uid": "a1", "name": "OK"}]}, VALID)
    assert out == [{"uid": "a1", "name": "OK"}]


def test_drops_bad_names():
    out = sanitize_renames({"army_renames": [
        {"uid": "a1", "name": "x" * 13},   # too long
        {"uid": "a2", "name": "  "},       # empty
        {"uid": "a3", "name": "a\nb"},     # newline
    ]}, VALID)
    assert out == []


def test_non_list_returns_empty():
    assert sanitize_renames({}, VALID) == []
    assert sanitize_renames({"army_renames": "nope"}, VALID) == []


def test_trims_name_and_dedups_uid_last_wins():
    out = sanitize_renames({"army_renames": [{"uid": "a1", "name": " D1 "},
                                             {"uid": "a1", "name": "D1b"}]}, VALID)
    assert out == [{"uid": "a1", "name": "D1b"}]   # last wins, trimmed


def test_drops_rename_when_claimed_pawn_mismatches_dominant():
    dom = {"a1": "3206", "a2": "3305", "a3": "3101"}
    out = sanitize_renames({"army_renames": [
        {"uid": "a1", "name": "Đội 1", "pawn": 3206},   # matches -> keep
        {"uid": "a3", "name": "Đội 2", "pawn": 3305},   # a3 is 3101, claims IMP -> drop
    ]}, {"a1", "a2", "a3"}, dom)
    assert out == [{"uid": "a1", "name": "Đội 1"}]


def test_pawn_check_skipped_without_dominant_map():
    out = sanitize_renames({"army_renames": [{"uid": "a1", "name": "X", "pawn": 3305}]},
                           {"a1"})   # no dominant map -> no verification
    assert out == [{"uid": "a1", "name": "X"}]


# --- explicit renames the player spelled out: parsed, not guessed by the LLM ----------- #
from nta_agent.brain.guard import explicit_renames

ARMIES = [{"uid": u, "name": n} for u, n in (
    ("u5", "Đội 5"), ("u3", "Đội 3"), ("d2", "D2"), ("d4", "D4"), ("d1", "D1"),
    ("d3", "D3"), ("u4", "Đội 4"), ("u2", "Đội 2"))]
CHAIN = [{"uid": "u2", "name": "Đội 3"}, {"uid": "u3", "name": "Đội 4"},
         {"uid": "u4", "name": "Đội 5"}, {"uid": "u5", "name": "Đội 6"}]


def test_explicit_pairs_with_arrows():
    # the player's exact sentence (2026-12-11): the LLM picked D3 for 'Đội 4'
    msg = "Đổi tên các đội như sau: Đội 2 -> Đội 3, Đội 3 -> Đội 4, Đội 4 -> Đội 5, Đội 5 -> Đội 6"
    assert explicit_renames(msg, ARMIES) == CHAIN


def test_explicit_range():
    # the LLM picked D2 for 'Đội 4' here
    assert explicit_renames("Đổi tên các đội từ Đội 2-5 thành Đội 3-6 giúp tôi", ARMIES) == CHAIN
    assert explicit_renames("đổi tên 4 đội Đội 2-5 thành Đội 3-6 giúp tôi", ARMIES) == CHAIN


def test_explicit_pairs_with_thanh_and_va():
    out = explicit_renames("đổi tên D1 thành Tank A và D3 thành Cung B", ARMIES)
    assert out == [{"uid": "d1", "name": "Tank A"}, {"uid": "d3", "name": "Cung B"}]


def test_not_explicit_when_a_source_is_not_an_army_name():
    # a description, not a name: leave it to the LLM (+ the ambiguity guard)
    assert explicit_renames("đổi tên đội rìu khiên thành Tank", ARMIES) is None
    assert explicit_renames("Đội 7 -> Đội 8", ARMIES) is None
    assert explicit_renames("Đội 2-9 thành Đội 3-10", ARMIES) is None   # 6..9 don't exist
    assert explicit_renames("dồn lính cho Đội 2", ARMIES) is None


def test_missing_spelled_source_is_reported():
    """'Đội 2' no longer exists (the composer renamed it to its goal name 'Đội 1'):
    report that name instead of falling back to a generic 'which army?'."""
    armies = [a for a in ARMIES if a["name"] != "Đội 2"]
    lost: list = []
    assert explicit_renames("Đổi tên các đội từ Đội 2-5 thành Đội 3-6 giúp tôi", armies, lost) is None
    assert lost == ["Đội 2"]
    lost = []
    assert explicit_renames("Đội 2 -> Đội 3, Đội 3 -> Đội 4", armies, lost) is None
    assert lost == ["Đội 2"]
    lost = []
    assert explicit_renames("đổi tên đội rìu khiên thành Tank", armies, lost) is None
    assert lost == []                      # a description, not a missing name
