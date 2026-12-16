"""Shared definitions only. Credentials, code and memory never leave a tenant."""
from contextlib import closing, contextmanager
import json
import sqlite3
from uuid import uuid4

from pydantic import BaseModel

from .gateway.models import Agent
from .integrations.catalog import BUILTINS


class AudienceDraft(BaseModel):
    group_ids: list[str] | None = None


class PublicationDraft(AudienceDraft):
    name: str
    expected: int | None = None


class SharedAgents:
    def __init__(self, root):
        self.path = root / 'data/shared-agents.db'
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('''CREATE TABLE IF NOT EXISTS agents(
                id TEXT PRIMARY KEY, owner TEXT, name TEXT, definition TEXT, group_ids TEXT,
                UNIQUE(owner,name))''')
            if 'group_ids' not in {row[1] for row in db.execute('PRAGMA table_info(agents)')}:
                db.execute('ALTER TABLE agents ADD COLUMN group_ids TEXT')
            if 'version' not in {row[1] for row in db.execute('PRAGMA table_info(agents)')}:
                db.execute('ALTER TABLE agents ADD COLUMN version INTEGER')
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            yield db

    @staticmethod
    def _visible(groups, memberships):
        return groups is None or bool(memberships.intersection(groups))

    def list(self, memberships=frozenset(), *, actor=None, admin=False):
        with self.connect() as db:
            rows = db.execute('SELECT id,owner,name,definition,group_ids,version FROM agents ORDER BY name,id').fetchall()
        catalog = []
        for id_, owner, name, value, audience, version in rows:
            groups = json.loads(audience) if audience is not None else None
            can_use = self._visible(groups, memberships)
            can_manage = admin or owner == actor
            if can_use or can_manage:
                catalog.append({
                    'id': id_, 'version': version, 'original_name': name, 'agent': self.agent(id_, value).model_dump(),
                    'can_use': can_use, 'can_manage': can_manage, 'is_owner': owner == actor,
                    'group_ids': groups if can_manage else None,
                    'restricted': groups is not None,
                })
        return catalog

    def agent(self, id_, value):
        agent = Agent.model_validate_json(value)
        agent.name = id_
        agent.memory.path = 'data/shared/' + id_ + '.db'
        agent.mcp_tools = []
        return agent

    def get(self, id_, memberships=frozenset()):
        return self.versioned(id_, memberships)[0]

    def versioned(self, id_, memberships=frozenset()):
        with self.connect() as db:
            row = db.execute('SELECT definition,group_ids,version FROM agents WHERE id=?', (id_,)).fetchone()
        if not row or not self._visible(json.loads(row[1]) if row[1] is not None else None, memberships):
            raise ValueError('Общий агент больше недоступен')
        return self.agent(id_, row[0]), row[2]

    def scope(self, memberships):
        return ScopedSharedAgents(self, memberships)

    def publish(self, owner, agent, group_ids=None, *, keep_audience=False, version=None):
        if agent.name.startswith('shared_'):
            raise ValueError('Создайте личного агента для публикации')
        if agent.subagents:
            raise ValueError('Перед публикацией отключите личных помощников')
        if agent.guides:
            raise ValueError('Перед публикацией отключите личные навыки Markdown.')
        if set(agent.skills) - BUILTINS.keys():
            raise ValueError('Общий агент может использовать встроенные навыки. Пользовательский Python-код не публикуется.')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT id,group_ids FROM agents WHERE owner=? AND name=?', (owner, agent.name)).fetchone()
            if not row and db.execute('SELECT count(*) FROM agents').fetchone()[0] >= 200:
                raise ValueError('Каталог общих агентов заполнен')
            id_ = row[0] if row else 'shared_' + uuid4().hex[:24]
            audience = row[1] if row and keep_audience else self._encoded_groups(group_ids)
            public = agent.model_copy(update={'mcp_tools': []})
            db.execute('''INSERT INTO agents(id,owner,name,definition,group_ids,version) VALUES(?,?,?,?,?,?)
                ON CONFLICT(owner,name) DO UPDATE SET definition=excluded.definition,group_ids=excluded.group_ids,version=excluded.version''',
                (id_, owner, agent.name, public.model_dump_json(), audience, version))
        return id_

    @staticmethod
    def _encoded_groups(groups):
        return None if groups is None else json.dumps(sorted(set(groups)))

    def set_audience(self, actor, id_, group_ids, *, admin):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require_manager(db, actor, id_, admin)
            db.execute('UPDATE agents SET group_ids=? WHERE id=?', (self._encoded_groups(group_ids), id_))

    def unpublish(self, actor, id_, admin=False):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require_manager(db, actor, id_, admin)
            db.execute('DELETE FROM agents WHERE id=?', (id_,))

    @staticmethod
    def _require_manager(db, actor, id_, admin):
        row = db.execute('SELECT owner FROM agents WHERE id=?', (id_,)).fetchone()
        if not row or (row[0] != actor and not admin):
            raise PermissionError('Управлять публикацией может автор или администратор')


class ScopedSharedAgents:
    def __init__(self, store, memberships):
        self.store = store
        self.memberships = memberships

    def list(self):
        return self.store.list(self.memberships())

    def versioned(self, id_):
        return self.store.versioned(id_, self.memberships())

    def get(self, id_):
        return self.store.get(id_, self.memberships())
