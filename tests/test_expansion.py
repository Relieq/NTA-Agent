from nta_agent.execution.expansion import owned_neighbors, sort_key

W = 600


def test_owned_neighbors_counts_4dir():
    c = 100 * W + 100
    owned = {c - 1, c + 1, c - W}  # left, right, up owned; down not
    assert owned_neighbors(c, owned, W) == 3
    assert owned_neighbors(c, set(), W) == 0



def test_octopus_prefers_high_value_then_loss():
    rich = sort_key("octopus", owned_neighbors=3, land_value=50, loss_percent=40)
    poor = sort_key("octopus", owned_neighbors=1, land_value=5, loss_percent=0)
    assert rich < poor  # richer land wins even if harder / more exposed


def test_hybrid_value_then_exposure_then_loss():
    a = sort_key("hybrid", owned_neighbors=2, land_value=50, loss_percent=10)
    b = sort_key("hybrid", owned_neighbors=1, land_value=50, loss_percent=10)
    assert b < a  # same value -> fewer owned neighbours wins


def test_unknown_mode_falls_back_to_loss():
    assert sort_key("none", owned_neighbors=9, land_value=0, loss_percent=5) == (5,)


def test_a_profile_that_still_says_spiral_becomes_octopus(tmp_path):
    from nta_agent.execution.profile import load_profile
    p = tmp_path / "profile.json"
    p.write_text('{"occupy": {"expansion": "spiral", "max_loss": 3}}', encoding="utf-8")
    occ = load_profile(p).occupy
    assert occ["expansion"] == "octopus" and occ["max_loss"] == 3
