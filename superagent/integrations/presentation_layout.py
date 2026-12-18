"""Measure editable PowerPoint text before committing space to each exhibit."""

import io
import math
import re
from decimal import Decimal
from functools import lru_cache
from itertools import zip_longest

from PIL import Image, ImageFont, ImageOps
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Inches, Pt

from .presentation_charts import WorkbookData

WIDTH, HEIGHT = 13 + 1/3, 7.5
MARGIN = .72
CONTENT = WIDTH - 2 * MARGIN
INK, WHITE = '#101B33', '#FFFFFF'
FONT = 'Arial'


def rgb(value):
    return RGBColor.from_string(value[1:].upper())


def mix(base, other, amount):
    return '#' + ''.join(f'{round(x + (y-x)*amount):02X}' for x, y in zip(rgb(base), rgb(other)))


def luminance(value):
    def linear(channel):
        v = channel / 255
        return v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
    return sum(k * linear(c) for k, c in zip((.2126, .7152, .0722), rgb(value)))


def contrast(a, b):
    lo, hi = sorted((luminance(a), luminance(b)))
    return (hi + .05) / (lo + .05)


def readable(accent, background, minimum=4.5):
    target = max((WHITE, '#060C19'), key=lambda c: contrast(c, background))
    for step in range(11):
        color = mix(accent, target, step / 10)
        if contrast(color, background) >= minimum:
            return color
    return target


@lru_cache(maxsize=2)
def _font(bold):
    # Liberation Sans has Arial metrics on Linux. No dependency on a desktop or fontconfig.
    style = 'Bold' if bold else 'Regular'
    for name in ('arialbd.ttf' if bold else 'arial.ttf',
                 '/System/Library/Fonts/Supplemental/Arial' + (' Bold' if bold else '') + '.ttf',
                 f'LiberationSans-{style}.ttf', 'DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf'):
        try:
            return ImageFont.truetype(name, 100)
        except OSError:
            pass
    return None


@lru_cache(maxsize=2048)
def glyph_width(character, bold):
    # Cache individual glyphs only. Text fragments must not survive the request.
    font = _font(bold)
    if font and font.getbbox(character)[2]:
        return font.getlength(character) / 100
    if character.isspace():
        return .32
    return 1.0 if ord(character) >= 0x2E80 else (.79 if character.isupper() else .63)


def measure(text, bold=False):
    return sum(glyph_width(ch, bold) for ch in text)


def lines(text, width, size, bold=False):
    """Estimate wrapping with headroom for kerning and equivalent fonts on other hosts."""
    limit = width * 72 / size * .945
    count, used = 1, 0
    for word in text.split():
        length = measure(word, bold)
        space = glyph_width(' ', bold) if used else 0
        if used and used + space + length > limit:
            count += 1
            used = space = 0
        if length > limit:
            for char in word:
                step = glyph_width(char, bold)
                if used + step > limit:
                    count += 1
                    used = 0
                used += step
        else:
            used += space + length
    return count


def text_height(text, width, size, bold=False):
    return lines(text, width, size, bold) * size * 1.25 / 72 if text else 0


def font_style(font, size, color, bold=False):
    font.name = FONT
    font.size = Pt(size)
    font.bold = bold
    font.color.rgb = rgb(color)


def label(slide, role, text, x, y, width, height, size, color, *, bold=False, bullet=None):
    if not text:
        return
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height))
    box.name = role
    frame = box.text_frame
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.word_wrap = True
    frame.vertical_anchor = MSO_ANCHOR.TOP
    frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    frame.text = ' '.join(text.split())
    paragraph = frame.paragraphs[0]
    paragraph.space_before = paragraph.space_after = Pt(0)
    font_style(paragraph.font, size, color, bold)
    if bullet:
        props = paragraph._p.get_or_add_pPr()
        props.set('marL', str(int(Inches(.34))))
        props.set('indent', str(-int(Inches(.34))))
        fill = OxmlElement('a:buClr')
        color_node = OxmlElement('a:srgbClr')
        color_node.set('val', bullet[1:])
        fill.append(color_node)
        props.insert(0, fill)
        char = OxmlElement('a:buChar')
        char.set('char', '•')
        props.insert(1, char)


