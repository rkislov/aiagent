"""One private catalogue over immutable uploads, run outputs and generated images."""
from contextlib import closing
from datetime import datetime
import json
import re
import time

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from superagent.core.dialog_search import dialog_databases, dialog_result, dialog_text
from superagent.core.operations import readonly
from superagent.gateway.models import StrictModel
from superagent.integrations import folder_index, folder_review_queue
from superagent.integrations.office_files import OfficeFiles
from superagent.integrations.smart_folders import SmartFolders
from .file_versions import version_source
from .projects import ID, database, shared_projects


class Change(StrictModel):
    trashed: bool


def _images(root):
    directory = root / 'data/images'
    if directory.resolve() != directory or not directory.is_dir():
        return
    for path in directory.glob('*.png'):
        if path.is_symlink() or not re.fullmatch('[a-f0-9]{32}', path.stem) or not path.is_file():
            continue
        stat = path.stat()
        yield dict(id=path.stem, name='image-'+path.stem[:8]+'.png', extension='png',
                   created=stat.st_mtime, size=stat.st_size, generated=True, source='image_generate')


def _move(root, key, trash):
    store = SmartFolders(root).store
    with closing(store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute('SELECT 1 FROM files WHERE id=?', (key,)).fetchone():
            if not any(image['id'] == key for image in _images(root)):
                raise HTTPException(404, 'Файл не найден')
        prior = db.execute('SELECT folders FROM file_trash WHERE file=?', (key,)).fetchone()
        if bool(prior) == trash:
            return
        if trash:
            folders = [r[0] for r in db.execute('SELECT folder FROM smart_folder_files WHERE file=?', (key,))]
            for folder in folders:
                folder_review_queue.cancel_pending(db, folder, key)
                folder_index.remove(db, folder, key)
            db.execute('DELETE FROM smart_folder_files WHERE file=?', (key,))
            db.execute('INSERT INTO file_trash VALUES (?,?,?)', (key, time.time(), json.dumps(folders)))
        else:
            db.execute('DELETE FROM file_trash WHERE file=?', (key,))
            # Rebuild the index under current grants. Restoring is not a new review event.
            for folder in json.loads(prior['folders']):
                if db.execute('SELECT 1 FROM smart_folders WHERE id=?', (folder,)).fetchone():
                    db.execute('INSERT INTO smart_folder_files VALUES (?,?)', (folder, key))
                    folder_index.enqueue(db, folder, key)


def _dialogs(service, store):
    """Incrementally discover attachments in chats predating run_inputs. Never cache message text."""
    dialogs = {}
    marker = 'Прикреплённые файлы (для чтения используй office_read):'
    with closing(store.connect()) as index, index:
        index.execute('CREATE TABLE IF NOT EXISTS library_cursor(path TEXT PRIMARY KEY, last INTEGER NOT NULL)')
        index.execute('''CREATE TABLE IF NOT EXISTS library_attachments(
            file TEXT, owner TEXT, session TEXT, PRIMARY KEY(file,owner,session))''')
        for path, owners in dialog_databases(service.root, service.registry).items():
            reader = readonly(path)
            if not reader:
                continue
            with reader as db:
                tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'messages','sessions'} <= tables:
                    continue
                archives = dict(db.execute('SELECT session_id,archived_at FROM session_archive')) if 'session_archive' in tables else {}
                for sid, owner, title, created in db.execute('SELECT id,agent,title,created FROM sessions'):
                    if owner in owners:
                        dialogs[owner, sid] = dict(dialog_result(sid, owner, title, created), id=sid,
                                                   archived_at=archives.get(sid))
                name = str(path.relative_to(service.root))
                cursor = index.execute('SELECT last FROM library_cursor WHERE path=?', (name,)).fetchone()
                last = cursor[0] if cursor else 0
                end = db.execute('SELECT max(id) FROM messages').fetchone()[0] or 0
                if end <= last:
                    continue
                links = set()
                for sid, owner, raw in db.execute('''SELECT s.id,s.agent,m.payload FROM messages m
                        JOIN sessions s ON s.id=m.session_id WHERE m.id>? AND m.id<=?
                        AND instr(m.payload,?)>0''', (last, end, marker)):
                    if owner not in owners or json.loads(raw).get('role') != 'user':
                        continue
                    try:
                        entries = json.loads(dialog_text(raw).rsplit(marker, 1)[-1])
                    except (ValueError, RecursionError):
                        continue
                    if isinstance(entries, list):
                        for item in entries:
                            if isinstance(item, dict) and re.fullmatch('[a-f0-9]{32}', str(item.get('file_id',''))):
                                links.add((item['file_id'], owner, sid))
                index.executemany('INSERT OR IGNORE INTO library_attachments VALUES (?,?,?)', links)
                index.execute('INSERT OR REPLACE INTO library_cursor VALUES (?,?)', (name,end))
        attachments = list(index.execute('SELECT file,owner,session FROM library_attachments'))
    return dialogs, attachments


