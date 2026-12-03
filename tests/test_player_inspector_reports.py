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
