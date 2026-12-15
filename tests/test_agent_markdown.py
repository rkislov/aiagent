import json

import pytest
from fastapi.testclient import TestClient

from superagent.gateway.markdown import Guide, as_markdown, markdown_fields, read_agent
from superagent.gateway.models import Agent
from superagent.web.app import create_app
from test_auth import login
from test_conversations_poll import Recorder


def test_edit_file_and_round_trip(platform):
    path = platform.root / 'agents/editor.md'
    path.write_text('\ufeff---\r\nmodel: demo:office\r\nskills: [report_gen]\r\n---\r\n# Текст\n\n---\nПример')
    registry = platform.registry
    registry.scan()
    agent = registry.build('editor')
    assert agent.instructions == '# Текст\n\n---\nПример'
    agent.title = 'Новая версия'
    registry.save_agent(agent)
    assert agent == read_agent(path)
    assert not path.with_suffix('.yaml').exists()
    assert markdown_fields('# Только текст') == {'instructions': '# Только текст'}
    assert not {'memory', 'template_id'} & markdown_fields(as_markdown(agent)).keys()
    path.with_suffix('.yaml').write_text('name: editor')
    registry.scan()
    assert 'editor' not in registry.agents
    with pytest.raises(ValueError, match='Две конфигурации'):
        registry.save_agent(agent)


@pytest.mark.parametrize('bad', [
    '---\nname: duplicate\nname: other\n---\nhello',
    '---\nmodel: x\n---\nhello', '---\nname: test', '---\nunknown: true\n---\nhello',
    '---\nname: shared_bad\n---\nhello', '---\nmemory: {}\n---\nhello',
    '---\ntitle: &t x\nname: *t\n---\nhi', '---\nmax_steps: 101\n---\nhello',
    '---\nname: !!python/object:os.foo x\n---\nhello', '---\nname: ok\n---\n ',
    'x' * 524289,
], ids=lambda s:s[:35])
def test_bad_files(bad):
    with pytest.raises(ValueError):
        markdown_fields(bad)


def test_guide_patch_preserves_mode_and_rejects_invalid_writes(platform):
    assert markdown_fields('Новый текст', guide=True) == {'instructions': 'Новый текст'}
    patch = markdown_fields('---\nalways-apply: false\n---\nТекст', guide=True)
    assert patch == {'always-apply': False, 'instructions': 'Текст'}
    guide = Guide(name='check', description='Проверка', instructions='OK')
    platform.registry.save_guide(guide)
    with pytest.raises(ValueError):
        platform.registry.save_guide(guide.model_copy(update={'instructions': 'Bad\x00'}))
    platform.registry.scan()
    assert platform.registry.guides['check'] == guide


def test_preview_and_skills_are_scoped(platform):
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as a, TestClient(app, base_url='http://localhost') as b:
        preview = '/api/markdown/preview'
        assert a.post(preview, json={'text':'# Hi'}).status_code == 401
        a.post('/api/auth/setup', json={'username':'alice','password':'alice-long-password'})
        login(a,'alice','alice-long-password')
        a.post('/api/users', json={'username':'bob','password':'bob-long-password'})
        login(b,'bob','bob-long-password')
        raw = '---\nname: copy-check\ndescription: Check copy\nalways-apply: true\n---\n# One'
        guide = a.post(preview, json={'text':raw, 'guide':True}).json()
        assert guide['always-apply']
        assert not a.get('/api/workspace').json()['guides']
        path = '/api/guides/copy-check?create_only=true'
        assert a.put(path, json=guide).is_success
        assert a.put(path, json=guide).status_code == 400
        assert b.get('/api/guides/copy-check').status_code == 404
        assert a.post('/api/markdown/export',json=guide).json()['text']==raw
        assert a.post(preview, json={'text':raw.replace('always-apply: true','allowed-tools: [save_report]'),'guide':True}).status_code==400
        agent = dict(name='helper',model='demo:office',instructions='Instructions',guides=['copy-check'])
        url = '/api/agents/helper?markdown=true&create_only=true'
        assert b.put(url, json=agent).status_code == 400
        assert a.put(url, json=agent).is_success
        assert a.put(url, json=agent).status_code == 400
        assert a.post('/api/agents/helper/build',json={}).is_success
        assert a.get('/api/workspace').json()['guides'][0]['name']=='copy-check'


def test_guide_selection_does_not_authorize_other_tools(platform):
    reg=platform.registry
    for name in ('always','optional','other'):
        reg.save_guide(Guide.model_validate({'name':name,'description':'Use for '+name,
            'instructions':'rules-'+name,'always-apply':name=='always'}))
    with pytest.raises(ValueError):
        reg.save_guide(Guide(name='email_filter',description='Test',instructions='text'))
    reg.save_agent(Agent(name='example',model='demo:office',instructions='Test',guides=['always','optional']),markdown=True)
    class Provider(Recorder):
        def chat(self,messages,tools):
            result=super().chat(messages,tools)
            if len(self.calls)>2:
                return result
            name = 'other' if len(self.calls)==1 else 'optional'
            return {'role':'assistant','content':'','tool_calls':[{'id':name,'type':'function',
                'function':{'name':'load_guide','arguments':json.dumps({'name':name})}}]}
    provider=Provider()
    events=list(platform.runner.run_conversation('Do it','demo:office',attached_agent='example',provider=provider))
    assert [e['status'] for e in events if e['type']=='skill_result']==['denied','ok']
    initial, tools=provider.calls[0]
    assert 'rules-always' in str(initial) and 'rules-optional' not in str(initial)
    assert 'rules-optional' in str(provider.calls[2]) and 'rules-other' not in str(provider.calls)
    assert 'rules-optional' not in str(platform.runner.conversation_memory().load(events[0]['session_id']))
    selector=next(t['function'] for t in tools if t['function']['name']=='load_guide')
    assert selector['parameters']['properties']['name']['enum']==['optional']
