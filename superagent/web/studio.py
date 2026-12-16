"""One isolated first turn of an unsaved agent. No executor, memory or chat session."""
import hashlib
import json
import threading
import time
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from superagent.core import budgets
from superagent.core.cancellation import RunCancelled
from superagent.core.chat_connections import agent_tool_names
from superagent.core.guide_tools import prepare_guides
from superagent.core.providers.base import ProviderError
from superagent.core.providers.capabilities import supports_chat
from superagent.core.providers.connection import cancel_model_requests
from superagent.core.providers.factory import make_provider
from superagent.core.providers.pool import resolve_provider
from superagent.core.studio_permissions import studio_permissions
from superagent.core.subagents import SubagentTeam
from superagent.gateway.models import Agent, StrictModel
from superagent.integrations.external_mcp import granted_tools
from superagent.integrations.mcp_selection import MAX_TOOLS, SEARCH_NAME, SEARCH_SCHEMA, rank_tools
from .temporary import run_one_shot


# Standard uncached text input / output in USD per million, not a provider bill.
# https://developers.openai.com/api/docs/models/ and https://platform.claude.com/docs/en/about-claude/pricing
# For https://api-docs.deepseek.com/quick_start/pricing use the peak rate as a conservative reference.
_PUBLIC_RATES = {
    ('openai', 'https://api.openai.com/v1'): {
        'chat-latest': (5, 30),
        'gpt-4o-mini': (0.15, 0.60), 'gpt-4o': (2.50, 10), 'gpt-4.1': (2, 8),
        'gpt-4.1-mini': (0.40, 1.60), 'gpt-5-mini': (0.25, 2),
        'gpt-5.4': (2.50, 15), 'gpt-5.4-mini': (0.75, 4.50),
    },
    ('openai', 'https://api.deepseek.com'): {'deepseek-flash': (0.30, 1.20), 'deepseek-v4-pro': (1.32, 3.96)},
    ('anthropic', 'https://api.anthropic.com'): {'claude-sonnet-4-5': (3, 15)},
}


class Trial(StrictModel):
    agent: Agent
    message: str = Field(min_length=1, max_length=32000)
    max_output: Literal[256, 512, 1024, 2048, 4096] = 512


class TrialRun(Trial):
    request_id: UUID = Field(default_factory=uuid4)
    fingerprint: str = Field(pattern=r'^[a-f0-9]{64}$')


class Comparison(Trial):
    models: list[Annotated[str, Field(pattern=r'^[a-z][a-z0-9_-]*:.+$')]] = Field(min_length=2, max_length=4)


