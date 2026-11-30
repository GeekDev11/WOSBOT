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


@pytest.mark.asyncio
async def test_svs_back_and_home_clear_graphic_in_single_navigation(monkeypatch):
    from types import SimpleNamespace
    from cogs import command_center
    from cogs.wos_svs import SvsShareView
    import discord
    calls = []
    async def open_section(cog, interaction, section, **kwargs):
        calls.append((section, kwargs))
    async def show_main_menu(interaction, **kwargs):
        calls.append(("home", kwargs))
    monkeypatch.setattr(command_center, "open_section", open_section)
    center = SimpleNamespace(show_main_menu=show_main_menu)
    interaction = SimpleNamespace(client=SimpleNamespace(get_cog=lambda name: center))
    view = SvsShareView(1, object(), 1493, discord.Embed())
    await view.back.callback(interaction)
    await view.home.callback(interaction)
    assert calls == [("intel", {"clear_attachments": True}), ("home", {"clear_attachments": True})]


def test_frost_comparison_render():
    from cogs.state_comparison_cards import card_png
    from PIL import Image
    import io
    rows = [("Chief power","","",426100000000,269880000000),
            ("Rank 1","سعد","你好China",200,100),
            ("Day II · Available Soon","","",None,None)]
    im = Image.open(io.BytesIO(card_png("Overview",1501,1493,rows,full_scores=True)))
    assert im.width == 1000
    assert im.height == 170 + 3*146 + 15
    assert im.getpixel((450,237)) != im.getpixel((620,237))
