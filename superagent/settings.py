from pydantic import SecretStr
from .gateway.config import Config, credential_entries
from .gateway.registry import atomic_write
import yaml

SECRETS = ('api_key', 'password', 'secret', 'client_secret', 'refresh_token', 'browser_login')

def unpack(value):
    if isinstance(value, SecretStr): return value.get_secret_value()
    if isinstance(value, dict): return {k: unpack(v) for k,v in value.items()}
    if isinstance(value, list): return [unpack(v) for v in value]
    return value


def public(config):
    data = config.model_dump()
    for entry in [*data['providers'].values(), *data['connections'].values(), *data['channels'].values()]:
        for key in SECRETS:
            if key in entry:
                entry[key + '_present'] = bool(entry.pop(key))
    return data


def update(service, draft):
    previous = unpack(service.config.model_dump())
    for section in ('providers', 'connections', 'channels'):
        for name, entry in draft.get(section, {}).items():
            old = previous[section].get(name, {})
            exchange_fields = {field for field in ('tenant_id', 'client_id', 'allow_writes') if field in entry and entry[field] != old.get(field)
                               } if section == 'connections' and name == 'exchange_online' else set()
            for key in SECRETS:
                entry.pop(key + '_present', None)
                if key == 'browser_login' and key in entry:
                    continue
                if key in old and not entry.get(key) and not (key == 'client_secret' and 'client_id' in exchange_fields):
                    entry[key] = old[key]
            if exchange_fields:
                entry.update(enabled=False, refresh_token=None)
    candidate = Config.model_validate({**previous, **draft})
    for name, provider in candidate.providers.items():
        old = service.config.providers.get(name)
        if old and (old.type, old.base_url, old.verify_tls) != (provider.type, provider.base_url, provider.verify_tls):
            if any(rule.trusted and model in old.routing and old.routing[model].trusted
                   for model, rule in provider.routing.items()):
                raise ValueError("Сохраните новое подключение и затем заново разрешите ему конфиденциальные запросы.")
    candidate._model_pool=service.config._model_pool.copy()
    candidate._shared_privacy_models=service.config._shared_privacy_models
    candidate._health_root = service.config._health_root
    candidate._health_owner = service.config._health_owner
    candidate._policy_lookup = service.config._policy_lookup
    candidate._budget_operations = service.config._budget_operations
    candidate._record_usage=service.config._record_usage
    if (service.root / '.tenant').exists():
        # Templates may contain environment defaults; tenants always use their own keys.
        for entry in credential_entries(candidate):
            for field in ('api_key_env','password_env','secret_env'):
                if hasattr(entry, field): setattr(entry, field, None)
    from .channels import validate_channel
    for entry in candidate.channels.values():
        if entry.enabled:validate_channel(service,entry,config=candidate)
    atomic_write(service.root / 'config.yaml', yaml.safe_dump(unpack(candidate.model_dump()), allow_unicode=True, sort_keys=False))
    service.config = candidate
    service.registry.config = candidate
    service.runner.builtins.config = candidate
    service.audit.secrets.extend(entry.key() for entry in credential_entries(candidate) if entry.key())
    return public(candidate)
