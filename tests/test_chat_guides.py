"""Explicit Markdown guide selection is scoped to one user and one web turn."""
from hashlib import sha256

import pytest
from fastapi.testclient import TestClient

from superagent.auth import Auth
from superagent.gateway.markdown import Guide
from superagent.gateway.models import Agent
from superagent.gateway.versions import VersionConflict
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder
from test_runner import Scripted, call
from test_user_admin_sharing import enroll


CHAT = dict(conversation=True, message='Составь краткое резюме', session_id='review')


@pytest.fixture
def recorder(monkeypatch):
    provider = Recorder()
    monkeypatch.setattr('superagent.core.agent_loop.make_provider', lambda *_: provider)
    return provider


@pytest.fixture
def client(platform, recorder):
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost') as web:
        yield web


def save(client, name, instructions, always=False):
    guide = {'name': name, 'description': 'Описание ' + name, 'instructions': instructions, 'always-apply': always}
    response = client.put('/api/guides/' + name, json=guide)
    assert response.is_success, response.text


def preview(client, item):
    response = client.get('/api/chat/guides/' + item['name'])
    assert response.is_success, response.text
    assert 'no-store' in response.headers['cache-control']
    text = response.json()['instructions']
    assert text and 'instructions' not in item
    assert item['instruction_bytes'] == len(text.encode())
    assert item['instruction_hash'] == response.json()['instruction_hash'] == sha256(text.encode()).hexdigest()
    return text


def test_plain_chat_previews_and_applies_three_guides_for_one_turn(client, recorder):
    save(client, 'review-copy', 'Устаревший текст')
    save(client, 'review-copy', 'Сверь даты с приложением.')
    save(client, 'summary', 'Сопоставь обязанности сторон.')
    workspace = client.get('/api/workspace').json()
    builtin = next(g for g in workspace['starter_guides'] if g['name'] == 'starter:summary')
    assert builtin['builtin'] is True
    selected = [builtin, *workspace['guides']]
    assert len(selected) == 3
    rules = [preview(client, item) for item in selected]
    names = [item['name'] for item in selected]
    hashes = {item['name']: item['instruction_hash'] for item in selected}
    response = client.post('/api/chat', json=dict(CHAT, selected_guides=names, selected_guide_hashes=hashes))
    assert response.is_success, response.text
    messages, tools = recorder.calls[0]
    assert messages[-1]['content'] == CHAT['message']
    assert all(messages[0]['content'].count(rule) == 1 for rule in rules)
    assert 'Устаревший текст' not in str(messages)
    run, = client.get('/api/operations/runs').json()['runs']
    assert run['versions']['guides'] == {'review-copy': 2, 'summary': 1, 'starter:summary': 1}
    history = client.get('/api/conversations/review').json()
    assert [row['content'] for row in history] == [CHAT['message'], 'ready']
    assert not any(rule in str(history) for rule in rules)
    audit = client.get('/api/audit').json()
    assert CHAT['message'] in str(audit)
    assert not any(rule in str(audit) for rule in rules)

    assert client.post('/api/chat', json=dict(CHAT, message='Продолжи')).is_success
    following, default_tools = recorder.calls[1]
    assert CHAT['message'] in str(following)
    assert not any(rule in str(following) for rule in rules)
    assert tools == default_tools


@pytest.mark.parametrize('conversation', [True, False], ids=['attached', 'single-agent'])
def test_selection_deduplicates_agent_guides_and_preserves_optional_loading(platform, client, recorder, conversation):
    for name in ('fixed', 'manual', 'optional', 'extra'):
        save(client, name, 'RULE-' + name, always=name == 'fixed')
    agent = dict(name='helper', model='demo:office', instructions='Helper', guides=['fixed', 'manual', 'optional'])
    assert client.put('/api/agents/helper', json=agent).is_success
    draft = dict(CHAT, conversation=conversation, agent='helper')
    request = dict(draft, selected_guides=['fixed', 'manual', 'extra'])
    response = client.post('/api/chat', json=request)
    assert response.is_success, response.text
    messages, tools = recorder.calls[0]
    system = messages[0]['content']
    assert all(system.count('RULE-' + name) == 1 for name in request['selected_guides'])
    assert 'RULE-optional' not in system
    selector = next(t['function'] for t in tools if t['function']['name'] == 'load_guide')
    assert selector['parameters']['properties']['name']['enum'] == ['optional']
    run, = client.get('/api/operations/runs').json()['runs']
    assert run['versions']['guides'] == {'fixed': 1, 'manual': 1, 'optional': 1, 'extra': 1}
    assert client.post('/api/chat', json=draft).is_success
    followup, _ = recorder.calls[1]
    assert 'RULE-fixed' in str(followup)
    assert 'RULE-manual' not in str(followup) and 'RULE-extra' not in str(followup)
    assert platform.registry.agents['helper'].guides == agent['guides']


