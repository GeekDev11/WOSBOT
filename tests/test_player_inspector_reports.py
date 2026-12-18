from cogs.player_inspector_reports import enhancement, ordered_slots, detailed_rows, star_progress

def test_legendary_display():
    for raw,display in ((100,0),(119,19),(120,20),(139,39),(140,40),(160,60),(180,80),(200,100)):
        assert enhancement({"quality_key":"legendary","enhancement_level":raw})[0]==display
    assert enhancement({"quality_key":"mythic","enhancement_level":100})[0]==100
    assert enhancement({"quality_key":"legendary","enhancement_level":None})==(None,None)

def test_formation():
    heroes=[{"position":p,"name":str(p)} for p in (5,2,1,4,3)]
    assert [h["position"] for h in ordered_slots(heroes)]==[1,2,3,4,5]
    assert ordered_slots([{"name":"Unknown"}]) is None

def test_detailed():
    rows=detailed_rows({"player":{"power":0},"ranks":{"power_rank":3,"leaderboards":[{"name":"Gear Forge","value":10,"state_rank":5}]},"troops":{"troops":[{"type":"infantry","tier":12,"fire_crystal_level":10}]}})
    assert ("Power","0","3") in rows
    assert ("Gear Forge","10","5") in rows
    assert ("Infantry","T12 · FC10","") in rows

def test_stars():
    assert star_progress({"star_label":"2-Star (Tier 4)"})==(2,4)
    assert star_progress({}) is None


def test_lineup_title_and_unenhanced_gear():
    from cogs.player_inspector_reports import lineup_title, gear_slot
    assert lineup_title("Napa") == "Napa's Lineup"
    assert lineup_title(None) == "Arena Lineup"
    assert enhancement({"quality_key":"mythic","enhancement_level":0}) == (None,None)
    assert enhancement({"quality_key":"legendary","enhancement_level":100})[0] == 0
    assert gear_slot({"name":"Sniper Gauntlets"}) == 1
    assert gear_slot({"name":"Guardian Belt"}) == 2


def test_detailed_includes_all_power_stats_and_no_alias_duplicates():
    from cogs.player_stats import POWER_STATS, METRICS
    values = [12000000, 765300000, 90900000, 27200000, 118100000,
              17000000, 19200000, 86000000, 29700000, 21000000]
    ranks = [11, 47, 63, 100, 73, 91, 80, 60, 165, 365]
    stats = {key: {"value": value, "rank": rank}
             for key, value, rank in zip(POWER_STATS.values(), values, ranks)}
    payload = {
        "player": {"power": 1120000000, "furnace_level": 10},
        "ranks": {"leaderboards": [
            {"name": "Personal Power", "value": 1120000000, "state_rank": 53},
            {"name": "Hero's Total Power", "value": 1, "state_rank": 999},
            {"name": "Gear Forge", "value": 50241, "state_rank": 70},
        ]},
        "power_stats_response": {"stats": stats, "age_seconds": 420},
        "troops": {"troops": [{"type": "infantry", "tier": 12, "fire_crystal_level": 10}]},
    }
    rows = detailed_rows(payload)
    assert [row[0] for row in rows[:16]] == [spec[0] for spec in METRICS]
    for label, value, rank in zip(POWER_STATS, values, ranks):
        assert (label, f"{value:,}", str(rank)) in rows
    assert ("Power", "1,120,000,000", "53") in rows
    assert not any(row[0] in ("Personal Power", "Hero's Total Power") for row in rows)
    assert ("Gear Forge", "50,241", "70") in rows
    assert ("Infantry", "T12 · FC10", "") in rows
    assert ("Furnace", "10", "") in rows


def test_detailed_missing_stats_are_not_zero_and_age_is_separate():
    from cogs.player_inspector_reports import detailed_power_note
    payload = {"player": {"power": 0},
               "power_stats_response": {"stats": {"expert_power": None, "pet_power": {"value": 0, "rank": 3}},
                                        "age_seconds": 420}}
    rows = detailed_rows(payload)
    assert ("Expert Power", "Not reported", "") in rows
    assert ("Pet Power", "0", "3") in rows
    assert ("Power", "0", "") in rows
    assert detailed_power_note(payload) == "Power breakdown · recorded 7m ago"
    assert "unavailable" in detailed_power_note({})
