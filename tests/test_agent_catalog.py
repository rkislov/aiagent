import io
import json
from contextlib import ExitStack

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from superagent.auth import Auth
from superagent.core.guide_tools import load_guide, prepare_guides
from superagent.gateway.engineering_guides import ENGINEERING_GUIDES
from superagent.gateway.markdown import Guide
from superagent.gateway.models import Agent
from superagent.gateway.template_catalog import CATALOG
from superagent.gateway.versions import history
from superagent.integrations.office import create_bytes
from superagent.web.app import create_app
from test_auth import login
from test_runner import Scripted, call


def test_catalog_creates_private_copies_and_reuses_sample_files(platform):
    auth = Auth(platform.root)
    for name in ('alice', 'bobby'):
        auth.create(name, name + '-long-password', bootstrap=name == 'alice')
    with ExitStack() as stack:
        app = create_app(platform)
        alice, bob = [stack.enter_context(TestClient(app, base_url='http://localhost')) for _ in range(2)]
        login(alice, 'alice', 'alice-long-password')
        login(bob, 'bobby', 'bobby-long-password')
        catalog = alice.get('/api/agent-templates').json()
        assert len(catalog) == 21
        model = {'model': 'ollama:qwen3:8b'}
        for template in catalog:
            response = alice.post('/api/agent-templates/' + template['id'] + '/install', json=model)
            assert response.status_code == 201, response.text
            assert response.json()['title'] == template['title']
        root = '/api/agent-templates/lawyer_rf/install'
        duplicate = alice.post(root, json=model).json()
        assert duplicate['name'] == 'lawyer_rf_2'
        assert duplicate['memory']['path'] != './data/agents/lawyer_rf.db'
        assert alice.post(root, json={'model': 'demo:office'}).status_code == 400
        assert bob.get('/api/workspace').json()['agents'] == []
        assert bob.get('/api/guides/qa_test_design').status_code == 404
        assert bob.post('/api/agents/lawyer_rf/trial', json={}).status_code != 200

        trial = alice.post('/api/agents/lawyer_rf/trial', json={}).json()
        assert trial == alice.post('/api/agents/lawyer_rf/trial', json={}).json()
        file, = trial['files']
        report = alice.get(file['url'])
        assert report.status_code == 200
        assert 'Поставка' in Document(io.BytesIO(report.content)).paragraphs[0].text
        assert bob.get(file['url']).status_code != 200
        assert len(alice.get('/api/files').json()) == 1
        assert alice.get('/api/operations/runs').json()['runs'] == []


def test_engineering_catalog_loads_matching_skills_and_trial_materials(platform):
    assert set(ENGINEERING_GUIDES) == {
        'software_tester', 'software_developer', 'devops_engineer', 'devsecops_engineer',
        'technical_writer', 'standards_controller', 'system_architect', 'system_analyst',
    }
    assert len({name for group in ENGINEERING_GUIDES.values() for name in group}) == 37
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        catalog = {item['id']: item for item in web.get('/api/agent-templates').json()}
        for key, guides in ENGINEERING_GUIDES.items():
            item = catalog[key]
            assert item['category'] == 'Разработка'
            assert [g['name'] for g in item['guides']] == list(guides)
            created = web.post(f'/api/agent-templates/{key}/install', json={'model': 'ollama:qwen3:8b'})
            assert created.status_code == 201, created.text
            name = created.json()['name']
            agent, snapshot, versions = platform.registry.snapshot(name)
            assert snapshot == guides
            assert agent.guides == list(guides) == list(versions['guides'])
            assert agent.skills == [tool['name'] for tool in item['tools']]
            assert all(tool['title'] != tool['name'] for tool in item['tools'])
            assert {'office_read', 'office_create'} <= set(agent.skills)
            assert set(agent.skills) <= {'git_repository', 'office_read', 'office_compare', 'office_create', 'office_redline'}
            assert not agent.mcp_tools
            if key == 'software_developer':
                assert 'git_repository' in agent.skills
            tools = []
            prompt, selectable = prepare_guides(platform.registry, agent, tools, allow_load=True, snapshot=snapshot)
            assert tools[0]['function']['name'] == 'load_guide'
            for guide in guides.values():
                assert guide.description in prompt and guide.instructions not in prompt
                assert load_guide(selectable, json.dumps({'name': guide.name})) == guide
                assert web.get('/api/chat/guides/' + guide.name).json()['instructions'] == guide.instructions
            example = web.post(f'/api/agents/{name}/trial', json={}).json()
            assert example['message'] == item['trial']
            assert len(example['files']) == 2
            assert [file['name'] for file in example['files']] == item['samples']
            assert all(web.get(file['url']).status_code == 200 for file in example['files'])


