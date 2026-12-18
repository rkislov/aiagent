"""Regression cases for Office soft breaks and a qualified headline measure."""

import io

import pytest
from pptx import Presentation
from pptx.util import Inches

from superagent.integrations.presentation_content import slide_entries
from superagent.integrations.presentation_design import validate_plan
from test_presentation_layout import create, design


def test_presentation_accepts_soft_breaks_and_keeps_each_fact(tmp_path):
    payload = design(
        {'layout': 'compare', 'title': 'Сроки пилота', 'points': [
            'До пилота\x0bНастройка за 3 дня\x0bТесты за 7 дней',
            'После пилота_x000B_Настройка за 2 дня\u2028Тесты за 5 дней',
        ]},
        {'layout': 'columns', 'title': 'Операции', 'points': [
            'Подготовка\x0bВыбрать площадку\x0bСоставить перечень материалов\x0bСогласовать график работ с заказчиком',
            'Проверка\x0bСравнить сроки\x0bПодтвердить результаты',
            'Сдача\x0bСобрать комплект\x0bПодписать акт',
        ]},
        {'layout': 'table', 'title': 'Показатели', 'table': {
            'headers': ['Филиал','Срок'], 'rows': [['Север\x0bСклад', 5], ['Юг', 0]]}},
    )
    plan = validate_plan(payload)
    assert plan.design.slides[0].points[1].splitlines() == ['После пилота', 'Настройка за 2 дня', 'Тесты за 5 дней']
    assert plan.design.slides[2].table.rows[0][0] == 'Север\nСклад'
    assert len(plan.design.slides[1].points[0]) > 90
    deck = Presentation(io.BytesIO(create(tmp_path, payload)))
    for i, original in enumerate(plan.design.slides[:2]):
        all_text = [shape.text for shape in deck.slides[i].shapes if shape.has_text_frame]
        for point in original.points:
            for fragment in point.splitlines():
                assert fragment in all_text
    assert len(deck.slides) == 3


def test_read_native_soft_breaks_but_keep_invalid_xml_blocked():
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(4), Inches(2)).text = 'Название\x0bФакт'
    slide.notes_slide.notes_text_frame.text = 'Вопрос\x0bОтвет'
    rows = dict(slide_entries(slide, 1))
    assert rows['slide/1/text/1'] == 'Название\nФакт'
    assert rows['slide/1/notes'] == 'Вопрос\nОтвет'
    with pytest.raises(ValueError, match='управляющие символы'):
        validate_plan(design({'title':'Те\x00ма', 'layout':'cover'}))


@pytest.mark.parametrize('theme', ['light','dark'])
def test_focal_metric_keeps_qualifiers_base_and_period_editable(tmp_path, theme):
    points = ['До 18 %', 'доля повторных заказов', 'За первый квартал', 'Годом ранее доля составила 12 %']
    raw = create(tmp_path, design({'layout':'metric','title':'Покупатели возвращаются','points':points}, theme=theme))
    slide = Presentation(io.BytesIO(raw)).slides[0]
    boxes = [shape for shape in slide.shapes if shape.has_text_frame]
    assert [box.text for box in boxes[1:]] == points
    assert boxes[1].name == 'Metric'
    assert boxes[1].text_frame.paragraphs[0].font.size.pt >= 44
    assert all(0 <= box.top < box.top + box.height <= Inches(7.5) for box in boxes)


def test_empty_metric_does_not_make_up_a_number():
    with pytest.raises(ValueError, match='число'):
        validate_plan(design({'layout':'metric','title':'Срок','points':['Нет данных', 'проверим']}))
