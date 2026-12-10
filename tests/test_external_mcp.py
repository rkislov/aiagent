import json

from fastapi.testclient import TestClient
import httpx2
from mcp.types import CallToolResult, TextContent, Tool
import pytest

from superagent.auth import Auth
from superagent.integrations import external_mcp, mcp_transport
from superagent.web.app import create_app
from test_auth import login


def test_streamable_http_uses_pinned_address_and_paginates(monkeypatch):
    seen = []

    async def transport(self, request):
        assert request.url.host == '93.184.216.34'
        assert request.headers['Host'] == 'mcp.example.org'
        assert request.extensions['sni_hostname'] == 'mcp.example.org'
        assert request.headers['Authorization'] == 'Bearer test-token'
        data = json.loads(await request.aread())
        seen.append(data['method'])
        if data['method'] == 'initialize':
            result = {'protocolVersion': data['params']['protocolVersion'], 'serverInfo': {'name': 'demo', 'version': '1'},
                      'capabilities': {'tools': {}}}
        elif data['method'] == 'notifications/initialized':
            return httpx2.Response(202)
        else:
            assert data['method'] == 'tools/list'
            more = not data.get('params', {}).get('cursor')
            result = {'tools': [{'name': 'first' if more else 'second', 'inputSchema': {'type': 'object'}}]}
            if more: result['nextCursor'] = 'next'
        response = {'jsonrpc': '2.0', 'id': data['id'], 'result': result}
        return httpx2.Response(200, stream=_stream(response), headers={'content-type': 'application/json'})

    class _stream(httpx2.AsyncByteStream):
        def __init__(self, value):
            self.value = value
        async def __aiter__(self):
            yield json.dumps(self.value).encode()

    monkeypatch.setattr(mcp_transport, 'public_address', lambda *_: '93.184.216.34')
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, 'handle_async_request', transport)
    tools = mcp_transport.exchange('https://mcp.example.org/mcp', 'test-token', mcp_transport.list_tools)
    assert [tool.name for tool in tools] == ['first', 'second']
    assert seen == ['initialize', 'notifications/initialized', 'tools/list', 'tools/list']


def test_mcp_catalog_is_private_and_revocable_during_approval(platform, monkeypatch):
    auth = Auth(platform.root)
    auth.create('owner', 'long-owner-password', bootstrap=True)
    auth.create('member', 'long-member-password')
    calls = []

    def exchange(url, token, operation):
        assert token == 'private-token'
        if operation is external_mcp.list_tools:
            return [Tool(name=name, description='Example', inputSchema={'type': 'object'}) for name in ('lookup', 'second')]
        calls.append(url)
        return CallToolResult(content=[TextContent(type='text', text='result private-token')])

    monkeypatch.setattr(external_mcp, 'exchange', exchange)
    app = create_app(platform)
    with TestClient(app, base_url='http://localhost') as owner, TestClient(app, base_url='http://localhost') as member:
        login(owner, 'owner', 'long-owner-password')
        login(member, 'member', 'long-member-password')
        source = owner.post('/api/mcp-connections', json={'title': 'MCP Example', 'url': 'https://mcp.example.org/mcp',
                           'token': 'private-token'}).json()
        assert source['token_present'] and 'token' not in source and source['tools'] == []
        assert member.get('/api/mcp-connections').json() == []
        path = '/api/mcp-connections/' + source['id']
        assert member.post(path + '/discover', json={}).status_code == 404
        catalog = owner.post(path + '/discover', json={}).json()['tools']
        alias = catalog[0]['alias']
        draft = {'name': 'worker', 'model': 'demo:office', 'instructions': 'Lookup', 'mcp_tools': [alias]}
        assert member.put('/api/agents/worker', json=draft).status_code == 400
        assert owner.put('/api/agents/worker', json=draft).is_success
        with auth.connect() as db:
            uid, = db.execute("SELECT id FROM users WHERE username='owner'").fetchone()
        tenant = auth.service({'id': uid})
        tenant.registry.scan()

        class Fake:
            def chat(self, messages, tools):
                if messages[-1]['role'] == 'tool':
                    return {'role': 'assistant', 'content': messages[-1]['content']}
                assert alias in {tool['function']['name'] for tool in tools}
                assert catalog[1]['alias'] not in {tool['function']['name'] for tool in tools}
                return {'role': 'assistant', 'tool_calls': [{'id': 'selected', 'function': {'name': alias, 'arguments': '{}'}}]}

        def allow(event):
            assert calls == [] and event['tool_title'] == 'MCP Example · lookup'
            return True

        events = list(tenant.runner.run('worker', 'Lookup', provider=Fake(), confirm=allow))
        assert len(calls) == 1
        assert 'private-token' not in events[-1]['content']
        assert '[REDACTED]' in events[-1]['content']

        def revoke(_event):
            assert owner.put('/api/agents/worker', json={**draft, 'mcp_tools': []}).is_success
            return True

        events = list(tenant.runner.run('worker', 'Lookup again', provider=Fake(), confirm=revoke))
        assert len(calls) == 1
        assert any(event.get('status') == 'denied' for event in events)


def test_mcp_rejects_nonpublic_resolution_before_connecting(monkeypatch):
    def deny(*args):
        raise ValueError('private address')
    monkeypatch.setattr(mcp_transport, 'public_address', deny)
    with pytest.raises(ValueError, match='публичный IP'):
        mcp_transport.exchange('https://mcp.example.org/mcp', '', mcp_transport.list_tools)
