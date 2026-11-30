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
    assert im.width == 1024
    assert 600 < im.height < 1000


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


def test_watercolor_assets_and_dynamic_comparison():
    from cogs.watercolor_cards import ARTWORK, _art, _painted_bar
    from cogs.state_comparison_cards import card_png, METRICS, EXTRA
    from PIL import Image
    import io
    import zipfile

    assert ARTWORK.is_file()
    with zipfile.ZipFile(ARTWORK) as archive:
        assert archive.testzip() is None
        assert set(archive.namelist()) == {"overview.jpg", "scout.jpg", "svs.jpg"}
    rows = [(label, "", "", 123456789, 234567890) for label, _ in METRICS]
    im = Image.open(io.BytesIO(card_png("Overview", 1501, 1493, rows)))
    assert im.size == _art("overview").size
    # Original illustration survives byte-for-byte in an unmodified region.
    assert im.crop((0, 0, 220, 100)).tobytes() == _art("overview").crop((0, 0, 220, 100)).tobytes()
    reversed_rows = [(label, "", "", b, a) for label, _, _, a, b in rows]
    reversed_im = Image.open(io.BytesIO(card_png("Overview", 1501, 1493, reversed_rows)))
    assert im.tobytes() != reversed_im.tobytes()
    extra = [(label, "", "", 100, 200) for label, _ in EXTRA]
    assert Image.open(io.BytesIO(card_png("More Stats", 1501, 1493, extra))).height > im.height
    rank = [(f"Rank {i}", "سعد", "Player", i * 200, i * 100) for i in range(1, 21)]
    data = card_png("Chief Power", 1501, 1493, rank)
    assert len(data) < 8 * 1024 * 1024
    assert Image.open(io.BytesIO(data)).height > 3000
    # Missing scores must not paint a comparison bar.
    paper = Image.new("RGB", (100, 20), "white")
    original = paper.tobytes()
    _painted_bar(paper, (0, 0, 100, 20), None, 25)
    assert paper.tobytes() == original
    _painted_bar(paper, (0, 0, 100, 20), 75, 25)
    assert paper.tobytes() != original


def test_watercolor_svs_all_days_can_be_active():
    from cogs.state_comparison_cards import card_png, svs_rows
    from PIL import Image
    import io
    days = [{"day": i, "status": "Available Soon", "state_score": 0, "opponent_score": 0}
            for i in range(1, 6)]
    info = {"score": 100, "opponent_score": 50, "days": days}
    before = card_png("SvS preparation", 1493, 1501, svs_rows(info), "Season 47", full_scores=True)
    for day in days:
        day.update(status="In Progress", state_score=123456, opponent_score=234567)
    after = card_png("SvS preparation", 1493, 1501, svs_rows(info), "Season 47", full_scores=True)
    a, b = Image.open(io.BytesIO(before)), Image.open(io.BytesIO(after))
    assert a.size == b.size
    assert a.tobytes() != b.tobytes()
