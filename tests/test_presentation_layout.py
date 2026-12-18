import io
import json
import zipfile
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.util import Inches

from superagent.integrations.office import edit_bytes, extract
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.presentation_design import presentation_events, validate_plan
from superagent.integrations.presentation_layout import contrast
from superagent.web.app import create_app


def design(*slides, **kwargs):
    return {'name': 'Проверка.pptx', 'design': {
        'topic': 'Сервис', 'style': 'Деловой', 'theme': 'light', 'accent': '#4330BF',
        'secondary': '#167D77', 'slides': list(slides), **kwargs,
    }}


def create(tmp_path, payload):
    events = presentation_events(tmp_path, None, validate_plan(payload), lambda: False)
    assert next(events)['phase'] == 'presentation_layout'
    with pytest.raises(StopIteration) as done:
        next(events)
    result = done.value.value
    return OfficeFiles(tmp_path).read(result['file']['id'])[1]


def chart_slide(kind):
    return {'layout': 'chart', 'title': 'Доля заявок', 'chart': {
        'kind': kind, 'categories': ['Март', 'Апрель'], 'unit': '%',
        'series': [{'name': 'Ремонт', 'values': [42, 27.5]}],
    }}


def editorial_plan(theme='light'):
    return design(
        {'layout':'cover', 'title':'Сервис без очереди', 'subtitle':'Результаты пилота в двух мастерских'},
        {'layout':'split', 'title':'Заявка больше не ждёт мастера',
         'points':['Приёмщик фиксирует неисправность вместе с владельцем.',
                   'Мастер видит историю ремонта до осмотра.',
                   'Клиент сразу получает время диагностики.']},
        {'layout':'compare', 'title':'Повторный ввод данных занимал половину приёмки',
         'points':['До пилота — Мастер переписывал заявку из бумажного журнала. На приёмку уходило 16 минут.',
                   'После — Приёмщик сразу заполняет электронную карточку. Приёмка занимает 8 минут.'],
         'notes':'Учебный пример. Сопоставлены одинаковые типы заявок.'},
        {'layout':'columns', 'title':'У клиентов и мастеров осталось больше времени',
         'points':['8 минут экономит клиент при сдаче техники', '64% заявок закрываются в день обращения',
                   '2 дня занимает ремонт с заказом деталей']},
        {'layout':'timeline', 'title':'Сначала проверим процесс в новой мастерской',
         'points':['Март — Обучаем приёмщиков и проверяем доступ к заявкам.',
                   'Апрель — Подключаем одну мастерскую к общей системе.',
                   'Май — Сравниваем сроки ремонта и число повторных обращений.']},
        {'layout':'timeline', 'title':'Как пройти путь от заявки до выдачи',
         'points':['Приёмка — Фиксируем неисправность и контакт для связи.',
                   'Осмотр — Мастер проверяет устройство и уточняет состав работ.',
                   'Смета — Владелец подтверждает цену и срок ремонта.',
                   'Ремонт — Техник меняет детали и проверяет результат.',
                   'Выдача — Клиент принимает исправное устройство.']},
        {'layout':'statement', 'title':'Расширим пилот в апреле', 'subtitle':'За оценку результатов отвечает руководитель сервиса.'},
        theme=theme, accent='#1F4FCB' if theme == 'light' else '#19498F', secondary='#008270',
    )


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_comparison_timeline_and_metrics_are_native_and_editable(tmp_path, theme):
    raw = create(tmp_path, editorial_plan(theme))
    changed = edit_bytes('pptx', raw, {'replace':[{'old':'Март','new':'Июнь','slide':5}]})
    deck = Presentation(io.BytesIO(changed))
    assert deck.slides[2].notes_slide.notes_text_frame.text.startswith('Учебный пример')
    names = [[s.name for s in slide.shapes] for slide in deck.slides]
    assert names[2].count('Alternative') == names[2].count('Rule') == 2
    assert names[3].count('Metric') == 3 and 'Number' not in names[3]
    assert [s.text for s in deck.slides[3].shapes if s.name == 'Metric'] == ['8 минут', '64%', '2 дня']
    assert 'Июнь' in [s.text for s in deck.slides[4].shapes]
    for i, count in [(4, 3), (5, 5)]:
        assert names[i].count('Track') == count - 1
        assert names[i].count('Milestone') == names[i].count('Node') == count
        nodes = [s for s in deck.slides[i].shapes if s.name == 'Node']
        assert len({s.top for s in nodes}) == (1 if count == 3 else 5)
    for slide in deck.slides:
        boxes = []
        for shape in slide.shapes:
            assert shape.has_text_frame or shape.shape_type == MSO_SHAPE_TYPE.GROUP
            left, top = shape.left, shape.top
            right, bottom = left + shape.width, top + shape.height
            assert 0 <= left < right <= deck.slide_width and 0 <= top < bottom <= deck.slide_height
            for x, y, x1, y1 in boxes:
                assert min(right, x1) <= max(left, x) or min(bottom, y1) <= max(top, y)
            boxes.append((left, top, right, bottom))
            if shape.has_text_frame and shape.text:
                font = shape.text_frame.paragraphs[0].font
                assert font.size.pt >= 16
                minimum = 7 if theme == 'dark' and shape.name == 'Metric' else 3
                assert contrast('#'+str(font.color.rgb), '#'+str(slide.background.fill.fore_color.rgb)) >= minimum


