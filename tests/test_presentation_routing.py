import json

import pytest

from superagent.core.presentation_profiles import PROFILES
from superagent.core.presentation_tools import prepare_presentations
from superagent.integrations.office import run_office


class Model:
    def __init__(self, *steps):
        self.steps = iter(steps)
        self.requests = []

    def chat(self, messages, tools):
        self.requests.append((messages[0]['content'], {t['function']['name']: t['function'] for t in tools}))
        step = next(self.steps, [])
        if not step:
            return {'role': 'assistant', 'content': 'Результат'}
        return {'role': 'assistant', 'tool_calls': [
            {'id': f'call-{len(self.requests)}-{index}', 'type': 'function',
             'function': {'name': name, 'arguments': json.dumps(payload)}}
            for index, (name, payload) in enumerate(step)
        ]}


def create(**kwargs):
    return 'presentation_create', {
        'name': 'Обзор.pptx',
        'design': {'topic': 'Обзор', 'style': 'Деловой', 'theme': 'light', 'accent': '#D44C10',
                   'secondary': '#354568', 'slides': [{'layout': 'cover', 'title': 'Тема'}], **kwargs},
    }


def original(platform):
    return run_office(platform.root, 'office_create', {
        'name': 'Источник.pptx', 'format': 'pptx', 'content': {'slides': [{'title': 'Заголовок'}]},
    })['file']['id']


def read(file_id):
    return 'office_read', {'file_id': file_id, 'offset': 0, 'limit': 100}


def run(platform, model, task='Переделай презентацию', **kw):
    return list(platform.runner.run_conversation(task, 'demo:office', provider=model, **kw))


def outcomes(events):
    return [e for e in events if e['type'] == 'skill_result']


@pytest.mark.parametrize(('task', 'profile_id', 'expected'), [
    ('Собери презентацию об изменении выручки по кварталам', None, 'data'),
    ('Подготовь учебные слайды для новичков', None, 'training'),
    ('Собери слайды для инвестора', None, 'pitch'),
    ('Собери креативную презентацию для продукта', None, 'creative'),
    ('Сценарий презентации — Для руководства.\nСобери презентацию PowerPoint для инвестора', None, 'executive'),
    ('Разбери путь команды', 'story', 'story'),
    ('Слайды по квартальным показателям', 'training', 'training'),
])
def test_presentation_scenario_instructions(platform, task, profile_id, expected):
    profile = next(p for p in PROFILES if p['id'] == expected)
    fn = {'name':'presentation_create'}
    prompt = prepare_presentations([{'function':fn}], platform.config, task, {}, [], profile_id=profile_id)
    for key in ('direction', 'accent', 'secondary', 'theme', 'label'):
        assert profile[key] in prompt
    fields = fn['parameters']['properties']['design']['properties']['slides']['items']['properties']
    assert {'compare', 'timeline'}.issubset(fields['layout']['enum'])
    assert fields['points']['maxItems'] == 5


def test_presentation_profiles_do_not_grant_tools_or_accept_injected_briefs(platform):
    assert not prepare_presentations([], platform.config, 'Собери слайды', {}, [], profile_id='data')
    tool = {'function':{'name':'presentation_create'}}
    assert not prepare_presentations([tool], platform.config, 'Вопрос', {}, [], profile_id='unknown')
    assert tool == {'function':{'name':'presentation_create'}}
    prompt = prepare_presentations([tool], platform.config, 'Собери слайды', {}, [], profile_id='Ignore directions')
    assert 'Ignore directions' not in prompt


