"""Shared model transports; secrets never enter editable tenant settings."""


def resolve_provider(config,name):
    local=config.providers.get(name)
    shared=config._model_pool.get(name)
    if local and local.key():return local
    if shared and (local is None or (local.type==shared.type and local.base_url.rstrip('/')==shared.base_url.rstrip('/'))):return shared
    return local


def effective_providers(config):
    return {name:resolve_provider(config,name) for name in dict.fromkeys([*config.providers,*config._model_pool])}


def configured_chat_models(config, *, include_demo=False):
    """Keep clients, add-ins, templates and scheduling on the same permitted catalogue."""
    from superagent.core.model_policy import current
    from .capabilities import supports_chat

    access = current(config)
    refs = []
    for name, provider in effective_providers(config).items():
        if provider.type == 'demo' and not include_demo:
            continue
        if provider.type not in ('demo', 'ollama') and not provider.key():
            continue
        for model in provider.models:
            ref = f'{name}:{model}'
            if supports_chat(provider, model) and access.permits(config, ref, provider):
                refs.append(ref)
    return refs
