"""Private, immutable document versions linked by the source of each saved file."""

from collections import defaultdict
from contextlib import closing
import re

from fastapi import HTTPException
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from superagent.gateway.models import StrictModel
from superagent.integrations.image_files import IMAGE_MIME
from superagent.integrations.office_files import MIME, OfficeFiles
from superagent.integrations.result_preview import revise_copy, revise_selections
from superagent.integrations.word_editor import MAX_PARAGRAPH
from .projects import ID

_MANUAL = 'manual_revision:'
_DOCUMENTS = MIME.keys() - IMAGE_MIME.keys()
_HEADERS = {'Cache-Control': 'private, no-store'}


class EditorSelection(StrictModel):
    path: str = Field(max_length=100, pattern=r'^(paragraph/[1-9]\d*|table/[1-9]\d*/[1-9]\d*/[1-9]\d*(/paragraph/[1-9]\d*)?)$')
    start: int = Field(strict=True, ge=0, lt=MAX_PARAGRAPH)
    old: str = Field(min_length=1, max_length=MAX_PARAGRAPH)
    new: str = Field(max_length=MAX_PARAGRAPH, pattern=r'^[^\x00-\x08\x0B-\x1F\uFFFE\uFFFF]*$')


class EditorBatch(StrictModel):
    edits: list[EditorSelection] = Field(min_length=1)


def version_source(source):
    """Agent edits carry a bare parent ID. Other source tags are not file IDs."""
    source = source or ''
    manual = source.startswith(_MANUAL)
    parent = source.removeprefix(_MANUAL)
    return (parent, manual) if re.fullmatch('[a-f0-9]{32}', parent) else (None, False)


def _entry(row):
    parent, manual = version_source(row['source'])
    return dict(id=row['id'], name=row['name'], extension=row['extension'], size=row['size'],
                created=row['created'], original=parent, manual=manual)


def _versions(store, file_id):
    # One snapshot of the owner's catalogue (at most 500 files). Do not use
    # OfficeFiles.list(), which only returns the 100 most recent live entries.
    with closing(store.connect()) as db:
        rows = list(db.execute('''SELECT f.id, name, extension, size, created, source, t.trashed
            FROM files f LEFT JOIN file_trash t ON t.file=f.id
            ORDER BY f.created DESC, f.rowid DESC'''))
    documents = {row['id']: row for row in rows if row['extension'] in _DOCUMENTS}
    links = defaultdict(set)
    for key, row in documents.items():
        parent, _ = version_source(row['source'])
        if parent in documents and parent != key:
            links[parent].add(key)
            links[key].add(parent)

    # A removed intermediate revision must not orphan its surviving branches.
    family = {file_id}
    pending = [file_id]
    while pending:
        for key in links[pending.pop()] - family:
            family.add(key)
            pending.append(key)

    visible = {}
    for key, row in documents.items():
        if key not in family or row['trashed'] is not None:
            continue
        try:
            store._path(row)
        except ValueError:
            continue
        visible[key] = _entry(row)
    if file_id not in visible:
        raise HTTPException(404, 'Документ недоступен')
    for item in visible.values():
        if item['original'] not in visible or item['original'] == item['id']:
            item['original'] = None
    return list(visible.values())


def _require_source(store, file_id):
    try:
        store.path(file_id)
    except ValueError:
        raise HTTPException(404, 'Документ недоступен') from None


def _save(store, file_id, data):
    # Recheck access after generating the redline, before publishing a copy.
    _require_source(store, file_id)
    stem = store.info(file_id)['name'].rsplit('.', 1)[0].removesuffix(' — правка')
    suffix = ' — правка.docx'
    name = stem[:180 - len(suffix)].rstrip() + suffix
    # Persist authorship and lineage in the same transaction as the file.
    row = store.save(name, data, source=_MANUAL + file_id)
    return {**_entry(row), 'url': row['url']}


def register_file_versions(app, service, edit_type):
    @app.get('/api/files/{file_id}/versions')
    def file_versions(file_id: ID):
        entries = _versions(OfficeFiles(service.root), file_id)
        return JSONResponse({'versions': entries}, headers=_HEADERS)

    @app.post('/api/files/{file_id}/versions', status_code=201)
    def save_version(file_id: ID, edit: edit_type):
        store = OfficeFiles(service.root)
        _require_source(store, file_id)
        data = revise_copy(store, file_id, edit.path, edit.old, edit.new)
        file = _save(store, file_id, data)
        return JSONResponse({'file': file}, status_code=201, headers=_HEADERS)

    @app.post('/api/files/{file_id}/editor/versions', status_code=201)
    def save_editor_version(file_id: ID, batch: EditorBatch):
        store = OfficeFiles(service.root)
        _require_source(store, file_id)
        data = revise_selections(store, file_id, batch.edits)
        file = _save(store, file_id, data)
        return JSONResponse({'file': file}, status_code=201, headers=_HEADERS)

    @app.post('/api/files/{file_id}/editor/download')
    def download_editor_version(file_id: ID, batch: EditorBatch):
        store = OfficeFiles(service.root)
        _require_source(store, file_id)
        data = revise_selections(store, file_id, batch.edits)
        _require_source(store, file_id)
        return Response(data, media_type=MIME['docx'], headers={
            **_HEADERS, 'Content-Disposition': 'attachment; filename="revision.docx"',
        })
