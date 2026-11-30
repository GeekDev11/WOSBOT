"""Watercolor intelligence cards. Reuse the approved painted artwork, not a redraw.

All data, including bar proportions, names, states, leads and day availability,
is rendered from the caller's snapshot. Artwork is bundled locally; no network.
"""
from functools import lru_cache
from pathlib import Path
import io
import zipfile

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

ARTWORK = Path(__file__).resolve().parents[1] / 'assets' / 'intel' / 'watercolor-artwork.zip'
W = 1024
INK = '#503a2c'
BLUE = '#285b87'
RED = '#a43c34'
MUTED = '#75665b'
# Coordinates of the actual painted rows, at the bundled 1024px width.
OV_EDGES = (413, 560, 710, 856, 1000, 1148, 1305)
OV_LABELS = ('active players', 'chief power', 'chief kills', 'troop power', 'migrant score', 'the labyrinth')


@lru_cache(maxsize=3)
def _art(name):
    with zipfile.ZipFile(ARTWORK) as z:
        with Image.open(io.BytesIO(z.read(name + '.jpg'))) as source:
            im = source.convert('RGB')
    if im.width != W:
        raise ValueError('Invalid watercolor artwork width')
    return im


def _stretch(im, box, size):
    return im.crop(box).resize(size, Image.Resampling.LANCZOS)


def _paper(im, box, *, source=None):
    """Fill a dynamic field with real blank watercolor paper, not a flat fill."""
    x0, y0, x1, y1 = box
    sample = source or _art('overview')
    tile = sample.crop((800, 428, 946, 471)) if source is None else source
    if tile.width < 1 or tile.height < 1:
        raise ValueError('Missing paper texture')
    # Keep the scale of the grain, mirror seams, and crop to exact bounds.
    patch = Image.new('RGB', (x1-x0, y1-y0))
    for y in range(0, patch.height, tile.height):
        for x in range(0, patch.width, tile.width):
            t = ImageOps.mirror(tile) if x//tile.width % 2 else tile
            if y//tile.height % 2:
                t = ImageOps.flip(t)
            patch.paste(t, (x,y))
    im.paste(patch, (x0,y0))


def _font(size, bold=False, text='', title=False):
    from .state_comparison_cards import _font as shared_font
    if title:
        import matplotlib
        return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / 'fonts' / 'ttf' / 'DejaVuSerif-Italic.ttf'), size)
    return shared_font(size, bold, text)


def _text(im, text, x, y, width, *, size=30, color=INK, bold=False, anchor='mm', title=False, minimum=19):
    from .state_comparison_cards import _draw_text, _safe
    text = _safe(text)
    d = ImageDraw.Draw(im)
    font = _font(size, bold, text, title)
    while size > minimum and d.textlength(text, font=font) > width:
        size -= 1
        font = _font(size, bold, text, title)
    _draw_text(d, (x,y), text, font, color, anchor, width)


def _label(im, label, x, y, width):
    words = str(label).split()
    if len(words) > 1 and len(label) > 10:
        cut = min(range(1,len(words)), key=lambda i: abs(len(' '.join(words[:i]))-len(' '.join(words[i:]))))
        _text(im, ' '.join(words[:cut]), x, y-17, width, size=31)
        _text(im, ' '.join(words[cut:]), x, y+17, width, size=31)
    else:
        _text(im,label,x,y,width,size=30)


