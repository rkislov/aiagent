"""Existing PPTX uploads are usable as a source without invoking a model."""

import io
import zipfile

import pytest
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches

from superagent.integrations.office import extract, run_office
from superagent.integrations.office_files import OfficeFileError, OfficeFiles, check_package
from superagent.integrations.presentation_content import iter_pictures


def _save(deck):
    data = io.BytesIO()
    deck.save(data)
    return data.getvalue()


@pytest.fixture
def chart_deck():
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    values = CategoryChartData()
    values.categories = ['Январь', 'Февраль', 'Март']
    values.add_series('План', (20, 33, 41))
    values.add_series('Факт', (15, None, 42))
    chart = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, 0, 0, Inches(8), Inches(5), values).chart
    chart.chart_title.text_frame.text = 'Заявки по месяцам'
    chart.value_axis.tick_labels.number_format = '0" шт."'
    slide.notes_slide.notes_text_frame.text = 'Данные оперативного учёта'
    return _save(deck)


def test_native_chart_upload_read_and_copy(chart_deck, tmp_path):
    store = OfficeFiles(tmp_path)
    original = store.save('План.pptx', chart_deck)
    read = run_office(tmp_path, 'office_read', {'file_id': original['id'], 'offset': 0, 'limit': 100})
    data = {row['path']: row['value'] for row in read['entries']}
    assert data['slide/1/notes'] == 'Данные оперативного учёта'
    assert data['slide/1/chart/1/title/1'] == 'Заявки по месяцам'
    assert data['slide/1/chart/1/axis/1/format'] == '0" шт."'
    assert data['slide/1/chart/1/series/2'] == 'Факт'
    assert data['slide/1/chart/1/series/1/point/2'] == 'Февраль = 33'
    assert data['slide/1/chart/1/series/2/point/2'] == 'Февраль = нет значения'
    assert data['slide/1/chart/1/series/2/point/3'] == 'Март = 42'
    assert 'Sheet1!' not in str(data) and 'rId' not in str(data)
    copy = run_office(tmp_path, 'office_edit', {'file_id': original['id'], 'name': 'Ещё.pptx',
                                                'changes': {'append_slides': [{'title': 'Итоги'}]}})['file']
    assert copy['source'] == original['id']
    assert store.read(original['id'])[1] == chart_deck
    assert extract('pptx', store.read(copy['id'])[1])[:len(data)] == read['entries']


def test_nested_shapes_picture_count_and_edit(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    picture = io.BytesIO()
    Image.new('RGB', (32, 16), '#CCAABB').save(picture, 'PNG')
    group = slide.shapes.add_group_shape().shapes.add_group_shape().shapes
    group.add_textbox(0, 0, Inches(3), Inches(1)).text = 'Отчёт за март'
    group.add_picture(picture, Inches(4), 0)
    # Native tables can occur in groups in imported presentations.
    frame = slide.shapes.add_table(1, 2, 0, Inches(2), Inches(5), Inches(1))
    frame.table.cell(0, 0).text = 'Расходы за март'
    frame.table.cell(0, 1).text = '120 ₽'
    group._grpSp.append(frame.element)
    store = OfficeFiles(tmp_path)
    original = store.save('Март.pptx', _save(deck))
    entries = extract('pptx', store.read(original['id'])[1])
    assert [row['value'] for row in entries] == ['', 'Отчёт за март', 'Расходы за март', '120 ₽',
                                                 'Растровых иллюстраций — 1']
    copy = run_office(tmp_path, 'office_edit', {'file_id': original['id'], 'name': 'Апрель.pptx',
                                                'changes': {'replace': [{'old': 'март', 'new': 'апрель'}]}})['file']
    changes = run_office(tmp_path, 'office_compare', {'file_id': original['id'], 'other_id': copy['id']})
    assert changes['total_changes'] == 2
    assert all(row['after'].endswith('апрель') for row in changes['changes'])
    result = Presentation(io.BytesIO(store.read(copy['id'])[1]))
    assert [pic.image.blob for pic in iter_pictures(result.slides[0].shapes)] == [picture.getvalue()]


def _rewrite(raw, modify):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        parts = {entry.filename: archive.read(entry) for entry in archive.infolist()}
    modify(parts)
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as rewritten:
        for name, value in parts.items():
            rewritten.writestr(name, value)
    return output.getvalue()


@pytest.mark.parametrize('bad', ['unrelated', 'ole', 'absent_ref', 'detached', 'external', 'nested', 'macro', 'formula'])
def test_only_passive_chart_books_are_accepted(chart_deck, bad):
    def edit_workbook(book):
        if bad == 'nested':
            book['xl/embeddings/object.xlsx'] = b'other'
        if bad == 'macro':
            book['xl/vbaProject.bin'] = b'other'
        if bad == 'external':
            name = 'xl/_rels/workbook.xml.rels'
            book[name] = book[name].replace(b'<Relationship ', b'<Relationship TargetMode="External" ', 1)
        if bad == 'formula':
            name = 'xl/worksheets/sheet1.xml'
            book[name] = book[name].replace(b'<v>', b'<f>1+2</f><v>', 1)

    def modify(parts):
        if bad == 'unrelated':
            parts['ppt/embeddings/Other.xlsx'] = b'other'
        elif bad == 'ole':
            name = 'ppt/charts/_rels/chart1.xml.rels'
            parts[name] = parts[name].replace(b'/package"', b'/oleObject"')
        elif bad == 'absent_ref':
            name = 'ppt/charts/chart1.xml'
            parts[name] = parts[name].replace(b'r:id="rId1"', b'r:id="rId2"')
        elif bad == 'detached':
            name = 'ppt/slides/slide1.xml'
            parts[name] = parts[name].replace(b'r:id="rId2"', b'r:id="rId99"')
        else:
            name = next(key for key in parts if key.endswith('.xlsx'))
            parts[name] = _rewrite(parts[name], edit_workbook)

    with pytest.raises(OfficeFileError):
        check_package(_rewrite(chart_deck, modify), 'pptx')


def test_shared_unpacked_size_budget(chart_deck, monkeypatch):
    def expand(parts):
        name = next(key for key in parts if key.endswith('.xlsx'))
        # Neither ZIP exceeds 1 MiB alone, their total inflated size does.
        padding = b'<test>' + b' ' * (600 * 1024) + b'</test>'
        parts['padding.xml'] = padding
        parts[name] = _rewrite(parts[name], lambda book: book.update({'padding.xml': padding}))

    monkeypatch.setattr('superagent.integrations.office_files.MAX_EXPANDED_MIB', 1)
    check_package(chart_deck, 'pptx')
    with pytest.raises(OfficeFileError, match='Распакованный документ'):
        check_package(_rewrite(chart_deck, expand), 'pptx')
