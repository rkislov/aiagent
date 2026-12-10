import io
import json
from contextlib import ExitStack

from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from superagent.auth import Auth
from superagent.gateway.models import Agent
from superagent.integrations.office import create_bytes
from superagent.web.app import create_app
from test_auth import login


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
        assert len(catalog) == 15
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
