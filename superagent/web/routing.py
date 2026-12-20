"""Pin eligible chat connections at admission. Revalidate each before use."""
import hashlib
import json
import re
from typing import Literal

from pydantic import Field, StrictBool

from superagent.core import model_health, model_policy
from superagent.core.budgets import estimate_tokens
from superagent.core.cancellation import RunCancelled
from superagent.core.model_routing import assess_task, choose_model, model_rates
from superagent.core.model_timings import read_timings
from superagent.core.providers import factory
from superagent.core.providers.capabilities import (
    effort_name, provider_reasoning, reasoning_details, reasoning_options, supports_autoroute,
)
from superagent.core.providers.pool import effective_providers
from superagent.gateway.config import ModelRoutingSettings
from superagent.gateway.models import StrictModel


ReasoningChoice = StrictBool | Literal['auto', 'none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max']


class RoutingPolicy(StrictModel):
    priority: Literal['balanced', 'quality', 'cost', 'speed'] = 'balanced'
    trusted_only: bool = Field(default=False, strict=True)
    failover: bool = Field(default=True, strict=True)


_VISION = re.compile(r'(?:^|[/:_-])(?:gpt-4o|gpt-4\.1|gpt-5|gpt-6|chat-latest|claude-(?:3|sonnet|opus|haiku)|'
                     r'llava|pixtral|gemini|vision|vl)(?:$|[.:-])', re.I)


def _options(config, admin, *, management=False, preview=False):
    access = None if management else (model_policy.current(config) if preview else model_policy.request_policy(config))
    for name, endpoint in effective_providers(config).items():
        if endpoint.type == 'demo' or not endpoint.base_url or not re.fullmatch(r'[a-z][a-z0-9_-]*', name):
            continue
        configured = endpoint.type == 'ollama' or bool(endpoint.key())
        shared = endpoint is config._model_pool.get(name)
        for model in dict.fromkeys(endpoint.models):
            if not (configured or endpoint.keyless_routing(model)) or not supports_autoroute(endpoint, model):
                continue
            rule = endpoint.routing.get(model) or ModelRoutingSettings()
            if not rule.enabled and not management:
                continue
            # A personal API key can shadow a shared name; never inherit trust by name.
            trusted = rule.trusted and (admin or shared)
            vision = rule.vision if rule.vision is not None else bool(_VISION.search(model))
            ref = f'{name}:{model}'
            if access and not access.permits(config, ref, endpoint):
                continue
            yield ref, endpoint, rule, trusted, vision, bool(reasoning_options(endpoint, model))


def _stock_model(ref, endpoint):
    # The unmodified loopback example alone is not evidence that Ollama is installed.
    return (ref == 'ollama:qwen3:8b' and endpoint.type == 'ollama'
            and endpoint.base_url == 'http://localhost:11434'
            and endpoint.models == ['qwen3:8b'] and not endpoint.routing)


def catalog(config, admin, root=None):
    candidates = [row for row in _options(config, admin, preview=True)
                  if not _stock_model(row[0], row[1]) or (root and read_timings(root, config, [row[0]]))]
    paused = model_health.paused_models(config, {r[0]:r[1] for r in candidates})
    rows = []
    for ref, endpoint, _, trusted, vision, _ in candidates:
        model = ref.partition(':')[2]
        options = reasoning_options(endpoint, model)
        rows.append(dict(model=ref, trusted=trusted, vision=vision, reasoning='none' in options,
                         reasoning_options=options, local=model_policy.local_model(endpoint, model),
                         paused=ref in paused))
    return rows


def _binding(ref, endpoint, trusted, vision, reasoning):
    # Tariff and timing updates should not rerank a request that was already admitted.
    values = (ref, endpoint.type, endpoint.base_url.rstrip('/'), endpoint.verify_tls,
              trusted, vision, reasoning)
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def task_intent(draft):
    return ('contract_team' if draft.contract_team
            else 'word' if draft.word_report or draft.editor_rewrite else draft.artifact_kind or '')