def prepare_picture(data, original=None):
    """Keep only the visible area of an original, dropping metadata and hidden margins."""
    try:
        with Image.open(io.BytesIO(data), formats=('PNG', 'JPEG', 'WEBP', 'GIF', 'BMP', 'TIFF')) as source:
            if source.width * source.height > 64_000_000:
                raise ValueError('Уменьшите разрешение иллюстрации до 64 мегапикселей')
            lossless = original is not None and source.format == 'PNG'
            source.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            ImageOps.exif_transpose(source, in_place=True)
            if original is not None:
                w, h = source.size
                area = (max(0, original.crop_left)*w, max(0, original.crop_top)*h,
                        (1-max(0, original.crop_right))*w, (1-max(0, original.crop_bottom))*h)
                if area[2]-area[0] < 1 or area[3]-area[1] < 1:
                    raise ValueError('Некорректное кадрирование исходной иллюстрации')
                source = source.crop(area)
            alpha = 'A' in source.getbands() or 'transparency' in source.info
            stream = io.BytesIO()
            with source.convert('RGBA' if alpha else 'RGB') as image:
                image.info.clear()
                image.save(stream, format='PNG' if alpha or lossless else 'JPEG', quality=92)
                return stream.getvalue(), image.width / image.height
    except (OSError, EOFError, SyntaxError, Image.DecompressionBombError):
        raise ValueError('Не удалось прочитать изображение. Выберите другой слайд.') from None


def picture(slide, data, item, x, y, width, height):
    # Crop generated artwork in PowerPoint. Fit reused pictures without trimming labels.
    blob, aspect = data
    ratio = aspect / (width / height)
    if item.source_slide:
        w, h = min(width, height * aspect), min(height, width / aspect)
        x, y = x + (width-w)/2, y + (height-h)/2
        width, height = w, h
    pic = slide.shapes.add_picture(io.BytesIO(blob), Inches(x), Inches(y), Inches(width), Inches(height))
    if not item.source_slide:
        if ratio > 1:
            pic.crop_left = pic.crop_right = (1 - 1/ratio) / 2
        elif ratio < 1:
            pic.crop_top = pic.crop_bottom = (1 - ratio) / 2
    pic._element.nvPicPr.cNvPr.set('descr', item.illustration or item.title)


def _paragraphs(item):
    # Remove exact echoes only. Keep numbers, punctuation, qualifications and notes.
    seen, points = set(), []
    for text in [item.title, item.subtitle, *item.points]:
        key = ' '.join(text.split())
        points.append(text if key and key not in seen else '')
        seen.add(key)
    return points[0], points[1], list(filter(None, points[2:]))


def _mark(shapes, name, kind, x, y, width, height, color):
    shape = shapes.add_shape(kind, Inches(x), Inches(y), Inches(width), Inches(height))
    shape.name = name
    shape.fill.solid()
    shape.fill.fore_color.rgb = rgb(color)
    shape.line.fill.background()
    # Avoid theme shadows on small markers in PowerPoint and Impress.
    style = shape.element.find(qn('p:style'))
    if style is not None:
        shape.element.remove(style)
    return shape


def _artwork(slide, scenario, colors):
    """Keep the cover illustration editable as a single native group."""
    group = slide.shapes.add_group_shape()
    group.name = 'Cover motif'
    x, y, side = WIDTH-MARGIN-4.1, (HEIGHT-4.1)/2, 4.1

    def mark(kind, dx, dy, w, h, tone):
        return _mark(group.shapes, 'Accent', kind, x+dx, y+dy, w, h, mix(*colors, tone))

    rect, dot = MSO_SHAPE.RECTANGLE, MSO_SHAPE.OVAL
    if scenario == 'data':
        # Abstract texture only, with no axis, legend or invented values.
        pitch = side / 7
        for i in range(7):
            for j in range(7):
                t = (1 + math.cos(math.hypot(i-1, j-5) * 1.05)) / 2
                d = .13 + .39*t
                mark(dot, pitch*(i+.5)-d/2, pitch*(j+.5)-d/2, d, d, t)
    elif scenario == 'creative':
        for i in range(4):
            for j in range(4):
                turn = i % 2 == j % 2
                tile = mark(MSO_SHAPE.RIGHT_TRIANGLE, i*1.04, j*1.04, .98, .98, (i+j)/6)
                tile.rotation = 90 * (2*(j % 2) + int(turn))
    elif scenario == 'training':
        mark(dot, 0, 0, 1.97, 1.97, 0)
        mark(MSO_SHAPE.RIGHT_TRIANGLE, 2.13, 0, 1.97, 1.97, 1)
        mark(rect, 0, 2.13, 1.97, 1.97, .44)
        mark(dot, 2.13, 2.13, 1.97, 1.97, 1)
    elif scenario == 'story':
        mark(dot, .72, 0, 2.66, 2.66, 0)
        for i in range(9):
            mark(rect, .17*i, 2.78+.15*i, side-.34*i, .115-.008*i, .35+.08*i)
    elif scenario == 'pitch':
        for i in range(15):
            t = i / 14
            start = 1.34*math.sin(math.pi*t)
            mark(rect, start, i*.276, side-start-1.6*t, .225, t)
    else:
        for i in range(21):
            t = i / 20
            top = .64 * (1 + math.sin(4.6*t + .74))
            bottom = side - .64 * (1 + math.sin(4.6*t + 1.97))
            mark(rect, i*.197, top, .158, bottom-top, t)


