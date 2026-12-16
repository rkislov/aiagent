"""Resolve a chat route once. A queued job may only resume on that connection."""
import hashlib
import json
import re
from typing import Literal

from pydantic import Field

from superagent.core.budgets import estimate_tokens
from superagent.core.model_routing import choose_model, model_rates
from superagent.core.model_timings import read_timings
from superagent.core.providers import factory
from superagent.core.providers.capabilities import supports_autoroute, supports_reasoning_toggle
from superagent.core.providers.pool import effective_providers
from superagent.gateway.config import ModelRoutingSettings
from superagent.gateway.models import StrictModel


class RoutingPolicy(StrictModel):
    priority: Literal['balanced', 'quality', 'cost', 'speed'] = 'balanced'
    trusted_only: bool = Field(default=False, strict=True)


_VISION = re.compile(r'(?:^|[/:_-])(?:gpt-4o|gpt-4\.1|gpt-5|chat-latest|claude-(?:3|sonnet|opus|haiku)|'
                     r'llava|pixtral|gemini|vision|vl)(?:$|[.:-])', re.I)


def _options(config, admin):
    for name, endpoint in effective_providers(config).items():
        if endpoint.type == 'demo' or not endpoint.base_url or not re.fullmatch(r'[a-z][a-z0-9_-]*', name):
            continue
        configured = endpoint.type == 'ollama' or bool(endpoint.key())
        shared = endpoint is config._model_pool.get(name)
        for model in dict.fromkeys(endpoint.models):
            if not (configured or endpoint.keyless_routing(model)) or not supports_autoroute(endpoint, model):
                continue
            rule = endpoint.routing.get(model) or ModelRoutingSettings()
            if not rule.enabled:
                continue
            # A personal API key can shadow a shared name; never inherit trust by name.
            trusted = rule.trusted and (admin or shared)
            vision = rule.vision if rule.vision is not None else bool(_VISION.search(model))
            ref = f'{name}:{model}'
            yield ref, endpoint, rule, trusted, vision, supports_reasoning_toggle(endpoint, model)


def _stock_model(ref, endpoint):
    # The unmodified loopback example alone is not evidence that Ollama is installed.
    return (ref == 'ollama:qwen3:8b' and endpoint.type == 'ollama'
            and endpoint.base_url == 'http://localhost:11434'
            and endpoint.models == ['qwen3:8b'] and not endpoint.routing)


def catalog(config, admin, root=None):
    return [dict(model=ref, trusted=trusted, vision=vision, reasoning=reasoning)
            for ref, endpoint, _, trusted, vision, reasoning in _options(config, admin)
            if not _stock_model(ref, endpoint) or (root and read_timings(root, config, [ref]))]


def _binding(ref, endpoint, trusted, vision, reasoning):
    # Tariff and timing updates should not rerank a request that was already admitted.
    values = (ref, endpoint.type, endpoint.base_url.rstrip('/'), endpoint.verify_tls,
              trusted, vision, reasoning)
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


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
    intent = ('contract_team' if draft.contract_team
              else 'word' if draft.word_report or draft.editor_rewrite else draft.artifact_kind or '')
    tokens = estimate_tokens([history, agent.instructions if agent else '', draft.message]) + 1024 * photos
    return route_for_task(service, policy.model_copy(update={'trusted_only': trusted_only}), admin=admin,
                          task=task, tokens=tokens, files=len(draft.files), photos=photos,
                          needs_vision=bool(needs_vision), reasoning_toggle=draft.reasoning is not None, intent=intent)


def route_for_task(service, policy, *, admin, task, tokens, files=0, photos=0, needs_vision=False,
                   reasoning_toggle=False, intent=''):
    config = service.config
    trusted_only = policy.trusted_only
    options = {ref: (endpoint, rule, trusted, vision, reasoning)
               for ref, endpoint, rule, trusted, vision, reasoning in _options(config, admin)
               if (not trusted_only or trusted) and (not needs_vision or vision)
               and (not reasoning_toggle or reasoning)}
    timings = read_timings(service.root, config, options)
    for ref, (endpoint, *_) in list(options.items()):
        if _stock_model(ref, endpoint) and ref not in timings:
            del options[ref]
    if not options:
        needs = ['доверенную' if trusted_only else 'доступную', 'модель']
        if needs_vision:
            needs.append('с поддержкой изображений')
        if reasoning_toggle:
            needs.append('с переключением рассуждения')
        raise ValueError('Автовыбор не нашёл ' + ' '.join(needs) + '. Проверьте раздел «Подключения → Модели».')
    candidates = []
    for ref, (endpoint, rule, _, _, reasoning) in options.items():
        _, model = ref.split(':', 1)
        candidates.append(dict(model=ref, rate=model_rates(endpoint, model), reasoning=reasoning,
                               quality=rule.quality, speed_ms=rule.speed_ms, **timings.get(ref, {})))
    receipt = choose_model(candidates, text=task, input_tokens=tokens, priority=policy.priority,
                           files=files, photos=photos, intent=intent)
    ref = receipt['model']
    endpoint, _, trusted, vision, reasoning = options[ref]
    receipt.update(trusted_only=trusted_only, trusted=trusted)
    return dict(receipt=receipt, binding=_binding(ref, endpoint, trusted, vision, reasoning))


def routed_provider(config, route, model, admin, trusted_only):
    """Revalidate the pinned endpoint at dispatch. Never try another model on failure."""
    for ref, endpoint, _, trusted, vision, reasoning in _options(config, admin):
        if (ref == model == route['receipt']['model'] and (not trusted_only or trusted)
                and route['binding'] == _binding(ref, endpoint, trusted, vision, reasoning)):
            name, model_id = ref.split(':', 1)
            return factory.configured_provider(name, endpoint, model_id, config)
    raise ValueError('Настройки выбранной модели изменились. Проверьте подключение и повторите запрос.')
