"""Text-only conversation forks in the caller's workspace."""
from contextlib import closing
from datetime import datetime, timezone
import json
from typing import Annotated

from fastapi import HTTPException
from pydantic import Field, StringConstraints

from superagent.core.semantic_dialogs import conversation_text
from .dialog_history import Source, _source
from .projects import ID, database

SHARED = '__conversation__'


class Fork(Source):
    new_session_id: ID
    message_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


def _tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS dialog_branches(
        child TEXT PRIMARY KEY, parent TEXT NOT NULL, owner TEXT NOT NULL,
        anchor INTEGER NOT NULL, boundary INTEGER NOT NULL, parent_title TEXT NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS branch_source ON dialog_branches(parent,owner)')


def relationships(service, session_id, owner=SHARED):
    with database(service) as db:
        _tables(db)
        row = db.execute('SELECT * FROM dialog_branches WHERE child=?', (session_id,)).fetchone() if owner == SHARED else None
        children = [dict(r) for r in db.execute('''SELECT s.id,s.title,a.archived_at
            FROM dialog_branches b JOIN sessions s ON s.id=b.child
            LEFT JOIN session_archive a ON a.session_id=b.child
            WHERE b.parent=? AND b.owner=? ORDER BY s.created DESC''', (session_id, owner))]
    if not children and not row:
        return {}
    parent = None
    if row:
        archived_at = None
        try:
            memory, _ = _source(service, Source(session_id=row['parent'],
                                               agent=None if row['owner'] == SHARED else row['owner']))
            with closing(memory.connect()) as origin:
                archive = origin.execute('SELECT archived_at FROM session_archive WHERE session_id=?',
                                         (row['parent'],)).fetchone()
                archived_at = archive[0] if archive else None
        except HTTPException as error:
            if error.status_code != 404:
                raise
            return {'branches': {'parent': None, 'children': children}} if children else {}
        parent = {'archived_at': archived_at, 'id': row['parent'], 'title': row['parent_title'], 'scope': 'conversation' if row['owner']==SHARED else 'agent',
                  'agent': row['owner'], 'boundary': row['boundary']}
    return {'branches': {'parent': parent, 'children': children}}


def _visible(payload):
    value = json.loads(payload)
    role = value.get('role')
    if role not in ('assistant', 'user') or value.get('tool_calls'):
        return None
    if role == 'user':
        # Drop the machine-added file inventory and all image bytes.
        text = conversation_text(payload)
        if not text and isinstance(value.get('content'), list):
            text = '[Вложение осталось в исходном диалоге]'
        if text:
            return {'role': role, 'content': text, '_connections': []}
    elif isinstance(value.get('content'), str) and value['content'].strip():
        return {'role': role, 'content': value['content'],
                **{k: value[k] for k in ('_speaker','_model') if isinstance(value.get(k), str)}}
    return None


def _copy(service, draft, source, title):
    key, owner = draft.new_session_id, draft.agent or SHARED
    created = datetime.now(timezone.utc).isoformat()
    with database(service) as db, closing(source.connect()) as origin:
        _tables(db)
        db.execute('BEGIN IMMEDIATE')
        existing = db.execute('SELECT title,created FROM sessions WHERE id=?', (key,)).fetchone()
        if existing:
            same = db.execute('''SELECT 1 FROM dialog_branches WHERE child=? AND parent=? AND owner=? AND anchor=?''',
                              (key, draft.session_id, owner, draft.message_id)).fetchone()
            if same and existing['title'] == draft.title:
                return {'scope':'conversation', 'id':key, **dict(existing)}
            raise HTTPException(409, 'Такой диалог уже существует')
        if db.execute('SELECT 1 FROM project_chats WHERE session_id=?', (key,)).fetchone():
            raise HTTPException(409, 'Этот диалог уже связан с проектом')
        if not origin.execute('SELECT 1 FROM messages WHERE session_id=? AND id=?',
                              (draft.session_id, draft.message_id)).fetchone():
            raise HTTPException(404, 'Сообщение для ветвления не найдено')
        db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (key, SHARED, draft.title, created))
        rows = origin.execute('''SELECT m.id,m.payload FROM messages m JOIN sessions s ON s.id=m.session_id
            WHERE s.id=? AND s.agent=? AND m.id<=? ORDER BY m.id''', (draft.session_id, owner, draft.message_id))
        boundary = None
        for message_id, payload in rows:
            item = _visible(payload)
            if item is None:
                continue
            if draft.agent and item['role']=='assistant':
                item['_speaker'] = draft.agent
            copied = db.execute('INSERT INTO messages(session_id,payload) VALUES(?,?)',
                                (key, json.dumps(item, ensure_ascii=False))).lastrowid
            if message_id == draft.message_id:
                boundary = copied
        if boundary is None:
            raise HTTPException(404, 'Сообщение для ветвления не найдено')
        db.execute('INSERT INTO dialog_branches VALUES(?,?,?,?,?,?)',
                   (key, draft.session_id, owner, draft.message_id, boundary, title))
        # Keep project membership without reattaching folders, an agent or any grants.
        if not draft.agent:
            db.execute('''INSERT INTO project_chats(session_id,project_id,agent)
                SELECT ?,project_id,NULL FROM project_chats WHERE session_id=?''', (key, draft.session_id))
        db.execute('CREATE TABLE IF NOT EXISTS dialog_memory(id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)')
        db.execute('INSERT INTO dialog_memory VALUES(?,0)', (key,))
        db.execute('CREATE TABLE IF NOT EXISTS dialog_folders(id TEXT PRIMARY KEY, folders TEXT NOT NULL)')
        db.execute("INSERT INTO dialog_folders VALUES(?, '[]')", (key,))
    return {'scope':'conversation', 'id':key, 'title':draft.title, 'created':created}


def _answers(db, key, owner, first):
    rows = db.execute('''SELECT m.id,m.payload FROM messages m JOIN sessions s ON s.id=m.session_id
        WHERE s.id=? AND s.agent=? AND m.id>=? AND json_extract(m.payload,'$.role')='assistant'
        ORDER BY m.id''', (key, owner, first))
    return [{'id': mid, 'text': item['content']} for mid, raw in rows if (item := _visible(raw))]


def register_branches(app, service, streams_lock, active):
    @app.post('/api/dialog-history/fork', status_code=201)
    def fork(draft: Fork):
        source, meta = _source(service, draft)
        with streams_lock:
            if ((service.root, draft.agent or SHARED, draft.session_id) in active or
                    (service.root, SHARED, draft.new_session_id) in active):
                raise HTTPException(409, 'Дождитесь завершения задания в этом диалоге.')
        return _copy(service, draft, source, meta['title'])

    @app.get('/api/conversations/{child}/compare')
    def compare(child: ID):
        with database(service) as db:
            _tables(db)
            link = db.execute('SELECT * FROM dialog_branches WHERE child=?', (child,)).fetchone()
            if not link:
                raise HTTPException(404, 'Ветка диалога не найдена')
            source, _ = _source(service, Source(session_id=link['parent'],
                                               agent=None if link['owner']==SHARED else link['owner']))
            with closing(source.connect()) as origin:
                left = _answers(origin, link['parent'], link['owner'], link['anchor'])
            right = _answers(db, child, SHARED, link['boundary']+1)
            return {'original': left, 'branch': right}
