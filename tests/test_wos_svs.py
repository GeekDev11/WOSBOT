"""Tests for the optional Frosty SvS API response models."""
import pytest

from cogs.wos_svs import parse_matchup, parse_scores, show_score


def test_matchup():
    item = parse_matchup({
        "ok": True, "season": 22, "stage": "armament", "bye": False,
        "state": {"kid": 1}, "opponent": {"kid": 39},
    })
    assert item == {"season": 22, "stage": "armament", "bye": False, "state": 1, "opponent": 39}


def test_bye():
    item = parse_matchup({"ok": True, "state": {"kid": 12}, "opponent": None, "bye": True})
    assert item["bye"] and item["opponent"] is None


def test_scores():
    result = parse_scores({"ok": True, "state": 1, "opponent": 39,
        "score": 166483680, "opponent_score": 60111200,
        "days": [{"day": 1, "name": "I", "status": "In Progress", "state_score": 100}],
    })
    assert result["days"][0]["status"] == "In Progress"
    assert show_score(result["score"]) == "166,483,680"


@pytest.mark.parametrize("input", [{}, None, {"ok": False}, {"days": {}}])
def test_invalid_scores_are_rejected(input):
    with pytest.raises(ValueError):
        parse_scores(input)


@pytest.mark.parametrize("input", [{}, None, {"ok": False}, {"state": None}])
def test_invalid_matchups_are_rejected(input):
    with pytest.raises(ValueError):
        parse_matchup(input)



def test_upcoming_days_not_scored():
    from cogs.state_comparison_cards import svs_rows
    rows = svs_rows({"score": 100, "opponent_score": 50, "days": [
        {"day": 1, "status": "In Progress", "state_score": 100, "opponent_score": 50},
        {"day": 2, "status": "Available Soon", "state_score": 0, "opponent_score": 0}]})
    assert rows[1][3:] == (100,50)
    assert rows[2][3:] == (None,None)


def test_dedicated_scout_image():
    from cogs.state_comparison_cards import scout_png
    from PIL import Image
    import io
    im = Image.open(io.BytesIO(scout_png("Chief Power",1493,[{"rank":1,"name":"سعد","score":123456}])))
    assert im.width == 1000
    assert im.height < 400
