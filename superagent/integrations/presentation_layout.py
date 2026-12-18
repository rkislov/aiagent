"""Measure editable PowerPoint text before committing space to each exhibit."""

import io
import re
from decimal import Decimal
from functools import lru_cache

from PIL import Image, ImageFont, ImageOps
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.text import MSO_AUTO_SIZE, MSO_ANCHOR, PP_ALIGN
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


def story(slide, item, x, width, ink, accent, *, hero=False, height=HEIGHT):
    title, subtitle, points = _paragraphs(item)
    # Choose the largest type scale that fits the real content. Preserve every
    # point at the same size, with a second layout for dense illustrated slides.
    for scale in range(12):
        ts = max(25, (47 if hero else 36) - scale * 2)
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


def columns(slide, item, ink, colors, top):
    _, _, points = _paragraphs(item)
    count = len(points)
    width = (CONTENT - .42 * (count - 1)) / count
    space = HEIGHT - top - .66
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


def render(deck, design, item, data, index):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    dark = design.theme == 'dark'
    hero = item.layout in ('cover', 'statement')
    bg = mix(INK if dark else WHITE, design.accent, .08 if dark else .028)
    if hero:
        bg = design.accent if item.layout == 'cover' else design.secondary
    ink = readable(WHITE if dark else INK, bg, 7)
    muted = readable(mix(ink, bg, .23), bg)
    colors = [readable(c, bg, 3.2) for c in (design.accent, design.secondary)]
    if contrast(colors[0], colors[1]) < 1.22 and sum(abs(a-b) for a,b in zip(*map(rgb, colors))) < 120:
        colors[1] = max((readable(c, bg, 3.2) for c in ('#EF7739', '#19AAA5', '#6155E6')),
                        key=lambda c: sum(abs(a-b) for a,b in zip(rgb(c), rgb(colors[0]))))
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = rgb(bg)
    if item.chart or item.table:
        top = heading_height(item, slide, ink, muted)
        if item.chart:
            chart(slide, item.chart, top, ink, bg, colors)
        else:
            table(slide, item.table, top, ink, bg, colors[0])
    elif item.layout == 'columns' and len(_paragraphs(item)[2]) >= 2:
        columns(slide, item, ink, colors, heading_height(item, slide, ink, muted))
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
            if not story(slide, item, MARGIN, CONTENT-.25, ink, colors[1], hero=hero):
                raise ValueError(f'На слайде {index} слишком много текста. Перенесите подробности в заметки.')
    if item.notes:
        slide.notes_slide.notes_text_frame.text = item.notes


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


def table_geometry(spec, top):
    def display(value):
        return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
    rows = [spec.headers] + [[display(cell) for cell in row] for row in spec.rows]
    count = len(spec.headers)
    lengths = [max(measure(row[i], j == 0) for j, row in enumerate(rows)) for i in range(count)]
    baseline = min(1.48, CONTENT / count)
    widths = [baseline + (CONTENT - count*baseline)*n/sum(lengths) for n in lengths]
    available = HEIGHT - top - .52
    for size in range(19, 11, -1):
        heights = [max(text_height(cell, width-.32, size, i == 0)
                       for cell, width in zip(row, widths)) + .16 for i, row in enumerate(rows)]
        if sum(heights) <= available:
            break
    if sum(heights) > available:
        raise ValueError('Таблица не помещается на слайде. Сократите подписи или разделите строки между слайдами.')
    extra = max(0, min(.42, (available-sum(heights))/len(rows)))
    heights = [v+extra for v in heights]
    return rows, widths, heights, size


def table(slide, spec, top, ink, bg, accent):
    rows, widths, heights, size = table_geometry(spec, top)
    frame = slide.shapes.add_table(len(rows), len(widths), Inches(MARGIN), Inches(top),
                                   Inches(CONTENT), Inches(sum(heights)))
    frame.name = 'Table'
    grid = frame.table
    grid.first_row = grid.horz_banding = False
    numeric = [all(not value or re.match(r'^[+−–(\d-]', value) for value in col)
               for col in zip(*rows[1:])]
    for i, width in enumerate(widths):
        grid.columns[i].width = Inches(width)
    for i, row in enumerate(rows):
        grid.rows[i].height = Inches(heights[i])
        for j, value in enumerate(row):
            cell = grid.cell(i, j)
            cell.margin_top = cell.margin_bottom = Inches(.03)
            cell.margin_left = cell.margin_right = Inches(.15)
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(accent if not i else mix(bg, accent, .11 if i%2 else .035))
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.text = ' '.join(value.split())
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.RIGHT if numeric[j] else PP_ALIGN.LEFT
            font_style(p.font, size, ink if i else readable(WHITE, accent), not i)
