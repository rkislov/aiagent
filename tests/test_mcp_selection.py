import json

import pytest

from benchmark_mcp_selection import TASKS, catalog
from superagent.gateway.models import Agent
from superagent.integrations.external_mcp import Connection, MCPConnections, Tool, granted_tools
from superagent.integrations.mcp_selection import MAX_TOOLS, SEARCH_NAME, SEARCH_SCHEMA, MCPSelection, rank_tools


def test_retrieval_covers_tasks_and_reduces_schema_size():
    grants = catalog()
    full = json.dumps([g.schema() for g in grants.values()], ensure_ascii=False).encode()
    selected_bytes = covered = 0
    for task, expected in TASKS:
        selected = rank_tools(grants, task)
        assert len(selected) <= MAX_TOOLS
        covered += any(g.tool.name == expected for g in selected.values())
        schemas = [g.schema() for g in selected.values()] + [SEARCH_SCHEMA]
        selected_bytes += len(json.dumps(schemas, ensure_ascii=False).encode())
    assert covered >= len(TASKS) - 1
    assert selected_bytes < len(TASKS) * len(full) // 2


def test_matching_uses_server_name_schema_and_identifier():
    grants = catalog()
    grant = next(iter(grants.values()))
    grant.connection.title = 'Договоры'
    grant.tool.name = 'findRecord'
    grant.tool.schema_['properties'] = {'referenceCode': {'type': 'string'}}
    grant.tool.description = 'Поиск'
    for query in ('договору', 'record', 'reference', 'findRecord', grant.tool.alias):
        assert grant.tool.alias in rank_tools(grants, query)
    assert not rank_tools(grants, 'метеосводка')
    assert not rank_tools(grants, 'mcp_find_ticket_revoked')
    # Many identical matches still produce a stable, bounded selection.
    assert len(rank_tools(grants, 'Договоры')) == MAX_TOOLS
    reversed_grants = dict(reversed(grants.items()))
    assert list(rank_tools(grants, 'Договоры')) == list(rank_tools(reversed_grants, 'Договоры'))


@pytest.fixture
def worker(platform):
    tools = [g.tool for g in catalog().values()]
    other = Tool(alias='mcp_private', name='private', description='Private catalog entry', schema={'type': 'object'})
    disabled = Tool(alias='mcp_offline', name='offline', description='Offline tool', schema={'type': 'object'})
    server = Connection(id='a' * 32, title='Workspace', url='https://workspace.example.org/mcp',
                        revision='b' * 32, token='only-for-server', enabled=True, tools=[*tools, other])
    offline = server.model_copy(update={'id': 'c' * 32, 'enabled': False, 'tools': [disabled]})
    MCPConnections(platform.root).save([server, offline])
    agent = Agent(name='worker', instructions='Select a tool', model='demo:office',
                  mcp_tools=[tool.alias for tool in tools] + [disabled.alias])
    platform.registry.save_agent(agent)
    return agent


def external_names(tools):
    return [t['function']['name'] for t in tools if t['function']['name'].startswith('mcp_')]


def call(name, arguments=None):
    return {'id': name, 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(arguments or {})}}


def test_only_granted_tools_are_searchable_and_history_contains_only_titles(platform, worker):
    class Provider:
        def chat(self, messages, tools):
            assert all(value not in json.dumps(tools) for value in ('mcp_private', 'mcp_offline', 'only-for-server'))
            assert not any('_mcp_selection' in m for m in messages)
            assert 'office_read' in {t['function']['name'] for t in tools}
            if messages[-1]['role'] == 'user':
                assert external_names(tools) == []
                return {'role': 'assistant', 'tool_calls': [call(SEARCH_NAME, {'query': 'private offline'})]}
            assert json.loads(messages[-1]['content']) == {'found': 0}
            return {'role': 'assistant', 'content': 'Нет инструментов'}

    events = list(platform.runner.run_conversation('private offline', worker.model, worker.name, provider=Provider()))
    done = events[-1]
    assert done['mcp_selection'] == {'available': len(worker.mcp_tools) - 1, 'selected': []}
    history = platform.runner.conversation_memory().load(done['session_id'])
    assert history[-1]['_mcp_selection'] == done['mcp_selection']
    assert not any(e['type'] == 'confirmation' for e in events)
    assert not granted_tools(platform.root, worker.model_copy(update={'name': 'shared_worker'}))


