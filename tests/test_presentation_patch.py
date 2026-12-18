"""Replace a single slide while preserving the original PowerPoint package."""

import io
from zipfile import ZipFile

import pytest
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import PP_PLACEHOLDER
from pptx.util import Inches

from superagent.integrations.office_files import OfficeFiles, check_package
from superagent.integrations.presentation_content import iter_pictures
from superagent.integrations.presentation_design import presentation_events, validate_plan
from superagent.integrations.presentation_layout import prepare_picture
from superagent.integrations.presentation_patch import replace_slide, slide_at
from test_presentation_layout import chart_slide, design


def _original(*, notes=True):
    # 4:3 canvas, shared artwork, a jump to the target, two embedded workbooks.
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(10), Inches(7.5)
    picture = io.BytesIO()
    Image.new('RGB', (40, 30), 'red').save(picture, format='PNG')
    for i in range(3):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(4), Inches(1)).text = f'Тема {i+1}'
        slide.shapes.add_picture(picture, Inches(5), Inches(3))
        if i:
            data = CategoryChartData()
            data.categories = ['А', 'Б']
            data.add_series('План', (i, i+1))
            slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, Inches(1), Inches(4), Inches(3), data)
        if notes:
            slide.notes_slide.notes_text_frame.text = f'Речь {i+1}'
    deck.slides[0].shapes[0].click_action.target_slide = slide
    slide._element.set('show', '0')
    # Move the last slide to position 2. File names must not determine slide order.
    ids = deck._element.sldIdLst
    ids.insert(1, ids[2])
    stream = io.BytesIO()
    deck.save(stream)
    return stream.getvalue()


TABLE = {'layout': 'table', 'title': 'Доля выросла',
         'table': {'headers': ['Год', 'Доля'], 'rows': [['2025', '20 %'], ['2026', '25 %']]}}


def test_rebuild_one_slide_keeps_other_parts_links_and_notes(tmp_path):
    store = OfficeFiles(tmp_path)
    raw = _original()
    source = store.save('Отчёт.pptx', raw)
    plan = validate_plan(design(TABLE, source_file_id=source['id'], replace_slide=2))
    events = presentation_events(tmp_path, None, plan, lambda: False)
    assert next(events)['phase'] == 'presentation_layout'
    with pytest.raises(StopIteration) as done:
        next(events)
    output = done.value.value
    assert output['updated_slide'] == 2 and output['slide_count'] == 3
    assert output['file']['source'] == source['id'] and output['file']['id'] != source['id']
    assert store.read(source['id'])[1] == raw
    _, updated = store.read(output['file']['id'])
    with ZipFile(io.BytesIO(raw)) as before, ZipFile(io.BytesIO(updated)) as after:
        assert after.testzip() is None
        assert len([n for n in after.namelist() if n.endswith('.xlsx')]) == 1
        assert 'ppt/charts/chart2.xml' not in after.namelist()
        for name in after.namelist():
            if name not in {'[Content_Types].xml', 'ppt/slides/slide3.xml', 'ppt/slides/_rels/slide3.xml.rels'}:
                assert after.read(name) == before.read(name), name
    deck = Presentation(io.BytesIO(updated))
    slide = slide_at(deck, 2)
    assert slide.part.partname == '/ppt/slides/slide3.xml'
    assert slide_at(deck, 1).shapes[0].click_action.target_slide == slide
    assert slide._element.get('show') == '0'
    assert slide.notes_slide.notes_text_frame.text == 'Речь 3'
    assert slide_at(deck, 3).shapes[0].text == 'Тема 2'
    assert len(list(iter_pictures(slide_at(deck, 3).shapes))) == 1
    assert (deck.slide_width, deck.slide_height) == (Inches(10), Inches(7.5))
    table = next(s for s in slide.shapes if s.has_table)
    assert table.table.cell(2, 1).text == '25 %'
    assert abs(sum(c.width for c in table.table.columns) - table.width) <= 2
    assert abs(sum(r.height for r in table.table.rows) - table.height) <= 3
    for shape in slide.shapes:
        assert 0 <= shape.left < shape.left + shape.width <= deck.slide_width
        assert 0 <= shape.top < shape.top + shape.height <= deck.slide_height


@pytest.mark.parametrize('notes', [True, False])
def test_replacing_chart_uses_new_workbook_and_can_set_notes(notes):
    raw = _original(notes=notes)
    item = {**chart_slide('line'), 'notes': 'Новая речь'}
    plan = validate_plan(design(item, source_file_id='1'*32, replace_slide=2))
    out, count = replace_slide(io.BytesIO(raw), plan.design, None)
    assert count == 3
    check_package(out.getvalue(), 'pptx')
    deck = Presentation(out)
    changed = slide_at(deck, 2)
    assert changed.notes_slide.notes_text_frame.text == 'Новая речь'
    assert slide_at(deck, 1).has_notes_slide == notes
    old_chart = next(s.chart for s in slide_at(deck, 3).shapes if s.has_chart)
    new_chart = next(s.chart for s in changed.shapes if s.has_chart)
    assert old_chart.series[0].values == (1, 2)
    assert new_chart.series[0].values == (42, 27.5)
    assert old_chart.part.chart_workbook.xlsx_part.blob != new_chart.part.chart_workbook.xlsx_part.blob


