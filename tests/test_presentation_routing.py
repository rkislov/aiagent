import json

import pytest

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
