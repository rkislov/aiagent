from fastapi import Query
from pydantic import Field

from superagent.gateway.models import NAME, StrictModel
from superagent.integrations.smart_folders import SmartFolders


class FolderName(StrictModel):
    name: str = Field(max_length=100)


class FolderFiles(StrictModel):
    files: list[str] = Field(min_length=1, max_length=100)


class ReviewRule(StrictModel):
    enabled: bool
    agent: str | None = Field(default=None, pattern=NAME)
    model: str | None = Field(default=None, max_length=250, pattern=r'^[a-z][a-z0-9_-]*:.+$')


class IndexRule(StrictModel):
    enabled: bool
    scope_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


def register_smart_folders(app, service):
    @app.get('/api/smart-folders')
    def list_folders():
        return SmartFolders(service.root).list()

    @app.post('/api/smart-folders')
    def create_folder(draft: FolderName):
        return SmartFolders(service.root).save(draft.name)

    @app.put('/api/smart-folders/{folder}')
    def rename_folder(folder: str, draft: FolderName):
        return SmartFolders(service.root).save(draft.name, folder)

    @app.delete('/api/smart-folders/{folder}')
    def delete_folder(folder: str):
        SmartFolders(service.root).delete(folder)
        return {'ok': True}

    @app.get('/api/smart-folders/{folder}/files')
    def documents(folder: str, offset: int = Query(0, ge=0)):
        return SmartFolders(service.root).documents(folder, offset)

    @app.post('/api/smart-folders/{folder}/files')
    def add_documents(folder: str, draft: FolderFiles):
        SmartFolders(service.root).add(folder, draft.files)
        return {'ok': True}

    @app.delete('/api/smart-folders/{folder}/files/{file}')
    def remove_document(folder: str, file: str):
        SmartFolders(service.root).remove(folder, file)
        return {'ok': True}

    @app.get('/api/smart-folders/{folder}/index')
    def get_index(folder: str):
        return SmartFolders(service.root).index_state(folder, service.config)

    @app.put('/api/smart-folders/{folder}/index')
    def set_index(folder: str, draft: IndexRule):
        folders = SmartFolders(service.root)
        config = service.config
        state = folders.index_state(folder, config)
        if draft.enabled and (not state['available'] or state['scope_id'] != draft.scope_id):
            raise ValueError('Настройки embedding-модели изменились. Обновите страницу папки и подтвердите индексацию.')
        folders.configure_index(folder, config, draft.enabled)
        return folders.index_state(folder, config)

    @app.get('/api/smart-folders/{folder}/graph')
    def graph(folder: str, offset: int = Query(0, ge=0, le=2**31 - 1)):
        from superagent.integrations.knowledge_graph import folder_graph
        return folder_graph(SmartFolders(service.root), folder, offset=offset)

    @app.get('/api/smart-folders/{folder}/review')
    def get_rule(folder: str):
        return {'rule': SmartFolders(service.root).review_rule(folder)}

    @app.put('/api/smart-folders/{folder}/review')
    def set_rule(folder: str, draft: ReviewRule):
        folders = SmartFolders(service.root)
        if not draft.enabled:
            return {'rule': folders.pause_review_rule(folder)}
        if not draft.agent or not draft.model:
            raise ValueError('Выберите агента и модель для автопроверки договоров')
        from superagent.core.folder_reviews import review_model
        service.registry.scan()
        service.registry.build(draft.agent)
        endpoint = review_model(service.config, draft.model)
        return {'rule': folders.set_review_rule(folder, draft.agent, draft.model, endpoint, True)}
