"""PvP comparisons of reported player snapshots, not battle predictions."""
import io
import math

from PIL import Image

from . import watercolor_cards as wc
from .player_inspector_reports import (
    arena_png, enhancement, normalize, objects, rarity, val,
)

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
LABYRINTH = tuple((label, label.lower().replace(" ", "_")) for label in (
    "Land of Heroes", "Cave of Monsters", "Charm Mine",
    "Research Center", "Gear Forge", "Gaia Heart",
))
INCLUDES = ("base", "ranks", "troops", "heroes", "chief_gear")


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


def comparison_rows(first, second, specs=METRICS):
    return [(spec[0], metric(first, spec), metric(second, spec)) for spec in specs]


def difference(a, b, absolute=False):
    if not (numeric(a) and numeric(b)):
        return "Not comparable", wc.MUTED
    if a == b:
        return "Equal", wc.MUTED
    color = wc.BLUE if a > b else wc.RED
    low, high = sorted((a, b))
    if absolute or not low:
        return f"+{high-low:,.0f}", color
    pct = (high-low)/low*100
    return (f"+{pct:,.1f}%" if pct >= .05 else "<0.1%"), color


def player_name(payload, fid):
    return str(mapping(payload.get("player")).get("nick_name") or f"Chief {fid}")


def state(payload):
    return mapping(payload.get("player")).get("kid")


def identity(payload, fid, age, power_age=None):
    p = mapping(payload.get("player"))
    a = mapping(p.get("alliance"))
    tag = a.get("abbr") or p.get("alliance_abbr")
    return (
        player_name(payload, fid),
        " · ".join(filter(None, (f"[{tag}]" if tag else "", f"State {state(payload)}" if state(payload) is not None else "State unknown"))),
        f"Chief {fid} · {age}",
    ) + ((power_age,) if power_age else ())


def header(title, identities):
    art = wc._art("overview").crop((0, 0, wc.W, 218))
    wc._text(art, title, 512, 158, 335, size=48, title=True, minimum=24)
    row = wc._plain_row(150 if any(len(info) > 3 for info in identities) else 122)
    for x, color, info in zip((270, 754), (wc.BLUE, wc.RED), identities):
        for y, text, size in zip((27, 63, 96, 125), info, (34, 25, 21, 19)):
            wc._text(row, text, x, y, 430, size=size, minimum=15, color=color, bold=y == 27)
    return [art, row]


def stats_png(title, rows, identities, states):
    from .state_comparison_cards import compact, fmt
    parts = header(title, identities)
    for label, (a, ar), (b, br) in rows:
        row = wc._plain_row(128)
        wc._text(row, label, 512, 20, 890, size=27, bold=True)
        use_compact = label.endswith("Power") or label in ("Power", "Kills")
        show = compact if use_compact else fmt
        for x, value, rank, sid, color, other, anchor in (
            (75, a, ar, states[0], wc.BLUE, b, "lm"),
            (949, b, br, states[1], wc.RED, a, "rm"),
        ):
            wc._text(row, show(value) if numeric(value) else "Not reported", x, 53, 365,
                     size=33, color=color, bold=numeric(value) and numeric(other) and value > other, anchor=anchor)
            if type(rank) is int and rank > 0:
                rank_text = f"#{rank} in State {sid}" if sid is not None else f"State rank #{rank}"
                wc._text(row, rank_text, x, 82, 375, size=21, color=wc.MUTED, anchor=anchor)
        delta, color = difference(a, b, absolute=title == "Labyrinth")
        wc._text(row, delta, 512, 57, 195, size=23, color=color, bold=True)
        wc._painted_bar(row, (75, 101, 949, 115), a, b)
        parts.append(row)
    return wc._combine(parts + [wc._footer()])


def troop_values(payload):
    troops = payload.get("troops")
    if isinstance(troops, dict):
        troops = troops.get("troops") or troops.get("items")
    result = {}
    aliases = {"cavalry": "lancer", "archer": "marksman"}
    for item in objects(troops):
        key = normalize(item.get("type"))
        key = aliases.get(key, key)
        tier, fc = item.get("tier"), item.get("fire_crystal_level")
        parts = ([f"T{tier}"] if numeric(tier) else []) + ([f"FC{fc}"] if numeric(fc) else [])
        if parts and key:
            result[key] = " · ".join(parts)
    return result


def troop_rows(a, b):
    left, right = troop_values(a), troop_values(b)
    return [(key.capitalize(), left.get(key, "Not reported"), right.get(key, "Not reported"))
            for key in ("infantry", "lancer", "marksman")]