def _header(title, first, second=None, *, svs=False, subtitle=""):
    source = _art('svs' if svs else 'overview')
    height = 355 if svs else 413
    im = source.crop((0,0,W,height))
    if svs:
        _text(im,title,512,82 if subtitle else 99,340,size=43,title=True,minimum=24)
        if subtitle:
            _text(im,subtitle,512,123,320,size=23,color=INK)
        _text(im,f'State {first}',313,279,235,size=34)
        _text(im,f'State {second}',710,279,235,size=34)
    else:
        _text(im,title,512,158,335,size=52,title=True,minimum=24)
        if second is not None:
            _text(im,f'State {first}',326,347,225,size=34)
            _text(im,f'State {second}',709,347,225,size=34)
        else:
            # Reuse the painted blue castle badge; remove both original badge
            # positions using actual snowy texture. Never display an opponent.
            # The background strip is painted snow from the same illustration.
            # Feather its edges and cut the actual blue castle badge out of the art.
            snow = source.crop((200,1350,490,1418)).resize((830,180),Image.Resampling.LANCZOS)
            mask = Image.new('L',snow.size)
            ImageDraw.Draw(mask).rectangle((12,7,817,176),fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(5))
            im.paste(snow,(100,218),mask)
            badge=source.crop((150,220,502,393))
            shape=Image.new('L',badge.size)
            d=ImageDraw.Draw(shape)
            d.rounded_rectangle((5,63,347,168),radius=53,fill=255)
            d.polygon([(94,85),(94,45),(119,45),(119,29),(147,29),(147,17),(174,0),(195,6),(195,36),(215,36),(215,51),(229,48),(229,31),(257,31),(257,64),(278,82)],fill=255)
            im.paste(badge,(336,220),shape.filter(ImageFilter.GaussianBlur(2)))
            _text(im,f'State {first}',512,347,225,size=34)
    return im


