"""Shareable state intelligence cards, generated locally from already fetched data."""
import io
import math
from functools import lru_cache
import unicodedata
from pathlib import Path

import discord
from PIL import Image, ImageDraw, ImageFont
from PIL import features

METRICS = (("Active players", "active_players"), ("Chief power", "power"),
           ("Chief kills", "kills"), ("Troop power", "troop_power"),
           ("Migrant score", "migrant_score"), ("The Labyrinth", "labyrinth"))
EXTRA = (("Expert power", "master_power"), ("Chief gear", "chief_gear_power"),
         ("Chief charms", "chief_charm_power"), ("Pet power", "pet_power"),
         ("Research power", "research_power"), ("Building power", "building_power"),
         ("Hero power", "hero_power"), ("Island prosperity", "island_prosperity"))


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def fmt(value):
    return f"{value:,.0f}" if number(value) else "Not reported"


def compact(value):
    if not number(value):
        return "—"
    for scale, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if value >= scale:
            return f"{value/scale:.2f}".rstrip("0").rstrip(".") + suffix
    return fmt(value)


def aggregate_rows(first, second, extra=False):
    return [(label, "", "", first.get(key), second.get(key))
            for label, key in (EXTRA if extra else METRICS)]


def ranked_rows(first, second):
    def index(entries):
        result = {}
        for row in entries:
            try:
                rank = int(row.get("rank"))
            except (TypeError, ValueError):
                continue
            if 1 <= rank <= 20 and rank not in result:
                result[rank] = row
        return result
    a, b = index(first), index(second)
    return [(f"Rank {i}", a.get(i, {}).get("name", "—"), b.get(i, {}).get("name", "—"),
             a.get(i, {}).get("score"), b.get(i, {}).get("score")) for i in range(1, 21)]


def comparison_summary(rows):
    a = sum(number(x) and number(y) and x > y for _, _, _, x, y in rows)
    b = sum(number(x) and number(y) and y > x for _, _, _, x, y in rows)
    ties = sum(number(x) and number(y) and x == y for _, _, _, x, y in rows)
    return a, b, ties, len(rows)-a-b-ties


def rank_totals(rows):
    return tuple(sum(row[i] for row in rows) if len(rows) == 20 and all(number(row[i]) for row in rows) else None
                 for i in (3, 4))


def svs_rows(info):
    days = {str(d.get("day")): d for d in info["days"]}
    rows = [("Total preparation", "", "", info["score"], info["opponent_score"])]
    for i, roman in enumerate(("I", "II", "III", "IV", "V"), 1):
        day = days.get(str(i), {})
        status = str(day.get("status") or "Not reported")
        upcoming = status.casefold().replace("_", " ") in {"available soon", "not started", "upcoming", "pending", "locked", "not reported"}
        rows.append((f"Day {roman} · {status}", "", "", None if upcoming else day.get("state_score"), None if upcoming else day.get("opponent_score")))
    return rows


@lru_cache(maxsize=256)
def _load_font(path, size):
    return ImageFont.truetype(str(path), size)


@lru_cache(maxsize=32)
def _font_coverage(path):
    # Matplotlib already ships fontTools as a dependency.
    from fontTools.ttLib import TTFont
    with TTFont(str(path), fontNumber=0, lazy=True) as font:
        return frozenset(font.getBestCmap() or {})


def _font(size, bold=False, text=""):
    import matplotlib
    root = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    primary = root / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf")
    candidates = [primary,
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path(__file__).resolve().parents[1] / "fonts" / "unifont-16.0.04.otf"]
    needed = {ord(c) for c in str(text) if not c.isspace()
              and unicodedata.category(c) not in ("Cf", "Cc")
              and not (0xFE00 <= ord(c) <= 0xFE0F)}
    best, count = primary, -1
    for path in candidates:
        if not path.exists():
            continue
        try:
            coverage = _font_coverage(path)
            score = len(needed & coverage)
            if score > count:
                best, count = path, score
            if score == len(needed):
                break
        except Exception:
            continue
    return _load_font(best, size)


def _safe(text):
    return "".join(c for c in str(text) if c not in "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\r\n")


def _draw_text(draw, xy, text, font, fill, anchor="lt", limit=0):
    text = _safe(text)
    if not features.check_feature("raqm"):
        import arabic_reshaper
        from bidi.algorithm import get_display
        text = get_display(arabic_reshaper.reshape(text))
    if limit and draw.textlength(text, font=font) > limit:
        while text and draw.textlength(text + "…", font=font) > limit:
            text = text[:-1]
        text += "…"
    draw.text(xy, text, font=font, fill=fill, anchor=anchor)


def card_png(title, first, second, rows, footer="", *, full_scores=False):
    from .watercolor_cards import card_png as render
    return render(title, first, second, rows, footer, full_scores=full_scores)


def scout_png(title, state, entries, footer=""):
    from .watercolor_cards import scout_png as render
    return render(title, state, entries, footer)


async def deliver(interaction, embed, png=None, *, private=False):
    if not private:
        # Explicit share only; respect the invoking member and bot channel access.
        perms = interaction.permissions
        app = interaction.app_permissions
        if not (perms.send_messages and app.send_messages and app.embed_links
                and (png is None or app.attach_files)):
            await (interaction.followup.send if interaction.response.is_done() else interaction.response.send_message)("Cannot post here. Use Export Image instead.", ephemeral=True)
            return
    kwargs = {"embed": embed.copy(), "ephemeral": private,
              "allowed_mentions": discord.AllowedMentions.none()}
    if png is not None:
        kwargs["file"] = discord.File(io.BytesIO(png), filename="state-intelligence.png")
        from .watercolor_cards import image_only
        kwargs["embed"] = image_only(embed, "state-intelligence.png")
    await (interaction.followup.send if interaction.response.is_done() else interaction.response.send_message)(**kwargs)
