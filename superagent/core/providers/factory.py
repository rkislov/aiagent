from superagent.core import model_health
from superagent.core.model_routing import model_rates
from superagent.gateway.config import Config
from .anthropic import AnthropicProvider
from .base import ProviderError
from .demo import DemoProvider
from .ollama import OllamaProvider
from .openai import OpenAIProvider


def make_provider(model: str, config: Config):
    from .pool import resolve_provider
    name, model_id = model.split(":", 1)
    provider=resolve_provider(config,name)
    if provider is None:
        raise ProviderError(f"Unknown provider: {name}")
    if provider is config._model_pool.get(name) and model_id not in provider.models:
        raise ProviderError('Модель не разрешена в общем каталоге администратора')
    return configured_provider(name, provider, model_id, config)


def configured_provider(name, provider, model_id, config):
    """Use an already resolved connection without looking it up in a tenant's pool."""
    model = f"{name}:{model_id}"
    from superagent.core.model_policy import guard_provider
    guard_provider(config, model, provider)
    if provider.type == "demo":
        return DemoProvider()
    classes = {"openai": OpenAIProvider, "anthropic": AnthropicProvider, "ollama": OllamaProvider}
    if provider.type not in classes:
        raise ProviderError(f"Unsupported provider type: {provider.type}")
    client = classes[provider.type](model_id, provider.base_url, provider.key(), config.model_timeout,
                                  budget_operations=config._budget_operations,
                                  rates=model_rates(provider, model_id),
                                  health=model_health.binding(config, model, provider),
                                  usage_sink=config._record_usage, model_ref=model, verify_tls=provider.verify_tls)
    if config._policy_lookup:
        # Keep the original request scope even if a tool resumes on another thread.
        from superagent.core.model_policy import active_project, active_mode, model_scope
        project, mode = active_project(), active_mode()

        def recheck():
            with model_scope(project, mode):
                guard_provider(config, model, provider)

        client.check_policy = recheck
    return client