def test_native_covers_use_distinct_editable_artwork_for_each_scenario(tmp_path):
    from superagent.core.presentation_profiles import PROFILES

    motifs = set()
    for profile in PROFILES:
        payload = design({'layout':'cover', 'title':'Проект', 'subtitle':'Итоги года'},
                         **{key:profile[key] for key in ('accent', 'secondary', 'theme')})
        raw = create(tmp_path, payload)
        entries = extract('pptx', raw)
        assert [e['value'] for e in entries if not e['path'].endswith('/notes')] == ['', 'Проект', 'Итоги года']
        assert any(e['path'] == 'slide/1/notes' and e['value'] for e in entries)
        deck = Presentation(io.BytesIO(raw))
        slide = deck.slides[0]
        group = next(s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.GROUP)
        assert len({str(s.fill.fore_color.rgb) for s in group.shapes}) >= 2
        assert all(s.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE for s in group.shapes)
        assert all(s.left+s.width < group.left for s in slide.shapes if s.has_text_frame and s.text)
        assert group.left+group.width <= deck.slide_width and group.top+group.height <= deck.slide_height
        motifs.add(tuple(s.auto_shape_type for s in group.shapes))
    assert len(motifs) == len(PROFILES)


def test_plain_comparison_and_undated_timeline_preserve_all_meaning(tmp_path):
    points = ['Встретиться в 12:30', 'Отправить отчёт за 2025–2026 годы']
    raw = create(tmp_path, design(*[{'layout':kind,'title':'План','points':points} for kind in ('compare','timeline')]))
    deck = Presentation(io.BytesIO(raw))
    for slide in deck.slides:
        assert [s.text for s in slide.shapes if s.name == 'Detail'] == points
    assert [s.text for s in deck.slides[1].shapes if s.name == 'Milestone'] == ['01','02']


@pytest.mark.parametrize(('kind','points','extra'), [
    ('compare',['А'],{}), ('compare',['А','Б','В'],{}), ('timeline',['А'],{}),
    ('timeline',['А','Б'],{'illustration':'Земля'}), ('compare',['А','Б'],{'source_slide':1}),
    ('columns',['А','Б','В','Г','Д'],{}),
])
def test_exhibit_limits(kind, points, extra):
    with pytest.raises(ValueError):
        validate_plan(design({'title':'Этапы','layout':kind,'points':points,**extra}, source_file_id='0'*32))


