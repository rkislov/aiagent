"""Private, immutable Office attachments. No caller-supplied filesystem paths."""
import hashlib
import io
import json
import os
import re
import sqlite3
import time
import zipfile
import zlib
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore
from uuid import uuid4

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from .document_import import (
    CONVERT_FORMATS, IMPORT_MIME, LEGACY_MIME, MAX_FILE, MAX_FILE_MIB, ODF_MIME,
    OOXML_IMPORT_PARTS, TEXT_MIME, decode_text,
)
from .image_files import IMAGE_MIME, check_image

MAX_EXPANDED_MIB = 2 * MAX_FILE_MIB
MAX_STORAGE_BYTES = 1024 ** 3
COPY_CHUNK_SIZE = 1024 * 1024
HYPERLINK_PREFIXES = ('https://', 'http://', 'mailto:', 'consultantplus://')
MIME = {'docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        'xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'pptx':'application/vnd.openxmlformats-officedocument.presentationml.presentation'} | IMPORT_MIME | IMAGE_MIME
OOXML_PARTS = {'docx': 'word/document.xml', 'xlsx': 'xl/workbook.xml',
               'pptx': 'ppt/presentation.xml'} | OOXML_IMPORT_PARTS
ANALYSIS_VERSION = 1
DOCUMENT_ANALYSIS = BoundedSemaphore(1)


class OfficeFileError(ValueError):
    """A validation error whose message is safe to show in the upload audit."""


def check_package(data, extension):
    _check_package(io.BytesIO(data), len(data), extension)


def _check_package(stream, size, extension):
    if extension not in MIME:
        raise OfficeFileError('Неподдерживаемый формат документа')
    if not 0 < size <= MAX_FILE:
        raise OfficeFileError(f'Нужен непустой файл размером до {MAX_FILE_MIB} МиБ')
    try:
        if extension not in OOXML_PARTS and extension not in ODF_MIME:
            _check_non_zip(stream, extension)
            return
        with zipfile.ZipFile(stream) as archive:
            entries=archive.infolist()
            if len(entries) > 2000:
                raise OfficeFileError('Внутри Office-документа больше 2000 частей')
            if sum(x.file_size for x in entries) > MAX_EXPANDED_MIB * 1024 * 1024:
                raise OfficeFileError(f'Распакованный документ превышает {MAX_EXPANDED_MIB} МиБ')
            names=[x.filename for x in entries]
            if len(set(names)) != len(names):
                raise OfficeFileError('Внутри Office-документа есть части с одинаковыми именами')
            if extension in ODF_MIME:
                if ('content.xml' not in names or 'mimetype' not in names
                        or archive.getinfo('mimetype').file_size > 256
                        or archive.read('mimetype') != ODF_MIME[extension].encode('ascii')):
                    raise OfficeFileError('Формат содержимого не соответствует расширению файла')
            elif OOXML_PARTS[extension] not in names or '[Content_Types].xml' not in names:
                raise OfficeFileError('Формат содержимого не соответствует расширению файла')
            for entry in entries:
                name=entry.filename.lower()
                if entry.flag_bits & 1:
                    raise OfficeFileError('В Office-документе есть зашифрованная часть')
                if 'vbaproject' in name or (extension in ODF_MIME and name.startswith(('basic/', 'scripts/'))):
                    raise OfficeFileError('Документ содержит макросы')
                if '/embeddings/' in name:
                    raise OfficeFileError('Документ содержит встроенный объект')
                if '/externallinks/' in name:
                    raise OfficeFileError('Документ содержит внешние связи')
                if entry.file_size > MAX_FILE:
                    raise OfficeFileError('В документе слишком большой вложенный файл')
                if name.endswith(('.xml','.rels')):
                    if entry.file_size > 10_000_000:
                        raise OfficeFileError('В документе слишком большой раздел XML. Разделите документ на несколько файлов.')
                    node=ElementTree.fromstring(archive.read(entry))
                    if extension in ODF_MIME and any(
                        item.tag.endswith('}encryption-data') for item in node.iter()
                    ):
                        raise OfficeFileError('Документ защищён паролем')
                    if name.endswith('.rels'):
                        for rel in node:
                            if rel.get('TargetMode') != 'External':
                                continue
                            if not rel.get('Type', '').endswith('/hyperlink'):
                                raise OfficeFileError('Документ содержит внешние подключения')
                            if not rel.get('Target', '').lower().startswith(HYPERLINK_PREFIXES):
                                raise OfficeFileError('Документ содержит гиперссылку с неподдерживаемым протоколом')
                    if name == '[content_types].xml':
                        for item in node:
                            content_type = item.get('ContentType', '').lower()
                            if extension == 'xlsb' and content_type == 'application/vnd.ms-excel.sheet.binary.macroenabled.main':
                                continue
                            if 'macroenabled' in content_type:
                                raise OfficeFileError('Документ содержит макросы')
    except DefusedXmlException as exc:
        raise OfficeFileError('Документ содержит запрещённую разметку XML') from exc
    except ElementTree.ParseError as exc:
        raise OfficeFileError('Повреждён XML внутри Office-документа') from exc
    except (zipfile.BadZipFile, KeyError, UnicodeError, zlib.error) as exc:
        raise OfficeFileError('Повреждённый Office-документ') from exc
    except NotImplementedError as exc:
        raise OfficeFileError('В документе используется неподдерживаемый метод сжатия') from exc


