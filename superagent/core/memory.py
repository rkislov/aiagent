import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class Memory:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, agent TEXT NOT NULL, title TEXT NOT NULL, created TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL)")
            db.execute("CREATE INDEX IF NOT EXISTS messages_by_session ON messages(session_id, id)")
            db.execute("CREATE TABLE IF NOT EXISTS session_archive (session_id TEXT PRIMARY KEY, archived_at TEXT NOT NULL)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def ensure(self, session_id: str, agent: str, title: str):
        with self.connect() as db:
            row = db.execute("SELECT agent FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row and row[0] != agent:
                raise ValueError("Session belongs to another agent")
            db.execute("INSERT OR IGNORE INTO sessions VALUES(?,?,?,?)", (session_id, agent, title[:100], datetime.now(timezone.utc).isoformat()))

    def web(self, session_id, enabled=None):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS dialog_settings(id TEXT PRIMARY KEY, web INTEGER NOT NULL DEFAULT 0)')
            if enabled is not None:
                db.execute('INSERT INTO dialog_settings VALUES(?,?) ON CONFLICT(id) DO UPDATE SET web=excluded.web', (session_id, int(enabled)))
            row = db.execute('SELECT web FROM dialog_settings WHERE id=?', (session_id,)).fetchone()
            return bool(row[0]) if row else False

    def load(self, session_id: str, *, include_message_ids: bool = False) -> list[dict]:
        with self.connect() as db:
            rows = db.execute("SELECT id, payload FROM messages WHERE session_id=? ORDER BY id", (session_id,))
            messages = []
            for message_id, payload in rows:
                message = json.loads(payload)
                content = message.get('content')
                if include_message_ids and not message.get('tool_calls') and (
                        message.get('role') == 'user' or
                        (message.get('role') == 'assistant' and isinstance(content, str) and content)):
                    message['_message_id'] = message_id
                messages.append(message)
        return messages

    def save_feedback(self, session_id: str, agent: str, message_id: int, rating: str | None) -> bool:
        with self.connect() as db:
            result = db.execute('''
                UPDATE messages SET payload=json_set(payload, '$._feedback', ?)
                WHERE id=? AND session_id=?
                  AND EXISTS (SELECT 1 FROM sessions WHERE id=? AND agent=?)
                  AND json_extract(payload, '$.role')='assistant'
                  AND json_type(payload, '$.content')='text'
                  AND json_extract(payload, '$.content')<>''
                  AND coalesce(json_array_length(payload, '$.tool_calls'), 0)=0
            ''', (rating, message_id, session_id, session_id, agent))
            return result.rowcount == 1

    def answer(self, session_id: str, agent: str, message_id: int) -> str | None:
        result = self.answer_for_export(session_id, agent, message_id)
        return result[0] if result is not None else None

    def answer_for_export(self, session_id: str, agent: str, message_id: int) -> tuple[str, str | None] | None:
        answer = self.answer_details(session_id, agent, message_id)
        return answer[:2] if answer is not None else None

    def answer_details(self, session_id: str, agent: str, message_id: int) -> tuple[str, str | None, dict | None] | None:
        """Read the text, layout and original model choice for a completed answer."""
        with self.connect() as db:
            row = db.execute('''
                SELECT m.payload FROM messages m JOIN sessions s ON s.id=m.session_id
                WHERE m.id=? AND s.id=? AND s.agent=?
            ''', (message_id, session_id, agent)).fetchone()
        if row:
            message = json.loads(row[0])
            content = message.get('content')
            if message.get('role') == 'assistant' and not message.get('tool_calls') and isinstance(content, str):
                layout = message.get('_word_layout')
                route = message.get('_routing')
                return (content, layout if layout in ('resume', 'report', 'standard') else None,
                        route if isinstance(route, dict) else None)
        return None

    def reuse_source(self, session_id: str, agent: str, message_id: int):
        answer = self.answer(session_id, agent, message_id)
        if not answer:
            return None
        with self.connect() as db:
            requests = db.execute("""
                SELECT id,payload FROM messages WHERE session_id=? AND id<?
                  AND json_extract(payload,'$.role')='user'
                ORDER BY id DESC LIMIT 3
            """, (session_id, message_id)).fetchall()
            if not requests:
                return None
            skills = db.execute("""
                SELECT json_extract(payload,'$.name') FROM messages
                WHERE session_id=? AND id>? AND id<? AND json_extract(payload,'$.role')='tool'
                  AND CASE WHEN json_valid(json_extract(payload,'$.content'))
                           THEN json_type(json_extract(payload,'$.content'),'$.error') IS NULL END
                ORDER BY id LIMIT 40
            """, (session_id, requests[0][0], message_id)).fetchall()
        texts = []
        for _, payload in requests:
            text = json.loads(payload).get('content')
            if isinstance(text, list):
                text = '\n'.join(part.get('text', '') for part in text if part.get('type') == 'text')
            texts.append((text or '').split('\n\nПрикреплённые файлы (для чтения используй office_read):', 1)[0])
        source = {'request': texts[0][:5000], 'answer': answer[:7500],
                  'skills': list(dict.fromkeys(name for (name,) in skills if name))}
        if len(texts) > 1:
            source['prior_requests'] = [text[:1500] for text in reversed(texts[1:])]
        return source

    def memory_enabled(self, session_id, enabled=None):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS dialog_memory(id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)')
            if enabled is not None:
                db.execute('INSERT INTO dialog_memory VALUES(?,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled',
                           (session_id, int(enabled)))
            row = db.execute('SELECT enabled FROM dialog_memory WHERE id=?', (session_id,)).fetchone()
        return bool(row[0]) if row else True

    def create_with_context(self, session_id, title, context):
        created = datetime.now(timezone.utc).isoformat()
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._context_table(db)
            existing = db.execute('SELECT title,created FROM sessions WHERE id=? AND agent=?',
                                  (session_id, '__conversation__')).fetchone()
            payload = json.dumps(context, ensure_ascii=False)
            if existing:
                row = db.execute('SELECT payload FROM dialog_context WHERE id=?', (session_id,)).fetchone()
                if not row or row[0] != payload:
                    raise ValueError('Этот диалог уже существует')
                return {'id': session_id, 'scope': 'conversation', 'title': existing[0], 'created': existing[1]}
            db.execute('INSERT INTO sessions VALUES (?,?,?,?)', (session_id, '__conversation__', title, created))
            db.execute('INSERT INTO dialog_context VALUES (?,?)', (session_id, payload))
        return {'id': session_id, 'scope': 'conversation', 'title': title, 'created': created}

    @staticmethod
    def _context_table(db):
        db.execute('CREATE TABLE IF NOT EXISTS dialog_context(id TEXT PRIMARY KEY,payload TEXT NOT NULL)')

    def attached_context(self, session_id):
        with self.connect() as db:
            self._context_table(db)
            row = db.execute('SELECT payload FROM dialog_context WHERE id=?', (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def detach_context(self, session_id):
        with self.connect() as db:
            self._context_table(db)
            db.execute('DELETE FROM dialog_context WHERE id=?', (session_id,))

    def knowledge(self,session_id,collections=None):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS dialog_knowledge(id TEXT PRIMARY KEY,collections TEXT NOT NULL)')
            if collections is not None:
                db.execute('INSERT INTO dialog_knowledge VALUES(?,?) ON CONFLICT(id) DO UPDATE SET collections=excluded.collections',(session_id,json.dumps(list(collections))))
            row=db.execute('SELECT collections FROM dialog_knowledge WHERE id=?',(session_id,)).fetchone()
            return json.loads(row[0]) if row else []

    def append(self, session_id: str, message: dict) -> int:
        with self.connect() as db:
            return db.execute("INSERT INTO messages(session_id, payload) VALUES(?,?)",
                              (session_id, json.dumps(message, ensure_ascii=False))).lastrowid

    def save_team_steps(self, session_id, message_id, members):
        with self.connect() as db:
            db.execute("UPDATE messages SET payload=json_set(payload,'$._team_steps',json(?)) WHERE session_id=? AND id=?",
                       (json.dumps(members, ensure_ascii=False), session_id, message_id))

    def folders(self, session_id, ids=None):
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS dialog_folders(id TEXT PRIMARY KEY, folders TEXT NOT NULL)')
            if ids is not None:
                db.execute('INSERT INTO dialog_folders VALUES(?,?) ON CONFLICT(id) DO UPDATE SET folders=excluded.folders',
                           (session_id, json.dumps(ids)))
            row = db.execute('SELECT folders FROM dialog_folders WHERE id=?', (session_id,)).fetchone()
            return json.loads(row[0]) if row else []

    def set_archived(self, session_id: str, agent: str, archived: bool):
        with self.connect() as db:
            if archived:
                db.execute('''INSERT OR IGNORE INTO session_archive(session_id, archived_at)
                    SELECT id, ? FROM sessions WHERE id=? AND agent=?''',
                    (datetime.now(timezone.utc).isoformat(), session_id, agent))
            else:
                db.execute('''DELETE FROM session_archive WHERE session_id IN
                    (SELECT id FROM sessions WHERE id=? AND agent=?)''', (session_id, agent))

    def sessions(self, agent: str, *, archived: bool = False):
        return self.sessions_for([agent], archived=archived)

    def sessions_for(self, agents, *, archived=False):
        # Many agents share one SQLite file. Limit each query to the visible
        # agents only, including when a shared agent has just been revoked.
        items = []
        with self.connect() as db:
            for start in range(0, len(agents), 400):
                group = agents[start:start+400]
                placeholders = ','.join('?' for _ in group)
                rows = db.execute(f"""SELECT s.id,s.agent,s.title,s.created,a.archived_at
                    FROM sessions s LEFT JOIN session_archive a ON a.session_id=s.id
                    WHERE s.agent IN ({placeholders}) AND (a.archived_at IS NOT NULL)=?
                    ORDER BY COALESCE(a.archived_at,s.created) DESC LIMIT ?""",
                    (*group, archived, -1 if archived else 100))
                items.extend(dict(id=id_, agent=owner, title=title, created=created,
                                  **({'archived_at': date} if archived else {}))
                             for id_, owner, title, created, date in rows)
        if len(agents) > 400:
            items.sort(key=lambda row: row.get('archived_at', row['created']), reverse=True)
        return items if archived else items[:100]
