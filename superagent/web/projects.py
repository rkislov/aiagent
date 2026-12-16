"""Personal projects. Only references to folders and conversations live here."""
import sqlite3
from contextlib import contextmanager, closing
from typing import Annotated
from uuid import uuid4

from fastapi import HTTPException
from pydantic import Field, field_validator

from superagent.gateway.models import NAME, StrictModel
from superagent.integrations.smart_folders import SmartFolders

ID = Annotated[str, Field(pattern=r'^[a-f0-9]{32}$')]


class Project(StrictModel):
    title: str = Field(min_length=1, max_length=100)
    instructions: str = Field(default='', max_length=12000)
    agent: str | None = Field(default=None, pattern=NAME)
    folders: list[ID] = Field(default_factory=list, max_length=10)

    @field_validator('title')
    @classmethod
    def clean(cls, title):
        if not title.strip():
            raise ValueError('Укажите название проекта')
        return title.strip()


class ProjectUpdate(Project):
    revision: ID


@contextmanager
def database(service):
    with closing(service.runner.conversation_memory().connect()) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, revision TEXT NOT NULL, data TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS project_chats(
            session_id TEXT PRIMARY KEY, project_id TEXT NOT NULL, agent TEXT)''')
        db.execute('CREATE INDEX IF NOT EXISTS by_project ON project_chats(project_id)')
        yield db


def unpack(row):
    return {'id': row['id'], 'revision': row['revision'], **Project.model_validate_json(row['data']).model_dump()}


def lookup(db, project_id, revision):
    row = db.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Проект не найден в вашем пространстве')
    if row['revision'] != revision:
        raise HTTPException(409, 'Настройки проекта изменились. Откройте его заново.')
    return unpack(row)


def shared_projects(service, key=None):
    team = service.registry.team
    if not team:
        return {}
    return {k:dict(**row, folders=[], agent=None, dialogs=[]) for k,row in team.visible('projects',key).items()}


def available_project(service, db, key):
    row = db.execute('SELECT * FROM projects WHERE id=?', (key,)).fetchone()
    return unpack(row) if row else shared_projects(service,key).get(key)


def current_project(service, session_id):
    with database(service) as db:
        row = db.execute('SELECT project_id,agent FROM project_chats WHERE session_id=?', (session_id,)).fetchone()
        if row:
            project = available_project(service,db,row['project_id'])
            if project:
                return {**project,'current_agent':row['agent']}


def source_project_id(service, session_id, agent):
    """Resolve the policy from the stored source, even if a shared project is no longer visible."""
    if agent:
        # Agent histories live in separate databases and can reuse a conversation ID.
        return None
    with database(service) as db:
        row = db.execute('SELECT project_id FROM project_chats WHERE session_id=?', (session_id,)).fetchone()
        return row[0] if row else None


def bind_project(service, draft):
    """Called under the chat admission lock. Never reassign an existing conversation implicitly."""
    with database(service) as db:
        db.execute('BEGIN IMMEDIATE')
        link = db.execute('SELECT project_id FROM project_chats WHERE session_id=?', (draft.session_id,)).fetchone()
        # A fork must not implicitly enable every configured source on its first API turn.
        if draft.connections is None and db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dialog_branches'").fetchone():
            if db.execute('SELECT 1 FROM dialog_branches WHERE child=?', (draft.session_id,)).fetchone():
                draft.connections = []
        if link and not draft.project_id and not available_project(service,db,link[0]):
            from superagent.core.model_policy import current
            if current(service.config, link[0]) != current(service.config):
                raise HTTPException(403, 'Проект недоступен. Его правила по-прежнему защищают переписку.')
            # Only the recipient's own transcript remains after revocation.
            db.execute('DELETE FROM project_chats WHERE session_id=?', (draft.session_id,))
            link = None
        if link and link[0] != draft.project_id:
            raise HTTPException(409, 'Диалог принадлежит другому проекту. Откройте его заново.')
        if not draft.project_id:
            return None
        project = available_project(service,db,draft.project_id)
        if not project:
            raise HTTPException(404, 'Проект недоступен. Обновите список.')
        if project['revision'] != draft.project_revision:
            raise HTTPException(409, 'Настройки проекта изменились. Откройте его заново.')
        if not link and db.execute('SELECT 1 FROM sessions WHERE id=?', (draft.session_id,)).fetchone():
            raise HTTPException(409, 'Начните новый диалог в проекте.')
        if draft.smart_folders is None:
            draft.smart_folders = project['folders']
            # Never reconnect a folder the user switched off in this conversation.
            if link and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dialog_folders'").fetchone():
                import json
                previous = db.execute('SELECT folders FROM dialog_folders WHERE id=?', (draft.session_id,)).fetchone()
                if previous:
                    draft.smart_folders = [key for key in json.loads(previous[0]) if key in project['folders']]
            SmartFolders(service.root).select(draft.smart_folders)
        if set(draft.smart_folders) - set(project['folders']):
            raise HTTPException(400, 'Сначала добавьте папку в настройки проекта.')
        db.execute('INSERT OR REPLACE INTO project_chats VALUES(?,?,?)',
                   (draft.session_id, draft.project_id, draft.agent))
        return project


def register_projects(app, service, streams_lock, active):
    def validate(draft):
        if draft.agent:
            service.registry.scan()
            service.registry.build(draft.agent)
        SmartFolders(service.root).select(draft.folders)
        return Project.model_validate(draft.model_dump(exclude={'revision'}))

    @app.get('/api/projects')
    def projects():
        with database(service) as db:
            items = {r['id']: {**unpack(r), 'dialogs': []} for r in db.execute('SELECT * FROM projects ORDER BY rowid DESC')}
            items.update(shared_projects(service))
            for r in db.execute('''SELECT c.project_id, s.id, s.title, s.created, a.archived_at
                    FROM project_chats c JOIN sessions s ON s.id=c.session_id
                    LEFT JOIN session_archive a ON a.session_id=s.id ORDER BY s.created DESC'''):
                if r['project_id'] not in items:
                    continue
                items[r['project_id']]['dialogs'].append({**dict(r), 'scope': 'conversation'})
            return list(items.values())

    @app.post('/api/projects', status_code=201)
    def create(draft: Project):
        project = validate(draft)
        key, rev = uuid4().hex, uuid4().hex
        with database(service) as db:
            db.execute('INSERT INTO projects VALUES(?,?,?)', (key, rev, project.model_dump_json()))
        return {'id': key, 'revision': rev, **project.model_dump()}

    @app.put('/api/projects/{key}')
    def edit(key: ID, draft: ProjectUpdate):
        project = validate(draft)
        with database(service) as db:
            db.execute('BEGIN IMMEDIATE')
            lookup(db, key, draft.revision)
            rev = uuid4().hex
            db.execute('UPDATE projects SET data=?,revision=? WHERE id=?', (project.model_dump_json(), rev, key))
        return {'id': key, 'revision': rev, **project.model_dump()}

    @app.delete('/api/projects/{key}')
    def remove(key: ID, revision: ID):
        with streams_lock, database(service) as db:
            db.execute('BEGIN IMMEDIATE')
            lookup(db, key, revision)
            for row in db.execute('SELECT session_id FROM project_chats WHERE project_id=?', (key,)):
                if (service.root, '__conversation__', row[0]) in active:
                    raise HTTPException(409, 'Дождитесь завершения запущенных заданий проекта.')
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dialog_folders'").fetchone():
                db.execute('DELETE FROM dialog_folders WHERE id IN (SELECT session_id FROM project_chats WHERE project_id=?)', (key,))
            db.execute('DELETE FROM project_chats WHERE project_id=?', (key,))
            if service.registry.team:
                service.registry.team.remove('projects',key)
            db.execute('DELETE FROM projects WHERE id=?', (key,))
        return {'ok': True}