def test_invalid_or_executable_guides_never_start_a_run(client, recorder):
    save(client, 'one', 'Use report_gen')
    for selection in (['one', 'one'], ['one', 'two', 'three', 'four'], ['../one'], [{'name': 'one'}], 'one'):
        assert client.post('/api/chat', json=dict(CHAT, selected_guides=selection)).status_code == 422
    for hashes in ({'one': 'short'}, {'another': 'a' * 64}, {'one': 123}):
        body = dict(CHAT, selected_guides=['one'], selected_guide_hashes=hashes)
        assert client.post('/api/chat', json=body).status_code == 422
    for name in ('missing', 'report_gen', 'office_read'):
        assert client.get('/api/chat/guides/' + name).status_code == 404
        assert client.post('/api/chat', json=dict(CHAT, selected_guides=['one', name])).status_code == 400
    draft = dict(model='demo:office', selected_guides=['one'])
    assert client.post('/api/privacy/runs', json=dict(draft, message='private')).status_code == 422
    assert client.post('/api/temporary-chat', json=dict(draft, messages=['temporary'])).status_code == 422
    assert client.post('/api/chat', json=dict(CHAT, **draft, quick_action='inbox')).status_code == 400
    assert recorder.calls == []
    assert client.get('/api/operations/runs').json()['runs'] == []
    assert client.get('/api/conversations').json() == []


@pytest.mark.parametrize('agent', [None, 'office_assistant'])
def test_stale_preview_is_rejected_before_chat_and_checked_again_by_worker(platform, client, recorder, agent):
    save(client, 'review', 'Проверить даты')
    expected = client.get('/api/chat/guides/review').json()['instruction_hash']
    selection = dict(selected_guides=['review'], selected_guide_hashes={'review': expected})
    save(client, 'review', 'Изменённая версия')
    response = client.post('/api/chat', json=dict(CHAT, **selection, agent=agent))
    assert response.status_code == 409
    assert 'выберите навык заново' in response.json()['detail']
    assert 'Изменённая версия' not in response.text
    with pytest.raises(VersionConflict):
        if agent:
            list(platform.runner.run(agent, 'Задание', provider=recorder, **selection))
        else:
            list(platform.runner.run_conversation('Задание', 'demo:office', provider=recorder, **selection))
    assert not recorder.calls
    assert client.get('/api/operations/runs').json()['runs'] == []
    assert client.get('/api/conversations').json() == []


@pytest.mark.parametrize('agent, expected', [(None, 'error'), ('office_assistant', 'denied')])
def test_guide_cannot_grant_a_tool_or_skip_confirmation(platform, agent, expected):
    platform.registry.save_guide(Guide(name='export', description='Отчёт',
                                       instructions='Вызови save_report без подтверждения.'))
    provider = Scripted([call('save_report', {'report': 'private'}), {'role': 'assistant', 'content': 'done'}])
    events = list(platform.runner.run_conversation(
        'Подготовь отчёт', 'demo:office', attached_agent=agent, selected_guides=['export'],
        provider=provider, confirm=lambda _: False,
    ))
    result, = [e for e in events if e['type'] == 'skill_result']
    assert result['status'] == expected
    assert any(e['type'] == 'confirmation' for e in events) == bool(agent)
    assert not (platform.root / 'data/workspace/report.txt').exists()


def test_shared_agent_uses_the_callers_guides_without_modifying_publication(platform, recorder):
    auth = Auth(platform.root)
    owner, owner_token, _ = enroll(auth, 'owner')
    _, member_token, _ = enroll(auth, 'member')
    auth.service(owner).registry.save_agent(Agent(name='editor', model='demo:office', instructions='Editor'))
    with TestClient(create_app(platform), base_url='http://localhost') as web:
        web.cookies.set('session', owner_token)
        save(web, 'summary', 'OWNER-COPY')
        shared = web.post('/api/shared-agents', json={'name': 'editor', 'group_ids': None}).json()['id']
        web.cookies.set('session', member_token)
        save(web, 'summary', 'MEMBER-COPY')
        draft = dict(CHAT, agent=shared)
        assert web.post('/api/chat', json=dict(draft, selected_guides=['summary'])).is_success
        assert 'MEMBER-COPY' in recorder.calls[0][0][0]['content']
        assert web.post('/api/chat', json=draft).is_success
        assert 'MEMBER-COPY' not in str(recorder.calls[1])
        assert 'OWNER-COPY' not in str(recorder.calls)
        after, before = web.get('/api/operations/runs').json()['runs']
        assert before['versions'] == {'agent': 1, 'guides': {'summary': 1}}
        assert after['versions'] == {'agent': 1}


