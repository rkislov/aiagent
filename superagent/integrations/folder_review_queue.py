"""Transactional outbox for reviews triggered by new smart-folder membership."""
import os
from contextlib import closing
from datetime import datetime, timezone

from .document_import import CONVERT_FORMATS

REVIEW_FORMATS = {'docx', 'pdf', 'txt'} | {
    extension for extension, target in CONVERT_FORMATS.items() if target == 'docx'
}
SOURCE = 'folder_review'


def initialize(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS folder_review_rules (
            folder TEXT PRIMARY KEY, agent TEXT NOT NULL, model TEXT NOT NULL, endpoint TEXT NOT NULL,
            enabled INTEGER NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS folder_review_jobs (
            id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
            folder TEXT NOT NULL, digest TEXT NOT NULL, file TEXT NOT NULL, filename TEXT NOT NULL,
            agent TEXT NOT NULL, model TEXT NOT NULL, endpoint TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued', created REAL NOT NULL DEFAULT (unixepoch()),
            pid INTEGER, detail TEXT NOT NULL DEFAULT '', UNIQUE(folder, digest)
        )
    """)
    db.execute('CREATE INDEX IF NOT EXISTS folder_review_jobs_waiting ON folder_review_jobs(status, created)')


def rule(db, folder):
    row = db.execute('SELECT agent,model,enabled FROM folder_review_rules WHERE folder=?', (folder,)).fetchone()
    return {**dict(row), 'enabled': bool(row['enabled'])} if row else None


def set_rule(db, folder, agent, model, endpoint, enabled):
    db.execute("""
        INSERT INTO folder_review_rules VALUES (?,?,?,?,?)
        ON CONFLICT(folder) DO UPDATE SET
          agent=excluded.agent, model=excluded.model, endpoint=excluded.endpoint, enabled=excluded.enabled
    """, (folder, agent, model, endpoint, enabled))
    db.execute("""
        UPDATE folder_review_jobs SET status='cancelled', detail='Правило изменилось до начала проверки'
        WHERE folder=? AND status='queued' AND (?=0 OR agent<>? OR model<>? OR endpoint<>?)
    """, (folder, enabled, agent, model, endpoint))
    return rule(db, folder)


def enqueue(db, folder, document):
    if document['extension'] in REVIEW_FORMATS:
        db.execute("""
            INSERT INTO folder_review_jobs(folder,digest,file,filename,agent,model,endpoint)
            SELECT folder,?,?,?,agent,model,endpoint FROM folder_review_rules
            WHERE folder=? AND enabled=1
            ON CONFLICT(folder,digest) DO UPDATE SET id=lower(hex(randomblob(16))), file=excluded.file, filename=excluded.filename,
                agent=excluded.agent, model=excluded.model, endpoint=excluded.endpoint,
                status='queued', created=unixepoch(), pid=NULL, detail=''
            WHERE folder_review_jobs.status IN ('cancelled','error','interrupted')
              AND NOT EXISTS (SELECT 1 FROM files WHERE source='folder_review:' || folder_review_jobs.id)
        """,
                   (document['sha256'], document['id'], document['name'], folder))


def cancel_pending(db, folder, file=None):
    if file is None:
        db.execute('DELETE FROM folder_review_rules WHERE folder=?', (folder,))
        db.execute("""
            UPDATE folder_review_jobs SET status='cancelled', detail='Умная папка удалена'
            WHERE folder=? AND status='queued'
        """, (folder,))
    else:
        db.execute("""
            UPDATE folder_review_jobs SET status='cancelled', detail='Файл убран из папки до начала проверки'
            WHERE folder=? AND file=? AND status='queued'
        """, (folder, file))


def process_exists(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def table_exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='folder_review_jobs' AND type='table'").fetchone()


def has_pending(path):
    from superagent.core.operations import readonly
    connection = readonly(path)
    if connection is None:
        return False
    with connection as db:
        return bool(table_exists(db) and db.execute(
            "SELECT 1 FROM folder_review_jobs WHERE status IN ('queued','running')").fetchone())


def claim(store):
    with closing(store.connect()) as db, db:
        if not table_exists(db):
            return None
        db.execute('BEGIN IMMEDIATE')
        active = db.execute("SELECT id,pid FROM folder_review_jobs WHERE status='running'").fetchall()
        db.executemany("""
            UPDATE folder_review_jobs SET status='interrupted', detail='Сервис завершился во время проверки'
            WHERE id=?
        """, [(row['id'],) for row in active if not process_exists(row['pid'])])
        if db.execute("SELECT 1 FROM folder_review_jobs WHERE status='running'").fetchone():
            return None
        row = db.execute("""
            SELECT * FROM folder_review_jobs WHERE status='queued' ORDER BY created,rowid LIMIT 1
        """).fetchone()
        if row:
            db.execute("UPDATE folder_review_jobs SET status='running',pid=? WHERE id=?", (os.getpid(), row['id']))
            return dict(row)
    return None


def finish(store, job, status, detail):
    with closing(store.connect()) as db, db:
        db.execute("UPDATE folder_review_jobs SET status=?,detail=? WHERE id=? AND status='running'",
                   (status, detail, job))


def visible_jobs(db, limit):
    if not table_exists(db):
        return []
    return db.execute("""
        SELECT j.*, f.id AS report_id, f.name AS report_name
        FROM folder_review_jobs j LEFT JOIN files f ON f.source='folder_review:' || j.id
        ORDER BY j.status IN ('queued','running') DESC, j.created DESC, j.rowid DESC LIMIT ?
    """, (limit,)).fetchall()


def run_placeholder(job):
    status = job['status']
    if status == 'running' and not process_exists(job['pid']):
        status = 'interrupted'
    files = ([{'id': job['report_id'], 'name': job['report_name'], 'extension': 'docx'}]
             if job['report_id'] else [])
    return {'id': job['id'], 'started': datetime.fromtimestamp(job['created'], timezone.utc).isoformat(),
            'agent': job['agent'], 'model': job['model'], 'source': SOURCE, 'session_id': None,
            'conversation': True, 'status': status, 'phase': 'starting' if status == 'running' else status,
            'detail': job['detail'], 'team': [], 'files': files, 'message_id': None,
            'title': ('Проверка договора — ' + job['filename'])[:110]}
