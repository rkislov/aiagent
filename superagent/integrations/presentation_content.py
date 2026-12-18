"""Read PowerPoint content without rendering or opening workbook formulas."""

import re

from pptx.oxml.ns import qn
from pptx.shapes.group import GroupShape
from pptx.shapes.picture import Picture


_SOFT_BREAKS = re.compile(r'\r\n?|\x0b|\x85|\u2028|\u2029|_x000[bB]_')


def normalize_breaks(value):
    """PowerPoint soft returns appear as VT in python-pptx, or as an OOXML escape."""
    return _SOFT_BREAKS.sub('\n', value) if isinstance(value, str) else value


def iter_shapes(shapes):
    """Walk leaf shapes in document order, including nested groups."""
    for shape in shapes:
        if isinstance(shape, GroupShape):
            yield from iter_shapes(shape.shapes)
        else:
            yield shape


def _is_picture(shape):
    if not isinstance(shape, Picture):
        return False
    # Reading an illustration count must not unpack or convert the image.
    rid = shape.element.blip_rId
    if not rid or rid not in shape.part.rels:
        return False
    rel = shape.part.rels[rid]
    return (not rel.is_external and rel.reltype.endswith('/image')
            and rel.target_part.content_type in {
                'image/png', 'image/jpeg', 'image/jpg', 'image/gif', 'image/tiff', 'image/bmp', 'image/webp',
            })


def iter_pictures(shapes):
    return (shape for shape in iter_shapes(shapes) if _is_picture(shape))


def _points(series, name):
    """Read only cached points. Indices can be sparse; never allocate ptCount slots."""
    values = {}
    source = series.find(qn('c:' + name))
    if source is not None:
        for point in source.iter(qn('c:pt')):
            index = point.get('idx', '')
            if not index.isdecimal() or len(index) > 10:
                continue
            if len(values) >= 20_000:
                raise ValueError('Диаграмма слишком велика для анализа')
            values[int(index)] = point.findtext(qn('c:v'), '')
    return values


def _chart_entries(chart, path):
    # Chart titles can be rich text or references with a cached value. Ignore
    # c:f and c:externalData and keep labels paired with their cached numbers.
    root = chart.element
    for index, title in enumerate(root.iter(qn('c:title')), 1):
        text = ''.join(t.text or '' for t in title.iter(qn('a:t'), qn('c:v')))
        if text:
            yield f'{path}/title/{index}', text
    # e.g. 0% and 0"%" have different meanings. Preserve the format verbatim.
    for index, axis in enumerate(root.iter(qn('c:valAx')), 1):
        fmt = axis.find(qn('c:numFmt'))
        if fmt is not None and fmt.get('formatCode') not in ('General', '', None):
            yield f'{path}/axis/{index}/format', fmt.get('formatCode')
    for index, series in enumerate(root.iter(qn('c:ser')), 1):
        prefix = f'{path}/series/{index}'
        label = series.find(qn('c:tx'))
        if label is not None:
            yield prefix, next((t.text for t in label.iter(qn('c:v')) if t.text), '')
        for source in series.iter(qn('c:val'), qn('c:yVal')):
            fmt = source.findtext('.//' + qn('c:formatCode'))
            if fmt and fmt != 'General':
                yield f'{prefix}/format', fmt
        categories = _points(series, 'cat') or _points(series, 'xVal')
        numbers = _points(series, 'val') or _points(series, 'yVal')
        if not numbers:
            yield f'{prefix}/missing', 'Данные ряда не сохранены в диаграмме'
        for point in sorted(categories.keys() | numbers.keys()):
            category = categories.get(point, str(point + 1))
            yield f'{prefix}/point/{point + 1}', f'{category} = {numbers.get(point, "нет значения")}'


def slide_entries(slide, number):
    path = f'slide/{number}'
    yield path, ''
    count = 0
    for index, shape in enumerate(iter_shapes(slide.shapes), 1):
        if shape.has_text_frame:
            # Native accents and timeline nodes have a text frame even when
            # empty. Preserve each real shape's index without paging through art.
            text = normalize_breaks(shape.text)
            if text.strip():
                yield f'{path}/text/{index}', text
        elif shape.has_table:
            for r, row in enumerate(shape.table.rows, 1):
                for c, cell in enumerate(row.cells, 1):
                    yield f'{path}/table/{index}/{r}/{c}', normalize_breaks(cell.text)
        elif shape.has_chart:
            yield from _chart_entries(shape.chart, f'{path}/chart/{index}')
        elif _is_picture(shape):
            count += 1
    if count:
        yield f'{path}/images', f'Растровых иллюстраций — {count}'
    if slide.has_notes_slide:
        notes = slide.notes_slide.notes_text_frame
        if notes is not None:
            yield f'{path}/notes', normalize_breaks(notes.text)
