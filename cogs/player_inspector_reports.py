"""Player Inspector reports, using the original bundled watercolor artwork."""
import io
import re
import asyncio
from functools import lru_cache
from pathlib import Path
from zipfile import ZipFile
from PIL import Image, ImageDraw, ImageOps, ImageEnhance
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
        empty = ImageEnhance.Brightness(ImageOps.grayscale(full).convert("RGBA")).enhance(.45)
        empty.putalpha(full.getchannel("A"))
        for i in range(5):
            image = full if i < progress[0] else empty
            if i == progress[0] and progress[1]:
                # Six angular segments derived from the actual star artwork.
                mask = Image.new("L",full.size)
                ImageDraw.Draw(mask).pieslice((0,0,full.width-1,full.height-1),-90,-90+60*progress[1],fill=255)
                image = Image.composite(full,empty,mask)
            canvas.paste(image,(x+30+i*40,y),image)
    except (OSError,ValueError):
        wc._text(canvas,val(hero.get("star_label") or hero.get("stars")),x+130,y+16,248,size=23)

def tile(canvas,item,x,y,fetched,widget=False,hero_name=""):
    d = ImageDraw.Draw(canvas)
    color = RARITY["mythic"] if widget else RARITY.get(rarity(item),"#b7aa96")
    d.rounded_rectangle((x,y,x+80,y+102),radius=9,fill=color,outline="#94724e",width=1)
    name = item.get("name") or item.get("slot")
    asset = icon_bytes(item,fetched,"widgets" if widget else "gear",hero_name if widget else name)
    if not paste_icon(canvas,asset,(x+5,y+13,x+75,y+77)):
        wc._text(canvas,val(name or ("Widget" if widget else "")),x+40,y+48,73,size=15,minimum=11,color="#ffffff")
    level = item.get("level") if widget else item.get("refine_level")
    if level is not None:
        wc._text(canvas,"Lv. "+val(level),x+40,y+89,74,size=17,minimum=13,color="#ffffff",bold=True)
    if not widget:
        n,bg = enhancement(item)
        if n is not None:
            d.rounded_rectangle((x+30,y-5,x+80,y+18),radius=6,fill=bg)
            wc._text(canvas,"+"+str(n),x+55,y+6,46,size=17,minimum=12,color="#ffffff",bold=True)
        troop = item.get("troop_label") or item.get("troop")
        if str(troop).lower()=="cavalry":
            troop="lancer"
        paste_icon(canvas,local_asset("class_rarity",troop),(x+1,y+1,x+23,y+23))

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

def arena_png(heroes,subtitle,fetched):
    slots = ordered_slots(heroes)
    if slots is None:
        return None
    header = wc._art("overview").crop((0,0,wc.W,218))
    wc._text(header,"Arena Defence",512,158,335,size=48,title=True,minimum=24)
    heading = wc._plain_row(62)
    wc._text(heading,subtitle,512,31,880,size=30,bold=True)
    parts = [header,heading]
    for indexes in ((0,1),(2,3,4)):
        row = wc._plain_row(440)
        width = 294
        gap = 16
        start = (wc.W-(len(indexes)*width+(len(indexes)-1)*gap))//2
        for j,i in enumerate(indexes):
            hero = slots[i]
            if hero is None:
                continue
            x = start+j*(width+gap)
            center = x+width//2
            ImageDraw.Draw(row).rounded_rectangle((x,10,x+width,430),radius=15,outline="#c1a17c",width=2)
            name = hero.get("name") or ""
            paste_icon(row,icon_bytes(hero,fetched,"portraits",name),(center-60,17,center+60,137))
            wc._text(row,name,center,157,270,size=27,bold=True)
            stars(row,hero,x+17,178)
            fields = []
            if hero.get("level") is not None:
                fields.append("Lv. "+val(hero["level"]))
            if hero.get("power") is not None:
                fields.append(val(hero["power"]))
            wc._text(row," · ".join(fields),center,232,275,size=22)
            skills = [val(s["level"]) for s in objects(hero.get("skill_levels")) if s.get("level") is not None]
            if skills:
                wc._text(row,"Skills "+" / ".join(skills),center,259,275,size=18)
            weapon = hero.get("exclusive_gear")
            if not isinstance(weapon,dict):
                weapon = {}
            if weapon or hero.get("exclusive_gear_level") is not None:
                weapon = dict(weapon)
                if weapon.get("level") is None:
                    weapon["level"] = hero.get("exclusive_gear_level")
                tile(row,weapon,center-42,285,fetched,True,name)
            for k,item in enumerate(objects(hero.get("gear"))[:4]):
                # Four smaller gear tiles fit under the portrait, surrounding widget.
                # Two on either side at the same scale in a two-row arrangement.
                gx = x+7 if k%2==0 else x+207
                gy = 278 if k<2 else 0
                if k>=2:
                    gy=0
                    # Upper side tiles flank the portrait, not the name or stars.
                    gy=24
                tile(row,item,gx,gy,fetched)
        parts.append(row)
    parts.append(wc._footer())
    return wc._combine(parts)

def detailed_rows(payload):
    rows=[]
    player = payload.get("player")
    if not isinstance(player,dict):
        player={}
    ranks = payload.get("ranks")
    if not isinstance(ranks,dict):
        ranks={}
    seen=set()
    def add(name,value,rank=None):
        key=normalize(name)
        if value is not None and key not in seen:
            seen.add(key)
            rows.append((str(name),val(value),val(rank)))
    for key,label in (("power","Power"),("kills","Kills"),("furnace_level","Furnace"),
                      ("migrant_score","Migrant Score"),("labyrinth","Labyrinth")):
        rankkey="furnace_rank" if key=="furnace_level" else key.replace("_score","")+"_rank"
        add(label,ranks.get(key,player.get(key)),ranks.get(rankkey))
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

def detailed_pngs(payload,subtitle):
    rows = detailed_rows(payload)
    columns=(("Statistic",65,410,"lm"),("Value",760,270,"rm"),("Rank",950,150,"rm"))
    return [wc.report_table_png("Detailed",subtitle,columns,rows[i:i+20])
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
