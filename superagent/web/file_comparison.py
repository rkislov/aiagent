"""Authenticated, read-only comparison. Never send either document to a provider."""
from contextlib import closing
from threading import BoundedSemaphore

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response

from superagent.gateway.models import StrictModel
from superagent.integrations.image_files import IMAGE_MIME
from superagent.integrations.office_files import MIME, OfficeFiles
from .projects import ID

_HEADERS = {'Cache-Control': 'private, no-store'}
_DOCUMENTS = MIME.keys() - IMAGE_MIME.keys()
_word_slots = BoundedSemaphore(2)


class Comparison(StrictModel):
    other_id: ID


def _check_pair(store, before, after):
    if before == after:
        raise HTTPException(400, 'Выберите два разных документа.')
    try:
        for key in (before, after):
            if store.info(key)['extension'] not in _DOCUMENTS:
                raise ValueError
            store.path(key)
    except ValueError:
        raise HTTPException(404, 'Один из документов недоступен. Выберите другой файл.') from None


def register_file_comparison(app, service):
    @app.get('/api/file-library/documents')
    def documents():
        # The store holds at most 500 entries. Do not scan conversations, launch
        # logs or folder contents when the user opens a comparison from chat.
        store = OfficeFiles(service.root)
        with closing(store.connect()) as db:
            rows = db.execute('''SELECT id, name, extension, size, created FROM files
                                 WHERE id NOT IN (SELECT file FROM file_trash)
                                 ORDER BY created DESC, rowid DESC''')
            files = [dict(row) for row in rows if row['extension'] in _DOCUMENTS]
        return JSONResponse({'files': files}, headers=_HEADERS)

    @app.post('/api/files/{file_id}/compare')
    def compare(file_id: ID, draft: Comparison):
        from superagent.integrations.document_diff import compare_documents

        store = OfficeFiles(service.root)
        _check_pair(store, file_id, draft.other_id)
        result = compare_documents(store, file_id, draft.other_id)
        return JSONResponse(result, headers=_HEADERS)

    @app.post('/api/files/{file_id}/compare/word')
    def export_word(file_id: ID, draft: Comparison):
        from superagent.integrations.word_redline import compare_redline

        store = OfficeFiles(service.root)
        _check_pair(store, file_id, draft.other_id)
        if not _word_slots.acquire(blocking=False):
            raise HTTPException(429, 'Сервер уже готовит документы Word. Попробуйте чуть позже.')
        try:
            with store.open(file_id) as (a, before), store.open(draft.other_id) as (b, after):
                if a['extension'] != 'docx' or b['extension'] != 'docx':
                    raise HTTPException(400, 'Для экспорта исправлений выберите два DOCX.')
                data = compare_redline(before, after)
            # A document may have been trashed while the comparison was running.
            _check_pair(store, file_id, draft.other_id)
        finally:
            _word_slots.release()
        return Response(data, media_type=MIME['docx'], headers={
            **_HEADERS, 'Content-Disposition': 'attachment; filename="comparison.docx"',
        })
