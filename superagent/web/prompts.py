"""Private, versioned prompt templates. Substitution happens only in the browser."""
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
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


def register_prompts(app, service):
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
    def remove(key: str, version: int):
        with library(service) as db:
            db.execute('BEGIN IMMEDIATE')
            check_version(db, key, version)
            db.execute('DELETE FROM prompt_versions WHERE id=?', (key,))
            db.execute('DELETE FROM prompts WHERE id=?', (key,))
        return {'ok': True}
