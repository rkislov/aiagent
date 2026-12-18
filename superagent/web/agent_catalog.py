"""List templates, install private copies, and prepare local trial attachments."""
from contextlib import closing
from itertools import count
from pathlib import Path

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import Field

from superagent.core.chat_connections import CONNECTIONS
from superagent.core.providers.capabilities import supports_chat
from superagent.core.providers.pool import effective_providers
from superagent.core.studio_permissions import skill_title
from superagent.gateway.chat_guides import instruction_info
from superagent.gateway.engineering_guides import ENGINEERING_GUIDES
from superagent.gateway.markdown import Guide, as_markdown, markdown_fields
from superagent.gateway.models import Agent, StrictModel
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
            existing = db.execute('SELECT id FROM files WHERE source=? AND id NOT IN (SELECT file FROM file_trash) LIMIT 1', (source,)).fetchone()
        file = store.info(existing['id']) if existing else store.save(sample.name, example_bytes(sample), source=source)
        files.append({key: file[key] for key in ('id', 'name', 'url')})
    return files


class MarkdownDraft(StrictModel):
    text: str = Field(max_length=524288)
    guide: bool = False


def register_agent_catalog(app, owner_root, service, registry_lock):
    # Use the same built-in profiles as installation. Never preview personal
    # workspace files or require a configured provider to browse the catalog.
    capabilities = {}
    for key, guides in ENGINEERING_GUIDES.items():
        profile = CATALOG[key].agent(owner_root, key, 'demo:office')
        capabilities[key] = {
            'guides': [{'name': g.name, 'description': g.description} for g in guides.values()],
            'tools': [{'name': name, 'title': skill_title(name)} for name in profile.skills],
        }

    @app.post('/api/markdown/preview')
    def preview(draft: MarkdownDraft):
        return markdown_fields(draft.text, guide=draft.guide)

    @app.post('/api/markdown/export')
    def export(draft: Agent | Guide):
        return {'text': as_markdown(draft)}

    def versions(kind, name, number, before):
        try:
            with registry_lock:
                result = service.registry.versions(kind, name, number, before)
        except LookupError:
            raise HTTPException(404, 'Личная запись не найдена') from None
        return JSONResponse(result, headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/agents/{name}/versions')
    def agent_versions(name: str, number: int | None = Query(None, ge=1, le=2**31),
                       before: int | None = Query(None, ge=1, le=2**31)):
        return versions('agents', name, number, before)

    @app.get('/api/guides/{name}/versions')
    def guide_versions(name: str, number: int | None = Query(None, ge=1, le=2**31),
                       before: int | None = Query(None, ge=1, le=2**31)):
        return versions('guides', name, number, before)

    @app.get('/api/guides/{name}')
    def get_guide(name: str):
        with registry_lock:
            service.registry.scan()
            guide = service.registry.guides.get(name)
            if not guide:
                raise HTTPException(404, 'Навык не найден')
            return guide.model_dump(by_alias=True)

    @app.get('/api/chat/guides/{name}')
    def preview_chat_guide(name: str):
        headers = {'Cache-Control': 'private, no-store'}
        try:
            guide = service.registry.chat_guides([name])[name]
        except ValueError:
            raise HTTPException(404, 'Навык недоступен. Обновите список навыков.', headers=headers) from None
        return JSONResponse({'name': name, 'description': guide.description, 'instructions': guide.instructions,
                             **instruction_info(guide.instructions)}, headers=headers)

    @app.put('/api/guides/{name}')
    def save_guide(name: str, guide: Guide, create_only: bool = False, expected: int | None = None):
        if name != guide.name:
            raise ValueError('Имя навыка изменилось')
        with registry_lock:
            service.registry.scan()
            service.registry.save_guide(guide, create_only=create_only, expected=expected)
        return {'ok': True}

    @app.get('/api/agent-templates')
    def catalog():
        return [{'id': item.id, 'title': item.title, 'category': item.category, 'input': item.input,
                 'result': item.result, 'trial': item.trial, 'samples': [sample.name for sample in item.samples],
                 'folder': item.folder, 'schedule': item.schedule, **capabilities.get(item.id, {}),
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
            guides = list(ENGINEERING_GUIDES.get(template_id, {}).values())
            agent = service.registry.install_profile(agent, guides)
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
