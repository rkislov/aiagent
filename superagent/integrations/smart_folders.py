"""Private document collections. Membership references immutable Office files."""

from uuid import uuid4

from .office_files import OfficeFiles


class SmartFolders:
    def __init__(self, root):
        self.store = OfficeFiles(root)
        with self.store.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS smart_folders (id TEXT PRIMARY KEY, name TEXT NOT NULL, created INTEGER NOT NULL DEFAULT (strftime('%s','now')))")
            db.execute('''CREATE TABLE IF NOT EXISTS smart_folder_files (
                folder TEXT NOT NULL, file TEXT NOT NULL, PRIMARY KEY (folder, file))''')

    def list(self):
        with self.store.connect() as db:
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
        with self.store.connect() as db:
            if folder:
                self._require(db, folder)
                db.execute('UPDATE smart_folders SET name=? WHERE id=?', (name, folder))
            else:
                folder = uuid4().hex
                db.execute('INSERT INTO smart_folders(id,name) VALUES (?,?)', (folder, name))
        return {'id': folder, 'name': name}

    def delete(self, folder):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            db.execute('DELETE FROM smart_folder_files WHERE folder=?', (folder,))
            db.execute('DELETE FROM smart_folders WHERE id=?', (folder,))

    def add(self, folder, files):
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            self._require(db, folder)
            for file in dict.fromkeys(files):
                if not db.execute('SELECT 1 FROM files WHERE id=?', (file,)).fetchone():
                    raise ValueError('Файл не найден в вашем пространстве')
                db.execute('INSERT OR IGNORE INTO smart_folder_files VALUES (?,?)', (folder, file))

    def remove(self, folder, file):
        with self.store.connect() as db:
            self._require(db, folder)
            db.execute('DELETE FROM smart_folder_files WHERE folder=? AND file=?', (folder, file))

    def documents(self, folder, offset=0, limit=50):
        if not 0 <= offset <= 2**31 - 1 or not 1 <= limit <= 100:
            raise ValueError('Недопустимый диапазон списка документов')
        with self.store.connect() as db:
            self._require(db, folder)
            rows = db.execute('''SELECT d.id,d.name,d.extension,d.size FROM smart_folder_files m
                JOIN files d ON d.id=m.file WHERE m.folder=? ORDER BY m.rowid
                LIMIT ? OFFSET ?''', (folder, limit + 1, offset)).fetchall()
        return {'files': [{**dict(row), 'url': f"/api/files/{row['id']}/download"} for row in rows[:limit]],
                'next_offset': offset + limit if len(rows) > limit else -1}