def _prepare(service, draft, *, state=None):
    agent, registry = draft.agent, service.registry
    if not draft.message.strip() or not agent.instructions.strip():
        raise ValueError('Добавьте инструкции агента и тестовое задание.')
    if agent.name.startswith('shared_'):
        raise ValueError('Для теста используйте личный черновик.')
    provider, model = agent.model.split(':', 1)
    endpoint = resolve_provider(service.config, provider)
    if not endpoint or model not in endpoint.models or not supports_chat(endpoint, model):
        raise ValueError('Выберите модель чата из списка подключений.')
    if state is None:
        registry.scan()
        state = budgets.snapshot(service.operations)
    registry.build(agent.name, candidate=agent)
    names, _ = agent_tool_names(agent, service.config)
    implicit = sorted(names.difference(agent.skills))
    permissions = studio_permissions(registry, agent.model_copy(update={'skills': [*agent.skills, *implicit]}))
    for row in permissions:
        if row['kind'] == 'skill':
            row['implicit'] = row['name'] in implicit
            if row['name'] not in names:
                row['details'].append('Доступ зависит от подключений и контекста диалога.')

    # Generic schemas only. Do not copy real mailbox folder names or read any sources.
    tools = [registry.skills[name].tool() for name in sorted(names)]
    extra, _ = prepare_guides(registry, agent, tools, allow_load='load_guide' not in names)
    if agent.subagents:
        extra += SubagentTeam(registry, service.audit, []).prepare(agent, tools)
    if agent.mcp_tools:
        grants = {k: v for k, v in granted_tools(registry.root, agent).items() if k not in names}
        if len(grants) > MAX_TOOLS and SEARCH_NAME not in names:
            grants = rank_tools(grants, draft.message)
            tools.append(SEARCH_SCHEMA)
        tools.extend(grant.schema() for grant in grants.values())
    messages = [
        {'role': 'system', 'content': agent.instructions + extra +
         '\nПробный запуск. Ответь на тестовое задание или предложи вызов инструмента. '
         'Вызовы не исполняются. Не утверждай, что получил данные или выполнил действие.'},
        {'role': 'user', 'content': draft.message},
    ]
    demo = endpoint.type == 'demo'
    incoming = budgets.estimate_tokens((messages, tools))
    left = min((state[k]['remaining'] for k in ('user', 'run') if state[k]['remaining'] is not None),
               default=None) if not demo else None
    output = draft.max_output if left is None else min(draft.max_output, max(0, left - incoming))
    # Rebuild at dispatch: even a change in the effective output cap needs a new quote.
    binding = [agent.model_dump(), endpoint.type, endpoint.base_url, endpoint.verify_tls,
               messages, tools, permissions, draft.max_output, output]
    digest = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    base = endpoint.base_url.rstrip('/')
    rates = _PUBLIC_RATES.get((endpoint.type, base), {}).get(model)
    rate = dict(input=rates[0], output=rates[1], currency='USD') if rates else None
    missing_key = (endpoint.type == 'anthropic' or (endpoint.type, base) in _PUBLIC_RATES) and not endpoint.key()
    rate_scope = hashlib.sha256(base.encode()).hexdigest()
    preview = dict(fingerprint=digest, demo=demo, permissions=permissions, remaining=left, rate=rate,
                   rate_scope=rate_scope, peak_rate=bool(rates and base == 'https://api.deepseek.com'),
                   missing_key=missing_key,
                   estimate=dict(input_tokens=incoming, output_tokens=output, total_tokens=incoming + output))
    return preview, messages, tools


def _generate(service, draft, preview, messages, tools, provider, cancelled):
    agent, demo = draft.agent, preview['demo']
    started = time.monotonic()
    status = 'error'
    result = {}

    def first_turn():
        counts = None
        yield {'type': 'phase', 'phase': 'thinking'}
        try:
            if cancelled.is_set():
                raise RunCancelled()
            provider.output_limit = preview['estimate']['output_tokens']
            sink = getattr(provider, 'usage_sink', None)
            if sink:
                def collect(model, usage):
                    nonlocal counts
                    counts = usage
                    sink(model, usage)
                provider.usage_sink = collect
            with cancel_model_requests(cancelled):
                requested = time.monotonic()
                response = provider.chat(messages, tools)
                duration = max(1, round((time.monotonic() - requested) * 1000))
            if cancelled.is_set():
                raise RunCancelled()
            # Proposals are data. Never forward arguments to tools, the log or the client.
            available = {t['function']['name'] for t in tools}
            calls = []
            for call in response.get('tool_calls') or []:
                name = call['function']['name']
                calls.append({'name': name[:100], 'available': name in available})
            answer = response.get('content') or ''
            if not isinstance(answer, str) or not (calls or answer.strip()):
                raise ValueError
            usage = _usage(counts, preview, response)
            result.update(answer=answer, calls=calls, usage=usage, demo=demo, duration_ms=duration)
        except (budgets.BudgetExceeded, RunCancelled):
            raise
        except ProviderError as exc:
            hint = {401: 'Проверьте ключ подключения.', 403: 'Проверьте доступ к модели.',
                    429: 'Проверьте лимиты и баланс API.'}.get(exc.status, 'Проверьте подключение и поддержку инструментов.')
            code = f' (HTTP {exc.status})' if type(exc.status) is int else ''
            raise HTTPException(502, f'Модель не ответила{code}. {hint}') from None
        except Exception:
            # The provider's raw error can include the test prompt or credentials.
            raise HTTPException(502, 'Модель не вернула ответ. Проверьте подключение и поддержку инструментов.') from None
        yield {'type': 'done'}

    try:
        for _ in service.operations.observe(
                first_turn(), agent=agent.name, model=agent.model, source='studio', session_id='',
                conversation=False, title='Тест черновика', redact=service.audit.redact, cancelled=cancelled):
            pass
        status = 'ok'
        return result
    finally:
        service.audit.record(agent=agent.name, kind='model', status='cancelled' if cancelled.is_set() else status,
                             output={'source': 'studio', 'model': agent.model, 'demo': demo},
                             duration_ms=(time.monotonic() - started) * 1000)