def _painted_bar(im, box, a, b):
    from .state_comparison_cards import number
    if not (number(a) and number(b) and a+b):
        return
    x0,y0,x1,y1=box
    width,height=x1-x0,y1-y0
    source=_art('overview')
    left = source.crop((477,482,726,498))
    right = source.crop((741,482,940,498))
    split=max(0,min(width,round(width*a/(a+b))))
    stripe=Image.new('RGB',(width,height))
    if split:
        stripe.paste(left.resize((split,height),Image.Resampling.LANCZOS),(0,0))
    if split<width:
        stripe.paste(right.resize((width-split,height),Image.Resampling.LANCZOS),(split,0))
    mask=Image.new('L',(width,height))
    ImageDraw.Draw(mask).rounded_rectangle((0,0,width-1,height-1),radius=height//2,fill=255)
    im.paste(stripe,(x0,y0),mask)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((x0,y0,x1-1,y1-1),radius=height//2,outline='#8b7773',width=1)
    if 0<split<width:
        d.line((x0+split,y0+1,x0+split,y1-2),fill='#fff0df',width=2)


def _lead(a,b,first,second):
    from .state_comparison_cards import number, compact
    if not (number(a) and number(b)):
        return 'Comparison unavailable', MUTED
    if a == b:
        return 'Tied', INK
    return f'State {first if a>b else second} leads +{compact(abs(a-b))}', BLUE if a>b else RED


def _pending(label,a,b):
    from .state_comparison_cards import number
    return (not number(a) and not number(b) and str(label).startswith('Day ') and
            str(label).rsplit(' · ',1)[-1].casefold().replace('_',' ') in
            {'available soon','not started','upcoming','pending','locked'})


def _overview_row(label, left, right, a, b, first, second, index, *, full_scores=False):
    from .state_comparison_cards import compact, fmt
    source=_art('overview')
    top,bottom=OV_EDGES[index:index+2]
    row=source.crop((0,top,W,bottom))
    h=row.height
    # Original left artwork is preserved; only the old, fixed painted bar and
    # crown are cleared, using the original parchment texture.
    _paper(row,(452,12,965,h-10))
    _label(row,label,344,h//2,164)
    show=fmt if full_scores or str(label).casefold()=='active players' else compact
    _text(row,show(a),583,40,232,size=34,bold=True,color=BLUE)
    _text(row,show(b),838,40,232,size=34,bold=True,color=RED)
    _painted_bar(row,(469,66,950,88),a,b)
    lead,color=_lead(a,b,first,second)
    _text(row,lead,710,112,473,size=26,color=color)
    return row


def _plain_row(height):
    source=_art('overview')
    # Keep the hand-painted parchment edge and row separators, replacing just
    # the center so a rank or any metric can use the space without wrong icons.
    row=_stretch(source,(0,560,W,710),(W,height))
    _paper(row,(48,4,978,height-3))
    return row


def _comparison_row(label,left,right,a,b,first,second,*,full_scores=False):
    from .state_comparison_cards import compact,fmt
    row=_plain_row(150)
    ranked=bool(left or right)
    _text(row,label,512,20,875,size=27,bold=True)
    if ranked:
        _text(row,left,73,50,420,size=29,anchor='lm')
        _text(row,right,951,50,420,size=29,anchor='rm')
    y=84 if ranked else 57
    show=fmt if full_scores or str(label).casefold()=='active players' else compact
    _text(row,show(a),75,y,400,size=33,color=BLUE,bold=True,anchor='lm')
    _text(row,show(b),949,y,400,size=33,color=RED,bold=True,anchor='rm')
    _painted_bar(row,(75,106,949,123),a,b)
    lead,color=_lead(a,b,first,second)
    _text(row,lead,512,135,850,size=23,color=color)
    return row


def _svs_row(label,left,right,a,b,first,second,*,index):
    from .state_comparison_cards import fmt,number
    source=_art('svs')
    # Both templates contain real painted calendar or preparation icons.
    # No fixed score boxes or prepainted bars are used for dynamic content.
    source_row=source.crop((0,355,W,472)) if index==0 else source.crop((0,591,W,689))
    h=146
    row=source_row.resize((W,h),Image.Resampling.LANCZOS)
    _paper(row,(179,9,967,h-9))
    label=str(label)
    pending = _pending(label,a,b)
    _text(row,label.split(' · ',1)[0] if pending else label,574,24,752,size=28,bold=True)
    if pending:
        _text(row,'Not started',574,86,725,size=31,color=MUTED)
        return row
    if not number(a) and not number(b):
        _text(row,'Scores unavailable',574,86,725,size=30,color=MUTED)
        return row
    _text(row,fmt(a),194,59,361,size=29,color=BLUE,bold=True,anchor='lm')
    _text(row,fmt(b),950,59,361,size=29,color=RED,bold=True,anchor='rm')
    _painted_bar(row,(194,86,950,104),a,b)
    lead,color=_lead(a,b,first,second)
    _text(row,lead,572,126,740,size=24,color=color)
    return row


def _footer(*,svs=False,scout=False,footer=''):
    source=_art('scout' if scout else 'svs' if svs else 'overview')
    # Include the original painted snow, fence, lantern and berries.
    top=1165 if scout else 994 if svs else 1305
    bottom=source.height
    im=source.crop((0,top,W,bottom))
    if footer:
        # Season only; no source branding or refresh note.
        _paper(im,(380,4,644,44))
        _text(im,footer,512,24,250,size=24)
    return im


def _combine(parts):
    im=Image.new('RGB',(W,sum(p.height for p in parts)))
    y=0
    for part in parts:
        im.paste(part,(0,y));y+=part.height
    stream=io.BytesIO()
    im.save(stream,format='PNG',optimize=True)
    return stream.getvalue()


def card_png(title,first,second,rows,footer='',*,full_scores=False):
    rows=list(rows)
    svs=full_scores and bool(rows) and str(rows[0][0]).casefold()=='total preparation'
    if svs:
        parts=[_header(title,first,second,svs=True,subtitle=footer)]
        parts.extend(_svs_row(*r,first,second,index=i) for i,r in enumerate(rows))
    else:
        parts=[_header(title,first,second)]
        for r in rows:
            label=str(r[0]).casefold()
            if label in OV_LABELS and not (r[1] or r[2]):
                parts.append(_overview_row(*r,first,second,OV_LABELS.index(label),full_scores=full_scores))
            else:
                parts.append(_comparison_row(*r,first,second,full_scores=full_scores))
    if footer and not svs:
        note = _plain_row(65)
        _text(note,footer,512,32,890,size=24,color=MUTED)
        parts.append(note)
    parts.append(_footer(svs=svs))
    return _combine(parts)


def scout_png(title,state,entries,footer=''):
    from .state_comparison_cards import fmt
    entries=list(entries)[:20]
    parts=[_header('State Scout',state)]
    row=_plain_row(62)
    _text(row,f'{title} · Top {len(entries)}',512,31,880,size=32,bold=True)
    parts.append(row)
    for entry in entries:
        row=_plain_row(70)
        rank=entry.get('rank','—')
        name=str(entry.get('name') or 'Unknown')
        # A blue rank marker painted over parchment; no red badge or vs bars.
        d=ImageDraw.Draw(row)
        d.rounded_rectangle((62,12,119,58),radius=12,fill='#d7e4f0',outline=BLUE,width=2)
        _text(row,rank,90,35,48,size=28,color=BLUE,bold=True)
        _text(row,name,142,35,475,size=32,anchor='lm')
        _text(row,fmt(entry.get('score')),950,35,325,size=31,color=BLUE,bold=True,anchor='rm')
        parts.append(row)
    if footer:
        note = _plain_row(55)
        _text(note,footer,512,27,890,size=24,color=MUTED)
        parts.append(note)
    parts.append(_footer(scout=True))
    return _combine(parts)


def report_table_png(title, subtitle, columns, rows, footer=''):
    """Render a bounded report using the original painted parchment and snow."""
    rows = list(rows)
    if len(rows) > 20:
        raise ValueError("Report pages support at most 20 rows")
    if not columns:
        raise ValueError("Report requires columns")
    # Keep the painted title ribbon and winter scenery, without state badges.
    header = _art('overview').crop((0, 0, W, 218))
    _text(header, title, 512, 158, 335, size=48, title=True, minimum=24)
    parts = [header]
    h = _plain_row(66)
    _text(h, subtitle, 512, 32, 880, size=30, bold=True)
    parts.append(h)
    h = _plain_row(55)
    for label, x, width, anchor in columns:
        _text(h, label, x, 27, width, size=26, bold=True, anchor=anchor)
    parts.append(h)
    # Constrain each cell to its allocated horizontal region, so long names cannot overlap adjacent values.
    fitted = []
    for index, (label, x, width, anchor) in enumerate(columns):
        # Respect explicit column boundaries; anchor positions are not column centers.
        bounds = [max(52, x-width if anchor == 'rm' else x-width/2 if anchor == 'mm' else x),
                  min(972, x+width if anchor == 'lm' else x+width/2 if anchor == 'mm' else x)]
        fitted.append((label, x, max(20, int(bounds[1]-bounds[0])), anchor))
    for values in rows:
        h = _plain_row(67)
        for value, (label, x, width, anchor) in zip(values, fitted):
            value = str(value)
            color = BLUE if value.startswith('T11') else '#72518b' if value.startswith('T12') else MUTED if value == 'Unknown' else INK
            if str(label).casefold() == 'change':
                color = '#39764c' if value.startswith('+') or value == 'Upgraded' else RED if value.startswith('-') or value == 'Decreased' else MUTED
            _text(h, value, x, 33, width, size=30, color=color, anchor=anchor)
        parts.append(h)
    if not rows:
        h = _plain_row(70)
        _text(h, 'No records found', 512, 35, 850, size=30)
        parts.append(h)
    if footer:
        h = _plain_row(55)
        _text(h, footer, 512, 27, 900, size=22, color=MUTED)
        parts.append(h)
    parts.append(_footer())
    return _combine(parts)


def image_only(embed, filename):
    """Use only after a complete report has rendered successfully.
    Keep the original embed untouched for text fallback.
    """
    import discord
    result = discord.Embed()
    result.set_image(url=f"attachment://{filename}")
    return result


def insert_profile_portrait(png, portrait):
    """Add a portrait row within the original artwork, without replacing the painted header."""
    from PIL import ImageDraw
    try:
        with Image.open(io.BytesIO(portrait)) as source:
            if source.width * source.height > 4_000_000:
                return png
            avatar = ImageOps.fit(source.convert("RGB"), (140, 140), Image.Resampling.LANCZOS)
        with Image.open(io.BytesIO(png)) as source:
            card = source.convert("RGB")
        row = _plain_row(180)
        mask = Image.new("L", avatar.size)
        ImageDraw.Draw(mask).ellipse((0, 0, 139, 139), fill=255)
        row.paste(avatar, ((W-140)//2, 20), mask)
        ImageDraw.Draw(row).ellipse(((W-140)//2, 20, (W+140)//2-1, 159), outline=BLUE, width=3)
        return _combine([card.crop((0,0,W,218)), row, card.crop((0,218,W,card.height))])
    except Exception:
        return png