def _catalog(service, username):
    store = SmartFolders(service.root).store
    with closing(store.connect()) as db:
        db.execute('BEGIN')
        folders = dict(db.execute('SELECT id,name FROM smart_folders'))
        rows = [dict(row) for row in db.execute('SELECT id,name,extension,size,sha256,created,source FROM files')]
        deleted = {key: (date, json.loads(ids)) for key,date,ids in db.execute('SELECT * FROM file_trash')}
        members = list(db.execute('SELECT folder,file FROM smart_folder_files'))
        reviews = dict(db.execute('SELECT id,file FROM folder_review_jobs'))
    items = {}
    for row in [*rows, *_images(service.root)]:
        key = row['id']
        source = row.pop('source') or ''
        date, previous = deleted.get(key, (None, []))
        sample = source.startswith('template_sample:')
        parent, manual = version_source(source)
        result = bool(parent or source.startswith('folder_review:') or source in ('image_generate','legal_practice_report'))
        items[key] = dict(row, trashed=date, author='Шаблон' if sample else 'Агент' if result and not manual else username,
                          result=result, manual=manual, original=parent, folders=set(previous), dialogs={}, projects={}, runs=[])
    for folder, key in members:
        if key in items:
            items[key]['folders'].add(folder)
    dialogs, attachments = _dialogs(service, store)
    with database(service) as db:
        projects = {key:json.loads(data) for key,data in db.execute('SELECT id,data FROM projects')}
        projects.update(shared_projects(service))
        linked = dict(db.execute('SELECT session_id,project_id FROM project_chats'))

    def connect(item, owner, sid):
        chat = dialogs.get((owner,sid))
        if chat:
            item['dialogs'][owner,sid] = chat
            if owner == '__conversation__' and linked.get(sid) in projects:
                project = linked[sid]
                item['projects'][project] = projects[project]['title']

    for key, owner, sid in attachments:
        if key in items:
            connect(items[key], owner, sid)
    with closing(service.operations.connect()) as db:
        for run, agent, shared, sid, title, started, status, outputs, inputs in db.execute('''
                SELECT r.id,r.agent,r.conversation,r.session_id,r.title,r.started,r.status,r.files,i.files
                FROM runs r LEFT JOIN run_inputs i ON i.run_id=r.id
                WHERE r.files!='[]' OR i.run_id IS NOT NULL OR r.source='folder_review'
                ORDER BY r.started DESC'''):
            generated = {file['id'] for file in json.loads(outputs)}
            used = set(json.loads(inputs or '[]'))
            if run in reviews:
                used.add(reviews[run])
            for key in (generated | used) & items.keys():
                item = items[key]
                connect(item, '__conversation__' if shared else agent, sid)
                item['runs'].append(dict(id=run, title=title, started=started, status=status, agent=agent))
                # Older runs also list existing files returned by read tools.
                if (key in generated and key not in used and 'result_author' not in item
                        and item['created'] >= datetime.fromisoformat(started).timestamp()):
                    item.update(result=True, result_author=agent)
    for item in items.values():
        agent = item.pop('result_author', None)
        if agent and not item['manual']:
            item['author'] = 'Модель' if agent == 'plain_chat' else agent
        for key, project in projects.items():
            if item['folders'].intersection(project.get('folders', [])):
                item['projects'][key] = project['title']
        item['folders'] = [folders[key] for key in sorted(item['folders']) if key in folders]
        item['dialogs'] = list(item['dialogs'].values())
        item['projects'] = [dict(id=key,title=name) for key,name in item['projects'].items()]
    return sorted(items.values(), key=lambda row: row['trashed'] or row['created'], reverse=True)


def register_file_library(app, service):
    @app.get('/api/file-library/fingerprints')
    def fingerprints():
        return JSONResponse(OfficeFiles(service.root).fingerprints(), headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/file-library')
    def library(request: Request):
        user = getattr(request.state, 'user', None) or {}
        return JSONResponse(_catalog(service, user.get('username') or 'Вы'), headers={'Cache-Control':'private, no-store'})

    @app.put('/api/file-library/{file_id}', status_code=204)
    def change(file_id: ID, draft: Change):
        _move(service.root, file_id, draft.trashed)
        service.audit.record(agent='', kind='file_trash' if draft.trashed else 'file_restore',
                             status='ok', output={'file_id':file_id})
