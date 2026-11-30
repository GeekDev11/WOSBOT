"""Shareable state intelligence cards, generated locally from already fetched data."""
import io
import math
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


def _font(size, bold=False, text=""):
    # DejaVu is bundled with matplotlib, an existing runtime dependency.
    import matplotlib
    root = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    # CJK needs the existing broad-coverage fallback on minimal hosts.
    if any(0x3400 <= ord(ch) <= 0x9fff or 0xac00 <= ord(ch) <= 0xd7af or 0x3040 <= ord(ch) <= 0x30ff for ch in str(text)):
        candidates = [Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
                      Path(__file__).resolve().parents[1] / "fonts" / "unifont-16.0.04.otf"]
        for path in candidates:
            if path.exists():
                return ImageFont.truetype(str(path), size)
    return ImageFont.truetype(str(root / name), size)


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


BLUE, RED = "#478cf5", "#ed5364"
WHITE, MUTED = "#f3f5fa", "#aab4c5"
BG, PANEL = "#141923", "#202735"


def _png(im):
    stream = io.BytesIO()
    im.save(stream, format="PNG")
    return stream.getvalue()


def card_png(title, first, second, rows, footer="", *, full_scores=False):
    w = 1000
    h = 188 + len(rows)*146 + (90 if footer else 20)
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    big, medium, small = _font(44, True), _font(37, True), _font(29)
    _draw_text(d, (40, 26), title, big, WHITE, limit=920)
    for x, label, color in ((40, first, BLUE), (520, second, RED)):
        d.rounded_rectangle((x, 85, x+440, 155), 18, fill=PANEL, outline=color, width=3)
        _draw_text(d, (x+220, 120), f"State {label}", medium, color, "mm", 410)
    for i, (label, left, right, x, y) in enumerate(rows):
        top = 175 + 146*i
        d.rounded_rectangle((30, top, 970, top+136), 16, fill=PANEL)
        _draw_text(d, (500, top+12), label, _font(30, True), WHITE, "mt", 900)
        if full_scores and not number(x) and not number(y):
            status = label.rsplit(" · ", 1)[-1].casefold()
            message = "Not started" if status.replace("_", " ") in {"available soon", "not started", "upcoming", "pending", "locked"} else "Scores unavailable"
            _draw_text(d, (500, top+77), message, small, MUTED, "mm")
            continue
        if left or right:
            _draw_text(d, (50, top+48), left, _font(31, True, left), WHITE, limit=425)
            _draw_text(d, (950, top+48), right, _font(31, True, right), WHITE, "rt", 425)
        show = fmt if full_scores or label == "Active players" else compact
        win_a, win_b = number(x) and number(y) and x>y, number(x) and number(y) and y>x
        sy = top+82 if left or right else top+54
        _draw_text(d, (50, sy), show(x), medium, BLUE if win_a else WHITE, limit=420)
        _draw_text(d, (950, sy), show(y), medium, RED if win_b else WHITE, "rt", 420)
        if not (left or right):
            lead = f"State {first if win_a else second} leads +{compact(abs(x-y))}" if win_a or win_b else "Tied" if number(x) and number(y) else "Unavailable"
            _draw_text(d, (500, top+96), lead, _font(23, True), BLUE if win_a else RED if win_b else MUTED, "mm", 880)
        elif win_a or win_b:
            _draw_text(d, (500, top+92), "LEAD", _font(20, True), BLUE if win_a else RED, "mm")
            d.ellipse((475 if win_a else 513, top+104, 487 if win_a else 525, top+116), fill=BLUE if win_a else RED)
        if number(x) and number(y) and x+y:
            bar_y = top+122
            split = round(900*x/(x+y))
            d.rounded_rectangle((50,bar_y,950,bar_y+8), 4, fill=RED)
            if split:
                d.rectangle((50,bar_y,50+split,bar_y+8), fill=BLUE)
    if footer:
        _draw_text(d, (40,h-43), footer, _font(25), MUTED, limit=920)
    return _png(im)


def scout_png(title, state, entries, footer=""):
    entries = entries[:20]
    h = 150 + len(entries)*72 + (60 if footer else 15)
    im = Image.new("RGB", (1000,h), BG)
    d = ImageDraw.Draw(im)
    _draw_text(d,(40,26),f"State {state} · Top {len(entries)}",_font(44,True),WHITE,limit=920)
    _draw_text(d,(40,88),title,_font(32,True),BLUE,limit=920)
    for i,row in enumerate(entries):
        y=145+i*72
        d.rounded_rectangle((30,y,970,y+64),12,fill=PANEL)
        name=str(row.get("name") or "Unknown")
        _draw_text(d,(50,y+32),str(row.get("rank","—"))+".",_font(32,True),BLUE,"lm")
        _draw_text(d,(125,y+32),name,_font(34,True,name),WHITE,"lm",510)
        _draw_text(d,(950,y+32),fmt(row.get("score")),_font(32,True),WHITE,"rm",300)
    if footer:
        _draw_text(d,(40,h-43),footer,_font(25),MUTED,limit=920)
    return _png(im)


async def deliver(interaction, embed, png=None, *, private=False):
    if not private:
        # Explicit share only; respect the invoking member and bot channel access.
        perms = interaction.permissions
        app = interaction.app_permissions
        if not (perms.send_messages and app.send_messages and app.embed_links
                and (png is None or app.attach_files)):
            await interaction.response.send_message("Cannot post here. Use Export Image instead.", ephemeral=True)
            return
    kwargs = {"embed": embed.copy(), "ephemeral": private,
              "allowed_mentions": discord.AllowedMentions.none()}
    if png is not None:
        kwargs["file"] = discord.File(io.BytesIO(png), filename="state-intelligence.png")
        kwargs["embed"].set_image(url="attachment://state-intelligence.png")
    await interaction.response.send_message(**kwargs)
