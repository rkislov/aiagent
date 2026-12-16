"""Durable browser chat receipts, isolated in each workspace's operations DB.

No stream log. Messages, tool outputs and files remain in their normal stores.
Only queued turns and incomplete model requests are safe to start on boot.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
import sqlite3
import time
from uuid import uuid4

RETENTION = 7 * 86400 * 1000


def now_ms():
    return int(time.time() * 1000)


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS chat_jobs (
            id TEXT PRIMARY KEY, session TEXT NOT NULL, scope TEXT NOT NULL, agent TEXT NOT NULL,
            started INTEGER NOT NULL, finished INTEGER, seen INTEGER NOT NULL DEFAULT 0,
            state TEXT NOT NULL, pid INTEGER NOT NULL, lease TEXT NOT NULL,
            request TEXT, session_hash TEXT, turn INTEGER, checkpoint INTEGER, step INTEGER,
            attempts INTEGER NOT NULL DEFAULT 0, signature TEXT, answer INTEGER
        );
        CREATE INDEX IF NOT EXISTS chat_jobs_unseen ON chat_jobs(seen, started DESC);
    """)


@contextmanager
def connection(path):
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        yield db


def receipts(path, run_id=None):
    with connection(path) as db:
        query = """SELECT j.id AS run_id,j.session AS id,j.scope,j.agent,j.started,j.finished,
                          CASE WHEN j.state='done' AND r.status='partial' THEN 'partial' ELSE j.state END AS outcome,
                          j.answer,r.files,r.message_id
                   FROM chat_jobs j LEFT JOIN runs r ON r.id=j.id
                   WHERE j.finished IS NOT NULL AND j.finished>=?"""
        if run_id is None:
            rows = db.execute(query+' AND j.seen=0 ORDER BY j.started DESC LIMIT 64', (now_ms()-RETENTION,))
        else:
            rows = db.execute(query+' AND j.id=?', (now_ms()-RETENTION, run_id))
        return [{**row, 'files': json.loads(row['files'] or '[]'), 'phase': 'complete',
                 'done': True, 'word_report': bool(row['message_id']), 'can_clarify': False} for row in rows]


def seen(path, run_id):
    with connection(path) as db:
        return bool(db.execute('UPDATE chat_jobs SET seen=1 WHERE id=? AND finished IS NOT NULL',
                               (run_id,)).rowcount)