def test_install_preserves_personal_skills_and_existing_profiles(platform):
    registry = platform.registry
    personal = Guide(name='qa_test_design', description='Мои тесты', instructions='Моя инструкция')
    registry.save_guide(personal)
    with TestClient(create_app(platform, authentication=False), base_url='https://localhost') as web:
        def copy():
            result = web.post('/api/agent-templates/software_tester/install', json={'model': 'ollama:qwen3:8b'})
            assert result.status_code == 201, result.text
            return result.json()
        first, second = copy(), copy()
        assert first['name'] != second['name']
        assert not set(first['guides']) & set(second['guides'])
        assert registry.guides[personal.name] == personal
        assert registry.guides['qa_test_design_2'].instructions != personal.instructions
        assert registry.build(first['name']).guides == first['guides']
        assert 'qa_test_design_3' in second['guides']
        provider = Scripted([
            call('load_guide', {'name': personal.name}),
            call('load_guide', {'name': 'qa_test_design_3'}),
            {'role': 'assistant', 'content': 'Готово'},
        ])
        events = list(platform.runner.run_conversation(
            'Составь проверки', second['model'], attached_agent=second['name'], provider=provider))
        assert [e['status'] for e in events if e['type'] == 'skill_result'] == ['denied', 'ok']
        assert events[-1]['type'] == 'done'


def test_failed_profile_install_removes_only_new_files(platform, monkeypatch):
    from superagent.gateway import registry as module
    registry = platform.registry
    write = module.atomic_write
    key = 'software_tester'
    skills = platform.root / 'skills'
    before = set(skills.iterdir())

    def fail_on_agent(path, text):
        if path.parent.name == 'agents':
            raise OSError('Disk full')
        write(path, text)

    monkeypatch.setattr(module, 'atomic_write', fail_on_agent)
    with pytest.raises(OSError, match='Disk full'):
        registry.install_profile(CATALOG[key].agent(platform.root, key, 'ollama:qwen3:8b'),
                                 list(ENGINEERING_GUIDES[key].values()))
    assert set(skills.iterdir()) == before
    assert not registry.path('agents', key).exists()
    assert not registry.guides.keys() & ENGINEERING_GUIDES[key].keys()
    with history(platform.root) as db:
        assert db.execute("SELECT COUNT(*) FROM versions WHERE name LIKE 'qa_%'").fetchone()[0] == 0


def test_template_sources_follow_enabled_connections_and_dialog_scope(platform):
    platform.registry.save_agent(Agent(name='briefing', model='ollama:qwen3:8b',
                                       instructions='Собери утреннюю сводку.', template_id='morning_briefing'))
    platform.config.connections.gmail.enabled = True
    platform.config.connections.google_calendar.enabled = True
    observed = []

    class Model:
        def chat(self, messages, tools):
            observed.append({tool['function']['name'] for tool in tools})
            return {'role': 'assistant', 'content': 'Сводка.'}

    for sources in ([], ['gmail'], None):
        result = list(platform.runner.run_conversation('Сводка', 'ollama:qwen3:8b', attached_agent='briefing',
                                                      connections=sources, provider=Model()))
        assert result[-1]['type'] == 'done'
    cloud = {'gmail_read', 'google_calendar_read'}
    assert [names & cloud for names in observed] == [set(), {'gmail_read'}, cloud]


def test_excel_report_has_native_chart():
    content = {'sheets': [{'name': 'План', 'rows': [['Этап', 'Остаток'], ['А', 2], ['Б', 1]],
                           'charts': [{'type': 'bar', 'title': 'Динамика', 'categories_col': 1, 'values_cols': [2]}]}]}
    workbook = load_workbook(io.BytesIO(create_bytes('xlsx', content)))
    chart, = workbook['План']._charts
    assert chart.series[0].val.numRef.f.endswith('$B$2:$B$3')
    assert chart.series[0].cat.numRef.f.endswith('$A$2:$A$3')
