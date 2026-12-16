"""Versioned group publications. Only explicitly selected instruction text crosses workspaces."""
import json
from contextlib import closing
from uuid import uuid4

from fastapi import HTTPException


def create_tables(db):
    db.execute('''CREATE TABLE IF NOT EXISTS team_items(
        id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, source TEXT NOT NULL, version TEXT NOT NULL, revision TEXT NOT NULL,
        snapshot TEXT NOT NULL, UNIQUE(owner,kind,source))''')
    db.execute('''CREATE TABLE IF NOT EXISTS team_access(
        item TEXT NOT NULL REFERENCES team_items(id) ON DELETE CASCADE,
        audience TEXT NOT NULL REFERENCES user_groups(id) ON DELETE CASCADE,
        PRIMARY KEY(item,audience))''')
    db.execute('CREATE INDEX IF NOT EXISTS team_by_group ON team_access(audience)')


class TeamResources:
    def __init__(self, connect, uid):
        self.connect, self.uid = connect, uid

    def visible(self, kind, key=None):
        with closing(self.connect()) as db:
            rows = db.execute('''SELECT DISTINCT t.id,t.version,t.revision,u.username,t.snapshot
                FROM team_items t JOIN team_access a ON t.id=a.item JOIN users u ON u.id=t.owner
                JOIN user_group_members m ON a.audience=m.group_id
                JOIN users reader ON reader.id=m.user_id AND reader.disabled=0
                WHERE m.user_id=? AND t.owner<>m.user_id AND u.disabled=0 AND t.kind=?
                AND (? IS NULL OR t.id=?) AND (u.admin=1 OR EXISTS (
                    SELECT 1 FROM user_group_members g WHERE g.group_id=a.audience AND g.user_id=u.id))
                ORDER BY u.username,t.source''', (self.uid, kind, key, key))
            return {k:dict(**json.loads(data), id=k, version=v, revision=rev, author=user)
                    for k,v,rev,user,data in rows}

    def owned(self, kind, allowed):
        with closing(self.connect()) as db:
            result = {}
            for key, version, revision, group in db.execute('''
                SELECT t.source,t.version,t.revision,a.audience FROM team_items t
                LEFT JOIN team_access a ON t.id=a.item WHERE t.kind=? AND t.owner=?''', (kind,self.uid)):
                row = result.setdefault(key,dict(version=version,revision=revision,group_ids=[]))
                if group in allowed:
                    row['group_ids'].append(group)
            return result

    def remove(self, kind, key):
        with closing(self.connect()) as db, db:
            db.execute('DELETE FROM team_items WHERE owner=? AND kind=? AND source=?',(self.uid,kind,key))

    def publish(self, kind, key, snapshot, draft):
        from .web.prompts import destinations
        with closing(self.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            params = (self.uid,kind,key)
            current = db.execute('SELECT id,revision FROM team_items WHERE owner=? AND kind=? AND source=?',params).fetchone()
            if draft.revision != (current[1] if current else None):
                raise HTTPException(409, 'Настройки доступа изменились. Обновите список.')
            groups = set(draft.group_ids)
            if groups - {g['id'] for g in destinations(db, self.uid)}:
                raise HTTPException(403, 'Выберите доступные группы')
            if current:
                db.execute('DELETE FROM team_items WHERE id=?',(current[0],))
            if not groups:
                return None
            key_id = current[0] if current else uuid4().hex
            revision = uuid4().hex
            db.execute('INSERT INTO team_items VALUES(?,?,?,?,?,?,?)',
                       (key_id,*params,draft.version,revision,json.dumps(snapshot,ensure_ascii=False)))
            db.executemany('INSERT INTO team_access VALUES(?,?)', ((key_id,g) for g in groups))
            return dict(version=draft.version, revision=revision, group_ids=sorted(groups))