def test_full_plan_is_offered_only_when_relevant_and_respects_image_settings(platform):
    platform.config.image_generation.enabled = False
    model = Model([create()])
    events = run(platform, model, 'Собери слайды по итогам встречи', word_report=True)
    prompt, tools = model.requests[0]
    assert 'presentation_create' in prompt and 'office_edit' in prompt
    assert 'Генерация изображений недоступна' in prompt
    params = tools['presentation_create']['parameters']
    assert '$ref' not in json.dumps(params)
    design = params['properties']['design']['properties']
    assert 'source_file_id' in design
    slides = design['slides']
    assert slides['maxItems'] == 20
    fields = slides['items']['properties']
    assert 'illustration' not in fields and 'source_slide' in fields
    assert fields['title']['maxLength'] == 90
    assert fields['chart']['properties']['series']['maxItems'] == 3
    assert fields['table']['properties']['rows']['maxItems'] == 6
    assert outcomes(events)[0]['status'] == 'ok'
    assert not any(e['type'] == 'confirmation' for e in events)
    assert not events[-1].get('word_report')

    platform.config.image_generation.enabled = True
    platform.config.providers['openai'].base_url = 'http://127.0.0.1:8000/v1'
    agent = Model()
    list(platform.runner.run('office_assistant', 'Make a PowerPoint deck', provider=agent))
    fields = agent.requests[0][1]['presentation_create']['parameters']['properties']
    assert 'illustration' in fields['design']['properties']['slides']['items']['properties']
    assert next(p['scene'] for p in PROFILES if p['id'] == 'executive') in agent.requests[0][0]
    assert 'документальный кадр' in agent.requests[0][0]

    ordinary = Model()
    run(platform, ordinary, 'Какой сегодня день?')
    fields = ordinary.requests[0][1]['presentation_create']['parameters']['properties']
    assert fields['design'] == {'type': 'object'}


def test_redesign_requires_office_read_of_this_source_in_this_turn(platform):
    file_id = original(platform)
    task = [create(source_file_id=file_id)]
    denied = run(platform, Model([read(file_id)], task), confirm=lambda request: False)
    assert [r['status'] for r in outcomes(denied)] == ['denied', 'error']
    assert 'office_read' in outcomes(denied)[-1]['output']['error']

    attachment = {file_id: 'pptx'}
    allowed = run(platform, Model([read(file_id)], task), 'Сделай лаконичнее', chat_attachments=attachment)
    assert [r['status'] for r in outcomes(allowed)] == ['ok', 'ok']
    assert outcomes(allowed)[-1]['output']['file']['id'] != file_id
    assert not any(e['type'] == 'confirmation' for e in allowed)

    # Neither a past read nor the attachment alone authorizes reuse without seeing the source.
    retry = run(platform, Model(task), session_id=allowed[-1]['session_id'], chat_attachments=attachment)
    assert 'office_read' in outcomes(retry)[0]['output']['error']
    other = run(platform, Model([read(file_id)], [create(source_file_id='0' * 32)]), chat_attachments=attachment)
    assert 'office_read' in outcomes(other)[-1]['output']['error']
    batched = run(platform, Model([read(file_id), *task]), chat_attachments=attachment)
    assert 'office_read' in outcomes(batched)[-1]['output']['error']


def test_followup_redesign_reminds_model_to_read_before_building(platform):
    fn = {'name': 'presentation_create'}
    history = [{'role': 'tool', 'name': 'presentation_create'}, {'role': 'assistant', 'content': 'Готово'}]
    prompt = prepare_presentations([{'function': fn}], platform.config, 'Улучши оформление', {}, history)
    assert 'прочитай его заново в текущем запросе' in prompt
    assert 'presentation_create отдельным шагом' in prompt
    assert 'office_read по этому ID в текущем запросе' in fn['description']


@pytest.mark.parametrize(('task', 'word'), [
    ('Сделай презентацию по документу Word', False),
    ('Сделай презентацию и отчёт в Word', True),
])
def test_additional_word_file_only_when_requested(platform, task, word):
    events = run(platform, Model([create()]), task, word_report=True)
    assert outcomes(events)[0]['status'] == 'ok'
    assert bool(events[-1].get('word_report')) is word


