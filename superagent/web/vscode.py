"""Code review and edit proposals for the desktop extension."""

import json
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request
from pydantic import Field

from superagent.core.providers.capabilities import supports_chat
from superagent.core.providers.pool import effective_providers
from superagent.gateway.agent_templates import software_developer
from superagent.gateway.models import StrictModel


class CodeRequest(StrictModel):
    agent: str = Field(pattern=r'^[a-z][a-z0-9_]{0,63}$')
    mode: Literal['review', 'edit']
    instruction: str = Field(min_length=1, max_length=4_000)
    filename: str = Field(min_length=1, max_length=255)
    language: str = Field(min_length=1, max_length=80)
    code: str = Field(min_length=1, max_length=60_000)
    start_line: int = Field(ge=1)


def register_vscode(app, service, registry_lock, chat_type, start_chat, poll_chat, cancel_chat):
    def available_agents():
        models = [f'{name}:{model}' for name, cfg in effective_providers(service.config).items()
                  if cfg.type != 'demo' and (cfg.key() or cfg.type == 'ollama')
                  for model in cfg.models if supports_chat(cfg, model)]
        if not models:
            return {}
        agents = {}
        with registry_lock:
            service.registry.scan()
            published = {entry['id']: entry['original_name'] for entry in service.registry.shared_store.list()}
            published['software_developer'] = 'Разработчик'
            for name, agent in service.registry.agents.items():
                if name.startswith('shared_') and agent.model not in models:
                    agent = agent.model_copy(update={'model': models[0]})
                if agent.model in models:
                    agents[name] = (agent, published.get(name, name))
        agents.setdefault('software_developer', (software_developer(models[0]), 'Разработчик'))
        return agents

    @app.get('/api/v1/vscode/agents')
    def list_agents():
        return {'agents': [{'id': id_, 'name': title, 'model': agent.model}
                           for id_, (agent, title) in available_agents().items()]}

    @app.post('/api/v1/vscode/runs', status_code=202)
    async def start_run(draft: CodeRequest, request: Request):
        found = available_agents().get(draft.agent)
        if not found:
            raise HTTPException(404, 'Агент или его модель недоступны')
        if not draft.instruction.strip() or not draft.code.strip():
            raise HTTPException(400, 'Укажите задачу и отправляемый код')
        payload = draft.model_dump(exclude={'agent', 'mode'})
        message = json.dumps(payload, ensure_ascii=False)
        if len(message) > 100_000:
            raise HTTPException(413, 'Фрагмент слишком большой. Выделите часть файла.')
        agent, _ = found
        request.state.code_agent = agent
        request.state.code_mode = draft.mode
        response = await start_chat(chat_type(
            agent=None, model=agent.model, conversation=True, connections=[], message=message, transport='poll',
            web_enabled=False, knowledge_collections=[], session_id=f"vscode_{uuid4().hex}",
        ), request)
        return json.loads(response.body)

    app.add_api_route('/api/v1/vscode/runs/{run_id}', poll_chat, methods=['GET'])
    app.add_api_route('/api/v1/vscode/runs/{run_id}/cancel', cancel_chat, methods=['POST'])
