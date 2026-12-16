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


def supports_reasoning_toggle(provider, model):
    """Only families accepting both an explicit on and an explicit off."""
    if provider.type == 'ollama':
        return model.split(':')[0].lower() in {'qwen3', 'qwen3.5'} and not any(
            flag in model.lower() for flag in ('instruct', 'thinking', '2507'))
    return (provider.type == 'openai' and urlsplit(provider.base_url).hostname != 'api.deepseek.com'
            and bool(re.fullmatch(r'gpt-5\.(?:1|2|4(?:-mini)?|5)(?:-\d{4}-\d{2}-\d{2})?', model)))