def test_search_updates_next_call_only_and_external_action_still_needs_approval(platform, worker):
    expected = next(g.tool.alias for g in catalog().values() if g.tool.name == 'stock_location')
    prompts = []

    class Provider:
        def chat(self, messages, tools):
            prompts.append(external_names(tools))
            if len(prompts) == 1:
                assert prompts[0] == []
                return {'role': 'assistant', 'tool_calls': [
                    call(SEARCH_NAME, {'query': 'storage location'}), call(expected)]}
            assert prompts[-1] == [expected]
            if len(prompts) == 2:
                assert json.loads(messages[-2]['content'])['tools'] == {expected: ['sku']}
                assert 'error' in json.loads(messages[-1]['content'])
                return {'role': 'assistant', 'tool_calls': [call(expected, {'sku': 'P92'})]}
            return {'role': 'assistant', 'content': 'Отменено'}

    events = list(platform.runner.run(worker.name, 'Где товар?', provider=Provider(), confirm=lambda _: False))
    assert [e['skill'] for e in events if e['type'] == 'confirmation'] == [expected]
    assert [e['status'] for e in events if e['type'] == 'skill_result'] == ['ok', 'error', 'denied']
    assert events[-1]['mcp_selection']['selected'] == ['Workspace · stock_location']


def test_revoking_during_search_cannot_reveal_or_add_tools(platform, worker):
    class Provider:
        def chat(self, messages, tools):
            if messages[-1]['role'] == 'user':
                assert external_names(tools)
                platform.registry.save_agent(worker.model_copy(update={'mcp_tools': ['mcp_private']}))
                return {'role': 'assistant', 'tool_calls': [call(SEARCH_NAME, {'query': 'ticket private'})]}
            assert not external_names(tools)
            assert json.loads(messages[-1]['content']) == {'found': 0}
            return {'role': 'assistant', 'content': 'Нет доступа'}

    events = list(platform.runner.run(worker.name, 'ticket', provider=Provider()))
    assert events[-1]['mcp_selection'] == {'available': 0, 'selected': []}


def test_changed_connection_before_model_call_clears_search_results(platform, worker):
    class Provider:
        def chat(self, messages, tools):
            if messages[-1]['role'] == 'user':
                return {'role': 'assistant', 'tool_calls': [call(SEARCH_NAME, {'query': 'ticket'})]}
            assert not external_names(tools)
            assert json.loads(messages[-1]['content']) == {'found': 0}
            return {'role': 'assistant', 'content': 'Нет доступа'}

    events = platform.runner.run(worker.name, 'Подскажи', provider=Provider())
    for event in events:
        if event.get('phase') == 'analysis':
            store = MCPConnections(platform.root)
            server, offline = store.list()
            store.save([server.model_copy(update={'revision': 'd' * 32}), offline])
    assert event['mcp_selection'] == {'available': 0, 'selected': []}


def test_clarification_refines_the_selection(platform, worker):
    notes = iter(['Остаток отпуска'])

    def clarify(**kwargs):
        if kwargs.get('finishing'):
            return next(notes, None)

    class Provider:
        def chat(self, messages, tools):
            names = external_names(tools)
            if 'Уточнение' in messages[-1]['content']:
                assert any('leave_balance' in name for name in names)
            else:
                assert not names
            return {'role': 'assistant', 'content': 'Готово'}

    events = list(platform.runner.run(worker.name, 'Подскажи', provider=Provider(), take_clarification=clarify))
    assert events[-1]['mcp_selection']['selected'] == ['Workspace · leave_balance']


def test_small_catalog_keeps_all_tools_and_rejects_bad_search_input(platform, worker):
    selection = MCPSelection(platform.registry, worker, {}, 'Подскажи')
    for raw in ('', '[]', '{}', '{"query": 123}', '{"query": " "}', json.dumps({'query': 'x' * 501})):
        assert selection.search(raw, 0)[1] == 'error'
    worker = worker.model_copy(update={'mcp_tools': worker.mcp_tools[:MAX_TOOLS]})
    platform.registry.save_agent(worker)
    small = MCPSelection(platform.registry, worker, {}, 'Подскажи')
    assert external_names(small.schemas()) == worker.mcp_tools
    assert not small.searchable and small.summary is None