def cover(slide, design, item, ink, muted, colors):
    from superagent.core.presentation_profiles import PROFILES, profile_for

    title, subtitle, points = _paragraphs(item)
    width = CONTENT - 4.7
    for size in range(60, 31, -2):
        head = text_height(title, width, size, True)
        sub_size = max(17, min(23, size // 2))
        sub = text_height(subtitle, width, sub_size)
        details = [text_height(p, width-.34, 18) for p in points]
        height = head + (.26 + sub if subtitle else 0) + sum(h + .18 for h in details)
        if height <= HEIGHT - 1.65:
            break
    else:
        return False
    y = (HEIGHT - height) / 2
    label(slide, 'Title', title, MARGIN, y, width, head, size, ink, bold=True)
    label(slide, 'Subtitle', subtitle, MARGIN, y+head+.26, width, sub, sub_size, muted)
    row_y = y + head + (.26 + sub if subtitle else 0)
    for point, h in zip(points, details):
        label(slide, 'Point', point, MARGIN, row_y+.18, width, h, 18, ink, bullet=colors[0])
        row_y += h+.18
    _mark(slide.shapes, 'Cover key', MSO_SHAPE.RECTANGLE, MARGIN, y-.3, .88, .082, colors[0])
    _mark(slide.shapes, 'Cover key', MSO_SHAPE.RECTANGLE, MARGIN+.98, y-.3, .31, .082, colors[1])
    # A model may use the recommended colors or a custom brand palette.
    palette = (design.accent.upper(), design.secondary.upper())
    style = next((p for p in PROFILES if (p['accent'], p['secondary']) == palette), None)
    style = style or profile_for(f'{design.topic} {title} {design.style}')
    _artwork(slide, style['id'], colors)
    return True


def story(slide, item, x, width, ink, accent, *, hero=False, height=HEIGHT):
    title, subtitle, points = _paragraphs(item)
    # Choose the largest type scale that fits the real content. Preserve every
    # point at the same size, with a second layout for dense illustrated slides.
    title_size = 47 if hero else 36
    if hero and len(title) < 33 and not points:
        # A compact headline gets display type, but avoid reserving an
        # extra line for the last short word if a small reduction fits it.
        title_size = 62
        while title_size > 47 and lines(title, width, title_size, True) > 1:
            title_size -= 1
    for scale in range(20):
        ts = max(25, title_size - scale * 2)
        ss = max(16, 23 - scale)
        ps = max(16, 22 - scale)
        heights = [text_height(title, width, ts, True), text_height(subtitle, width, ss)]
        heights += [text_height(point, width - .34, ps) for point in points]
        gaps = [0, .20 if subtitle else 0] + ([.40] + [.18] * (len(points)-1) if points else [])
        total = sum(heights) + sum(gaps)
        if total <= height - 1.18:
            break
    if total > height - 1.18:
        return False
    y = (height - total) * .46
    label(slide, 'Title', title, x, y, width, heights[0], ts, ink, bold=True)
    y += heights[0] + gaps[1]
    label(slide, 'Subtitle', subtitle, x, y, width, heights[1], ss, ink)
    y += heights[1]
    for i, point in enumerate(points):
        y += gaps[i+2]
        label(slide, 'Point', point, x, y, width, heights[i+2], ps, ink, bullet=accent)
        y += heights[i+2]
    return True


def heading_height(item, slide=None, ink=None, muted=None):
    title, subtitle, _ = _paragraphs(item)
    size = 33
    while size > 26 and text_height(title, CONTENT, size, True) > 1.2:
        size -= 1
    height = text_height(title, CONTENT, size, True)
    y = .53
    if slide is not None:
        label(slide, 'Title', title, MARGIN, y, CONTENT, height, size, ink, bold=True)
    y += height
    if subtitle:
        height = text_height(subtitle, CONTENT, 18)
        y += .12
        if slide is not None:
            label(slide, 'Subtitle', subtitle, MARGIN, y, CONTENT, height, 18, muted)
        y += height
    return y + .34


def _fragments(text):
    return [' '.join(line.split()) for line in text.splitlines() if line.strip()]


def _entry(point):
    # A hard break is meaningful even when the heading contains a colon or dash.
    rows = _fragments(point)
    if len(rows) > 1:
        return rows[0], '\n'.join(rows[1:])
    # Split an explicit heading only. Keep URLs, numeric ranges and times intact.
    point = ' '.join(point.split())
    match = re.fullmatch(r'(.{1,32}?)(?:\s+[—–-]\s+|:\s+)(.+)', point)
    return match.groups() if match else ('', point)


def structured_columns(item):
    return (item.layout == 'columns' and len(item.points) >= 2
            and all(len(_fragments(p)) >= 2 for p in item.points))


def split_text(slide, item, ink, muted, accent, bg):
    """Without artwork, give the conclusion its own column opposite the evidence."""
    title, subtitle, points = _paragraphs(item)
    if len(points) < 2:
        return False
    left = CONTENT * .42
    right = CONTENT - left - .62
    for step in range(9):
        ts, ps, ss = 42 - step * 2, max(17, 23 - step), max(16, 20 - step)
        head = text_height(title, left, ts, True)
        sub = text_height(subtitle, left, ss)
        heights = [text_height(point, right - .34, ps) for point in points]
        body = sum(heights) + .38 * (len(points) - 1)
        if max(head + .22 + sub, body) <= HEIGHT - 1.3:
            break
    else:
        return False
    y = (HEIGHT - head - .22 - sub) * .46
    label(slide, 'Title', title, MARGIN, y, left, head, ts, readable(accent, bg), bold=True)
    label(slide, 'Subtitle', subtitle, MARGIN, y+head+.22, left, sub, ss, muted)
    y = (HEIGHT - body) * .46
    for point, h in zip(points, heights):
        label(slide, 'Point', point, MARGIN + left + .62, y, right, h, ps, ink, bullet=accent)
        y += h + .38
    return True


def _across(entries, top, layout):
    """Measure paired facts by row so a wrapped line never shifts its neighbours."""
    timeline = layout == 'timeline'
    count = len(entries)
    gap = .4 if timeline or count > 2 else .82
    width = (CONTENT - gap * (count - 1)) / count
    available = HEIGHT - top - .55
    columns = [[text] if timeline else _fragments(text) for _, text in entries]
    rows = list(zip_longest(*columns, fillvalue=''))
    body_start = 22 if timeline or count > 2 else (25 if entries[0][0] else 31)
    title_start = 31 if timeline or count > 2 else 38
    for step in range(16):
        title_size = max(18, title_start - step * 2)
        body_size = max(16, body_start - step)
        heading = max(text_height(name, width, title_size, True) for name, _ in entries)
        heights = [max(text_height(value, width, body_size) for value in row) for row in rows]
        free = available - heading - sum(heights) - .55
        if free < .18 * (len(rows)-1):
            continue
        if timeline and (heading > 1.15 or sum(heights) > 2.45):
            # Long milestones are easier to scan in rows than in narrow columns.
            return
        spacing = min(.46, free / max(1, len(rows)-1))
        y = top + (free - spacing*(len(rows)-1)) * .43
        parts = []
        for i, (name, _) in enumerate(entries):
            x = MARGIN + (width + gap) * i
            kind = {'timeline':'Milestone', 'compare':'Alternative', 'columns':'Column title'}[layout]
            pigment = i % 2
            if name:
                parts.append((kind, name, x, y, width, heading, title_size, pigment))
            line = y + heading + .16
            if timeline:
                parts.append(('Node', '', x, line, .16, .16, 0, pigment))
                if i < count - 1:
                    parts.append(('Track', '', x + .22, line + .067, width + gap - .28, .026, 0, pigment))
            else:
                parts.append(('Rule', '', x, line, width, .055, 0, pigment))
            row_y = y + heading + .55
            for j, text in enumerate(columns[i]):
                if j:
                    parts.append(('Divider', '', x, row_y - spacing/2 - .007, width, .014, 0, None))
                parts.append(('Detail', text, x, row_y, width, heights[j], body_size, None))
                row_y += heights[j] + spacing
        return parts


def _down(entries, top):
    available = HEIGHT - top - .5
    for size in range(23, 15, -1):
        for share in (.21, .29, .37):
            first = CONTENT * share
            second = CONTENT - first - .72
            heights = [max(text_height(name, first, size, True), text_height(text, second, size))
                       for name, text in entries]
            free = available - sum(heights)
            if free < .12 * (len(entries) - 1):
                continue
            gap = min(.55, free / (len(entries) - 1))
            y = top + (free - gap * (len(entries) - 1)) * .42
            parts = []
            for i, ((name, text), h) in enumerate(zip(entries, heights)):
                pigment = i % 2
                x, center = MARGIN + first + .28, y + size * .59 / 72
                parts.append(('Milestone', name, MARGIN, y, first, h, size, pigment))
                parts.append(('Node', '', x, center - .08, .16, .16, 0, pigment))
                if i < len(entries) - 1:
                    parts.append(('Track', '', x + .067, center + .12, .026, h + gap - .24, 0, pigment))
                parts.append(('Detail', text, MARGIN + first + .72, y, second, h, size, None))
                y += h + gap
            return parts


def exhibit_geometry(item, top, index):
    """Preflight and drawing use the same positions and minimum font sizes."""
    timeline = item.layout == 'timeline'
    entries = [_entry(point) for point in item.points]
    if not all(name for name, _ in entries):
        # No invented dates, categories or labels for unstructured text.
        entries = [(f'{i:02}' if timeline else '', text) for i, text in enumerate(item.points, 1)]
    parts = _across(entries, top, item.layout) if not timeline or len(entries) < 5 else None
    if not parts and timeline:
        parts = _down(entries, top)
    if not parts:
        raise ValueError(f'На слайде {index} слишком много текста. Сократите подписи или перенесите детали в заметки.')
    return parts


def exhibit(slide, item, top, index, ink, colors, bg):
    emphasis = [readable(color, bg, 7 if luminance(bg) < .2 else 4.5) for color in colors]
    for role, text, x, y, width, height, size, pigment in exhibit_geometry(item, top, index):
        color = emphasis[pigment] if pigment is not None else ink
        if text:
            label(slide, role, text, x, y, width, height, size, color, bold=pigment is not None)
            continue
        kind = MSO_SHAPE.OVAL if role == 'Node' else MSO_SHAPE.RECTANGLE
        if role in ('Track', 'Divider'):
            color = mix(bg, color, .52 if role == 'Track' else .2)
        _mark(slide.shapes, role, kind, x, y, width, height, color)


_METRIC = re.compile(
    r'^([+−-]?\d+(?:\s\d{3})*(?:[.,]\d+)?\s*(?:[%₽€$×]|км|кг|дней|дня|день|час(?:а|ов)?|минут[ыау]?|секунд[ыау]?|'
    r'(?:млрд|млн|тыс\.)(?:\s*(?:[₽€$]|руб\.))?))\s+(.+)$',
    re.I,
)


def columns(slide, item, ink, colors, top):
    _, _, points = _paragraphs(item)
    count = len(points)
    width = (CONTENT - .42 * (count - 1)) / count
    space = HEIGHT - top - .66
    metrics = [_METRIC.fullmatch(point) for point in points]
    if all(metrics):
        for size in range(46, 26, -2):
            caption_size = max(17, size // 2)
            number_h = text_height('0', width, size, True)
            height = max(text_height(m[2], width, caption_size) for m in metrics)
            total = number_h + .16 + height
            if total > space or any(lines(m[1], width, size, True) != 1 for m in metrics):
                continue
            y = top + (space-total)*.42
            for i, metric in enumerate(metrics):
                x = MARGIN + (width+.42)*i
                label(slide, 'Metric', metric[1], x, y, width, number_h, size, colors[i % 2], bold=True)
                label(slide, 'Point', metric[2], x, y+number_h+.16, width, height, caption_size, ink)
            return
    size = 24
    while size > 17 and max(text_height(p, width, size) for p in points) + .98 > space:
        size -= 1
    height = max(text_height(p, width, size) for p in points)
    if height + .98 > space:
        # A long individual point is better as a full-width list than tiny columns.
        step = space / count
        for i, point in enumerate(points):
            label(slide, 'Point', point, MARGIN, top+i*step, CONTENT, step, 17, ink, bullet=colors[0])
        return
    y = top + max(0, (space-height-.98)*.38)
    for i, point in enumerate(points):
        x = MARGIN + (width+.42)*i
        label(slide, 'Number', f'{i+1:02}', x, y, width, .84, 44, colors[i % 2], bold=True)
        label(slide, 'Point', point, x, y+.98, width, height, size, ink)


def render_metric(slide, item, top, index, ink=None, emphasis=None):
    """Keep the original value and qualifiers together. Measure before any image requests."""
    value, caption, *details = item.points
    free = HEIGHT - top - .55
    left = CONTENT * .49 if details else CONTENT
    right = CONTENT - left - .74
    for step in range(13):
        display, body = 92 - 5 * step, max(17, 26 - step)
        vh = text_height(value, left, display, True)
        if lines(value, left, display, True) > (1 if display > 42 else 2):
            continue
        ch = text_height(caption, left, body)
        lh = vh + .18 + ch
        sizes = [text_height(text, right, max(17, body - 3)) for text in details]
        rh = sum(sizes) + .38 * max(0, len(details)-1)
        if max(lh, rh) > free:
            continue
        if slide is None:
            return
        y = top + (free - lh) / 2
        label(slide, 'Metric', value, MARGIN, y, left, vh, display, emphasis, bold=True)
        label(slide, 'Caption', caption, MARGIN, y + vh + .18, left, ch, body, ink)
        y = top + (free - rh) / 2
        for text, height in zip(details, sizes):
            label(slide, 'Detail', text, MARGIN + left + .74, y, right, height, max(17, body - 3), ink)
            y += height + .38
        return
    raise ValueError(f'На слайде {index} оставьте число с единицей в первом пункте, а объяснение во втором.')


def render(deck, design, item, data, index, *, slide=None):
    if slide is None:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
    dark = design.theme == 'dark'
    hero = item.layout in ('cover', 'statement')
    graphic_cover = item.layout == 'cover' and not data and len(_paragraphs(item)[2]) <= 2
    bg = mix(INK if dark else WHITE, design.accent, .08 if dark else .028)
    if hero and not graphic_cover:
        bg = design.accent if item.layout == 'cover' else design.secondary
    ink = readable(WHITE if dark else INK, bg, 7)
    muted = readable(mix(ink, bg, .23), bg)
    colors = [readable(c, bg, 3.2) for c in (design.accent, design.secondary)]
    if contrast(colors[0], colors[1]) < 1.22 and sum(abs(a-b) for a,b in zip(*map(rgb, colors))) < 120:
        colors[1] = max((readable(c, bg, 3.2) for c in ('#EF7739', '#19AAA5', '#6155E6')),
                        key=lambda c: sum(abs(a-b) for a,b in zip(rgb(c), rgb(colors[0]))))
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(bg)
    if graphic_cover:
        if not cover(slide, design, item, ink, muted, colors):
            if not story(slide, item, MARGIN, CONTENT, ink, colors[1], hero=True):
                raise ValueError(f'На слайде {index} слишком много текста. Перенесите подробности в заметки.')
    elif item.layout == 'metric':
        render_metric(slide, item, heading_height(item, slide, ink, muted), index, ink,
                      readable(colors[0], bg, 7 if dark else 4.5))
    elif item.layout in ('timeline', 'compare') or structured_columns(item):
        exhibit(slide, item, heading_height(item, slide, ink, muted), index, ink, colors, bg)
    elif item.chart or item.table:
        top = heading_height(item, slide, ink, muted)
        if item.chart:
            chart(slide, item.chart, top, ink, bg, colors)
        else:
            table(slide, item.table, top, ink, bg, colors[0])
    elif item.layout == 'columns' and len(_paragraphs(item)[2]) >= 2:
        emphasis = [readable(c, bg, 7 if dark else 4.5) for c in colors]
        columns(slide, item, ink, emphasis, heading_height(item, slide, ink, muted))
    elif (data and item.source_slide and data[1] >= 2.0 and
          story(slide, item, MARGIN, CONTENT, ink, colors[1], hero=hero,
                height=HEIGHT - min(CONTENT/data[1], 3.8) - .55)):
        # Screenshots and wide figures need enough horizontal space to read.
        height = min(CONTENT / data[1], 3.8)
        picture(slide, data, item, MARGIN, HEIGHT-height-.55, CONTENT, height)
    else:
        left = item.layout == 'split' and index % 2 == 0
        if data:
            w = WIDTH * (.49 if item.layout == 'cover' else .45)
            x = w + .56 if left else MARGIN
            fits = story(slide, item, x, WIDTH-w-MARGIN-.56, ink, colors[1], hero=hero)
            if fits:
                picture(slide, data, item, 0 if left else WIDTH-w, 0, w, HEIGHT)
            else:
                # A long brief needs the whole width for the headline.
                top = heading_height(item, slide, ink, muted)
                height = HEIGHT - top - .5
                picture(slide, data, item, WIDTH-MARGIN-4.1, top, 4.1, height)
                points = _paragraphs(item)[2]
                for i, point in enumerate(points):
                    step = height / len(points)
                    label(slide, 'Point', point, MARGIN, top + i*step, CONTENT-4.5, step, 17, ink, bullet=colors[1])
        else:
            fits = item.layout == 'split' and split_text(slide, item, ink, muted, colors[0], bg)
            if not fits and not story(slide, item, MARGIN, CONTENT-.25, ink, colors[1], hero=hero):
                raise ValueError(f'На слайде {index} слишком много текста. Перенесите подробности в заметки.')
    if item.notes.strip():
        from .presentation_notes import write_notes
        write_notes(slide, item.notes)


def chart(slide, spec, top, ink, bg, colors):
    kind = {'bar': XL_CHART_TYPE.BAR_CLUSTERED, 'column': XL_CHART_TYPE.COLUMN_CLUSTERED,
            'line': XL_CHART_TYPE.LINE_MARKERS}[spec.kind]
    # The model supplies values in display units. Quoting '%' prevents Excel
    # multiplying them by 100. Use the same format in the cache and workbook.
    digits = max(-Decimal(str(v)).normalize().as_tuple().exponent for s in spec.series for v in s.values)
    fmt = '#,##0' + ('.' + '0'*digits if digits > 0 else '')
    if digits > 4:
        fmt = '0.####E+00'
    if spec.unit:
        fmt += '"%"' if spec.unit == '%' else f'" {spec.unit}"'
    frame = slide.shapes.add_chart(kind, Inches(MARGIN), Inches(top), Inches(CONTENT),
                                   Inches(HEIGHT - top - .47), WorkbookData(spec, FONT, fmt))
    frame.name = 'Chart'
    obj = frame.chart
    font_style(obj.font, 14, ink)
    obj.has_legend = len(spec.series) > 1
    if obj.has_legend:
        obj.legend.position = XL_LEGEND_POSITION.TOP
        obj.legend.include_in_layout = False
        font_style(obj.legend.font, 14, ink, True)
    else:
        obj.chart_title.text_frame.text = spec.series[0].name
        font_style(obj.chart_title.text_frame.paragraphs[0].font, 15, ink, True)
    category, value = obj.category_axis, obj.value_axis
    for axis in (category, value):
        axis.format.line.fill.background()
        font_style(axis.tick_labels.font, 13, ink)
    value.tick_labels.number_format = fmt
    value.has_major_gridlines = True
    grid = value.major_gridlines.format.line
    grid.width = Pt(.75)
    grid.color.rgb = rgb(mix(bg, ink, .15))
    palette = [*colors, ink]
    for i, series in enumerate(obj.series):
        color = rgb(palette[i])
        if spec.kind == 'line':
            series.format.line.color.rgb = color
            series.format.line.width = Pt(3)
            series.marker.style = (XL_MARKER_STYLE.CIRCLE, XL_MARKER_STYLE.DIAMOND, XL_MARKER_STYLE.SQUARE)[i]
            series.marker.size = 8
            series.marker.format.fill.solid()
            series.marker.format.fill.fore_color.rgb = color
            series.marker.format.line.color.rgb = color
        else:
            series.format.fill.solid()
            series.format.fill.fore_color.rgb = color
            series.format.line.fill.background()
    plot = obj.plots[0]
    if spec.kind != 'line':
        plot.gap_width = 60
    if len(spec.series) == 1 and len(spec.unit) <= 6:
        plot.has_data_labels = True
        labels = plot.data_labels
        labels.show_value = True
        labels.position = XL_LABEL_POSITION.ABOVE if spec.kind == 'line' else XL_LABEL_POSITION.OUTSIDE_END
        labels.number_format = fmt
        font_style(labels.font, 13, ink, True)


def _numeric_columns(rows):
    numeric = []
    for column in zip(*rows[1:]):
        values = [line for value in column for line in value.splitlines() if line.lower() not in ('—', '–', '-', 'н/д')]
        numeric.append(bool(values) and all(re.fullmatch(
            r'[+−–(-]?[₽€$]?\d[\d .,]*\)?(?:[eE][+-]?\d+)?(?:\s*[^\s\d]{1,6}){0,2}', value)
            for value in values))
    return numeric


def _table_widths(preferred, minimum, size):
    """Reserve room for units and whole words before distributing spare width."""
    scale = size / (72 * .945)
    desired = [length * scale + .34 for length in preferred]
    widths = [max(1.30, length * scale + .34) for length in minimum]
    if sum(widths) > CONTENT:
        # Long identifiers can still wrap; height is checked at the actual width.
        widths = [1.30] * len(desired)
    extra = CONTENT - sum(widths)
    need = [max(0, length-width) for length, width in zip(desired, widths)]
    missing = sum(need)
    if missing >= extra and missing:
        return [w + extra * n / missing for w, n in zip(widths, need)]
    return [w + n + (extra - missing)/len(widths) for w, n in zip(widths, need)]


def table_geometry(spec, top):
    def display(value):
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return '\n'.join(_fragments(str(value)))

    rows = [[display(cell) for cell in row] for row in [spec.headers, *spec.rows]]
    numeric = _numeric_columns(rows)
    preferred, minimum = [], []
    for j, column in enumerate(zip(*rows)):
        spans = [(line, i == 0 or (j == 0 and not numeric[j]), i > 0 and numeric[j])
                 for i, cell in enumerate(column) for line in cell.splitlines()]
        preferred.append(max(measure(line, bold) for line, bold, _ in spans))
        minimum.append(max(measure(word, bold) for line, bold, number in spans
                           for word in ([line] if number else line.split())))
    available = HEIGHT - top - .52
    for size in range(23, 11, -1):
        widths = _table_widths(preferred, minimum, size)
        heights = []
        for i, row in enumerate(rows):
            height = size*1.25/72
            for j, cell in enumerate(row):
                bold = i == 0 or (j == 0 and not numeric[j])
                height = max(height, sum(text_height(line, widths[j]-.32, size, bold)
                                         for line in cell.splitlines()))
            heights.append(height + .16)
        if sum(heights) <= available:
            break
    if sum(heights) > available:
        raise ValueError('Таблица не помещается на слайде. Сократите подписи или разделите строки между слайдами.')
    extra = max(0, min(.54, (available-sum(heights))/len(rows)))
    heights = [v+extra for v in heights]
    return rows, widths, heights, size


def _cell_edges(cell, separator):
    # Override Office's theme grid. Keep a single subtle rule between body rows.
    props = cell._tc.get_or_add_tcPr()
    for side in ('L', 'R', 'T', 'B'):
        line = OxmlElement('a:ln' + side)
        if separator and side == 'B':
            line.set('w', str(int(Pt(.8))))
            fill = OxmlElement('a:solidFill')
            color = OxmlElement('a:srgbClr')
            color.set('val', separator[1:])
            fill.append(color)
            line.append(fill)
        else:
            line.append(OxmlElement('a:noFill'))
        props.append(line)


def table(slide, spec, top, ink, bg, accent):
    rows, widths, heights, size = table_geometry(spec, top)
    top += max(0, HEIGHT - top - .52 - sum(heights)) * .34
    frame = slide.shapes.add_table(len(rows), len(widths), Inches(MARGIN), Inches(top),
                                   Inches(CONTENT), Inches(sum(heights)))
    frame.name = 'Table'
    grid = frame.table
    grid.first_row = grid.horz_banding = False
    numeric = _numeric_columns(rows)
    header_ink = INK if luminance(bg) < .2 else WHITE
    header_fill = readable(accent, header_ink, 7 if header_ink == INK else 5)
    divider = mix(bg, ink, .16)
    for i, width in enumerate(widths):
        grid.columns[i].width = Inches(width)
    for i, row in enumerate(rows):
        grid.rows[i].height = Inches(heights[i])
        for j, value in enumerate(row):
            cell = grid.cell(i, j)
            _cell_edges(cell, divider if 0 < i < len(rows)-1 else None)
            cell.margin_top = cell.margin_bottom = Inches(.03)
            cell.margin_left = cell.margin_right = Inches(.15)
            stub = j == 0 and not numeric[j]
            tint = (.09 if i%2 else .025) + (.045 if stub else 0)
            fill = mix(bg, accent, tint) if i else header_fill
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(fill)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text = value
            for p in cell.text_frame.paragraphs:
                p.space_before = p.space_after = Pt(0)
                p.alignment = PP_ALIGN.RIGHT if numeric[j] else PP_ALIGN.LEFT
                font_style(p.font, size, readable(ink, fill) if i else header_ink, not i or stub)