def _usage(counts, preview, response):
    if preview['demo']:
        return dict(input_tokens=0, output_tokens=0, total_tokens=0, estimated=False)
    if counts is None:
        incoming = preview['estimate']['input_tokens']
        outgoing = budgets.estimate_tokens(response)
        return dict(input_tokens=incoming, output_tokens=outgoing, total_tokens=incoming+outgoing, estimated=True)
    incoming, outgoing, total = counts
    if incoming + outgoing != total:
        # Some gateways report only a total. A per-direction estimate would misprice it.
        incoming = outgoing = None
    return dict(input_tokens=incoming, output_tokens=outgoing, total_tokens=total, estimated=False)


def register_studio(app, service, auth, registry_lock, streams_lock, active, users):
    pending = {}

    def key_for(request, request_id):
        return (request.state.user['id'] if auth else None, request_id)

    @app.post('/api/studio/run/{request_id}/cancel')
    async def cancel(request_id: UUID, request: Request):
        # A reverse proxy can keep the connection open after a browser abort.
        event = pending.get(key_for(request, request_id))
        if event is not None:
            event.set()
        return {'stopping': event is not None}

    @app.post('/api/studio/preview')
    def preview(draft: Trial):
        with registry_lock:
            data, _, _ = _prepare(service, draft)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.post('/api/studio/compare/preview')
    def compare_preview(draft: Comparison):
        if len(set(draft.models)) != len(draft.models) or draft.models[0] != draft.agent.model:
            raise HTTPException(422, 'Выберите от двух до четырёх разных моделей.')
        plans = []
        with registry_lock:
            service.registry.scan()
            state = budgets.snapshot(service.operations)
            for model in draft.models:
                agent = draft.agent.model_copy(update={'model': model})
                candidate = Trial(agent=agent, message=draft.message, max_output=draft.max_output)
                plan, messages, tools = _prepare(service, candidate, state=state)
                if not plans:
                    common = (messages, tools)
                elif common != (messages, tools):
                    raise HTTPException(409, 'Модели получили разные инструкции или инструменты.')
                plans.append({'model': model, **plan})
        # A run cap applies per independent trial. Only the monthly cap is shared.
        total = sum(p['estimate']['total_tokens'] for p in plans if not p['demo'])
        remaining = state['user']['remaining']
        data = dict(plans=plans, monthly_remaining=remaining, total_tokens=total,
                    over_budget=remaining is not None and total > remaining,
                    tools=[tool['function']['name'] for tool in tools])
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.post('/api/studio/run')
    async def run(draft: TrialRun, request: Request):
        cancelled = threading.Event()
        key = key_for(request, draft.request_id)

        def generate():
            with registry_lock:
                data, messages, tools = _prepare(service, draft)
                if not data['estimate']['output_tokens']:
                    raise HTTPException(409, 'В бюджете недостаточно токенов для теста.')
                if data['fingerprint'] != draft.fingerprint:
                    raise HTTPException(409, 'Настройки изменились. Проверьте обновлённую оценку перед запуском.')
                if data['missing_key']:
                    raise HTTPException(409, 'Добавьте API-ключ в настройках модели.')
                provider = make_provider(draft.agent.model, service.config)
            return _generate(service, draft, data, messages, tools, provider, cancelled)

        if key in pending:
            raise HTTPException(409, 'Этот тест уже выполняется.')
        pending[key] = cancelled
        try:
            result = await run_one_shot(generate, cancelled, request, auth, streams_lock, active, users)
        except budgets.BudgetExceeded as exc:
            raise HTTPException(409, str(exc)) from None
        except RunCancelled:
            raise HTTPException(409, 'Тест остановлен') from None
        finally:
            pending.pop(key, None)
        if cancelled.is_set():
            raise HTTPException(409, 'Тест остановлен')
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})