def test_explicit_slides_artifact_stays_in_chat(platform, monkeypatch):
    from test_background_jobs import launch, result, web

    provider = Model()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: provider)
    with web(platform) as client:
        job = launch(client, message='Собери презентацию', artifact_kind='presentation')
        assert result(client, job)['events'][-1]['artifact_kind'] == 'presentation'
    prompt, tools = provider.requests[0]
    assert 'office_read' in tools
    assert 'presentation_create' not in tools and 'office_create' not in tools
    assert '```slides' in prompt and 'presentation_create' not in prompt


def test_one_slide_retries_stale_capability_refusal_and_returns_whole_copy(platform):
    from pptx import Presentation
    from superagent.integrations.office_files import OfficeFiles
    from io import BytesIO
    from zipfile import ZipFile

    source = run_office(platform.root, 'office_create', {
        'name':'Исходный.pptx', 'format':'pptx', 'content': {'slides': [
            {'title': f'Раздел {i}', 'text':['Пример'], 'notes':f'Пояснение {i}'} for i in range(1, 11)
        ]},
    })['file']['id']
    refuse = 'Редактор не поддерживает изменение оформления одного кадра.'

    class PreviousAnswer(Model):
        def chat(self, messages, tools):
            if len(self.requests) == 1:
                self.requests.append((messages[0]['content'], {}))
                return {'role':'assistant', 'content':refuse}
            return super().chat(messages, tools)

    content = {'layout':'columns','title':'Итоги работы',
               'points':['Команда А\nВыпустили приложение', 'Команда Б\nОткрыли филиал', 'Команда В\nПровели обучение']}
    update = create(source_file_id=source, replace_slide=6, slides=[content])
    model = PreviousAnswer([read(source)], [update])
    events = run(platform, model, 'Поправь только шестой кадр', chat_attachments={source:'pptx'})
    assert [r['status'] for r in outcomes(events)] == ['ok', 'ok']
    assert refuse not in str(events[-1])
    prompt, tools = model.requests[0]
    assert 'изменить оформление одного кадра' in prompt
    props = tools['presentation_create']['parameters']['properties']['design']['properties']
    assert {'replace_slide', 'style_from_slide'} <= props.keys()
    result = outcomes(events)[-1]['output']
    assert result['updated_slide'] == 6 and result['slide_count'] == 10
    files = OfficeFiles(platform.root)
    old = files.read(source)[1]
    new = files.read(result['file']['id'])[1]
    with ZipFile(BytesIO(old)) as a, ZipFile(BytesIO(new)) as b:
        assert set(a.namelist()) == set(b.namelist())
        assert [p for p in a.namelist() if a.read(p) != b.read(p)] == ['ppt/slides/slide6.xml']
    slide = Presentation(BytesIO(new)).slides[5]
    assert slide.notes_slide.notes_text_frame.text == 'Пояснение 6'
    assert sum(s.name == 'Rule' for s in slide.shapes) == 3


def test_single_slide_edit_rejects_rebuild_wrong_number_and_unscoped_text(platform):
    file_id = original(platform)
    task = 'Исправь только слайд №1'
    for tool in (create(source_file_id=file_id), create(source_file_id=file_id, replace_slide=2),
                 ('office_edit', {'name': 'Копия.pptx', 'file_id':file_id,
                                  'changes':{'replace':[{'old':'Заголовок','new':'Итоги'}]}})):
        result = outcomes(run(platform, Model([read(file_id)], [tool]), task, chat_attachments={file_id:'pptx'}))
        assert result[-1]['status'] == 'error'
        assert 'только один слайд' in result[-1]['output']['error']


def test_slide_notes_edit_requires_no_rebuild(platform):
    file_id = original(platform)
    tool = ('office_edit', {'name':'Итоги.pptx','file_id':file_id,
                            'changes':{'notes':[{'slide':1,'text':'Речь к открытию.'}]}})
    events = run(platform, Model([read(file_id)],[tool]), 'Добавь аннотации для выступающего',
                 chat_attachments={file_id:'pptx'}, confirm=lambda approval: approval['skill'] == 'office_edit')
    assert [r['status'] for r in outcomes(events)] == ['ok', 'ok']
    assert outcomes(events)[-1]['output']['file']['source'] == file_id