def test_target_can_reuse_a_picture_from_another_slide(tmp_path):
    store = OfficeFiles(tmp_path)
    source = store.save('Отчёт.pptx', _original())
    plan = validate_plan(design({'title': 'Сравнение', 'layout': 'split', 'source_slide': 1},
                                source_file_id=source['id'], replace_slide=2))
    out, _ = replace_slide(io.BytesIO(store.read(source['id'])[1]), plan.design, plan.source_pictures(tmp_path)[1])
    check_package(out.getvalue(), 'pptx')
    slide = slide_at(Presentation(out), 2)
    img, = iter_pictures(slide.shapes)
    assert img.width / img.height == pytest.approx(4/3, abs=.001)


@pytest.mark.parametrize('placeholder', ['absent', 'empty', 'deleted'])
def test_new_cover_image_auto_notes_and_deleted_placeholder(placeholder):
    source = io.BytesIO(_original(notes=placeholder != 'absent'))
    if placeholder != 'absent':
        deck = Presentation(source)
        notes = slide_at(deck, 1).notes_slide
        if placeholder == 'deleted':
            body = next(s for s in notes.placeholders if s.placeholder_format.type == PP_PLACEHOLDER.BODY)
            body.element.getparent().remove(body.element)
        else:
            notes.notes_text_frame.text = ' '
        source = io.BytesIO()
        deck.save(source)
    spec = {'layout': 'cover', 'title': 'Итоги года', 'subtitle': 'Поставки выросли на 5 %'}
    plan = validate_plan(design(spec, source_file_id='1'*32, replace_slide=1))
    blob = io.BytesIO()
    Image.new('RGB', (12, 24), 'blue').save(blob, format='PNG')
    out, _ = replace_slide(source, plan.design, prepare_picture(blob.getvalue()))
    check_package(out.getvalue(), 'pptx')
    deck = Presentation(out)
    cover = slide_at(deck, 1)
    img, = iter_pictures(cover.shapes)
    assert img.image.size == (12, 24)
    assert img.left + img.width <= deck.slide_width
    assert '5 %' in cover.notes_slide.notes_text_frame.text
    shared, = iter_pictures(slide_at(deck, 2).shapes)
    assert shared.image.size == (40, 30)


@pytest.mark.parametrize('number', [0, -1, True, 1.0, '2', 4])
def test_out_of_bounds_or_invalid_target_is_rejected(number):
    with pytest.raises(ValueError):
        slide_at(Presentation(io.BytesIO(_original())), number)


def test_out_of_bounds_style_is_rejected_before_rendering():
    item = {'title': 'Пилот', 'layout': 'compare', 'points': ['До\n3 дня', 'После\n2 дня']}
    plan = validate_plan(design(item, source_file_id='1'*32, replace_slide=2, style_from_slide=4))
    with pytest.raises(ValueError, match='слайда 4'):
        replace_slide(io.BytesIO(_original()), plan.design, None)


def test_reference_palette_survives_reordering_and_different_column_count():
    ref = {'title': 'Образец', 'layout': 'compare', 'points': ['Дата\nРаньше', 'Дата\nПозже']}
    plan = validate_plan(design(ref, source_file_id='1'*32, replace_slide=3, theme='dark',
                                accent='#B0A0EE', secondary='#2EE0BB'))
    before, _ = replace_slide(io.BytesIO(_original()), plan.design, None)
    item = {'title': 'Заказы', 'layout': 'columns', 'points': ['Март\n25 шт.', 'Апрель\n31 шт.', 'Май\n33 шт.']}
    patch = validate_plan(design(item, source_file_id='1'*32, replace_slide=2, style_from_slide=3))
    after, _ = replace_slide(before, patch.design, None)
    with ZipFile(before) as src, ZipFile(after) as result:
        # Position 3 in this deck is stored in slide2.xml.
        assert src.read('ppt/slides/slide2.xml') == result.read('ppt/slides/slide2.xml')
    deck = Presentation(after)
    sample, edited = slide_at(deck, 3), slide_at(deck, 2)
    assert edited.background.fill.fore_color.rgb == sample.background.fill.fore_color.rgb
    # Both titles fit at full size. The 4:3 conversion must not shrink a
    # reference font twice when mapping a 16:9 layout into the source canvas.
    def title_size(slide):
        shape = next(s for s in slide.shapes if s.name == 'Title')
        return shape.text_frame.paragraphs[0].font.size.pt

    assert title_size(edited) == pytest.approx(title_size(sample), abs=.01)
    headers = [s for s in edited.shapes if s.name == 'Column title']
    assert [s.text for s in headers] == ['Март', 'Апрель', 'Май']
    colors = [s.text_frame.paragraphs[0].font.color.rgb for s in sample.shapes if s.name == 'Alternative']
    assert [s.text_frame.paragraphs[0].font.color.rgb for s in headers] == [*colors, colors[0]]
    assert edited.notes_slide.notes_text_frame.text == 'Речь 3'