def equipment_values(items):
    result = {}
    for item in items:
        name = str(item.get("name") or item.get("slot") or "Equipment")
        slot = normalize(item.get("slot") or name)
        if not slot:
            continue
        details = " · ".join(f"{label} {val(item[key])}" for key, label in (
            ("tier", "Tier"), ("star", "Stars"), ("strength_level", "Strength"), ("score", "Score"),
        ) if item.get(key) is not None)
        result[(slot, "")] = (name, details or "Not reported")
        gems = objects(item.get("gems"))
        for index, gem in enumerate(gems, 1):
            gem_slot = str(gem.get("slot") if gem.get("slot") is not None else index)
            result[(slot, gem_slot)] = (f"{name} · Charm {gem_slot}",
                                       " · ".join(f"{label} {val(gem[key])}" for key, label in (
                                           ("level", "Lv."), ("value", "Value"),
                                       ) if gem.get(key) is not None) or "Not reported")
    return result


def equipment_rows(left_items, right_items, left_reason=None, right_reason=None):
    a, b = equipment_values(left_items or []), equipment_values(right_items or [])
    return [(a.get(key, b.get(key))[0],
             a.get(key, ("", left_reason or "Not reported"))[1],
             b.get(key, ("", right_reason or "Not reported"))[1])
            for key in dict.fromkeys((*a, *b))]


def text_pngs(title, rows, identities):
    rows = list(rows) or [("No data reported", "—", "—")]
    pages = []
    for start in range(0, len(rows), 20):
        parts = header(title, identities)
        for label, a, b in rows[start:start+20]:
            row = wc._plain_row(84)
            wc._text(row, label, 512, 20, 890, size=25, bold=True)
            wc._text(row, a, 74, 55, 425, size=27, minimum=16, color=wc.BLUE, anchor="lm")
            wc._text(row, b, 950, 55, 425, size=27, minimum=16, color=wc.RED, anchor="rm")
            parts.append(row)
        pages.append(wc._combine(parts + [wc._footer()]))
    return pages


def arena_side(heroes, identity, fetched, color):
    png = arena_png(heroes[:5], identity[0], fetched) if heroes else None
    if png:
        with Image.open(io.BytesIO(png)) as image:
            panel = image.convert("RGB")
        # Keep original hero tiles, portrait, skills, stars and widget rendering.
        # Replace only the name strip with the comparison team's color.
        heading = wc._plain_row(62)
        wc._text(heading, identity[0], 512, 31, 880, size=31, color=color, bold=True)
        panel.paste(heading, (0, 218))
        return panel
    # Unknown formation: report available equipment without inventing positions.
    parts = header("Arena Defence", (identity, ("", "", "")))
    if not heroes:
        row = wc._plain_row(82)
        wc._text(row, "Arena lineup not reported", 512, 41, 890, size=30, color=color)
        parts.append(row)
    for hero in heroes[:5]:
        row = wc._plain_row(158)
        wc._text(row, f"{hero.get('name') or 'Unnamed hero'} · Lv. {val(hero.get('level'))} · {val(hero.get('star_label') or hero.get('stars'))}",
                 512, 20, 900, size=25, color=color, bold=True)
        for i, gear in enumerate(objects(hero.get("gear"))[:4]):
            level, _ = enhancement(gear)
            text = f"{gear.get('name') or gear.get('slot') or 'Gear'} · {rarity(gear)}"
            if level is not None:
                text += f" +{level}"
            if gear.get("refine_level") is not None:
                text += f" · Mastery {gear['refine_level']}"
            wc._text(row, text, 512, 49+i*23, 900, size=21)
        weapon = mapping(hero.get("exclusive_gear")).get("level", hero.get("exclusive_gear_level"))
        if weapon is not None:
            wc._text(row, f"Exclusive weapon Lv. {weapon}", 512, 145, 890, size=20)
        parts.append(row)
    with Image.open(io.BytesIO(wc._combine(parts + [wc._footer()]))) as image:
        return image.convert("RGB")


def arena_comparison_png(left, right, identities, fetched):
    panels = [arena_side(left, identities[0], fetched, wc.BLUE),
              arena_side(right, identities[1], fetched, wc.RED)]
    canvas = Image.new("RGB", (wc.W * 2, max(p.height for p in panels)), "#f4e8d6")
    for i, panel in enumerate(panels):
        canvas.paste(panel, (i * wc.W, 0))
    stream = io.BytesIO()
    canvas.save(stream, format="PNG", optimize=True)
    return stream.getvalue()
