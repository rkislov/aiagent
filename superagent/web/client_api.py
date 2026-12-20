"""The same user-scoped operations exposed through JSON API and MCP."""

import json
from typing import Any
from uuid import uuid4

from fastapi import HTTPException, Request
from mcp.server import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, model_validator

from superagent.core.providers.pool import configured_chat_models
from superagent.gateway.models import StrictModel
from superagent.integrations.office_files import OfficeFiles
from superagent.web.word_addin import WordReview, require_word


class ClientRun(StrictModel):
    message: str = Field(min_length=1, max_length=100_000)
    agent: str | None = Field(default=None, pattern=r'^[a-z][a-z0-9_]{0,63}$')
    model: str | None = Field(default=None, pattern=r'^[a-z][a-z0-9_-]*:.+$', max_length=256)
    session_id: str | None = Field(default=None, pattern=r'^[a-zA-Z0-9_-]{1,40}$')
    web_enabled: bool = False
    masked_document: bool = False

    @model_validator(mode='after')
    def select_target(self):
        if (self.agent is None) == (self.model is None):
            raise ValueError('Укажите агента или модель')
        if self.masked_document and (not self.model or self.agent or self.web_enabled or self.session_id):
            raise ValueError('Для обезличенного документа выберите модель. Инструменты и история недоступны.')
        return self


def office_agents(registry):
    """Call under the registry lock for both Office panels and their draft checks."""
    registry.scan()
    published = {entry['id']: entry['original_name'] for entry in registry.shared_store.list()} if registry.shared_store else {}
    models = configured_chat_models(registry.config, include_demo=True)
    agents = {}
    for agent in registry.agents.values():
        model = agent.model
        if agent.name.startswith('shared_') and models:
            model = _shared_choice(models, model)
        if model in models:
            agents[agent.name] = {'id': agent.name, 'name': agent.title or published.get(agent.name, agent.name),
                                  'model': model}
    return agents


def chat_models(config):
    return [{'id': ref, 'provider': ref.partition(':')[0]}
            for ref in configured_chat_models(config, include_demo=True)]


def shared_chat_model(config, preferred):
    return _shared_choice(configured_chat_models(config, include_demo=True), preferred)


def _shared_choice(available, preferred):
    if not available:
        raise HTTPException(400, 'Для общего агента нужна настроенная модель')
    if preferred in available and not preferred.startswith('demo:'):
        return preferred
    return next((name for name in available if not name.startswith('demo:')), available[0])


def register_client_api(app, service, registry_lock, chat_type, start_chat, poll_chat, cancel_chat):
    def list_agents():
        with registry_lock:
            return {'agents': [{'id': row['id'], 'model': row['model']}
                               for row in office_agents(service.registry).values()]}

    def list_models():
        return {'models': chat_models(service.config)}

    async def start(draft, request):
        if not request.state.user['can_run']:
            raise HTTPException(403, 'У токена нет разрешения на запуск')
        model = draft.model
        if draft.agent:
            with registry_lock:
                target = office_agents(service.registry).get(draft.agent)
            if not target:
                raise HTTPException(404, 'Агент или его модель недоступны')
            model = target['model']
        elif model not in {row['id'] for row in list_models()['models']}:
            raise HTTPException(404, 'Модель недоступна')
        request.state.masked_document = draft.masked_document
        session_id = draft.session_id or uuid4().hex
        chat = chat_type(
            agent=draft.agent, model=model, conversation=True, connections=[],
            message=draft.message, transport='poll', web_enabled=draft.web_enabled, knowledge_collections=[],
            session_id=f"client_{request.state.user['token_id']}_{session_id}",
        )
        response = await start_chat(chat, request)
        return {**json.loads(response.body), 'session_id': session_id}

    def poll(run_id, request):
        response = json.loads(poll_chat(run_id, request).body)
        for event in response['events']:
            if 'session_id' in event:
                event['session_id'] = event['session_id'].removeprefix(f"client_{request.state.user['token_id']}_")
        return response

    app.add_api_route('/api/v1/agents', list_agents, methods=['GET'])
    app.add_api_route('/api/v1/models', list_models, methods=['GET'])

    @app.get('/api/v1/word/agents')
    def word_agents(request: Request):
        require_word(request)
        with registry_lock:
            return {'agents': list(office_agents(service.registry).values())}

    @app.post('/api/v1/word/runs', status_code=202)
    async def start_word_review(draft: WordReview, request: Request):
        require_word(request)
        if not draft.message.strip():
            raise HTTPException(400, 'Опишите, что нужно изменить')
        if OfficeFiles(service.root).info(draft.file_id)['extension'] != 'docx':
            raise HTTPException(400, 'Для рецензирования нужен DOCX')
        model = 'demo:office'
        if draft.agent.startswith('shared_'):
            model = shared_chat_model(service.config, service.registry.build(draft.agent).model)
        request.state.word_file = draft.file_id
        response = await start_chat(chat_type(
            agent=draft.agent, model=model, conversation=True, connections=[], files=[draft.file_id],
            message=draft.message.strip(), transport='poll', web_enabled=False, knowledge_collections=[],
            session_id=f"client_{request.state.user['token_id']}_{uuid4().hex}",
        ), request)
        return json.loads(response.body)

    @app.post('/api/v1/runs', status_code=202)
    async def start_run(draft: ClientRun, request: Request):
        return await start(draft, request)

    @app.get('/api/v1/runs/{run_id}')
    def read_run(run_id: str, request: Request):
        return poll(run_id, request)

    @app.post('/api/v1/runs/{run_id}/cancel')
    def cancel_run(run_id: str, request: Request):
        return cancel_chat(run_id, request)

    def build_mcp():
        mcp = MCPServer('aiagent')

        @mcp.tool(structured_output=True)
        def agents() -> dict[str, Any]:
            """List the agents available to this token's owner."""
            return list_agents()

        @mcp.tool(structured_output=True)
        def models() -> dict[str, Any]:
            """List configured chat models available to this token's owner."""
            return list_models()

        @mcp.tool(structured_output=True)
        async def run_start(ctx: Context, message: str, agent: str | None = None, model: str | None = None,
                            session_id: str | None = None, web_enabled: bool = False) -> dict[str, Any]:
            """Start an agent or model run. Use exactly one of agent and model. Approvals are shown in aiagent."""
            draft = ClientRun(message=message, agent=agent, model=model, session_id=session_id, web_enabled=web_enabled)
            return await start(draft, ctx.request_context.request)

        @mcp.tool(structured_output=True)
        def run_poll(ctx: Context, run_id: str) -> dict[str, Any]:
            """Read the next events for your run until done is true."""
            return poll(run_id, ctx.request_context.request)

        @mcp.tool(structured_output=True)
        def run_cancel(ctx: Context, run_id: str) -> dict[str, Any]:
            """Cancel a run started with this same token."""
            return cancel_chat(run_id, ctx.request_context.request)
        # The outer FastAPI middleware enforces TrustedHost and same-origin requests for MCP too.
        transport = mcp.streamable_http_app(stateless_http=True, json_response=True,
            transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        return mcp, transport

    async def dispatch_mcp(scope, receive, send):
        transport = scope.get('state', {}).get('mcp_transport')
        if transport is None:
            from fastapi.responses import PlainTextResponse
            await PlainTextResponse('MCP unavailable', status_code=503)(scope, receive, send)
            return
        await transport(scope, receive, send)

    app.mount('/', dispatch_mcp)
    return build_mcp