def selected_model_reasoning(endpoint, ref, choice, *, task, tokens, files=0, photos=0, intent='', pinned=False):
    """A fixed model with automatic effort needs a display receipt, never a routing plan."""
    model = ref.partition(':')[2]
    if choice != 'auto':
        return provider_reasoning(endpoint, model, choice), None
    complexity, task_reason = assess_task(task, tokens, files, photos, intent)
    setting = provider_reasoning(endpoint, model, choice, complexity=complexity)
    receipt = dict(model=ref, priority='manual', complexity=complexity, task_reason=task_reason,
                   reason='Модель задана в настройках агента.' if pinned else 'Модель задана в чате.',
                   **reasoning_details(endpoint, model, choice, setting, complexity))
    return setting, receipt


def select_route(service, draft, agent, admin, masked, task):
    policy = draft.routing
    trusted_only = masked or policy.trusted_only
    if trusted_only and draft.contract_team:
        raise ValueError('В доверенном режиме командная проверка недоступна. Выберите одного агента.')
    history = []
    if not masked and draft.session_id:
        history = [{k: v for k, v in msg.items() if not k.startswith('_')}
                   for msg in service.runner.conversation_memory().load(draft.session_id)]
    photos = len(draft.photo_ids or draft.images)
    needs_vision = photos or any(isinstance(m.get('content'), list) and any(
        isinstance(p, dict) and p.get('type') == 'image_url' for p in m['content']) for m in history)
    tokens = estimate_tokens([history, agent.instructions if agent else '', draft.message]) + 1024 * photos
    policy = policy.model_copy(update={
        'trusted_only': trusted_only,
        'failover': policy.failover and not (draft.contract_team or draft.quick_action),
    })
    return route_for_task(service, policy, admin=admin,
                          task=task, tokens=tokens, files=len(draft.files), photos=photos,
                          needs_vision=bool(needs_vision), reasoning_choice=draft.reasoning, intent=task_intent(draft))


def route_for_task(service, policy, *, admin, task, tokens, files=0, photos=0, needs_vision=False,
                   reasoning_choice=None, intent=''):
    config = service.config
    trusted_only = policy.trusted_only
    require_effort = reasoning_choice not in (None, 'auto')
    options = {}
    for ref, endpoint, rule, trusted, vision, reasoning in _options(config, admin):
        if (trusted_only and not trusted) or (needs_vision and not vision):
            continue
        model = ref.partition(':')[2]
        if require_effort and effort_name(reasoning_choice, model) not in reasoning_options(endpoint, model):
            continue
        options[ref] = (endpoint, rule, trusted, vision, reasoning)
    timings = read_timings(service.root, config, options)
    for ref, (endpoint, *_) in list(options.items()):
        if _stock_model(ref, endpoint) and ref not in timings:
            del options[ref]
    paused = model_health.paused_models(config, {ref:v[0] for ref,v in options.items()})
    if paused:
        options = {ref:value for ref,value in options.items() if ref not in paused}
        if not options:
            raise ValueError('Все подходящие модели временно на паузе из-за сбоев. Повторите через несколько минут.')
    if not options:
        if model_policy.active_mode() == 'local':
            raise ValueError('Нет доступной доверенной модели на локальном сервере. Внешние модели отключены.')
        needs = ['доверенную' if trusted_only else 'доступную', 'модель']
        if needs_vision:
            needs.append('с поддержкой изображений')
        if require_effort:
            needs.append('с выбранным уровнем рассуждения')
        raise ValueError('Автовыбор не нашёл ' + ' '.join(needs) + '. Проверьте раздел «Подключения → Модели».')
    candidates = []
    for ref, (endpoint, rule, _, _, reasoning) in options.items():
        _, model = ref.split(':', 1)
        candidates.append(dict(model=ref, rate=model_rates(endpoint, model), reasoning=reasoning,
                               quality=rule.quality, speed_ms=rule.speed_ms, **timings.get(ref, {})))
    # Freeze a bounded plan, including endpoint identity and the exact capability checks.
    # An admin adding a connection later cannot silently add it to an in-flight turn.
    ranked = []
    while candidates and len(ranked) < (3 if policy.failover else 1):
        receipt = choose_model(candidates, text=task, input_tokens=tokens, priority=policy.priority,
                               files=files, photos=photos, intent=intent)
        ref = receipt['model']
        endpoint, _, trusted, vision, reasoning = options[ref]
        model = ref.partition(':')[2]
        setting = provider_reasoning(endpoint, model, reasoning_choice, complexity=receipt['complexity'])
        receipt.update(trusted_only=trusted_only, trusted=trusted, failover=policy.failover,
                       candidate_count=len(options), switches=[],
                       **reasoning_details(endpoint, model, reasoning_choice, setting, receipt['complexity']))
        ranked.append(dict(receipt=receipt, binding=_binding(ref, endpoint, trusted, vision, reasoning)))
        # Aliases of the same upstream model are not a second destination.
        identity = _identity(ref, options)
        candidates = [m for m in candidates if _identity(m['model'], options) != identity]
    primary, *backups = ranked
    primary['receipt']['fallback_count'] = len(backups)
    return dict(**primary, backups=backups)