def pending(path):
    """Only take over after a process exit or an explicit shutdown handoff."""
    if not path.is_file() or path.resolve() != path:
        return []
    with connection(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='chat_jobs'").fetchone():
            return []
        rows = list(db.execute('SELECT * FROM chat_jobs WHERE finished IS NULL ORDER BY started'))
    jobs = []
    for row in rows:
        if row['pid'] and row['pid'] != os.getpid():
            try:
                os.kill(row['pid'], 0)
                continue
            except ProcessLookupError:
                pass
            except PermissionError:
                continue
        elif row['pid']:
            continue
        job = ChatJob(path, row['id'])
        with connection(path) as db:
            if db.execute('''UPDATE chat_jobs SET pid=?,lease=?,attempts=attempts+1
                              WHERE id=? AND lease=? AND finished IS NULL''',
                          (os.getpid(), job.lease, job.id, row['lease'])).rowcount:
                job.recovery = row
                jobs.append(job)
    return jobs


class ChatJob:
    def __init__(self, path, run_id):
        self.path, self.id = path, run_id
        self.lease = uuid4().hex
        self.recovery = None
        self.turn = None
        self.restored = []
        self.step = 0
        self.versions = {}
        self.recoverable = self.editor = False
        self.artifact_kind = None

    def enqueue(self, resume, draft, session_hash, *, queued=False):
        with connection(self.path) as db:
            db.execute('DELETE FROM chat_jobs WHERE finished<?', (now_ms()-RETENTION,))
            db.execute("""UPDATE chat_jobs SET seen=1 WHERE session=? AND scope=?
                          AND (scope='conversation' OR agent=?) AND finished IS NOT NULL""",
                       (resume['id'], resume['scope'], resume['agent']))
            db.execute("""INSERT INTO chat_jobs(id,session,scope,agent,started,state,pid,lease,request,session_hash)
                          VALUES(?,?,?,?,?,'queued',?,?,?,?)""",
                       (self.id, resume['id'], resume['scope'], resume['agent'], resume['started'],
                        os.getpid(), self.lease, draft, session_hash))

            if queued:
                timestamp = datetime.fromtimestamp(resume['started']/1000, timezone.utc).isoformat()
                db.execute("""INSERT INTO runs (id,started,updated,pid,agent,model,source,session_id,
                              conversation,status,phase,detail,team,files,title) VALUES
                              (?,?,?,?,?,?,'chat',?,?,'queued','queued','','[]','[]','Фоновое задание')""",
                           (self.id, timestamp, timestamp, os.getpid(), resume['agent'],
                            json.loads(draft).get('model','demo:office'), resume['id'], resume['scope']=='conversation'))

    def update(self, clause, *args):
        with connection(self.path) as db:
            if not db.execute(f'UPDATE chat_jobs SET {clause} WHERE id=? AND lease=? AND finished IS NULL',
                              (*args, self.id, self.lease)).rowcount:
                raise RuntimeError('Запуск уже завершён или передан другому процессу.')

    def handoff(self):
        self.update("pid=0, lease=''")

    def begin(self):
        # If the server exits while actually executing a tool, never replay the tool.
        self.update("state='working'")

    def record_turn(self, turn_id):
        self.turn = turn_id
        self.update("turn=?,request=json_remove(request,'$.message','$.images')", turn_id)

    def restart(self, runner, draft):
        row = self.recovery
        if row['state'] == 'queued':
            return
        if row['state'] != 'model' or not row['turn']:
            raise ValueError('Небезопасно повторять действие')
        memory = runner.conversation_memory() if draft.conversation else runner.memory(runner.registry.build(draft.agent))
        with closing(memory.connect()) as db:
            saved = list(db.execute("SELECT id,payload FROM messages WHERE session_id=? AND id>=? ORDER BY id",
                                    (draft.session_id, row['turn'])))
        if not saved or saved[0][0] != row['turn'] or saved[-1][0] != row['checkpoint']:
            raise ValueError('История диалога изменилась')
        self.restored = [json.loads(payload) for _, payload in saved]
        first = self.restored[0]
        if first['role'] != 'user' or not isinstance(first['content'], str):
            raise ValueError('Невозможно восстановить запрос')
        self.turn, self.step = row['turn'], row['step']
        draft.message = first['content']

    def _signature(self, model, tools):
        return hashlib.sha256(json.dumps([model, tools, self.versions], sort_keys=True).encode()).hexdigest()

    def switch_model(self, route, tools):
        # Keep the new receipt, model and recovery signature atomic. A restarted
        # worker resumes this exact connection with no more automatic handoffs.
        model = route['receipt']['model']
        self.update("request=json_set(request,'$.model',?,'$._auto_route',json(?)),signature=?",
                    model, json.dumps(route, ensure_ascii=False), self._signature(model, tools))

    def before_model(self, step, tools, model, memory, session_id):
        if not self.turn:
            return
        # Reject changes to selected model, permissions and guide/agent revisions.
        signature = self._signature(model, tools)
        if self.recovery and self.restored and step == self.step and signature != self.recovery['signature']:
            raise ValueError('Изменились модель или инструменты. Проверьте задание.')
        with closing(memory.connect()) as db:
            last = db.execute('SELECT max(id) FROM messages WHERE session_id=?', (session_id,)).fetchone()[0]
        self.update("state='model',checkpoint=?,step=?,signature=?", last, step, signature)

    def finish(self, outcome, answer=None):
        with connection(self.path) as db:
            if not db.execute("""UPDATE chat_jobs SET state=?,finished=?,answer=?,request=NULL,session_hash=NULL
                                 WHERE id=? AND lease=? AND finished IS NULL""",
                              (outcome, now_ms(), answer, self.id, self.lease)).rowcount:
                return
            if outcome in ('interrupted','cancelled','error'):
                db.execute("""UPDATE runs SET status=?,phase='complete' WHERE id=? AND status IN
                              ('queued','running','waiting','cancelled')""", (outcome, self.id))
