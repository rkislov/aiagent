"""Incremental, per-workspace index of text from conversations."""
from array import array
from hashlib import sha256
import sqlite3
import time
from urllib.parse import quote

from superagent.integrations.knowledge import embed, signature
from .dialog_search import dialog_databases, dialog_result, dialog_text


INDEX_BATCH = 64


def conversation_text(payload):
    return dialog_text(payload).split('\n\nПрикреплённые файлы (для чтения используй office_read):', 1)[0].strip()


def message_sample(text, limit):
    if len(text) <= limit:
        return text
    head = (limit - 3) * 2 // 3
    return text[:head] + '\n…\n' + text[-(limit - 3 - head):]


def _dialog_messages(root, registry):
    deadline = time.monotonic() + 4
    rows = []
    truncated = False
    for path, agents in dialog_databases(root, registry).items():
        if time.monotonic() >= deadline:
            truncated = True
            break
        if not path.is_file():
            continue
        try:
            with sqlite3.connect('file:' + quote(str(path), safe='/') + '?mode=ro', uri=True, timeout=.2) as db:
                db.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
                placeholders = ','.join('?' for _ in agents)
                cursor = db.execute(f'''
                    SELECT s.id,s.agent,s.title,s.created,m.id,m.payload
                    FROM sessions s JOIN messages m ON m.session_id=s.id
                    WHERE s.agent IN ({placeholders}) AND json_extract(m.payload,'$.role') IN ('user','assistant')
                ''', tuple(agents))
                for session, agent, title, created, message_id, payload in cursor:
                    text = conversation_text(payload)
                    if text:
                        rows.append((str(path.relative_to(root)), dialog_result(session, agent, title, created),
                                     message_id, message_sample(text, 1800)))
        except sqlite3.Error:
            truncated = True
    rows.sort(key=lambda row: (row[1]['created'], row[2]), reverse=True)
    return rows, truncated


def semantic_dialog_search(root, registry, config, query, limit, redact):
    rows, truncated = _dialog_messages(root, registry)
    if not rows:
        return {'dialogs': [], 'remaining': 0, 'truncated': truncated}
    path = root / 'data/dialog_vectors.db'
    if path.is_symlink() or not path.resolve().is_relative_to(root / 'data'):
        raise ValueError('Недопустимый индекс диалогов')

    version = signature(config)
    query_vector = embed(config, [redact(query)], timeout=25)[0]
    with sqlite3.connect(path, timeout=10) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS dialog_vectors (
            db TEXT, session TEXT, message INTEGER, signature TEXT, digest TEXT, vector BLOB,
            PRIMARY KEY (db, session, message)
        )''')
        cache = {(source, session, message): (digest, vector) for source, session, message, digest, vector in
                 db.execute('SELECT db,session,message,digest,vector FROM dialog_vectors WHERE signature=?', (version,))}
        vectors = {}
        pending = []
        width = array('f').itemsize * len(query_vector)
        for source, dialog, message, text in rows:
            key = (source, dialog['session_id'], message)
            sample = redact(dialog['title'] + '\n' + text)
            digest = sha256(sample.encode()).hexdigest()
            cached_digest, vector = cache.get(key, (None, b''))
            if digest == cached_digest and len(vector) == width:
                vectors[key] = array('f', vector)
            else:
                pending.append((key, digest, sample))
        batch = pending[:INDEX_BATCH]
        if batch:
            fresh = embed(config, [sample for _, _, sample in batch], timeout=30)
            if any(len(vector) != len(query_vector) for vector in fresh):
                raise ValueError('Размерность embedding-модели изменилась во время поиска')
            updates = []
            for (key, digest, _), values in zip(batch, fresh):
                vector = array('f', values)
                vectors[key] = vector
                updates.append((*key, version, digest, vector.tobytes()))
            db.executemany('INSERT OR REPLACE INTO dialog_vectors VALUES (?,?,?,?,?,?)', updates)

    matches = {}
    for source, dialog, message, snippet in rows:
        key = (source, dialog['session_id'])
        vector = vectors.get((*key, message))
        if vector is None:
            continue
        score = sum(left * right for left, right in zip(query_vector, vector))
        if key not in matches or score > matches[key][0]:
            matches[key] = (score, {**dialog, 'message_id': message, 'snippet': message_sample(snippet, 500)})
    ranked = sorted(matches.values(), key=lambda item: item[0], reverse=True)
    return {'dialogs': [dialog for _, dialog in ranked[:limit]], 'remaining': len(pending) - len(batch),
            'truncated': truncated}
