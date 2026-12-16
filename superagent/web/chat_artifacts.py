"""Editable copies of assistant text. Revisions never enter the model's transcript."""
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException, Query
from fastapi.responses import JSONResponse
from pydantic import Field, StringConstraints, field_validator

from superagent.core.artifact_formats import ArtifactKind
from superagent.gateway.models import StrictModel
from .dialog_history import SessionId
from .projects import ID


COLLECTION = '/api/conversations/{session_id}/artifacts'
ITEM = COLLECTION + '/{key}'
PositiveId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class Revision(StrictModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    content: str = Field(min_length=1, max_length=100_000)

    @field_validator('content')
    @classmethod
    def nonempty(cls, value):
        if not value.strip():
            raise ValueError('Добавьте содержимое артефакта.')
        return value  # Indentation and line breaks can be significant.


class Create(Revision):
    message_id: PositiveId
    kind: ArtifactKind
    block_index: int | None = Field(default=None, strict=True, ge=0, le=11)


class Edit(Revision):
    base_version: PositiveId


@contextmanager
def _store(service, *, write=False):
    # Auth selects a separate conversation database per user. Temporary and masked
    # calls never have a persisted assistant message to which a copy could attach.
    with closing(service.runner.conversation_memory().connect()) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS chat_artifacts(
            id TEXT PRIMARY KEY, session_id TEXT NOT NULL, message_id INTEGER NOT NULL,
            kind TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL, block_index INTEGER)''')
        db.execute('''CREATE INDEX IF NOT EXISTS artifact_source
            ON chat_artifacts(session_id, message_id)''')
        db.execute('''CREATE TABLE IF NOT EXISTS artifact_versions(
            id TEXT NOT NULL, version INTEGER NOT NULL, created TEXT NOT NULL,
            title TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY(id, version))''')
        # Memory connections do not enable foreign keys. Clean up from every
        # connection, including when the original message or conversation is purged.
        db.execute('''CREATE TRIGGER IF NOT EXISTS remove_answer_artifacts AFTER DELETE ON messages
            BEGIN DELETE FROM chat_artifacts WHERE session_id=OLD.session_id AND message_id=OLD.id; END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS remove_chat_artifacts AFTER DELETE ON sessions
            BEGIN DELETE FROM chat_artifacts WHERE session_id=OLD.id; END''')
        db.execute('''CREATE TRIGGER IF NOT EXISTS remove_artifact_versions AFTER DELETE ON chat_artifacts
            BEGIN DELETE FROM artifact_versions WHERE id=OLD.id; END''')
        db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield db


def _json(data, status=200):
    return JSONResponse(data, status_code=status, headers={'Cache-Control': 'private, no-store'})


def _detail(db, session_id, key, version=None):
    row = db.execute('''SELECT a.id, a.session_id, a.message_id, a.kind, a.created, a.block_index,
                               v.version, v.title, v.content, v.created AS updated
        FROM chat_artifacts a JOIN artifact_versions v ON v.id=a.id
        WHERE a.session_id=? AND a.id=? AND v.version=coalesce(?, a.version)''',
        (session_id, key, version)).fetchone()
    if not row:
        raise HTTPException(404, 'Артефакт или его версия не найдены в этом диалоге.')
    versions = db.execute('''SELECT version, title, created FROM artifact_versions
                             WHERE id=? ORDER BY version DESC''', (key,))
    return {**row, 'versions': [dict(v) for v in versions]}


def _check_version(db, session_id, key, base_version):
    row = db.execute('SELECT version FROM chat_artifacts WHERE session_id=? AND id=?',
                     (session_id, key)).fetchone()
    if not row:
        raise HTTPException(404, 'Артефакт не найден в этом диалоге.')
    if row['version'] != base_version:
        raise HTTPException(409, 'Артефакт изменён в другой вкладке. Откройте последнюю версию.')


def _save(db, key, version, created, draft):
    db.execute('INSERT INTO artifact_versions(id,version,created,title,content) VALUES(?,?,?,?,?)',
               (key, version, created, draft.title, draft.content))


def register_chat_artifacts(app, service):
    @app.get(COLLECTION)
    def artifacts(session_id: SessionId):
        with _store(service) as db:
            rows = db.execute('''SELECT a.*, v.title, v.created AS updated
                FROM chat_artifacts a JOIN artifact_versions v ON v.id=a.id AND v.version=a.version
                WHERE a.session_id=? ORDER BY v.created DESC, a.rowid DESC''', (session_id,))
            return _json([dict(row) for row in rows])

    @app.post(COLLECTION, status_code=201)
    def create_artifact(session_id: SessionId, draft: Create):
        with _store(service, write=True) as db:
            row = db.execute('''SELECT m.payload FROM messages m JOIN sessions s ON s.id=m.session_id
                WHERE s.id=? AND s.agent='__conversation__' AND m.id=?''',
                (session_id, draft.message_id)).fetchone()
            answer = json.loads(row['payload']) if row else {}
            if (answer.get('role') != 'assistant' or answer.get('tool_calls') or
                    not isinstance(answer.get('content'), str) or not answer['content'].strip()):
                raise HTTPException(404, 'Ответ в этом диалоге не найден.')
            key, created = uuid4().hex, datetime.now(timezone.utc).isoformat()
            db.execute('''INSERT INTO chat_artifacts(id,session_id,message_id,kind,version,created,block_index)
                          VALUES(?,?,?,?,1,?,?)''', (key, session_id, draft.message_id, draft.kind, created, draft.block_index))
            _save(db, key, 1, created, draft)
            return _json(_detail(db, session_id, key), 201)

    @app.get(ITEM)
    def artifact(session_id: SessionId, key: ID, version: int | None = Query(None, ge=1, le=2**63 - 1)):
        with _store(service) as db:
            return _json(_detail(db, session_id, key, version))

    @app.put(ITEM)
    def revise_artifact(session_id: SessionId, key: ID, draft: Edit):
        with _store(service, write=True) as db:
            _check_version(db, session_id, key, draft.base_version)
            changed = db.execute('''UPDATE chat_artifacts SET version=version+1 WHERE id=? AND NOT EXISTS (
                SELECT 1 FROM artifact_versions WHERE id=? AND version=? AND title=? AND content=?)''',
                (key, key, draft.base_version, draft.title, draft.content))
            if changed.rowcount:
                _save(db, key, draft.base_version + 1, datetime.now(timezone.utc).isoformat(), draft)
            return _json(_detail(db, session_id, key))

    @app.delete(ITEM, status_code=204)
    def delete_artifact(session_id: SessionId, key: ID, base_version: int = Query(ge=1, le=2**63 - 1)):
        with _store(service, write=True) as db:
            _check_version(db, session_id, key, base_version)
            db.execute('DELETE FROM chat_artifacts WHERE id=?', (key,))
