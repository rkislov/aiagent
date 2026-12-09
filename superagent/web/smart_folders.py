from fastapi import Query
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.integrations.smart_folders import SmartFolders


class FolderName(StrictModel):
    name: str = Field(max_length=100)


class FolderFiles(StrictModel):
    files: list[str] = Field(min_length=1, max_length=100)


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
