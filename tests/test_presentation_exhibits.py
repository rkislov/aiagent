"""Editable, aligned facts and native table typography in generated slides."""

import io

import pytest
from pptx import Presentation
from pptx.enum.text import PP_ALIGN

from superagent.integrations.office import edit_bytes, extract
from superagent.integrations.presentation_design import validate_plan
from superagent.integrations.presentation_layout import contrast
from test_presentation_layout import create, design


def examples(theme='light'):
    return design(
        {'title':'Прямая поставка экономит неделю', 'layout':'compare',
         'subtitle':'Сроки и оплата пробной партии',
         'points':['Через склад\n14 дней с момента подтверждения заказа\nАванс 30%\nДоставка 45 000 ₽',
                   'Напрямую\n7 дней\nОплата после приёмки всей партии\nДоставка 38 000 ₽']},
        {'title':'Три команды отвечают за запуск', 'layout':'columns',
         'points':['Закупки\nПроверяют остатки\nВыбирают поставщика',
                   'Логистика\nСогласует маршрут\nГотовит перевозку и страхование',
                   'Приёмка\nПроверяет партию\nПодписывает акт']},
        {'title':'На материалы приходится половина затрат', 'layout':'table',
         'subtitle':'Расчёт на партию из 50 приборов',
         'table':{'headers':['Статья', 'Условия', 'Стоимость', 'Доля'],
                  'rows':[['Материалы', 'Поставка со склада\nдвумя партиями', '125 000 ₽', '50%'],
                          ['Сборка', 'Включая калибровку', '75 000 ₽', '30%'],
                          ['Логистика', 'Доставка до мастерской', '37 500 ₽', '15%'],
                          ['Упаковка', 'Возвратная тара', '12 500 ₽', '5%']]}},
        {'title':'Срок ожидания сократился на два дня', 'layout':'table',
         'table':{'headers':['Мастерская', 'До пилота, дней', 'После пилота, дней'],
                  'rows':[['Северная', 5, 3], ['Южная', 4, 2]]}},
        theme=theme, accent='#13586B', secondary='#A54D17',
    )


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_facts_are_separate_editable_rows_aligned_across_columns(tmp_path, theme):
    payload = examples(theme)
    raw = create(tmp_path, payload)
    deck = Presentation(io.BytesIO(raw))
    for i, role in enumerate(('Alternative', 'Column title')):
        slide = deck.slides[i]
        columns = [p.splitlines() for p in payload['design']['slides'][i]['points']]
        headings = [s for s in slide.shapes if s.name == role]
        assert [s.text for s in headings] == [c[0] for c in columns]
        tops = []
        for heading, column in zip(headings, columns):
            facts = [s for s in slide.shapes if s.name == 'Detail' and s.left == heading.left]
            assert [s.text for s in facts] == column[1:]
            tops.append([(s.top, s.height) for s in facts])
        assert len(set(map(tuple, tops))) == 1
        assert sum(s.name == 'Divider' for s in slide.shapes) == sum(len(c)-2 for c in columns)
        boxes = []
        for shape in slide.shapes:
            left, top = shape.left, shape.top
            right, bottom = left+shape.width, top+shape.height
            assert 0 <= top < bottom <= deck.slide_height
            assert 0 <= left < right <= deck.slide_width
            for x, y, x1, y1 in boxes:
                assert min(right, x1) <= max(left, x) or min(bottom, y1) <= max(top, y)
            boxes.append((left, top, right, bottom))
    changed = edit_bytes('pptx', raw, {'replace':[{'old':'Аванс 30%', 'new':'Аванс 25%', 'slide':1}]})
    assert 'Аванс 25%' in [item['value'] for item in extract('pptx', changed)]


@pytest.mark.parametrize('separator', ['\n', '\x0b', '_x000B_'])
def test_hard_breaks_override_punctuation_and_unequal_row_counts_do_not_truncate(tmp_path, separator):
    points = ['План — 2026\n10:30\nПо согласованию\nhttps://example.org/a:b',
              'Пилот — 2027\n12:45\nБесплатно']
    raw = create(tmp_path, design({'layout':'compare', 'title':'Итоги',
                                   'points':[p.replace('\n', separator) for p in points]}))
    slide = Presentation(io.BytesIO(raw)).slides[0]
    assert [s.text for s in slide.shapes if s.name in ('Alternative', 'Detail')] == [
        line for point in points for line in point.splitlines()]


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_native_table_cells_keep_breaks_units_and_decimal_alignment(tmp_path, theme):
    payload = examples(theme)
    deck = Presentation(io.BytesIO(create(tmp_path, payload)))
    for index in (2, 3):
        frame = next(s for s in deck.slides[index].shapes if s.has_table)
        assert frame.top + frame.height <= deck.slide_height
        assert frame.left + frame.width <= deck.slide_width
        spec = payload['design']['slides'][index]['table']
        for i, row in enumerate([spec['headers'], *spec['rows']]):
            for j, value in enumerate(row):
                cell = frame.table.cell(i, j)
                assert cell.text == str(value)
                for p in cell.text_frame.paragraphs:
                    assert p.font.size.pt >= 16
                    assert p.font.bold == (i == 0 or j == 0)
                    assert p.alignment == (PP_ALIGN.LEFT if j < len(row)-2 else PP_ALIGN.RIGHT)
                    assert contrast('#'+str(p.font.color.rgb), '#'+str(cell.fill.fore_color.rgb)) >= 4.5


def test_many_hard_breaks_fail_preflight_instead_of_overflow():
    for kind in ('compare', 'columns'):
        with pytest.raises(ValueError, match='слайде 1'):
            validate_plan(design({'title':'Три строки','layout':kind,
                                  'points':['А\n' + '1\n'*30, 'Б\n2\n3']}))
    with pytest.raises(ValueError, match='Таблица'):
        validate_plan(design({'title':'Отчёт','layout':'table',
                              'table':{'headers':['А','Б'],'rows':[['1\n'*25, '2']]}}))
