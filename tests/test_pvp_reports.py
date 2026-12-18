"""PvP regression tests against the existing Detailed response shape."""
import io

from PIL import Image
from cogs import pvp_reports as pvp


def test_overview_matches_all_sixteen_metrics_and_preserves_ranks():
    first = {"player": {"power": 123, "kid": 1501}, "ranks": {"leaderboards": [
        {"name": "Personal Power", "value": 1030, "state_rank": 120},
        {"name": "Hero's Total Power", "value": 134, "state_rank": 62},
        {"name": "Master Power", "value": 32, "state_rank": 100},
        {"name": "Island Prosperity", "value": 191700, "state_rank": 111},
        {"name": "Chief Gear Power", "value": 16},
        {"name": "Chief Charm Power", "value": 18},
    ]}, "chief_gear": {"hidden": True}}
    second = {"player": {"power": 0}, "ranks": {"power_rank": 5}}
    rows = {label: (a, b) for label, a, b in pvp.comparison_rows(first, second)}
    assert len(rows) == 16
    assert rows["Power"] == ((1030, 120), (0, 5))
    assert rows["Hero Total Power"][0] == (134, 62)
    assert rows["Expert Power"][0] == (32, 100)
    assert rows["Island Prosperity"][0] == (191700, 111)
    assert rows["Chief Gear Power"][0] == (16, None)
    assert rows["Chief Charm Power"][0] == (18, None)
    assert rows["Tech Power"] == ((None, None), (None, None))


def test_delta_uses_lower_value_and_never_divides_by_zero():
    assert pvp.difference(200, 100) == ("+100.0%", pvp.wc.BLUE)
    assert pvp.difference(100, 200) == ("+100.0%", pvp.wc.RED)
    assert pvp.difference(0, 10) == ("+10", pvp.wc.RED)
    assert pvp.difference(0, 0)[0] == "Equal"
    assert pvp.difference(None, 10)[0] == "Not comparable"


def test_troops_align_by_type_not_response_order():
    a = {"troops": {"items": [{"type": "marksman", "tier": 12}, {"type": "infantry", "tier": 11, "fire_crystal_level": 8}]}}
    b = {"troops": [{"type": "cavalry", "tier": 12}]}
    assert pvp.troop_rows(a, b) == [
        ("Infantry", "T11 · FC8", "Not reported"),
        ("Lancer", "Not reported", "T12"),
        ("Marksman", "T12", "Not reported"),
    ]


def test_chief_equipment_hidden_and_slots_aligned():
    a = [{"slot": "cap", "name": "Cap", "tier": 3, "gems": [{"slot": 1, "level": 12}]}]
    b = [{"slot": "cap", "name": "Other Cap", "tier": 2, "gems": [{"slot": 1, "level": 10}]}]
    assert pvp.equipment_rows(a, b) == [("Cap", "Tier 3", "Tier 2"), ("Cap · Charm 1", "Lv. 12", "Lv. 10")]
    assert pvp.equipment_rows(a, [], None, "Chief equipment hidden")[1][2] == "Chief equipment hidden"


def test_watercolor_renderers_return_pngs():
    a = {"player": {"nick_name": "Blue", "kid": 1501, "power": 1030000000}}
    b = {"player": {"nick_name": "Red", "kid": 1493, "power": 1120000000}}
    identities = (pvp.identity(a, 1, "Recorded 0m ago"), pvp.identity(b, 2, "Recorded 3m ago"))
    png = pvp.stats_png("PvP Comparison", pvp.comparison_rows(a, b), identities, (1501, 1493))
    with Image.open(io.BytesIO(png)) as image:
        assert image.width == 1024 and image.height > 2000
    pages = pvp.text_pngs("Troops", pvp.troop_rows(a, b), identities)
    with Image.open(io.BytesIO(pages[0])) as image:
        assert image.width == 1024
    heroes = [{"position": i, "name": f"Hero {i}", "level": 80, "stars": 5,
               "gear": [{"name": "Boots", "quality_key": "legendary", "enhancement_level": 180, "refine_level": 19}]} for i in range(1, 6)]
    png = pvp.arena_comparison_png(heroes, heroes, identities, {})
    with Image.open(io.BytesIO(png)) as image:
        assert image.width == 2048


def test_official_power_stats_values_and_ranks():
    stats = {key: {"value": n, "rank": n+1}
             for n, key in enumerate(pvp.POWER_STATS.values(), 1)}
    payload = {"player": {"power": 1234}, "power_stats_response": {"stats": stats}}
    for label, key in pvp.POWER_STATS.items():
        spec = next(s for s in pvp.METRICS if s[0] == label)
        assert pvp.metric(payload, spec) == (stats[key]["value"], stats[key]["rank"])
    stats["expert_power"] = None
    assert pvp.metric(payload, next(s for s in pvp.METRICS if s[0] == "Expert Power")) == (None, None)


def test_small_and_labyrinth_differences_are_not_rounded_to_zero():
    assert pvp.difference(10509, 10514) == ("<0.1%", pvp.wc.RED)
    assert pvp.difference(10509, 10514, absolute=True) == ("+5", pvp.wc.RED)
    assert pvp.difference(40239, 40224, absolute=True) == ("+15", pvp.wc.BLUE)
