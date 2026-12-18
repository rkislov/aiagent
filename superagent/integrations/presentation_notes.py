"""Short speaker cues from supplied slide facts when the author omitted notes."""

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .presentation_design import Slide


def _label(value):
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return ' '.join(str(value).split())


def _table_cue(headers, rows):
    # Use one actual measure from two rows. Never impute blank cells or rank them.
    for column in range(1, len(headers)):
        measure = _label(headers[column])
        pairs = [(_label(row[0]), _label(row[column])) for row in rows if len(row) > column]
        pairs = [(key, value) for key, value in pairs if key and value]
        if measure and len(pairs) > 1:
            (a, x), (b, y) = pairs[:2]
            return f'Сравните строки по графе «{measure}». Для «{a}» указано {x}, для «{b}» — {y}.'
        if measure and pairs:
            key, value = pairs[0]
            return f'Покажите на примере «{key}», что означает значение {value} в графе «{measure}».'
    return ''


def _text_cue(title, points, subtitle=''):
    facts = [fact for fact in map(_label, points) if fact and fact != title]
    if facts:
        fact = next((point for point in facts if any(c.isdigit() for c in point)), facts[0])
        return f'Обратите внимание на «{fact.rstrip(".")}». Что это меняет для слушателей?'
    if subtitle:
        return f'«{subtitle.rstrip(".")}» — отправная точка для разговора о теме «{title}».'
    if title:
        return f'Какое значение имеет «{title}» для слушателей? Начните с их задачи.'
    return 'Спросите слушателей, какой вопрос им важно обсудить.'


def basic_speaker_notes(title, lines, rows):
    """Simple office_create slides use a row matrix including the header."""
    cue = _table_cue(rows[0], rows[1:]) if rows else ''
    # A single cell in a simple imported table can be much longer than a cue.
    if not cue or len(cue) > 600:
        cue = _text_cue(_label(title), lines)
    return cue


def speaker_notes(slide: 'Slide', next_title=''):
    """Preserve authored notes. Otherwise give a speaker one focus and a segue."""
    if slide.notes.strip():
        return slide.notes
    title = _label(slide.title)
    points = slide.points
    cue = ''
    if slide.chart:
        chart = slide.chart
        series = chart.series[0]
        unit = ('' if chart.unit == '%' else ' ') + chart.unit if chart.unit else ''
        cue = (f'Сопоставьте два значения ряда «{series.name}». '
               f'«{chart.categories[0]}» — {_label(series.values[0])}{unit}, '
               f'«{chart.categories[-1]}» — {_label(series.values[-1])}{unit}.')
    elif slide.table:
        cue = _table_cue(slide.table.headers, slide.table.rows)
    elif slide.layout == 'metric':
        cue = f'Поясните, что означает «{_label(points[0])}» для показателя «{_label(points[1])}».'
        if len(points) > 2:
            cue += f' Уточните контекст измерения — «{_label(points[2])}».'
    elif slide.layout in ('compare', 'timeline', 'columns') and len(points) > 1:
        labels = [re.split(r'\n|\s+[–—]\s+', point, maxsplit=1)[0].strip() for point in points]
        if slide.layout == 'timeline':
            cue = f'Пройдите путь от «{labels[0]}» до «{labels[-1]}». Что нужно для перехода между этапами?'
        elif slide.layout == 'compare':
            cue = f'Сопоставьте «{labels[0]}» и «{labels[1]}» по одному критерию. Какое различие важно для слушателей?'
        elif all(len(label) < len(point) for label, point in zip(labels, points)):
            names = ', '.join(f'«{name}»' for name in labels)
            cue = f'Выделите по одному факту из каждой колонки — {names}. Как они связаны между собой?'
    cue = cue or _text_cue(title, points, _label(slide.subtitle))
    if next_title and _label(next_title) != title:
        cue += f'\nПерейдите к теме «{_label(next_title)}».'
    return cue


def write_notes(slide, message):
    """Restore a deleted body placeholder without resetting the rest of the notes page."""
    from pptx.enum.shapes import PP_PLACEHOLDER

    page = slide.notes_slide
    if page.notes_text_frame is None:
        body = next((shape for shape in page.part.notes_master.placeholders
                     if shape.placeholder_format.type == PP_PLACEHOLDER.BODY), None)
        if body is None:
            raise ValueError('В образце заметок нет поля для текста докладчика')
        page.shapes.clone_placeholder(body)
    page.notes_text_frame.text = message
