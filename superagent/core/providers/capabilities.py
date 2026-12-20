"""Exclude obvious non-chat model families from chat pickers, keep discovery intact."""
import re
from urllib.parse import urlsplit

RETIRED_IMAGE_MODELS={'gpt-image-1','dall-e-2','dall-e-3'}
_NON_CHAT = re.compile(r'(?:^|[/.:_-])(?:embed\w*|bge|rerank\w*|whisper|tts|transcribe|'
                       r'moderation|realtime|audio|speech|image|dall-e|flux|stable-diffusion)(?:$|[/.:_-])', re.I)


def image_models(provider):
    return [m for m in provider.models if ('gpt-image' in m or m.startswith('chatgpt-image')) and (urlsplit(provider.base_url).hostname!='api.openai.com' or m not in RETIRED_IMAGE_MODELS)]


def supports_chat(provider,model):
    if provider.type!='openai' or urlsplit(provider.base_url).hostname!='api.openai.com':return True
    name=model.lower()
    return not (any(word in name for word in ('embedding','image','dall-e','whisper','tts','moderation','realtime','transcribe','audio','instruct','codex','deep-research')) or name.startswith(('babbage','davinci')))


def supports_autoroute(provider, model):
    return (bool(model.strip()) and model == model.strip() and not any(ord(c) < 32 for c in model)
            and supports_chat(provider, model) and not _NON_CHAT.search(model))


# Only advertise documented effort values. An alias such as chat-latest may
# change its underlying model independently of this deployment.
_BASIC = ('low', 'medium', 'high')
_EXTENDED = (*_BASIC, 'xhigh')
_FULL = (*_EXTENDED, 'max')
_DEEPSEEK_MODELS = ('deepseek-flash', 'deepseek-v4-pro', 'deepseek-v4-flash', 'deepseek-v4-flash-vision-exp')
_DEEPSEEK_EFFORTS = ('none', 'low', 'high', 'max')
_OPENAI_EFFORTS = {
    **dict.fromkeys(('o1', 'o3', 'o3-mini', 'o4-mini'), _BASIC),
    **dict.fromkeys(('gpt-5', 'gpt-5-mini', 'gpt-5-nano'), ('minimal', *_BASIC)),
    'gpt-5.1': ('none', *_BASIC),
    **dict.fromkeys(('gpt-5.2', 'gpt-5.4', 'gpt-5.4-mini', 'gpt-5.4-nano', 'gpt-5.5'),
                    ('none', *_EXTENDED)),
    **dict.fromkeys(('gpt-5.2-pro', 'gpt-5.4-pro', 'gpt-5.5-pro'), ('medium', 'high', 'xhigh')),
    **dict.fromkeys(('gpt-5.6', 'gpt-5.6-luna', 'gpt-5.6-terra', 'gpt-5.6-sol',
                     'gpt-6-luna', 'gpt-6-sol', 'gpt-6.1-terra'), ('none', *_FULL)),
    **dict.fromkeys(('gpt-6-astra', 'gpt-6.1-sol', 'gpt-6.2-sol', 'gpt-6.2-astra', 'gpt-6.3-astra'), _FULL),
}


def _efforts(model):
    return _OPENAI_EFFORTS.get(re.sub(r'-\d{4}-\d{2}-\d{2}$', '', model), ())


def fixed_reasoning(provider, model):
    # The live chat-latest alias accepts only medium. Display the limitation
    # separately from configurable levels and keep sending the API default.
    if (provider.type == 'openai' and urlsplit(provider.base_url).hostname == 'api.openai.com'
            and model == 'chat-latest'):
        return 'medium'
    return None


def reasoning_options(provider, model):
    if provider.type == 'openai' and urlsplit(provider.base_url).hostname == 'api.openai.com':
        levels = _efforts(model)
        return ('auto', *levels) if levels else ()
    if provider.type == 'openai' and urlsplit(provider.base_url).hostname == 'api.deepseek.com':
        return ('auto', *_DEEPSEEK_EFFORTS) if model in _DEEPSEEK_MODELS else ()
    # OpenAI-compatible servers do not necessarily implement Responses.
    if provider.type == 'ollama':
        supported = model.split(':')[0].lower() in {'qwen3', 'qwen3.5'} and not any(
            flag in model.lower() for flag in ('instruct', 'thinking', '2507'))
    else:
        supported = (provider.type == 'openai'
                     and re.fullmatch(r'gpt-5\.(?:1|2|4(?:-mini)?|5)(?:-\d{4}-\d{2}-\d{2})?', model))
    return ('none', 'medium') if supported else ()