def test_timeline_preflight_rejects_overflow_before_paid_illustrations():
    with pytest.raises(ValueError, match='слайде 2'):
        validate_plan(design({'title':'План','layout':'cover','illustration':'Деловой центр'},
                             {'title':'Ш'*90,'subtitle':'Ш'*155,'layout':'timeline',
                              'points':[str(i)+'Ш'*89 for i in range(5)]}))


@pytest.mark.parametrize('kind', ['bar', 'column', 'line'])
def test_natives_survive_publication_and_readback(tmp_path, kind):
    slide = chart_slide(kind)
    slide['chart']['categories'][0] = '=Апрель'
    table = {'layout': 'table', 'title': 'Сроки', 'subtitle': 'Дни с момента получения заявки',
             'table': {'headers': ['Отдел', 'Дни'], 'rows': [['Сервис', 12], ['Склад', 5]]}}
    raw = create(tmp_path, design(slide, table, theme='dark'))
    deck = Presentation(io.BytesIO(raw))
    chart = next(s.chart for s in deck.slides[0].shapes if s.has_chart)
    assert chart.series[0].values == (42, 27.5)
    assert chart.value_axis.tick_labels.number_format.endswith('"%"')
    assert not chart.has_legend
    grid = next(s.table for s in deck.slides[1].shapes if s.has_table)
    assert grid.cell(1, 1).text == '12'
    assert any('Апрель = 27.5' in str(e['value']) for e in extract('pptx', raw))
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        book = archive.read(next(n for n in archive.namelist() if n.endswith('.xlsx')))
    sheet = load_workbook(io.BytesIO(book)).active
    assert sheet['A2'].data_type == 's' and sheet['A2'].value == '=Апрель'
    assert sheet['B2'].value == 42 and sheet['B3'].value == 27.5


@pytest.mark.parametrize('layout', ['cover', 'statement', 'columns', 'split'])
def test_dense_russian_copy_fits_without_duplicate_or_overlap(tmp_path, layout):
    title = 'Срок ремонта оборудования сократился благодаря поставке запчастей со склада'
    point = 'На приёмку и диагностику приборов из других городов нужно два рабочих дня.'
    raw = create(tmp_path, design({
        'layout': layout, 'title': title, 'subtitle': title,
        'points': [point, point, 'Срок доставки зависит от графика поставщика.', 'Срок выдачи не изменился.'],
        'notes': 'Источники и оговорки',
    }, accent='#FFFFFF', secondary='#FFFFFF'))
    deck = Presentation(io.BytesIO(raw))
    slide = deck.slides[0]
    assert slide.notes_slide.notes_text_frame.text == 'Источники и оговорки'
    assert sum(s.text == title for s in slide.shapes) == 1
    assert sum(s.text == point for s in slide.shapes) == 1
    boxes = []
    for shape in slide.shapes:
        left, top = shape.left, shape.top
        right, bottom = left + shape.width, top + shape.height
        assert 0 <= left < right <= deck.slide_width and 0 <= top < bottom <= deck.slide_height
        for x, y, x1, y1 in boxes:
            assert min(right, x1) <= max(left, x) or min(bottom, y1) <= max(top, y)
        boxes.append((left, top, right, bottom))
        font = shape.text_frame.paragraphs[0].font
        assert contrast('#'+str(font.color.rgb), '#'+str(slide.background.fill.fore_color.rgb)) >= 3


def test_reject_inconsistent_plan_before_generation():
    bad = chart_slide('line')
    bad['chart']['series'][0]['values'].append(10)
    with pytest.raises(ValueError, match='категорию'):
        validate_plan(design(bad))
    with pytest.raises(ValueError, match='заголовков'):
        validate_plan(design({'title':'Раздел','layout':'table','table':{'headers':['А','Б'], 'rows':[['1','2','3']]}}))
    with pytest.raises(ValueError, match='source_file_id'):
        validate_plan(design({'title':'Обзор','layout':'cover','source_slide':1}))
    with pytest.raises(ValueError, match='таблиц|Таблиц'):
        validate_plan(design({'title':'Раздел','layout':'table','table':{
            'headers':['А','Б','В','Г','Д'], 'rows':[['Ш'*52]*5]*6}}))