def _check_non_zip(stream, extension):
    if extension in IMAGE_MIME:
        try:
            check_image(stream, extension)
        except ValueError as exc:
            raise OfficeFileError(str(exc)) from None
        return
    head = stream.read(1024)
    if extension == 'pdf':
        valid = b'%PDF-' in head
    elif extension in LEGACY_MIME:
        valid = head.startswith(bytes.fromhex('d0cf11e0a1b11ae1'))
    elif extension == 'rtf':
        valid = head.lstrip().startswith(b'{\\rtf')
    elif extension in TEXT_MIME:
        # Inspect a preview without treating a partial UTF-8/16 character as binary.
        try:
            decode_text(head, preview=True)
        except ValueError as exc:
            raise OfficeFileError(str(exc)) from None
        valid = True
    else:
        stream.seek(0)
        content = stream.read(10_000_001)
        if len(content) > 10_000_000:
            raise OfficeFileError('Раздел XML превышает 10 МБ')
        node = ElementTree.fromstring(content)
        namespace = 'urn:oasis:names:tc:opendocument:xmlns:office:1.0'
        expected = {'fodt': 'text', 'fods': 'spreadsheet', 'fodp': 'presentation'}[extension]
        valid = node.tag == f'{{{namespace}}}document' and node.find(
            f'{{{namespace}}}body/{{{namespace}}}{expected}') is not None
        if node.find(f'{{{namespace}}}scripts') is not None:
            raise OfficeFileError('Документ содержит скрипты')
    if not valid:
        raise OfficeFileError('Формат содержимого не соответствует расширению файла')


