"""List templates, install private copies, and prepare local trial attachments."""
from contextlib import closing
from itertools import count
from pathlib import Path

from fastapi import HTTPException
from pydantic import Field

from superagent.core.chat_connections import CONNECTIONS
from superagent.core.providers.capabilities import supports_chat
from superagent.core.providers.pool import effective_providers
from superagent.gateway.models import StrictModel
from superagent.gateway.template_catalog import CATALOG
from superagent.integrations.office import create_bytes
from superagent.integrations.office_files import OfficeFiles


class InstallTemplate(StrictModel):
    model: str = Field(min_length=3, max_length=250)


def find_template(template_id):
    if template_id not in CATALOG:
        raise HTTPException(404, 'Шаблон не найден')
    return CATALOG[template_id]


def working_models(config):
    return [f'{name}:{model}' for name, provider in effective_providers(config).items()
            if provider.type != 'demo' and (provider.key() or provider.type == 'ollama')
            for model in provider.models if supports_chat(provider, model)]


def example_bytes(sample):
    extension = Path(sample.name).suffix[1:]
    if extension == 'docx':
        return create_bytes('docx', {'blocks': [
            {'type': 'paragraph', 'text': line} for line in sample.content.splitlines()
        ]})
    if extension == 'xlsx':
        return create_bytes('xlsx', {'sheets': [
            {'name': 'Пример', 'rows': [list(row) for row in sample.content]}
        ]})
    return sample.content.encode()


def trial_files(store, template):
    files = []
    for index, sample in enumerate(template.samples):
        source = f'template_sample:{template.id}:{index}'
        with closing(store.connect()) as db:
            existing = db.execute('SELECT id FROM files WHERE source=? LIMIT 1', (source,)).fetchone()
        file = store.info(existing['id']) if existing else store.save(sample.name, example_bytes(sample), source=source)
        files.append({key: file[key] for key in ('id', 'name', 'url')})
    return files


def register_agent_catalog(app, owner_root, service, registry_lock):
    @app.get('/api/agent-templates')
    def catalog():
        return [{'id': item.id, 'title': item.title, 'category': item.category, 'input': item.input,
                 'result': item.result, 'trial': item.trial, 'samples': [sample.name for sample in item.samples],
                 'folder': item.folder, 'schedule': item.schedule,
                 'sources': [{'id': source, 'title': CONNECTIONS[source][0],
                              'enabled': getattr(service.config.connections, source).enabled}
                             for source in item.sources]}
                for item in CATALOG.values()]

    @app.post('/api/agent-templates/{template_id}/install', status_code=201)
    def install(template_id: str, draft: InstallTemplate):
        template = find_template(template_id)
        with registry_lock:
            if draft.model not in working_models(service.config):
                raise ValueError('Выберите подключённую модель для агента')
            for number in count(1):
                name = template.id if number == 1 else f'{template.id}_{number}'
                path = service.registry.path('agents', name)
                if not path.exists() and not path.is_symlink():
                    break
            agent = template.agent(owner_root, name, draft.model)
            service.registry.save_agent(agent)
        return agent.model_dump()

    @app.post('/api/agents/{name}/trial')
    def trial(name: str):
        with registry_lock:
            service.registry.scan()
            agent = service.registry.build(name)
            if name.startswith('shared_') or not agent.template_id:
                raise HTTPException(404, 'Создайте личную копию шаблона для пробного запуска')
            template = find_template(agent.template_id)
            if agent.model not in working_models(service.config):
                raise ValueError('Модель агента недоступна. Выберите подключённую модель в его настройках')
            files = trial_files(OfficeFiles(service.root), template)
        return {'message': template.trial, 'files': files}