def supports_reasoning_toggle(provider, model):
    """Old clients offer a binary switch and must be able to turn it off."""
    return 'none' in reasoning_options(provider, model)


def effort_name(choice, model=None):
    if isinstance(choice, bool):
        if not choice:
            return 'none'
        return 'high' if model in _DEEPSEEK_MODELS else 'medium'
    return choice


def automatic_effort(model, complexity):
    # Expensive xhigh/max levels always require an explicit choice.
    if model in _DEEPSEEK_MODELS:
        return {'simple': 'none', 'standard': 'low', 'complex': 'high'}[complexity]
    levels = _efforts(model)
    if not levels:
        return None
    return {'simple': levels[0], 'standard': 'medium', 'complex': 'high'}[complexity]


def provider_reasoning(endpoint, model, choice, *, complexity=None):
    """Bind the choice to the actual destination, including each failover."""
    if choice is None:
        return None
    options = reasoning_options(endpoint, model)
    if choice == 'auto':
        # The automatic model picker may also select a model without controls.
        return automatic_effort(model, complexity) if 'auto' in options else None
    if effort_name(choice, model) not in options:
        raise ValueError('Модель не поддерживает этот уровень рассуждения. Выберите другой уровень или «Авто».')
    if 'auto' not in options:
        return effort_name(choice) == 'medium'
    return choice


def reasoning_details(endpoint, model, choice, setting, complexity):
    """Describe the provider setting. Never infer an effort from a model's tier."""
    options = reasoning_options(endpoint, model)
    if setting is None:
        if fixed := fixed_reasoning(endpoint, model):
            return dict(effort=fixed, effort_mode='fixed',
                        effort_reason='У этой модели уровень фиксирован.')
        if not options:
            return dict(effort=None, effort_mode='unsupported',
                        effort_reason='Подключение не предоставляет выбор уровня рассуждения.')
        if urlsplit(endpoint.base_url).hostname == 'api.deepseek.com':
            return dict(effort='none', effort_mode='default',
                        effort_reason='Уровень не задан. По умолчанию подключение отключает рассуждение.')
        return dict(effort=None, effort_mode='default',
                    effort_reason='Уровень определяет сама модель. Точное значение неизвестно.')
    level = effort_name(setting, model)
    if choice != 'auto':
        if 'auto' not in options and setting is True:
            level = 'enabled'
        return dict(effort=level, effort_mode='manual', effort_reason='Режим задан вручную в чате.')
    if complexity == 'simple':
        reason = ('Для простого запроса рассуждение отключено, чтобы сократить время ответа.'
                  if level == 'none' else 'Для простого запроса выбран самый низкий доступный уровень.')
    elif complexity == 'standard':
        reason = ('У модели нет среднего уровня. Для обычной задачи достаточно низкого.'
                  if level == 'low' else 'Для обычной задачи выбран средний уровень.')
    else:
        reason = 'Для сложной задачи выбран высокий уровень, чтобы тщательнее проверить результат.'
    return dict(effort=level, effort_mode='auto', effort_reason=reason)


def resolve_reasoning(model, choice, messages):
    """Translate a provider-level setting without sending any extra request."""
    if choice == 'auto':
        from superagent.core.budgets import estimate_tokens
        from superagent.core.model_routing import task_complexity
        task = next((msg.get('content') for msg in reversed(messages) if msg.get('role') == 'user'), '')
        text = task if isinstance(task, str) else ' '.join(
            part.get('text', '') for part in task or () if isinstance(part, dict))
        return automatic_effort(model, task_complexity(text, estimate_tokens(task)))
    value = effort_name(choice, model)
    levels = _DEEPSEEK_EFFORTS if model in _DEEPSEEK_MODELS else _efforts(model)
    if value is not None and value not in levels:
        raise ValueError('Модель не поддерживает этот уровень рассуждения.')
    return value
