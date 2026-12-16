"""Private, append-only versions of validated studio definitions."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3


class VersionConflict(ValueError):
    pass


@contextmanager
def history(root):
    path = root / 'data/studio.sqlite3'
    if path.resolve() != path or path.is_symlink():
        raise ValueError('Недопустимый путь к истории версий')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        path.chmod(0o600)
        db.row_factory = sqlite3.Row
        db.execute('''CREATE TABLE IF NOT EXISTS versions (
            kind TEXT NOT NULL, name TEXT NOT NULL, number INTEGER NOT NULL,
            author TEXT NOT NULL, created TEXT NOT NULL, definition TEXT NOT NULL,
            PRIMARY KEY(kind, name, number))''')
        db.execute('BEGIN IMMEDIATE')
        yield db


def remember(db, kind, value, author='Из файла'):
    fields = value.model_dump(by_alias=True)
    if not fields.get('subagents'):
        fields.pop('subagents', None)  # Keep pre-delegation version numbers stable.
    definition = json.dumps(fields, ensure_ascii=False, sort_keys=True)
    last = db.execute('SELECT number,definition FROM versions WHERE kind=? AND name=? ORDER BY number DESC LIMIT 1',
                      (kind, value.name)).fetchone()
    if last and last['definition'] == definition:
        return last['number']
    number = last['number'] + 1 if last else 1
    db.execute('INSERT INTO versions VALUES (?,?,?,?,?,?)',
               (kind, value.name, number, author, datetime.now(timezone.utc).isoformat(), definition))
    return number


def check_version(current, expected):
    if expected is not None and current != expected:
        raise VersionConflict('Версия изменилась. Сохраните черновик в Markdown и заново откройте редактор.')


def read_versions(root, kind, current, number=None, before=None):
    with history(root) as db:
        latest = remember(db, kind, current)
        row = db.execute('SELECT definition FROM versions WHERE kind=? AND name=? AND number=?',
                         (kind, current.name, number if number is not None else latest)).fetchone()
        if row is None:
            raise ValueError('Версия не найдена')
        entries = db.execute('''SELECT number,author,created FROM versions
            WHERE kind=? AND name=? AND number<? ORDER BY number DESC LIMIT 31''',
            (kind, current.name, before if before is not None else latest+1)).fetchall()
        return {'current': latest, 'definition': json.loads(row['definition']),
                'versions': [dict(item) for item in entries[:30]], 'more': len(entries) > 30}
