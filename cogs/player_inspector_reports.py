"""Player Inspector reports, using the original bundled watercolor artwork."""
import io
import re
import asyncio
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile
from PIL import Image, ImageDraw, ImageOps, ImageEnhance, ImageColor, ImageFilter
from . import watercolor_cards as wc

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "intel" / "wos-game-assets.zip"
RARITY = {"legendary":"#d9685a","mythic":"#d5a12e","epic":"#9251c4",
          "rare":"#438dcd","uncommon":"#51a35d","common":"#92969c"}
BADGES = ("#92969c","#49a35a","#4a8ddb","#8b5ad6","#e58a8a","#d9534f")

def val(value):
    return f"{value:,}" if type(value) is int else str(value) if value is not None else ""

def objects(value):
    return [x for x in value if isinstance(x,dict)] if isinstance(value,list) else []

def normalize(value):
    return re.sub(r"[^a-z0-9]","",str(value or "").lower())

def rarity(item):
    for key in ("quality_key","quality_label","quality"):
        k = str(item.get(key,"")).lower().removeprefix("hq-")
        if k in RARITY:
            return k
    return "legendary" if item.get("red") is True else ""

def enhancement(item):
    raw = item.get("enhancement_level")
    if type(raw) is not int or raw < 0:
        return None, None
    if rarity(item) != "legendary" and raw == 0:
        return None, None
    if rarity(item) == "legendary":
        # Provider's documented enhancement is cumulative; rarity disambiguates +100.
        level = raw - 100 if raw >= 100 else raw
        if 0 <= level <= 100:
            return level, BADGES[min(level//20,5)]
    return raw, "#805d39"

@lru_cache(maxsize=1)
def asset_index():
    if not ASSETS.is_file():
        return {}
    with ZipFile(ASSETS) as z:
        result = {}
        for path in z.namelist():
            p = Path(path)
            if p.suffix.lower() not in (".png",".jpg",".jpeg",".webp") or "__MACOSX" in p.parts:
                continue
            stem = re.sub(r"_[0-9a-f]{8}$","",p.stem.lower())
            stem = stem.replace("seaboteur","saboteur")
            stem = stem + "s" if stem.endswith("gauntlet") else stem
            if stem == "sniper gauntlet":
                stem += "s"
            category = p.parent.name if p.parent.name in ("portraits","widgets","stars","class_rarity") else "gear"
            key = (category,normalize(stem))
            if key in result:
                result[key] = None
            else:
                result[key] = path
        return result

def local_asset(category, name):
    try:
        path = asset_index().get((category,normalize(name)))
        if not path:
            return None
        with ZipFile(ASSETS) as z:
            return z.read(path)
    except (OSError,ValueError,KeyError):
        return None

def icon_bytes(item, fetched, category, name):
    for key in ("icon","icon_url","image_url"):
        url = item.get(key)
        if isinstance(url,str) and fetched.get(url):
            return fetched[url]
    return local_asset(category,name)

def paste_icon(canvas, data, box):
    if not data:
        return False
    try:
        with Image.open(io.BytesIO(data)) as im:
            if im.width * im.height > 4_000_000:
                return False
            icon = ImageOps.contain(im.convert("RGBA"),(box[2]-box[0],box[3]-box[1]))
        canvas.paste(icon,(box[0]+(box[2]-box[0]-icon.width)//2,
                           box[1]+(box[3]-box[1]-icon.height)//2),icon)
        return True
    except (OSError,ValueError,Image.DecompressionBombError):
        return False

async def fetch_icons(items, fetch):
    urls = list(dict.fromkeys(i[k] for i in items for k in ("icon","icon_url","image_url")
                             if isinstance(i.get(k),str) and i[k].startswith("https://")))[:48]
    semaphore = asyncio.Semaphore(6)
    async def one(url):
        async with semaphore:
            return await fetch({"player":{"avatar_url":url}})
    return dict(zip(urls,await asyncio.gather(*(one(url) for url in urls))))

def star_progress(hero):
    label = str(hero.get("star_label") or "")
    match = re.search(r"(\d+)\s*[- ]?\s*star",label,re.I)
    tier = re.search(r"tier\s*(\d+)",label,re.I)
    if match:
        return min(5,int(match.group(1))), min(5,int(tier.group(1))) if tier else 0
    stars = hero.get("stars")
    if type(stars) is int and 0 <= stars <= 5:
        return stars,0
    return None

def stars(canvas,hero,x,y):
    progress = star_progress(hero)
    art = local_asset("stars","star")
    if progress is None or not art:
        label = hero.get("star_label") or hero.get("stars")
        if label is not None:
            wc._text(canvas,val(label),x+130,y+16,248,size=23)
        return
    try:
        with Image.open(io.BytesIO(art)) as im:
            full = ImageOps.contain(im.convert("RGBA"),(36,36))
        alpha = full.getchannel("A")
        gray = ImageOps.grayscale(full)
        full = ImageOps.colorize(gray, "#855009", "#fff4a0", mid="#e8a62c").convert("RGBA")
        full.putalpha(alpha)
        empty = ImageOps.colorize(gray, "#293342", "#81909d").convert("RGBA")
        empty.putalpha(full.getchannel("A"))
        for i in range(5):
            image = full if i < progress[0] else empty
            if i == progress[0] and progress[1]:
                # Six angular segments derived from the actual star artwork.
                mask = Image.new("L",full.size)
                ImageDraw.Draw(mask).pieslice((0,0,full.width-1,full.height-1),-120,-120+60*progress[1],fill=255)
                image = Image.composite(full,empty,mask)
            canvas.paste(image,(x+30+i*40,y),image)
    except (OSError,ValueError):
        wc._text(canvas,val(hero.get("star_label") or hero.get("stars")),x+130,y+16,248,size=23)

def gradient_tile(canvas, box, color, radius=16):
    x,y,w,h = box
    base = ImageColor.getrgb(color)
    mask = Image.new("L",(w,h))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),radius=radius,fill=255)
    shadow = Image.new("RGBA",(w+8,h+8))
    ImageDraw.Draw(shadow).rounded_rectangle((3,4,w+3,h+4),radius=radius,fill=(0,0,0,125))
    shadow = shadow.filter(ImageFilter.GaussianBlur(2))
    canvas.paste(shadow,(x-3,y-2),shadow)
    tile = Image.new("RGB",(w,h))
    d = ImageDraw.Draw(tile)
    for j in range(h):
        p=j/max(1,h-1)
        mix=.38*(1-p)
        shade=.88+.12*(1-p)
        rgb=tuple(round((v+(255-v)*mix)*shade) for v in base)
        d.line((0,j,w,j),fill=rgb)
    d.rounded_rectangle((1,1,w-2,h-2),radius=radius,outline=tuple(round(v*.68) for v in base),width=2)
    d.rounded_rectangle((3,3,w-4,h-4),radius=radius-3,outline=tuple(round(v+(255-v)*.23) for v in base),width=1)
    canvas.paste(tile,(x,y),mask)

def gear_slot(item):
    key=normalize(item.get("name"))
    for index,tokens in enumerate((("goggle","helmet","head","visor"),("gauntlet","glove","hand"),("belt","armor","waist"),("boot","shoe","feet"))):
        if any(token in key for token in tokens):
            return index
    key=normalize(item.get("slot"))
    for index,tokens in enumerate((("helmet","head","goggles"),("gloves","gauntlets","hand"),("armor","belt","waist"),("boots","feet"))):
        if key in tokens:
            return index
    return None

def tile(canvas,item,x,y,fetched,widget=False,hero_name=""):
    d=ImageDraw.Draw(canvas)
    color=RARITY["mythic"] if widget else RARITY.get(rarity(item),"#78818c")
    gradient_tile(canvas,(x,y,82,86),color)
    name=item.get("name") or item.get("slot")
    asset=icon_bytes(item,fetched,"widgets" if widget else "gear",hero_name if widget else name)
    if not paste_icon(canvas,asset,(x+8,y+13,x+74,y+66)):
        wc._text(canvas,val(name or ("Widget" if widget else "")),x+41,y+43,74,size=15,minimum=10,color="#ffffff")
    level=item.get("level") if widget else item.get("refine_level")
    if level is not None:
        wc._text(canvas,"Lv. "+val(level),x+41,y+75,75,size=16,minimum=12,color="#fff6d6",bold=True)
    if not widget:
        n,bg=enhancement(item)
        if n is not None:
            d.rounded_rectangle((x+40,y+3,x+79,y+20),radius=8,fill=bg)
            wc._text(canvas,"+"+str(n),x+59,y+11,36,size=14,minimum=10,color="#ffffff",bold=True)
        troop=item.get("troop_label") or item.get("troop")
        troop_names={"cavalry":"lancer","lancer":"cavalry","marksman":"archer","archer":"marksman"}
        badge=local_asset("class_rarity",troop) or local_asset("class_rarity",troop_names.get(str(troop).lower()))
        paste_icon(canvas,badge,(x-5,y-5,x+19,y+19))

def ordered_slots(heroes):
    result = [None]*5
    # Position is authoritative. Do not move an unknown-position hero into a known slot.
    positions = [h.get("position") for h in heroes]
    zero_based = any(type(p) is int and p == 0 for p in positions)
    for h in heroes:
        p = h.get("position")
        if type(p) is int:
            index = p if zero_based else p-1
            if 0 <= index < 5 and result[index] is None:
                result[index] = h
    # If positions are absent or ambiguous, retain all reported heroes as a list
    # rather than claiming their arrangement is verified.
    if sum(h is not None for h in result) != len(heroes):
        return None
    return result

def lineup_title(nickname):
    return f"{nickname.strip()}'s Lineup" if isinstance(nickname,str) and nickname.strip() else "Arena Lineup"

def arena_png(heroes,subtitle,fetched):
    slots=ordered_slots(heroes)
    if slots is None:
        return None
    header=wc._art("overview").crop((0,0,wc.W,218))
    wc._text(header,"Arena Defence",512,158,335,size=48,title=True,minimum=24)
    heading=wc._plain_row(62)
    wc._text(heading,lineup_title(subtitle),512,31,880,size=31,bold=True)
    row=wc._plain_row(716)
    for row_no,indexes in enumerate(((0,1),(2,3,4))):
        width=294
        gap=16
        start=(wc.W-(len(indexes)*width+(len(indexes)-1)*gap))//2
        y=10+row_no*354
        for j,i in enumerate(indexes):
            hero=slots[i]
            if hero is None:
                continue
            x=start+j*(width+gap)
            d=ImageDraw.Draw(row)
            d.rounded_rectangle((x,y,x+width-1,y+337),radius=17,fill="#111720",outline="#354153",width=2)
            d.line((x+17,y+2,x+width-18,y+2),fill="#be83e8",width=3)
            name=hero.get("name") or ""
            portrait=Image.new("RGB",(78,78),"#222b38")
            paste_icon(portrait,icon_bytes(hero,fetched,"portraits",name),(0,0,78,78))
            mask=Image.new("L",(78,78))
            ImageDraw.Draw(mask).rounded_rectangle((0,0,77,77),radius=12,fill=255)
            row.paste(portrait,(x+12,y+15),mask)
            wc._text(row,name,x+102,y+27,180,size=25,minimum=15,bold=True,color="#f2f4f8",anchor="lm")
            star_panel=Image.new("RGB",(264,38),"#1c2531")
            stars(star_panel,hero,0,1)
            star_panel=star_panel.resize((174,25),Image.Resampling.LANCZOS)
            row.paste(star_panel,(x+102,y+43))
            if hero.get("level") is not None:
                wc._text(row,"Lv. "+val(hero["level"]),x+102,y+83,178,size=19,color="#e4e8ef",anchor="lm")
            skills=[val(k["level"]) for k in objects(hero.get("skill_levels")) if k.get("level") is not None]
            if skills:
                wc._text(row,"Skills "+" / ".join(skills),x+14,y+111,266,size=17,color="#b4bfce",anchor="lm")
            weapon=hero.get("exclusive_gear")
            if not isinstance(weapon,dict):
                weapon={}
            if weapon or hero.get("exclusive_gear_level") is not None:
                weapon=dict(weapon)
                if weapon.get("level") is None:
                    weapon["level"]=hero.get("exclusive_gear_level")
                tile(row,weapon,x+14,y+137,fetched,True,name)
            gear=objects(hero.get("gear"))[:4]
            assigned={}
            unresolved=[]
            for item in gear:
                slot=gear_slot(item)
                if slot is not None and slot not in assigned:
                    assigned[slot]=item
                else:
                    unresolved.append(item)
            for index in range(4):
                if index not in assigned and unresolved:
                    assigned[index]=unresolved.pop(0)
            for index,item in assigned.items():
                col,dy=((1,0),(2,0),(0,98),(1,98))[index]
                tile(row,item,x+14+92*col,y+137+dy,fetched)
    return wc._combine([header,heading,row,wc._footer()])

def detailed_rows(payload):
    # Use the same canonical metrics, aliases and rank/value parsing as PvP.
    from .player_stats import METRICS, mapping, metric
    rows=[]
    player = mapping(payload.get("player"))
    ranks = mapping(payload.get("ranks"))
    seen=set()
    def add(name,value,rank=None):
        key=normalize(name)
        if value is not None and key not in seen:
            seen.add(key)
            rows.append((str(name),val(value),val(rank)))
    for spec in METRICS:
        label, *aliases = spec
        value, rank = metric(payload, spec)
        add(label, value if value is not None else "Not reported", rank)
        seen.update(normalize(alias) for alias in aliases)
    add("Furnace", ranks.get("furnace_level", player.get("furnace_level")), ranks.get("furnace_rank"))
    seen.add(normalize("Furnace Level"))
    for entry in objects(ranks.get("leaderboards")):
        if entry.get("name"):
            add(entry["name"],entry.get("value"),entry.get("state_rank"))
    troops=payload.get("troops")
    if isinstance(troops,dict):
        troops=troops.get("troops") or troops.get("items")
    for troop in objects(troops):
        if not troop.get("type"):
            continue
        text=[]
        if troop.get("tier") is not None:
            text.append("T"+val(troop["tier"]))
        if troop.get("fire_crystal_level") is not None:
            text.append("FC"+val(troop["fire_crystal_level"]))
        if text:
            add(str(troop["type"]).capitalize()," · ".join(text))
    return rows


def detailed_power_note(payload):
    from .player_stats import mapping, numeric
    response = mapping(payload.get("power_stats_response"))
    if not isinstance(response.get("stats"), dict):
        return "Power breakdown unavailable · try Detailed again later"
    age = response.get("age_seconds")
    if not numeric(age):
        return "Power breakdown · snapshot age unknown"
    mins = round(age / 60)
    hours, minutes = divmod(mins, 60)
    return f"Power breakdown · recorded {hours}h {minutes}m ago" if hours else f"Power breakdown · recorded {minutes}m ago"


def detailed_pngs(payload,subtitle):
    rows = detailed_rows(payload)
    columns=(("Statistic",65,410,"lm"),("Value",760,270,"rm"),("Rank",950,150,"rm"))
    return [wc.report_table_png("Detailed",subtitle,columns,rows[i:i+20], footer=detailed_power_note(payload))
            for i in range(0,len(rows),20)] or [wc.report_table_png("Detailed",subtitle,columns,[])]

def chief_rows(items):
    rows=[]
    for item in items:
        name=item.get("name") or item.get("slot") or "Equipment"
        details=[]
        for key,label in (("tier","Tier"),("star","Stars"),("strength_level","Strength"),("score","Score")):
            if item.get(key) is not None:
                details.append(label+" "+val(item[key]))
        rows.append((str(name)," · ".join(details)))
        for gem in objects(item.get("gems")):
            parts=[label+" "+val(gem[key]) for key,label in (("id","ID"),("level","Lv."),("value","Value")) if gem.get(key) is not None]
            if parts:
                rows.append(("Charm "+val(gem.get("slot"))," · ".join(parts)))
    return rows

def chief_pngs(items,subtitle):
    rows=chief_rows(items)
    columns=(("Equipment",65,350,"lm"),("Value",950,520,"rm"))
    return [wc.report_table_png("Chief Gear",subtitle,columns,rows[i:i+20])
            for i in range(0,len(rows),20)] or [wc.report_table_png("Chief Gear",subtitle,columns,[])]
