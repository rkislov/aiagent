import io
from zipfile import ZipFile

import pytest
from pptx import Presentation

from superagent.integrations.office import create_bytes, edit_bytes, extract, run_office
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.presentation_design import Slide
from superagent.integrations.presentation_notes import speaker_notes


@pytest.fixture(scope='module')
def deck():
    return create_bytes('pptx', {'slides': [
        {'title': 'Операции', 'text': ['Май', 'Выполнили 12 заказов']},
        {'title': 'Сроки', 'notes': 'Оговорка про единицы измерения.'},
        {'title': 'Сопоставление', 'rows': [['Склад', 'Срок'], ['Север', '3 дня'], ['Юг', '2 дня']]},
    ]})


def _values(raw):
    return {entry['path']: entry['value'] for entry in extract('pptx', raw)}


def test_simple_deck_notes_are_native_and_do_not_replace_authored_text(deck):
    result = edit_bytes('pptx', deck, {'append_slides': [{'title': 'Следующий шаг'}]})
    values = _values(result)
    assert '12 заказов' in values['slide/1/notes']
    assert values['slide/2/notes'] == 'Оговорка про единицы измерения.'
    assert all(fact in values['slide/3/notes'] for fact in ['Срок', 'Север', '3 дня', 'Юг', '2 дня'])
    assert 'Следующий шаг' in values['slide/4/notes']
    assert not any('Оговорка' in content for key, content in values.items() if not key.endswith('/notes'))


def test_office_edit_changes_only_one_notes_page_in_a_new_copy(deck, tmp_path):
    store = OfficeFiles(tmp_path)
    source = store.save('Отчёт.pptx', deck)
    message = 'Поясните, от какого события отсчитывается срок.\nОбсудите рабочие и календарные дни.'
    result = run_office(tmp_path, 'office_edit', {
        'file_id': source['id'], 'name': 'Для доклада.pptx',
        'changes': {'notes': [{'slide': 2, 'text': message}]},
    })['file']
    assert source['id'] == result['source'] != result['id']
    assert store.read(source['id'])[1] == deck
    raw = store.read(result['id'])[1]
    assert _values(raw) == {**_values(deck), 'slide/2/notes': message}
    with ZipFile(io.BytesIO(deck)) as old, ZipFile(io.BytesIO(raw)) as new:
        assert set(old.namelist()) == set(new.namelist())
        assert [p for p in new.namelist() if new.read(p) != old.read(p)] == ['ppt/notesSlides/notesSlide2.xml']


def test_notes_use_visible_order_on_reordered_deck_and_restore_missing_placeholder(deck):
    presentation = Presentation(io.BytesIO(deck))
    ids = presentation._element.sldIdLst
    ids.insert(0, ids[-1])
    placeholder = presentation.part.related_part(ids[0].rId).slide.notes_slide.notes_placeholder.element
    placeholder.getparent().remove(placeholder)
    stream = io.BytesIO()
    presentation.save(stream)
    raw = edit_bytes('pptx', stream.getvalue(), {'notes': [{'slide': 1, 'text': 'Уточните регион.'}]})
    values = _values(raw)
    assert values['slide/1/text/1'] == 'Сопоставление'
    assert values['slide/1/notes'] == 'Уточните регион.'
    assert values['slide/2/notes'] == _values(deck)['slide/1/notes']


def test_notes_and_text_edit_can_be_combined(deck):
    result = edit_bytes('pptx', deck, {
        'replace': [{'slide': 2, 'old': 'Сроки', 'new': 'Периоды'}],
        'notes': [{'slide': 2, 'text': 'Май\x0bИюнь'}, {'slide': 1, 'text': 'Объём работ'}],
    })
    assert _values(result) == {**_values(deck), 'slide/2/text/1': 'Периоды',
                               'slide/1/notes': 'Объём работ', 'slide/2/notes': 'Май\nИюнь'}


def test_add_first_note_to_an_import_without_changing_visible_parts():
    source = Presentation()
    for title in ['План', 'Факт']:
        source.slides.add_slide(source.slide_layouts[5]).shapes.title.text = title
    data = io.BytesIO()
    source.save(data)
    edited = edit_bytes('pptx', data.getvalue(), {'notes': [{'slide': 2, 'text': 'Обсудить сроки'}]})
    assert _values(edited) == {**_values(data.getvalue()), 'slide/2/notes': 'Обсудить сроки'}
    with ZipFile(data) as old, ZipFile(io.BytesIO(edited)) as new:
        for path in ('ppt/slides/slide1.xml', 'ppt/slides/slide2.xml', 'ppt/presentation.xml'):
            assert old.read(path) == new.read(path)


@pytest.mark.parametrize('bad', [
    None, [], {}, ['не объект'], [{'slide': 1}], [{'text': 'Тема'}],
    [{'slide': 1, 'text': 'А', 'extra': 1}],
    [{'slide': 2, 'text': 'А'}, {'slide': 2, 'text': 'Б'}],
    *[[{'slide': n, 'text': 'Тема'}] for n in (False, True, 0, -1, 4, '2', 1.0)],
    *[[{'slide': 2, 'text': t}] for t in (None, '', '\n  ', 17, 'А\x00', 'Б\uffff', 'Я' * 20001)],
])
def test_invalid_note_changes_are_rejected(deck, bad):
    with pytest.raises(ValueError):
        edit_bytes('pptx', deck, {'notes': bad})


def test_designed_notes_preserve_units_context_and_skip_fabricated_trends():
    chart = Slide(layout='chart', title='Доля участников', chart={
        'kind': 'bar', 'categories': ['Север', 'Юг'], 'unit': '%',
        'series': [{'name': 'Участники', 'values': [0, 5.3]}],
    })
    cue = speaker_notes(chart, 'Следующий вопрос')
    assert all(part in cue for part in ['Север', 'Юг', '0%', '5.3%', 'Следующий вопрос'])
    assert 'рост' not in cue
    metric = Slide(layout='metric', title='Итоги', points=['До 18 %', 'доля продаж', 'За первый квартал'])
    assert all(part in speaker_notes(metric) for part in metric.points)
    authored = 'Личная заметка.\nУточнить сумму.'
    assert speaker_notes(Slide(layout='cover', title='Тема', notes=authored), 'Сроки') == authored
    people = Slide(layout='columns', title='Команда', points=['А\nОтчёт', 'Б\nПилот', 'В\nСдача'])
    assert all(f'«{key}»' in speaker_notes(people) for key in 'АБВ')
