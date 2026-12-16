import json

from superagent.core.studio_permissions import studio_permissions
from superagent.gateway.markdown import Guide
from superagent.gateway.models import Agent, Skill
from superagent.integrations import external_mcp


def draft(**fields):
    return Agent(name='draft', model='demo:preview', instructions='secret prompt', **fields)


def test_studio_shows_effective_chat_approvals_and_exceptions(platform):
    skills = ['office_create', 'office_export_pdf', 'office_redline', 'office_read', 'image_generate',
              'web_read', 'presentation_create', 'office_list', 'folder_search', 'dialog_search']
    agent = draft(skills=skills, confirmation_required=['office_create', 'office_export_pdf'])
    rows = {r['name']: r for r in studio_permissions(platform.registry, agent)}
    assert [r['approval'] for r in rows.values()] == [
        'auto', 'auto', 'conditional', 'conditional', 'auto', 'conditional', 'conditional', 'auto', 'conditional', 'always']
    assert 'DOCX' in str(rows['office_redline']['details'])
    assert 'Вложения' in str(rows['office_read']['details'])
    assert all(r['kind'] == 'skill' and r['title'] != r['name'] for r in rows.values())
    agent.confirmation_required = skills
    guarded = {r['name']: r for r in studio_permissions(platform.registry, agent)}
    assert 'Вложения' not in str(guarded['office_read']['details'])
    for name in ['office_redline', 'web_read', 'presentation_create', 'office_list']:
        assert guarded[name]['approval'] == 'always'

    garant = draft(skills=['garant_search'])
    browser, = studio_permissions(platform.registry, garant)
    assert 'internet.garant.ru:443' in str(browser['details'])
    platform.config.connections.garant.auth_mode = 'api'
    api, = studio_permissions(platform.registry, garant)
    assert 'api.garant.ru:443' in str(api['details'])


def test_studio_python_permissions_and_model_without_executing_code(platform):
    registry = platform.registry
    registry.skills['trial'] = Skill(name='trial', description='Hidden', permissions={
        'filesystem': ['./data/workspace'], 'network': ['example.org:443'], 'subprocess': True})
    agent = draft(skills=['trial', 'report_gen', 'save_report'], skill_models={'trial': 'demo:analysis'})
    trial, plain, write = studio_permissions(registry, agent)
    assert trial['approval'] == write['approval'] == 'always'
    assert plain['approval'] == 'auto'
    for label in ('./data/workspace', 'example.org:443', 'дочерних процессов', 'demo:analysis'):
        assert label in str(trial['details'])
    assert 'необратимое' in str(write['details'])
    assert 'Hidden' not in str(trial)


def test_studio_rechecks_local_mcp_catalog_without_connecting_or_disclosing_secrets(platform, monkeypatch):
    def offline(*args):
        raise AssertionError('No MCP requests during preview')
    monkeypatch.setattr(external_mcp, 'exchange', offline)
    store = external_mcp.MCPConnections(platform.root)
    server = external_mcp.Connection(id='a'*32, title='Сервис', url='https://private.example.org/',
        token='private-key', enabled=True, revision='b'*32,
        tools=[{'name': 'lookup', 'alias': 'mcp_lookup', 'description': 'private description', 'schema': {}}])
    store.save([server])
    agent = draft(mcp_tools=['mcp_lookup', 'mcp_missing'])
    enabled, missing = studio_permissions(platform.registry, agent)
    assert enabled['kind'] == 'mcp' and enabled['approval'] == 'always'
    assert enabled['title'] == 'Сервис · lookup'
    assert 'private' not in str(enabled)
    assert missing['approval'] == 'unavailable'
    store.save([server.model_copy(update={'enabled': False})])
    assert all(r['approval'] == 'unavailable' for r in studio_permissions(platform.registry, agent))


def test_studio_markdown_and_helpers_do_not_inherit_extra_tools(platform):
    registry = platform.registry
    registry.guides['style'] = Guide(name='style', description='secret', instructions='secret text')
    registry.agents['helper'] = Agent(name='helper', title='Эксперт', instructions='secret', model='other:special',
                                     skills=['ssh_run'])
    agent = draft(guides=['style'], subagents={'helper': 'secret task'})
    rows = studio_permissions(registry, agent)
    guide, helper = rows
    assert guide['kind'] == 'guide' and guide['approval'] == 'none'
    assert helper['kind'] == 'subagent' and helper['approval'] == 'always'
    assert helper['title'] == 'Эксперт' and agent.model in str(helper['details'])
    assert 'secret' not in json.dumps(rows)