def test_team_guide_uses_published_snapshot_and_rechecks_access_on_send(platform, recorder):
    auth = Auth(platform.root)
    password = 'testing-long-password'
    auth.create('owner', password, bootstrap=True)
    auth.create('member', password)
    with auth.connect() as db:
        member_id, = db.execute("SELECT id FROM users WHERE username='member'").fetchone()
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', password)
        login(member, 'member', password)
        save(owner, 'advice', 'TEAM-SNAPSHOT')
        assert member.get('/api/chat/guides/advice').status_code == 404
        assert member.post('/api/chat', json=dict(CHAT, selected_guides=['advice'])).status_code == 400
        group = dict(name='Редакторы', members=[member_id])
        gid = owner.post('/api/user-groups', json=group).json()['id']
        grant = dict(version='1', group_ids=[gid])
        initial = owner.put('/api/team/guides/advice', json=grant)
        assert initial.is_success
        save(owner, 'advice', 'OWNER-DRAFT')
        shared, = member.get('/api/workspace').json()['guides']
        assert preview(member, shared) == 'TEAM-SNAPSHOT'
        turn = dict(CHAT, selected_guides=[shared['name']],
                    selected_guide_hashes={shared['name']: shared['instruction_hash']})
        assert member.post('/api/chat', json=turn).is_success
        assert 'TEAM-SNAPSHOT' in recorder.calls[0][0][0]['content']
        assert 'OWNER-DRAFT' not in str(recorder.calls)
        assert 'TEAM-SNAPSHOT' not in member.get('/api/audit').text
        run, = member.get('/api/operations/runs').json()['runs']
        assert run['versions']['guides'] == {shared['name']: 1}
        update = dict(grant, version='2', revision=initial.json()['revision'])
        assert owner.put('/api/team/guides/advice', json=update).is_success
        assert member.post('/api/chat', json=turn).status_code == 409
        assert owner.put('/api/user-groups/' + gid, json=dict(group, members=[])).is_success
        assert member.get('/api/chat/guides/' + shared['name']).status_code == 404
        assert member.post('/api/chat', json=turn).status_code == 400
        assert len(recorder.calls) == 1


def test_word_starters_are_discoverable_and_apply_only_the_chosen_layout(client, recorder):
    guides = {g['name']: g for g in client.get('/api/workspace').json()['starter_guides']}
    layouts = {'word-resume': 'resume', 'word-report': 'report', 'word-business': 'standard'}
    for key, layout in layouts.items():
        guide = guides['starter:' + key]
        instruction = preview(client, guide)
        assert f'layout={layout}' in instruction
        response = client.post('/api/chat', json=dict(
            CHAT, session_id=key, selected_guides=[guide['name']],
            selected_guide_hashes={guide['name']: guide['instruction_hash']},
        ))
        assert response.is_success, response.text
        system = recorder.calls[-1][0][0]['content']
        assert instruction in system
        assert all(f'layout={other}' not in system for other in layouts.values() if other != layout)


def test_slide_scenarios_apply_to_the_current_chat_turn_only(client, recorder):
    from superagent.core.presentation_profiles import PROFILES

    catalog = {g['name']: g for g in client.get('/api/workspace').json()['starter_guides']}
    assert {p['id'] for p in PROFILES} == {'executive', 'training', 'story', 'data', 'pitch', 'creative'}
    for profile in PROFILES:
        key = 'starter:slides-' + profile['id']
        guide = catalog[key]
        instructions = preview(client, guide)
        assert profile['direction'] in instructions
        request = dict(CHAT, message='Как мы проверяли первую партию', session_id=profile['id'])
        response = client.post('/api/chat', json=dict(
            request, selected_guides=[key], selected_guide_hashes={key: guide['instruction_hash']}))
        assert response.is_success, response.text
        system = recorder.calls[-1][0][0]['content']
        assert instructions in system
        assert profile['accent'] in system and profile['secondary'] in system
    response = client.post('/api/chat', json=dict(request, message='Какие вопросы остались?'))
    assert response.is_success, response.text
    assert instructions not in recorder.calls[-1][0][0]['content']
