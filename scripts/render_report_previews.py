"""Offline synthetic previews from production renderers; no player data or API access."""
from datetime import datetime, timedelta
from pathlib import Path
import io
from PIL import Image
from cogs.watercolor_cards import card_png, scout_png, report_table_png
from cogs.chief_stalker import profile_report_png
from cogs.wos_player_history import history_report_png
from cogs.command_center import alliance_overview_png
from cogs.bear_track import bear_data_embed

out = Path("report-previews")
out.mkdir(exist_ok=True)

def save(name, png):
    with Image.open(io.BytesIO(png)) as im:
        assert im.width == 1024
        im.verify()
    (out / (name + ".png")).write_bytes(png)

save("state-overview", card_png("Overview", 1501, 1493, [
    ("Active players", "", "", 1322, 978),
    ("Chief power", "", "", 426100000000, 269880000000),
    ("Chief kills", "", "", 21440000000, 22680000000),
    ("Troop power", "", "", 81870000000, 79030000000),
    ("Migrant score", "", "", 411720000, 391320000),
    ("The Labyrinth", "", "", 100, 120),
], "State 1501: 4 leads · State 1493: 2 leads"))
save("svs", card_png("SvS Scores", 1501, 1493, [
    ("Total preparation", "", "", 1245500000, 915500000),
    ("Day I", "", "", 1245500000, 915500000),
    ("Day II · Available Soon", "", "", None, None),
    ("Day III · Not started", "", "", None, None),
], "Season 10 · Preparation", full_scores=True))
names = ["سعد", "星辰", "Example Chief", "Łukasz", "✦ Snow ✦", "한글"]
save("state-scout", scout_png("Chief Power", 1501, [
    {"rank": i+1, "name": names[i % len(names)], "score": 3394214555-i*100000}
    for i in range(20)], "Recorded snapshot · Not live"))
portrait = io.BytesIO()
Image.new("RGB", (180,180), "#668c9c").save(portrait, format="PNG")
save("profile", profile_report_png({"age_seconds":30180, "player":{
    "nick_name":"سعد", "kid":1501, "power":3394214555, "kills":12345678,
    "furnace_level":80, "online":False, "last_active_at":1794608176,
    "x":123, "y":456, "vip":12, "alliance":{"abbr":"DEMO","name":"Example alliance"}
}}, 123456789, portrait.getvalue()))
save("player-history", history_report_png(123456789, [
    (1794608176, 3394214555, 20000, 80, 1501),
    (1794508176, 3200000000, 22000, 75, 1501)], "سعد"))
save("alliance-overview", alliance_overview_png("Example alliance", 100, 50000000000, 2, 75))
save("ranking-layout", report_table_png("Power Rankings", "Example alliance",
    (("Rank",80,55,"mm"),("Player",125,370,"lm"),("Power",695,180,"rm"),("Change",955,190,"rm")),
    [(i+1, n, "3,394,214,555", "+0.12%") for i,n in enumerate(names)], "Page 1/1"))
dates = [datetime(2026,11,1)+timedelta(days=2*i) for i in range(8)]
embed, file = bear_data_embed(alliance_id=1, alliance_name="Example alliance",
    hunting_trap=1, dates=dates, rallies_list=[50,52,51,53,54,55,56,57],
    total_damages=[12000000000+i*500000000 for i in range(8)])
assert file is not None and not embed.fields and not embed.description
save("bear-trap", file.fp.getvalue())

# Release 2.3.1.1: regression suite and eight production-renderer previews reviewed.

# Exercise the new reports with synthetic values and genuine bundled assets.
from cogs.player_inspector_reports import arena_png, detailed_pngs, chief_pngs, asset_index
assert asset_index(), "Game asset archive is empty or unavailable"
heroes = [{"position": i+1, "name": name, "level": 80, "star_label": "4-Star (Tier 3)" if i == 0 else "5-Star", "exclusive_gear_level": 8, "gear": [{"name": gear, "quality_key": "legendary", "enhancement_level": 100 + i*20, "refine_level": 10} for gear in ("Guardian Goggles", "Guardian Gauntlets", "Guardian Belt", "Guardian Boots")]} for i,name in enumerate(("Eleonora","Gregory","Blanchette","Freya","Rufus"))]
save("arena-defence", arena_png(heroes, "Example chief", {}))
for i,png in enumerate(detailed_pngs({"player":{"power":123456789},"ranks":{"leaderboards":[{"name":"Gear Forge","value":42,"state_rank":3}]},"troops":{"troops":[{"type":"infantry","tier":12,"fire_crystal_level":10}]}}, "Example chief")):
    save(f"player-detailed-{i+1}", png)
for i,png in enumerate(chief_pngs([{"name":"Example equipment","tier":3,"star":2,"strength_level":10,"gems":[{"slot":1,"id":123}]}], "Example chief")):
    save(f"chief-gear-{i+1}", png)
