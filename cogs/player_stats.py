"""Shared player statistic definitions and provider response parser."""
import math
import re


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def objects(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


# The names and board keys already used by state scouting and Detailed.
METRICS = (
    ("Power", "power", "personal_power", "chief_power"),
    ("Kills", "kills", "kill_count"),
    ("Migrant Score", "migrant_score", "state_transfer_score"),
    ("The Labyrinth", "labyrinth"),
    ("Building Power", "building_power"),
    ("Troop Power", "troop_power"),
    ("Hero Power", "hero_no_equip", "hero_power", "hero_without_gear"),
    ("Hero Gear Power", "hero_equip", "hero_gear_power", "hero_equipment"),
    ("Hero Total Power", "hero_total", "hero_total_power", "heroes_total_power", "hero's total power"),
    ("Chief Gear Power", "chief_gear", "chief_gear_power"),
    ("Chief Charm Power", "chief_charm", "chief_charm_power", "chief_charms_power"),
    ("Tech Power", "research_power", "tech_power", "technology_power"),
    ("Pet Power", "pet_power"),
    ("Expert Power", "master_power", "expert_power"),
    ("Exploration Stage", "rebel_conquest", "exploration_stage", "exploration"),
    ("Island Prosperity", "island_prosperity"),
)
# Official /v1/players/{id}/stats uses a separate nested value/rank object.
POWER_STATS = {
    "Building Power": "building_power", "Troop Power": "troop_power",
    "Hero Power": "hero_power", "Hero Gear Power": "hero_gear_power",
    "Hero Total Power": "hero_total_power", "Chief Gear Power": "chief_gear_power",
    "Chief Charm Power": "chief_charm_power", "Tech Power": "research_power",
    "Pet Power": "pet_power", "Expert Power": "expert_power",
}
def mapping(value):
    return value if isinstance(value, dict) else {}


def numeric(value):
    return (type(value) in (int, float) and value >= 0
            and (type(value) is int or math.isfinite(value)))


def metric(payload, spec):
    label, *keys = spec
    aliases = {normalize(k) for k in (label, *keys)}
    stats = mapping(mapping(payload.get("power_stats_response")).get("stats"))
    stats_key = POWER_STATS.get(label)
    if stats_key in stats:
        item = mapping(stats[stats_key])
        # Explicit null is not a zero and must not be inferred from unrelated power.
        return (item["value"], item.get("rank")) if numeric(item.get("value")) else (None, None)
    ranks = mapping(payload.get("ranks"))
    player = mapping(payload.get("player"))
    for entry in objects(ranks.get("leaderboards")):
        if not any(normalize(entry.get(k)) in aliases
                   for k in ("name", "key", "type", "board", "slug", "id")):
            continue
        if numeric(entry.get("value")):
            return entry["value"], entry.get("state_rank")
    for source in (ranks, player):
        for key in keys:
            if numeric(source.get(key)):
                rank = next((ranks[k] for k in (key + "_rank", key.removesuffix("_score") + "_rank")
                             if ranks.get(k) is not None), None)
                return source[key], rank
    return None, None