def _identity(ref, options):
    endpoint = options[ref][0]
    return endpoint.type, endpoint.base_url.rstrip('/'), ref.partition(':')[2]


class RouteChanged(ValueError):
    """An admitted route no longer has the binding or privileges it had at selection."""


def _approved_endpoint(config, route, model, admin, trusted_only):
    """Revalidate the pinned endpoint at dispatch without reranking the pool."""
    for ref, endpoint, _, trusted, vision, reasoning in _options(config, admin):
        if (ref == model == route['receipt']['model'] and (not trusted_only or trusted)
                and route['binding'] == _binding(ref, endpoint, trusted, vision, reasoning)):
            return endpoint
    raise RouteChanged('Настройки выбранной модели изменились. Проверьте подключение и повторите запрос.')


def routed_provider(config, route, model, admin, trusted_only, reasoning=None):
    endpoint = _approved_endpoint(config, route, model, admin, trusted_only)
    name, model_id = model.split(':', 1)
    provider = factory.configured_provider(name, endpoint, model_id, config)
    if reasoning is not None:
        provider.reasoning = provider_reasoning(endpoint, model_id, reasoning,
                                               complexity=route['receipt']['complexity'])
    return provider


class ModelPlan:
    def __init__(self, service, route, cancelled, *, auth, request, agent, trusted_only,
                 reasoning=None, session_id=None, recovery=None):
        self.service = service
        self.route = route
        self.cancelled = cancelled
        self.auth = auth
        self.request = request
        self.agent = agent
        self.trusted_only = trusted_only
        self.reasoning = reasoning
        self.session_id = session_id
        self.recovery = recovery

    def _refresh_access(self):
        self.check_active()
        admin = True
        if self.auth:
            # Always check the original user and refresh the admin pool. In particular
            # never rely on the role stored when an earlier provider started waiting.
            user = (self.auth.session_owner(self.recovery.recovery['session_hash']) if self.recovery
                    else self.auth.user(self.request.cookies.get('session')))
            if not user or user['id'] != self.request.state.user['id']:
                self.cancelled.set()
                raise RunCancelled()
            admin = bool(user.get('admin'))
            self.auth.service(user)
        return admin

    def check_dispatch(self):
        # Consent or a tool call can take minutes. Keep the original destination
        # and fail closed if permissions or the endpoint changed in the meantime.
        admin = self._refresh_access()
        _approved_endpoint(self.service.config, self.route, self.route['receipt']['model'],
                           admin, self.trusted_only)

    def _resolve(self, entry):
        admin = self._refresh_access()
        return routed_provider(self.service.config, entry, entry['receipt']['model'],
                               admin, self.trusted_only, self.reasoning)

    def start(self):
        self.provider = self._resolve(self.route)
        return self.provider

    def check_active(self):
        if self.cancelled.is_set():
            raise RunCancelled()

    def advance(self, reason, duration_ms):
        current = self.route['receipt']
        backups = self.route.get('backups', [])
        for i, entry in enumerate(backups):
            try:
                provider = self._resolve(entry)
                ref = entry['receipt']['model']
                endpoint = effective_providers(self.service.config).get(ref.partition(':')[0])
                if not endpoint or model_health.paused_models(self.service.config, {ref:endpoint}):
                    continue
            except RouteChanged:
                continue
            self.check_active()
            change = {'from': current['model'], 'to': entry['receipt']['model'], 'reason': reason}
            remaining = backups[i+1:]
            receipt = dict(entry['receipt'], switches=[*current['switches'], change],
                           fallback_count=len(remaining))
            self.route = dict(entry, receipt=receipt, backups=remaining)
            self.provider = provider
            self.cancelled.model_route = receipt
            self.service.audit.record(agent=self.agent, kind='model_switch', output=change,
                                      duration_ms=duration_ms, session_id=self.session_id)
            return receipt
        return None
