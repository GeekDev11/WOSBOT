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


BLUE, RED = "#456c98", "#b95750"
WHITE, MUTED = "#503c35", "#776b66"
BG, PANEL = "#c6d1e4", "#f8edda"


def _png(im):
    stream = io.BytesIO()
    im.save(stream, format="PNG")
    return stream.getvalue()


def _background(w, h):
    """Cozy winter paper palette, with original reusable illustrated scenery."""
    import random
    rng = random.Random(47)
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    for y in range(min(h, 200)):
        f = y / 200
        d.line((0,y,w,y), fill=(int(239-41*f),int(211-2*f),int(199+29*f)))
    d.ellipse((w-200,12,w-136,76),fill="#ffe5b9")
    d.polygon([(0,125),(90,35),(185,106),(280,48),(390,135),(0,160)],fill="#879fbe")
    d.polygon([(w,150),(w-80,46),(w-170,109),(w-245,66),(w-360,155)],fill="#9aacc8")
    d.polygon([(58,67),(90,35),(126,72),(91,60)],fill="#f3eee6")
    d.polygon([(w-110,81),(w-80,46),(w-49,83),(w-80,71)],fill="#f3eee6")
    for x in (28,w-110):
        d.rectangle((x,88,x+64,132),fill="#8b7775")
        d.polygon([(x-10,88),(x+32,55),(x+74,88)],fill="#6d7d98")
        d.line((x-10,88,x+32,55,x+74,88),fill="#f9f0e3",width=5)
        d.rectangle((x+22,98,x+41,117),fill="#f9d391")
    for _ in range(min(18000,w*h//90)):
        x,y=rng.randrange(w),rng.randrange(h)
        if y<150 or x<20 or x>w-20 or y>h-20:
            d.point((x,y),fill=rng.choice(("#e1dce1","#f7f0e9","#b4c3dc")))
    return im


def _panel(d, bounds, fill=PANEL, outline="#c5ac96", radius=16):
    d.rounded_rectangle(bounds, radius, fill=fill, outline=outline, width=2)


def _pill(d, bounds, text, color, *, active=True, size=32):
    x0,y0,x1,y1 = bounds
    fill = ("#d4e2ef" if color == BLUE else "#f2cfc4") if active else "#f1e5d5"
    _panel(d, bounds, fill, color if active else "#d4bfa8", 15)
    _draw_text(d, ((x0+x1)//2,(y0+y1)//2), text, _font(size,True), color if active else WHITE, "mm", x1-x0-18)


def _bar(im, bounds, x, y):
    if not (number(x) and number(y) and x+y):
        return
    x0,y0,x1,y1 = bounds
    split = round((x1-x0)*x/(x+y))
    mask = Image.new("L",(x1-x0,y1-y0))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,mask.width-1,mask.height-1), radius=mask.height//2, fill=255)
    stripe = Image.new("RGB",mask.size,"#db9185")
    if split:
        ImageDraw.Draw(stripe).rectangle((0,0,split-1,mask.height),fill="#86a6c9")
    # Draw rounded ends with clipped color segments.
    im.paste(stripe,(x0,y0),mask)


def _icon(d, x, y, label):
    """Small consistent monochrome UI symbols, not embedded game artwork."""
    _panel(d,(x-25,y-25,x+25,y+25),"#f1dfc7","#c6a98d",10)
    ink="#806657"
    low=label.lower()
    if "player" in low:
        d.ellipse((x-7,y-17,x+7,y-3),fill=ink)
        d.rounded_rectangle((x-15,y+1,x+15,y+16),6,fill=ink)
    elif "kill" in low:
        d.line((x-14,y-14,x+14,y+14),fill=ink,width=5)
        d.line((x+14,y-14,x-14,y+14),fill=ink,width=5)
    elif low.startswith("day"):
        d.rounded_rectangle((x-15,y-12,x+15,y+15),4,outline=ink,width=3)
        d.line((x-15,y-4,x+15,y-4),fill=ink,width=3)
        for dx in (-8,8):
            d.line((x+dx,y-17,x+dx,y-8),fill=ink,width=3)
    elif "power" in low:
        d.polygon([(x+4,y-18),(x-12,y+3),(x-1,y+3),(x-5,y+18),(x+13,y-5),(x+2,y-5)],fill=ink)
    else:
        for i,hh in enumerate((8,16,26)):
            d.rectangle((x-15+i*11,y+14-hh,x-8+i*11,y+14),fill=ink)


def card_png(title, first, second, rows, footer="", *, full_scores=False):
    w=1000
    h=170+len(rows)*146+(55 if footer else 15)
    im=_background(w,h)
    d=ImageDraw.Draw(im)
    _panel(d,(220,16,780,78),"#fbefd7","#a98a70",22)
    _draw_text(d,(500,30),title,_font(40,True),WHITE,"mt",530)
    _pill(d,(30,90,480,150),f"State {first}",BLUE,size=36)
    _pill(d,(520,90,970,150),f"State {second}",RED,size=36)
    for i,(label,left,right,x,y) in enumerate(rows):
        top=160+146*i
        _panel(d,(20,top,980,top+136))
        rank=bool(left or right)
        _draw_text(d,(500,top+9),label,_font(29,True),WHITE,"mt",900)
        if full_scores and not number(x) and not number(y):
            status=label.rsplit(" · ",1)[-1].casefold().replace("_"," ")
            msg="Not started" if status in {"available soon","not started","upcoming","pending","locked"} else "Scores unavailable"
            _icon(d,65,top+78,label)
            _panel(d,(340,top+56,660,top+108),"#e9dfd2","#c5ac96",16)
            _draw_text(d,(500,top+82),msg,_font(25),MUTED,"mm",300)
            continue
        wa=number(x) and number(y) and x>y
        wb=number(x) and number(y) and y>x
        show=fmt if full_scores or label=="Active players" else compact
        if rank:
            _draw_text(d,(42,top+45),left,_font(29,True,left),WHITE,limit=420)
            _draw_text(d,(958,top+45),right,_font(29,True,right),WHITE,"rt",420)
            _pill(d,(40,top+78,355,top+117),show(x),BLUE,active=wa,size=29)
            _pill(d,(645,top+78,960,top+117),show(y),RED,active=wb,size=29)
            _draw_text(d,(500,top+98),"← Leads" if wa else "Leads →" if wb else "Tied" if number(x) and number(y) else "Unavailable",_font(22,True),BLUE if wa else RED if wb else MUTED,"mm",260)
            _bar(im,(40,top+123,960,top+131),x,y)
        else:
            _icon(d,64,top+78,label)
            _pill(d,(105,top+49,420,top+104),show(x),BLUE,active=wa,size=30)
            _pill(d,(645,top+49,960,top+104),show(y),RED,active=wb,size=30)
            _bar(im,(432,top+67,633,top+84),x,y)
            lead=f"State {first if wa else second} leads +{compact(abs(x-y))}" if wa or wb else "Tied" if number(x) and number(y) else "Unavailable"
            _draw_text(d,(532,top+119),lead,_font(21,True),BLUE if wa else RED if wb else MUTED,"mm",850)
    if footer:
        _draw_text(d,(500,h-28),footer,_font(23),MUTED,"mm",920)
    return _png(im)


def scout_png(title, state, entries, footer=""):
    entries=entries[:20]
    h=150+len(entries)*72+(55 if footer else 15)
    im=_background(1000,h)
    d=ImageDraw.Draw(im)
    _panel(d,(120,12,880,76),"#fbefd7","#a98a70",22)
    _draw_text(d,(500,24),f"State {state} · Top {len(entries)}",_font(40,True),WHITE,"mt",720)
    _pill(d,(250,82,750,137),title,BLUE,size=31)
    for i,row in enumerate(entries):
        y=145+i*72
        _panel(d,(25,y,975,y+64),radius=13)
        _pill(d,(38,y+8,113,y+56),str(row.get("rank","—")),BLUE,size=29)
        name=str(row.get("name") or "Unknown")
        _draw_text(d,(135,y+32),name,_font(33,True,name),WHITE,"lm",480)
        _draw_text(d,(953,y+32),fmt(row.get("score")),_font(32,True),WHITE,"rm",320)
    if footer:
        _draw_text(d,(500,h-28),footer,_font(23),MUTED,"mm",920)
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
