"""Private, versioned prompt templates. Substitution happens only in the browser."""
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from pydantic import Field, field_validator

from superagent.gateway.models import StrictModel


class Prompt(StrictModel):
    title: str = Field(min_length=1, max_length=100)
    command: str = Field(default='', max_length=50)
    category: str = Field(default='', max_length=50)
    text: str = Field(min_length=1, max_length=16000)
    pinned: bool = False

    @field_validator('title', 'text')
    @classmethod
    def clean(cls, value):
        if not value.strip():
            raise ValueError('Укажите название и текст промпта.')
        return value.strip()

    @field_validator('command')
    @classmethod
    def normalize(cls, value):
        key = value.strip().removeprefix('/').lower()
        if key and not re.fullmatch(r'[а-яёa-z0-9_-]+', key):
            raise ValueError('Для команды используйте буквы, цифры, дефис или подчёркивание.')
        return key


class PromptEdit(Prompt):
    version: int = Field(ge=1)


@contextmanager
def library(service):
    with closing(service.runner.conversation_memory().connect()) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS prompts(
            id TEXT PRIMARY KEY, command TEXT UNIQUE, version INTEGER NOT NULL)''')
        db.execute('''CREATE TABLE IF NOT EXISTS prompt_versions(
            id TEXT, version INTEGER, data TEXT NOT NULL, created TEXT NOT NULL, PRIMARY KEY(id, version))''')
        yield db


def unpack(row):
    return {'id': row['id'], 'version': row['version'], 'created': row['created'],
            **Prompt.model_validate_json(row['data']).model_dump()}


def check_version(db, key, version):
    row = db.execute('SELECT version FROM prompts WHERE id=?', (key,)).fetchone()
    if not row:
        raise HTTPException(404, 'Промпт не найден')
    if row[0] != version:
        raise HTTPException(409, 'Промпт изменился в другой вкладке. Откройте библиотеку заново.')


class Audience(StrictModel):
    version: int = Field(ge=1)
    group_ids: list[str] = Field(max_length=100)
    revision: str | None = Field(default=None, pattern=r'^[a-f0-9]{32}$')


def destinations(db, uid):
    return [dict(id=key, name=name) for key, name in db.execute('''
        SELECT g.id, g.name FROM user_groups g JOIN users u ON u.id=?
        WHERE u.disabled=0 AND (u.admin=1 OR EXISTS (
            SELECT 1 FROM user_group_members m WHERE m.user_id=u.id AND m.group_id=g.id))
        ORDER BY g.name_key''', (uid,))]


def published(db, uid, key=None):
    # Recheck both memberships even for a previously opened template.
    return db.execute('''
        SELECT DISTINCT p.id, p.version, p.revision, u.username, p.snapshot
        FROM user_group_members m JOIN prompt_audience a ON a.group_id=m.group_id
        JOIN shared_prompts p ON p.id=a.prompt_id JOIN users u ON p.owner=u.id
        WHERE m.user_id=? AND u.disabled=0 AND p.owner<>m.user_id
        AND (u.admin=1 OR EXISTS (SELECT 1 FROM user_group_members author
            WHERE author.user_id=u.id AND author.group_id=a.group_id))
        AND (? IS NULL OR p.id=?) ORDER BY u.username,p.id''', (uid, key, key))


def register_prompts(app, service, auth):
    @app.get('/api/prompt-sharing')
    def sharing(request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        if not auth:
            return dict(groups=[], owned={}, shared=[])
        uid = request.state.user['id']
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN')
            groups = destinations(db, uid)
            allowed = {g['id'] for g in groups}
            owned = {}
            for key, version, revision, group in db.execute('''
                    SELECT p.id,p.version,p.revision,a.group_id FROM shared_prompts p
                    LEFT JOIN prompt_audience a ON a.prompt_id=p.id WHERE p.owner=?''', (uid,)):
                grant = owned.setdefault(key, dict(version=version, revision=revision, group_ids=[]))
                if group in allowed:
                    grant['group_ids'].append(group)
            shared = [dict(id=key, version=version, revision=revision, author=author,
                           **Prompt.model_validate_json(data).model_dump())
                      for key, version, revision, author, data in published(db, uid)]
            return dict(groups=groups, owned=owned, shared=shared)

    @app.get('/api/prompt-sharing/{key}')
    def verify_access(key: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        if auth:
            with closing(auth.connect()) as db:
                row = published(db, request.state.user['id'], key).fetchone()
                if row:
                    return {'revision': row[2]}
        raise HTTPException(404, 'Доступ к промпту закрыт. Откройте библиотеку заново.')

    @app.put('/api/prompts/{key}/sharing')
    def publish(key: str, draft: Audience, request: Request):
        if not auth:
            raise HTTPException(403, 'Для публикации требуется учётная запись')
        uid = request.state.user['id']
        with library(service) as personal, closing(auth.connect()) as db, db:
            personal.execute('BEGIN IMMEDIATE')
            check_version(personal, key, draft.version)
            db.execute('BEGIN IMMEDIATE')
            current = db.execute('SELECT owner, revision FROM shared_prompts WHERE id=?', (key,)).fetchone()
            if current and current[0] != uid:
                raise HTTPException(404, 'Промпт не найден')
            if draft.revision != (current[1] if current else None):
                raise HTTPException(409, 'Доступ уже изменён. Откройте библиотеку заново.')
            selected = set(draft.group_ids)
            if selected - {g['id'] for g in destinations(db, uid)}:
                raise HTTPException(403, 'Выберите доступные группы')
            db.execute('DELETE FROM shared_prompts WHERE id=? AND owner=?', (key, uid))
            if not selected:
                return None
            data, = personal.execute('SELECT data FROM prompt_versions WHERE id=? AND version=?',
                                     (key, draft.version)).fetchone()
            snapshot = Prompt.model_validate_json(data).model_dump_json(exclude={'pinned'})
            revision = uuid4().hex
            db.execute('INSERT INTO shared_prompts VALUES(?,?,?,?,?)', (key, uid, draft.version, revision, snapshot))
            db.executemany('INSERT INTO prompt_audience VALUES(?,?)', ((key, group) for group in selected))
            return dict(version=draft.version, revision=revision, group_ids=sorted(selected))

    @app.get('/api/prompts')
    def prompts():
        with library(service) as db:
            return [unpack(r) for r in db.execute('''SELECT v.* FROM prompts p
                JOIN prompt_versions v USING(id,version) ORDER BY v.created DESC''')]

    @app.get('/api/prompts/{key}/versions')
    def versions(key: str):
        with library(service) as db:
            rows = db.execute('SELECT * FROM prompt_versions WHERE id=? ORDER BY version DESC', (key,))
            result = [unpack(row) for row in rows]
            if not result:
                raise HTTPException(404, 'Промпт не найден')
            return result

    def save(key, draft, previous):
        with library(service) as db:
            db.execute('BEGIN IMMEDIATE')
            if previous:
                check_version(db, key, previous)
            version = previous + 1
            if draft.command and db.execute('SELECT 1 FROM prompts WHERE command=? AND id<>?', (draft.command, key)).fetchone():
                raise HTTPException(409, 'Эта команда уже занята. Выберите другую.')
            db.execute('INSERT OR REPLACE INTO prompts VALUES(?,?,?)', (key, draft.command or None, version))
            db.execute('INSERT INTO prompt_versions VALUES(?,?,?,?)',
                       (key, version, draft.model_dump_json(exclude={'version'}), datetime.now(timezone.utc).isoformat()))
            return unpack(db.execute('SELECT * FROM prompt_versions WHERE id=? AND version=?', (key, version)).fetchone())

    @app.post('/api/prompts', status_code=201)
    def create(draft: Prompt):
        return save(uuid4().hex, draft, 0)

    @app.put('/api/prompts/{key}')
    def edit(key: str, draft: PromptEdit):
        return save(key, draft, draft.version)

    @app.delete('/api/prompts/{key}')
    def remove(key: str, version: int, request: Request):
        with library(service) as db:
            db.execute('BEGIN IMMEDIATE')
            check_version(db, key, version)
            if auth:
                with closing(auth.connect()) as shared, shared:
                    shared.execute('DELETE FROM shared_prompts WHERE id=? AND owner=?', (key, request.state.user['id']))
            db.execute('DELETE FROM prompt_versions WHERE id=?', (key,))
            db.execute('DELETE FROM prompts WHERE id=?', (key,))
        return {'ok': True}