class OfficeFiles:
    def __init__(self,root):
        root=Path(root).resolve()
        self.directory=root/'data/office'
        if self.directory.is_symlink() or not self.directory.resolve().is_relative_to(root/'data'):
            raise ValueError('Недопустимое хранилище документов')
        self.directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.db=self.directory/'files.db'
        if self.db.is_symlink():raise ValueError('Недопустимая база документов')
        with self.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY,name TEXT,extension TEXT,size INTEGER,sha256 TEXT,created REAL,source TEXT)')
            db.execute('CREATE INDEX IF NOT EXISTS files_digest ON files(sha256, created DESC)')
            db.execute('''CREATE TABLE IF NOT EXISTS file_trash(
                file TEXT PRIMARY KEY, trashed REAL NOT NULL, folders TEXT NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS analysis(
                file TEXT PRIMARY KEY, sha256 TEXT NOT NULL, version INTEGER NOT NULL, entries TEXT NOT NULL)''')
        self.db.chmod(0o600)

    def connect(self):
        db=sqlite3.connect(self.db,timeout=15)
        db.row_factory=sqlite3.Row
        return db

    def info(self,file_id):
        return self.info_many([file_id])[0]

    @staticmethod
    def _info(row):
        return {**dict(row),'url':'/api/files/'+row['id']+'/download'}

    def info_many(self, file_ids, *, require_files=False):
        ids = list(file_ids)
        if not ids:
            return []
        if any(not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key) for key in ids):
            raise ValueError('Недопустимый ID файла')
        found = {}
        with self.connect() as db:
            db.execute('BEGIN')
            for start in range(0, len(ids), 500):
                batch = ids[start:start+500]
                marks = ','.join('?' for _ in batch)
                rows = db.execute(f'''SELECT * FROM files WHERE id IN ({marks})
                                      AND id NOT IN (SELECT file FROM file_trash)''', batch)
                found.update((row['id'], row) for row in rows)
        if any(key not in found for key in ids):
            raise ValueError('Файл не найден в вашем пространстве')
        if require_files:
            for row in found.values():
                self._path(row)
        return [self._info(found[key]) for key in ids]

    def path(self,file_id):
        return self._path(self.info(file_id))

    def _path(self,row):
        path=self.directory/(row['id']+'.'+row['extension'])
        if path.is_symlink() or not path.is_file():raise ValueError('Файл недоступен')
        return path

    @contextmanager
    def open(self,file_id):
        row=self.info(file_id)
        with self._path(row).open('rb') as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > MAX_FILE:
                raise ValueError('Файл слишком большой')
            if hashlib.file_digest(stream, 'sha256').hexdigest() != row['sha256']:
                raise ValueError('Содержимое файла изменилось')
            stream.seek(0)
            if row['extension'] not in IMAGE_MIME:
                _check_package(stream, size, row['extension'])
                stream.seek(0)
            yield row, stream

    def read(self,file_id):
        with self.open(file_id) as (row, stream):
            return row, stream.read()

    def extract(self, row, stream):
        from .office import extract

        extension = row['extension']
        if extension != 'pdf' and extension not in CONVERT_FORMATS and extension not in IMAGE_MIME:
            return extract(extension, stream)
        key = (row['id'], row['sha256'], ANALYSIS_VERSION)
        with self.connect() as db:
            saved = db.execute('SELECT entries FROM analysis WHERE file=? AND sha256=? AND version=?', key).fetchone()
        if saved is not None:
            return json.loads(saved['entries'])
        if not DOCUMENT_ANALYSIS.acquire(timeout=30):
            raise ValueError('Сервер обрабатывает другой документ. Повторите попытку.')
        try:
            with self.connect() as db:
                saved = db.execute('SELECT entries FROM analysis WHERE file=? AND sha256=? AND version=?', key).fetchone()
            if saved is not None:
                return json.loads(saved['entries'])
            entries = extract(extension, stream)
            with self.connect() as db:
                db.execute('INSERT OR REPLACE INTO analysis VALUES (?,?,?,?)',
                           (*key, json.dumps(entries, ensure_ascii=False)))
        finally:
            DOCUMENT_ANALYSIS.release()
        return entries

    def list(self):
        with self.connect() as db:
            rows = db.execute('''SELECT * FROM files WHERE id NOT IN (SELECT file FROM file_trash)
                                 ORDER BY created DESC LIMIT 100''')
            return [self._info(row) for row in rows]

    def fingerprints(self):
        """Return the active user's full upload index, independent of the recent files list."""
        with self.connect() as db:
            rows = db.execute('''SELECT id,sha256,extension,size,name,created FROM files
                                 WHERE id NOT IN (SELECT file FROM file_trash)
                                 ORDER BY created DESC, rowid DESC''').fetchall()
        fields = ('id', 'sha256', 'extension', 'size', 'name')
        return [{key: row[key] for key in fields} for row in rows if self._intact(row)]

    def _intact(self, row, *, verify=False):
        try:
            path = self._path(row)
            stat = path.stat()
            if stat.st_size != row['size']:
                return False
            # Library files are immutable. Recheck a changed file before advertising
            # its digest, and always verify the bytes when reusing an upload.
            if not verify and stat.st_mtime <= row['created']:
                return True
            with path.open('rb') as stored:
                return hashlib.file_digest(stored, 'sha256').hexdigest() == row['sha256']
        except (OSError, ValueError):
            return False

    def _matching_file(self, db, extension, size, sha256):
        formats = ('jpg', 'jpeg') if extension in ('jpg', 'jpeg') else (extension,)
        rows = db.execute('''SELECT * FROM files WHERE sha256=? AND size=?
                             AND id NOT IN (SELECT file FROM file_trash)
                             ORDER BY created DESC, rowid DESC''', (sha256, size))
        for row in rows:
            if row['extension'] in formats and self._intact(row, verify=True):
                return {**self._info(row), 'reused': True}
        return None

    def save(self,name,data,source='', *, reuse=False):
        return self.save_stream(name, io.BytesIO(data), source, reuse=reuse)

    def save_stream(self,name,stream,source='', *, reuse=False):
        if not isinstance(name,str) or len(name)>180 or any(c in name for c in '/\\\r\n\x00') or not name.strip():
            raise OfficeFileError('Укажите имя файла без каталогов (до 180 символов)')
        extension=Path(name).suffix.lstrip('.').lower()
        size = stream.seek(0, io.SEEK_END)
        stream.seek(0)
        _check_package(stream, size, extension)
        stream.seek(0)
        # Uploads are staged in a private temporary stream. Hash before taking the write lock.
        digest = hashlib.file_digest(stream, 'sha256') if reuse else hashlib.sha256()
        stream.seek(0)
        file_id=uuid4().hex
        path=self.directory/(file_id+'.'+extension)
        try:
            with self.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                # Check under the same lock as insertion so concurrent uploads share one ID.
                if reuse:
                    match = self._matching_file(db, extension, size, digest.hexdigest())
                    if match:
                        return match
                used, = db.execute('SELECT coalesce(sum(size),0) FROM files').fetchone()
                if used + size > MAX_STORAGE_BYTES:
                    raise OfficeFileError('При загрузке будет превышен объём личного хранилища в 1 ГиБ')
                with path.open('xb') as handle:
                    path.chmod(0o600)
                    while chunk := stream.read(COPY_CHUNK_SIZE):
                        if not reuse:
                            digest.update(chunk)
                        handle.write(chunk)
                db.execute('INSERT INTO files VALUES(?,?,?,?,?,?,?)',(file_id,name,extension,size,digest.hexdigest(),time.time(),source))
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return self.info(file_id)
