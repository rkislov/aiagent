"""Private vector index with a durable queue scoped to smart-folder membership."""

import heapq
import os
import re
import struct
from contextlib import closing

from .folder_review_queue import process_exists
from .knowledge import embed, normalize, signature

FOLDER_CONTEXT_TOOLS = {'folder_documents', 'folder_search', 'folder_analyze'}
_TABLE = 'folder_index_jobs'
_REFERENCE = re.compile(
    r'\b[АA]\d{1,3}[-–]\d{1,9}/\d{4}\b|'
    r'\b(?:договор\w*|накладн\w*|акт\w*)\s{0,6}№\s{0,4}[0-9][0-9а-яa-z./-]{1,39}', re.I)


def initialize(db):
    db.execute('CREATE TABLE IF NOT EXISTS folder_index_grants(folder TEXT PRIMARY KEY, model_key TEXT NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS folder_index_jobs(
        folder TEXT, file TEXT, token TEXT NOT NULL DEFAULT (lower(hex(randomblob(16)))),
        status TEXT NOT NULL DEFAULT 'queued', pid INTEGER, detail TEXT NOT NULL DEFAULT '',
        parts INTEGER NOT NULL DEFAULT 0, processed INTEGER NOT NULL DEFAULT 0,
        unrecognized INTEGER NOT NULL DEFAULT 0, center BLOB,
        PRIMARY KEY(folder,file))''')
    db.execute('CREATE INDEX IF NOT EXISTS folder_index_pending ON folder_index_jobs(status)')
    db.execute('''CREATE TABLE IF NOT EXISTS folder_vectors(
        folder TEXT, file TEXT, part INTEGER, start INTEGER, end INTEGER,
        text TEXT NOT NULL, vector BLOB NOT NULL, PRIMARY KEY(folder,file,part))''')
    db.execute('''CREATE TABLE IF NOT EXISTS folder_references(
        folder TEXT, file TEXT, label TEXT, PRIMARY KEY(folder,file,label))''')


def enqueue(db, folder, file):
    db.execute('''INSERT OR IGNORE INTO folder_index_jobs(folder,file)
                  SELECT folder,? FROM folder_index_grants WHERE folder=?''', (file, folder))


def remove(db, folder, file=None):
    clause, params = ('folder=?', (folder,)) if file is None else ('folder=? AND file=?', (folder, file))
    for table in ('folder_vectors', 'folder_references', _TABLE):
        db.execute(f'DELETE FROM {table} WHERE {clause}', params)
    if file is None:
        db.execute('DELETE FROM folder_index_grants WHERE folder=?', (folder,))


def configure(db, folder, key):
    prior = grant(db, folder)
    if key != prior:
        remove(db, folder)
        if key:
            db.execute('INSERT INTO folder_index_grants VALUES(?,?)', (folder, key))
    if key:
        db.execute('''INSERT OR IGNORE INTO folder_index_jobs(folder,file)
                      SELECT folder,file FROM smart_folder_files WHERE folder=?''', (folder,))
        db.execute('''UPDATE folder_index_jobs
                      SET status='queued',token=lower(hex(randomblob(16))),detail='',pid=NULL,parts=0,processed=0
                      WHERE folder=? AND status='error' ''', (folder,))


def grant(db, folder):
    row = db.execute('SELECT model_key FROM folder_index_grants WHERE folder=?', (folder,)).fetchone()
    return row[0] if row else None


def statuses(db, folder):
    return {row['file']: {key: row[key] for key in ('status', 'detail', 'parts', 'processed', 'unrecognized')}
            for row in db.execute('SELECT file,status,detail,parts,processed,unrecognized FROM folder_index_jobs WHERE folder=?', (folder,))}


def pack(vector):
    return struct.pack(f'<{len(vector)}f', *vector)


def unpack(raw):
    return struct.unpack(f'<{len(raw)//4}f', raw)


def has_pending(path):
    from superagent.core.operations import readonly

    connection = readonly(path)
    if connection is None:
        return False
    with connection as db:
        table = db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (_TABLE,)).fetchone()
        return bool(table and db.execute("SELECT 1 FROM folder_index_jobs WHERE status IN ('queued','running') LIMIT 1").fetchone())


def claim(store):
    with closing(store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        active = db.execute("SELECT token,pid FROM folder_index_jobs WHERE status='running'").fetchall()
        for token, pid in active:
            if not process_exists(pid):
                db.execute("UPDATE folder_index_jobs SET status='queued',pid=NULL,parts=0,processed=0 WHERE token=?", (token,))
        if db.execute("SELECT 1 FROM folder_index_jobs WHERE status='running'").fetchone():
            return None
        job = db.execute('''SELECT j.*, g.model_key FROM folder_index_jobs j
                            JOIN folder_index_grants g ON g.folder=j.folder WHERE j.status='queued'
                            ORDER BY j.rowid LIMIT 1''').fetchone()
        if job:
            db.execute("UPDATE folder_index_jobs SET status='running',pid=? WHERE token=?", (os.getpid(), job['token']))
            return dict(job)


def windows(entries):
    """Keep ordered paragraphs/cells/pages together. Split oversized entries without dropping text."""
    lines, size, first = [], 0, 0
    for offset, entry in enumerate(entries):
        value = entry['value']
        if value is None or not str(value).strip():
            continue
        value = str(value)
        for position in range(0, len(value), 1750):
            line = f"{entry['path']}: {value[position:position + 1750]}"
            if lines and size + len(line) > 2200:
                yield first, last + 1, '\n'.join(lines)
                lines, size = [], 0
            if not lines:
                first = offset
            lines.append(line)
            size += len(line) + 1
            last = offset
    if lines:
        yield first, last + 1, '\n'.join(lines)


def references(entries):
    labels = set()
    for entry in entries:
        for match in _REFERENCE.finditer(str(entry['value'])):
            label = ' '.join(match[0].upper().replace('–', '-').split())
            if '№' in label:
                prefix, _, number = label.partition('№')
                kind = 'Договор' if prefix.startswith('ДОГОВОР') else 'Накладная' if prefix.startswith('НАКЛАДН') else 'Акт'
                label = f'{kind} № {number.strip()}'
            elif label.startswith('A'):
                label = 'А' + label[1:]
            labels.add(label)
            if len(labels) >= 300:
                return labels
    return labels


def still_running(store, job):
    with closing(store.connect()) as db:
        return bool(db.execute("SELECT 1 FROM folder_index_jobs WHERE token=? AND status='running'", (job['token'],)).fetchone())


def progress(store, job, parts, processed):
    with closing(store.connect()) as db, db:
        db.execute("UPDATE folder_index_jobs SET parts=?,processed=? WHERE token=? AND status='running'",
                   (parts, processed, job['token']))


def index(store, job, config, active):
    with store.open(job['file']) as (file, stream):
        entries = store.extract(file, stream)
    empty = sum(entry.get('kind') in ('pdf_empty', 'image_empty') for entry in entries)
    parts = list(windows(entries))
    if not parts:
        raise ValueError('В документе нет извлечённого текста. Проверьте качество скана или изображения.')
    vectors = []
    progress(store, job, len(parts), 0)
    for batch in range(0, len(parts), 24):
        if not active() or not still_running(store, job):
            return None
        vectors.extend(embed(config, [text for _, _, text in parts[batch:batch + 24]], timeout=85))
        progress(store, job, len(parts), len(vectors))
    if len({len(vector) for vector in vectors}) != 1:
        raise ValueError('Embedding-модель изменила размерность во время индексации')
    average = [sum(column) for column in zip(*vectors)]
    center = pack(normalize(average)) if any(average) else None
    labels = references(entries)
    with closing(store.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        if not active() or not db.execute("SELECT 1 FROM folder_index_jobs WHERE token=? AND status='running'", (job['token'],)).fetchone():
            return None
        folder, file_id = job['folder'], job['file']
        db.executemany('INSERT INTO folder_vectors VALUES(?,?,?,?,?,?,?)',
                       [(folder, file_id, part, start, end, text, pack(vector))
                        for part, ((start, end, text), vector) in enumerate(zip(parts, vectors))])
        db.executemany('INSERT INTO folder_references VALUES(?,?,?)', [(folder, file_id, label) for label in sorted(labels)])
        db.execute("UPDATE folder_index_jobs SET status='ready',pid=NULL,parts=?,unrecognized=?,center=? WHERE token=?",
                   (len(parts), empty, center, job['token']))
    return len(parts)


def finish(store, job, status, detail=''):
    with closing(store.connect()) as db, db:
        db.execute("UPDATE folder_index_jobs SET status=?,detail=?,pid=NULL WHERE token=? AND status='running'",
                   (status, detail, job['token']))


def _scores(db, folder, query_vector):
    for file_id, name, part, raw in db.execute('''SELECT v.file,f.name,v.part,v.vector FROM folder_vectors v
        JOIN files f ON f.id=v.file WHERE v.folder=?''', (folder,)):
        vector = unpack(raw)
        if len(vector) != len(query_vector):
            raise ValueError('Размерность embedding-модели изменилась. Переиндексируйте папку.')
        yield sum(a * b for a, b in zip(vector, query_vector)), file_id, name, part


def search(store, config, folder, query, limit, *, stopped=None):
    if not query.strip() or len(query) > 4000 or not 1 <= limit <= 6:
        raise ValueError('Поисковый запрос до 4000 символов, от 1 до 6 результатов')
    key = signature(config) if config.embeddings.enabled else None
    with closing(store.connect()) as db:
        expected = grant(db, folder)
        if not key or key != expected:
            return {'matches': [], 'notice': 'Включите индексацию на странице этой умной папки.'}
        if not db.execute('SELECT 1 FROM folder_vectors WHERE folder=? LIMIT 1', (folder,)).fetchone():
            return {'matches': [], 'notice': 'Индекс пока пуст. Проверьте статус документов в папке.'}
    vector = embed(config, [query], stopped=stopped)[0]
    with closing(store.connect()) as db, db:
        db.execute('BEGIN')
        if grant(db, folder) != key:
            raise ValueError('Настройки индексации папки изменились.')
        best_of_file = {}
        for candidate in _scores(db, folder, vector):
            _, file_id, _, _ = candidate
            if file_id not in best_of_file or candidate > best_of_file[file_id]:
                best_of_file[file_id] = candidate
        matches = []
        for score, file_id, name, part in heapq.nlargest(limit, best_of_file.values()):
            blocks = db.execute('''SELECT part,start,end,text FROM folder_vectors WHERE folder=? AND file=?
                                   AND part BETWEEN ? AND ? ORDER BY part''', (folder, file_id, part - 1, part + 1))
            matches.append({'score': round(score, 4), 'file_id': file_id, 'name': name,
                            'url': f'/api/files/{file_id}/download',
                            'context': [dict(block) for block in blocks]})
        counts = db.execute('SELECT status,count(*) FROM folder_index_jobs WHERE folder=? GROUP BY status', (folder,))
        return {'matches': matches, 'index_status': dict(counts), 'untrusted': True}
