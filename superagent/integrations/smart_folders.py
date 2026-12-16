"""Private document collections. Membership references immutable Office files."""

from contextlib import closing
from uuid import uuid4

from . import folder_index, folder_review_queue
from .office_files import OfficeFiles


class SmartFolders:
    def __init__(self, root):
        self.store = OfficeFiles(root)
        with closing(self.store.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS smart_folders (id TEXT PRIMARY KEY, name TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (strftime('%s','now')))")
            db.execute('''CREATE TABLE IF NOT EXISTS smart_folder_files (
                folder TEXT NOT NULL, file TEXT NOT NULL, PRIMARY KEY (folder, file))''')
            folder_review_queue.initialize(db)
            folder_index.initialize(db)

    def list(self):
        with closing(self.store.connect()) as db:
            return [dict(row) for row in db.execute('''SELECT f.id,f.name,count(d.id) AS count
                FROM smart_folders f LEFT JOIN smart_folder_files m ON m.folder=f.id
                LEFT JOIN files d ON d.id=m.file GROUP BY f.id ORDER BY f.created DESC, f.name''')]

    def select(self, ids, *, strict=True):
        available = {row['id']: row for row in self.list()}
        selected = []
        for id_ in dict.fromkeys(ids):
            if id_ in available:
                selected.append(available[id_])
            elif strict:
                raise ValueError('Умная папка не найдена в вашем пространстве')
        return selected

    @staticmethod
    def _require(db, folder):
        if not db.execute('SELECT 1 FROM smart_folders WHERE id=?', (folder,)).fetchone():
            raise ValueError('Умная папка не найдена в вашем пространстве')

    def save(self, name, folder=None):
        name = name.strip()
        if not name or len(name) > 100 or any(ord(char) < 32 for char in name):
            raise ValueError('Укажите название папки до 100 символов')
        with closing(self.store.connect()) as db, db:
            if folder:
                self._require(db, folder)
                db.execute('UPDATE smart_folders SET name=? WHERE id=?', (name, folder))
            else:
                folder = uuid4().hex
                db.execute('INSERT INTO smart_folders(id,name) VALUES (?,?)', (folder, name))
        return {'id': folder, 'name': name}

    def delete(self, folder):
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            folder_review_queue.cancel_pending(db, folder)
            folder_index.remove(db, folder)
            db.execute('DELETE FROM smart_folder_files WHERE folder=?', (folder,))
            db.execute('DELETE FROM smart_folders WHERE id=?', (folder,))

    def add(self, folder, files):
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            for file in dict.fromkeys(files):
                document = db.execute('SELECT id,name,extension,sha256 FROM files WHERE id=? AND id NOT IN (SELECT file FROM file_trash)', (file,)).fetchone()
                if document is None:
                    raise ValueError('Файл не найден в вашем пространстве')
                inserted = db.execute('INSERT OR IGNORE INTO smart_folder_files VALUES (?,?)', (folder, file))
                if inserted.rowcount:
                    folder_review_queue.enqueue(db, folder, document)
                    folder_index.enqueue(db, folder, file)

    def remove(self, folder, file):
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            db.execute('DELETE FROM smart_folder_files WHERE folder=? AND file=?', (folder, file))
            folder_review_queue.cancel_pending(db, folder, file)
            folder_index.remove(db, folder, file)

    def index_state(self, folder, config):
        from .knowledge import signature
        from superagent.core.providers.pool import resolve_provider

        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN')
            self._require(db, folder)
            key = folder_index.grant(db, folder)
            jobs = folder_index.statuses(db, folder)
            total = db.execute('SELECT count(*) FROM smart_folder_files WHERE folder=?', (folder,)).fetchone()[0]
        settings = config.embeddings
        provider = resolve_provider(config, settings.provider)
        available = settings.enabled and provider is not None and provider.type == 'openai'
        scope_id = signature(config) if available else None
        return {'enabled': bool(key), 'stale': bool(key) and key != scope_id, 'scope_id': scope_id,
                'available': available, 'provider': settings.provider, 'model': settings.model,
                'endpoint': provider.base_url if provider else '', 'total': total, 'files': jobs}

    def configure_index(self, folder, config, enabled):
        from .knowledge import signature
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            folder_index.configure(db, folder, signature(config) if enabled else None)

    def review_rule(self, folder):
        with closing(self.store.connect()) as db:
            self._require(db, folder)
            return folder_review_queue.rule(db, folder)

    def set_review_rule(self, folder, agent, model, endpoint, enabled):
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            return folder_review_queue.set_rule(db, folder, agent, model, endpoint, enabled)

    def pause_review_rule(self, folder):
        with closing(self.store.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            db.execute('UPDATE folder_review_rules SET enabled=0 WHERE folder=?', (folder,))
            db.execute("""
                UPDATE folder_review_jobs SET status='cancelled', detail='Автопроверка приостановлена'
                WHERE folder=? AND status='queued'
            """, (folder,))
            return folder_review_queue.rule(db, folder)

    def documents(self, folder, offset=0, limit=50):
        if not 0 <= offset <= 2**31 - 1 or not 1 <= limit <= 100:
            raise ValueError('Недопустимый диапазон списка документов')
        with closing(self.store.connect()) as db, db:
            self._require(db, folder)
            rows = db.execute('''SELECT d.id,d.name,d.extension,d.size FROM smart_folder_files m
                JOIN files d ON d.id=m.file WHERE m.folder=? ORDER BY m.rowid
                LIMIT ? OFFSET ?''', (folder, limit + 1, offset)).fetchall()
        return {'files': [{**dict(row), 'url': f"/api/files/{row['id']}/download"} for row in rows[:limit]],
                'next_offset': offset + limit if len(rows) > limit else -1}

    def memberships(self, file, selected):
        if not selected:
            return []
        placeholders = ','.join('?' for _ in selected)
        with closing(self.store.connect()) as db:
            rows = db.execute(f'''SELECT f.id,f.name FROM smart_folder_files m
                JOIN smart_folders f ON f.id=m.folder WHERE m.file=? AND m.folder IN ({placeholders})''',
                              [file, *selected])
            names = {row['id']: row['name'] for row in rows}
        return [{'id': folder, 'name': names[folder]} for folder in selected if folder in names]
