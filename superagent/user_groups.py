"""Platform groups and their account memberships."""
import json
import sqlite3
from uuid import uuid4

from pydantic import BaseModel, Field


class GroupDraft(BaseModel):
    name: str = Field(max_length=80)
    members: list[str] = Field(default_factory=list)


class UserGroups:
    def __init__(self, connect):
        self.connect = connect

    @staticmethod
    def create_tables(db):
        db.execute("""CREATE TABLE IF NOT EXISTS user_groups (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE)""")
        db.execute("""CREATE TABLE IF NOT EXISTS user_group_members (
            group_id TEXT NOT NULL, user_id TEXT NOT NULL, PRIMARY KEY(group_id,user_id),
            FOREIGN KEY(group_id) REFERENCES user_groups(id) ON DELETE CASCADE,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE)""")
        db.execute("CREATE INDEX IF NOT EXISTS user_group_members_by_user ON user_group_members(user_id)")

    @staticmethod
    def require_admin(db, actor):
        if not db.execute("SELECT 1 FROM users WHERE id=? AND admin=1 AND disabled=0", (actor,)).fetchone():
            raise PermissionError("Только администратор")

    def list(self, actor, *, with_access=False):
        with self.connect() as db:
            self.require_admin(db, actor)
            db.execute("BEGIN")
            groups = {key: {"id": key, "name": name, "members": []} for key, name in
                      db.execute("SELECT id,name FROM user_groups ORDER BY name_key")}
            for group_id, user_id in db.execute("SELECT group_id,user_id FROM user_group_members"):
                groups[group_id]["members"].append(user_id)
            if with_access:
                for gid, raw in db.execute("SELECT target,bindings FROM model_policies WHERE scope='group' AND bindings IS NOT NULL"):
                    if gid in groups:
                        groups[gid]['model_count'] = len(json.loads(raw))
        return list(groups.values())

    def memberships(self, user_id):
        with self.connect() as db:
            return {row[0] for row in db.execute(
                "SELECT group_id FROM user_group_members WHERE user_id=?", (user_id,))}

    def save(self, actor, draft, group_id=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self.save_in(db, actor, draft, group_id)

    def save_in(self, db, actor, draft, group_id=None):
        """Write membership in the same transaction as any model grant."""
        name = " ".join(draft.name.split())
        if not name or not name.isprintable():
            raise ValueError("Укажите название группы")
        members = set(draft.members)
        try:
            self.require_admin(db, actor)
            if members - {row[0] for row in db.execute("SELECT id FROM users")}:
                raise ValueError("В списке участников есть неизвестная учётная запись")
            if group_id is None:
                group_id = uuid4().hex
                db.execute("INSERT INTO user_groups VALUES(?,?,?)", (group_id, name, name.casefold()))
            else:
                if not db.execute("UPDATE user_groups SET name=?,name_key=? WHERE id=?",
                                  (name, name.casefold(), group_id)).rowcount:
                    raise ValueError("Группа не найдена")
                db.execute("DELETE FROM user_group_members WHERE group_id=?", (group_id,))
            db.executemany("INSERT INTO user_group_members VALUES(?,?)", ((group_id, member) for member in members))
        except sqlite3.IntegrityError:
            raise ValueError("Группа с таким названием уже существует") from None
        return group_id

    def delete(self, actor, group_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_admin(db, actor)
            if not db.execute("DELETE FROM user_groups WHERE id=?", (group_id,)).rowcount:
                raise ValueError("Группа не найдена")