def test_upload_redesign_and_targeted_edit_keep_original(platform):
    source = Presentation()
    pixels = io.BytesIO()
    Image.new('RGB', (160, 80), '#2957BE').save(pixels, format='PNG')
    slide = source.slides.add_slide(source.slide_layouts[6])
    slide.shapes.add_textbox(0, 0, Inches(4), Inches(1)).text = 'Итог'
    slide.shapes.add_picture(pixels, 0, Inches(2)).crop_right = .5
    slide.notes_slide.notes_text_frame.text = 'Срок сократился с 12 до 6 дней.'
    raw = io.BytesIO()
    source.save(raw)
    client = TestClient(create_app(platform, authentication=False), base_url='http://localhost')
    upload = client.post('/api/files', content=raw.getvalue(), headers={
        'Content-Type': 'application/octet-stream', 'X-Office-Filename': quote('Исходник.pptx')})
    assert upload.status_code == 200
    file_id = upload.json()['id']
    plan = design({'layout':'cover','title':'Итог','source_slide':1},
                  {'layout':'split','title':'Итог','points':['Срок сократился с 12 до 6 дней.']},
                  source_file_id=file_id)

    class Model:
        def chat(self, messages, tools):
            seen = [m for m in messages if m['role']=='tool']
            if not seen:
                name, args = 'office_read', {'file_id':file_id,'offset':0,'limit':100}
            elif len(seen)==1:
                assert 'Срок сократился' in str(json.loads(seen[0]['content']))
                name, args = 'presentation_create', plan
            else:
                return {'role':'assistant', 'content':'Готово'}
            return {'role':'assistant','tool_calls':[{'id':name,'type':'function','function':{
                'name':name, 'arguments':json.dumps(args)}}]}

    events = list(platform.runner.run_conversation('Обнови дизайн презентации', 'demo:office',
                  chat_attachments={file_id:'pptx'}, provider=Model()))
    results = [e for e in events if e['type']=='skill_result']
    assert [r['status'] for r in results] == ['ok','ok']
    output = results[-1]['output']
    assert output['reused_images'] == 1 and output['generated_images'] == 0
    assert output['file']['source'] == file_id and output['file']['id'] != file_id
    download = client.get(output['file']['url'])
    assert download.status_code == 200
    changed = edit_bytes('pptx', download.content, {'replace':[{'old':'Итог','new':'Результат','slide':2}]})
    deck = Presentation(io.BytesIO(changed))
    assert deck.slides[0].shapes[0].text == 'Итог'
    assert deck.slides[1].shapes[0].text == 'Результат'
    assert deck.slides[0].shapes[1].image.size == (80,80)
    for invalid in [True, 0, 3]:
        with pytest.raises(ValueError, match='номер слайда'):
            edit_bytes('pptx', changed, {'replace':[{'old':'Итог','new':'Другое','slide':invalid}]})
    assert OfficeFiles(platform.root).read(file_id)[1] == raw.getvalue()


def test_basic_append_fits_a_four_by_three_deck():
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(10), Inches(7.5)
    deck.slides.add_slide(deck.slide_layouts[6])
    raw = io.BytesIO()
    deck.save(raw)
    updated = edit_bytes('pptx', raw.getvalue(), {'append_slides': [{
        'title':'Срок ремонта оборудования сократился благодаря поставке запчастей со склада',
        'text':['Для расчёта использовали данные за первые три месяца.'],
        'rows':[['Месяц', 'Срок, дней'], ['Январь',12], ['Февраль',10], ['Март',6]],
    }]})
    saved = Presentation(io.BytesIO(updated))
    slide = saved.slides[-1]
    assert slide.shapes.title.text.startswith('Срок ремонта')
    assert any(s.has_table for s in slide.shapes)
    for shape in slide.shapes:
        assert 0 <= shape.left < shape.left + shape.width <= saved.slide_width
        assert 0 <= shape.top < shape.top + shape.height <= saved.slide_height
