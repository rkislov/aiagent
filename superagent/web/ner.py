"""Platform-wide NER releases. Only fixed-size numeric parameters cross the wire."""
import base64
import json
import time
from contextlib import closing
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field, model_validator

from superagent.gateway.models import StrictModel

# Fixed feature order in frontend/src/ner-model.js, 19 traits × 7 contexts × 6 labels.
FORMAT = 1
SIZE = 19 * 7 * 6
Index = Annotated[int, Field(strict=True, ge=0, le=2**53-1)]
Coefficient = Annotated[int, Field(strict=True, ge=-1_000_000, le=1_000_000)]


class Release(StrictModel):
    format: Literal[1]
    revision: Index
    weights: list[Coefficient] = Field(min_length=SIZE, max_length=SIZE)
    reviewed: Index
    expected: Index
    hits: Index
    extra: Index
    previous_hits: Index
    previous_extra: Index

    @model_validator(mode='after')
    def require_comparison(self):
        if not (self.reviewed and self.expected and self.hits and self.previous_hits <= self.hits <= self.expected):
            raise ValueError('Проверьте результаты обучения.')
        if self.previous_extra < self.extra:
            raise ValueError('Стало больше ложных срабатываний.')
        return self


class Restore(StrictModel):
    revision: Index
    version: Index


def register_ner(app, service, auth, require_admin, require_admin_role):
    register_vault(app, auth, require_admin, require_admin_role)
    def active(db):
        row = db.execute('SELECT id, weights FROM ner_releases WHERE format=? ORDER BY id DESC LIMIT 1',
                         (FORMAT,)).fetchone()
        return dict(format=FORMAT, revision=row[0] if row else 0,
                    weights=json.loads(row[1]) if row and row[1] else None)

    @app.get('/api/privacy/ner')
    def current():
        if not auth:
            return dict(format=FORMAT, revision=0, weights=None)
        with closing(auth.connect()) as db:
            return JSONResponse(active(db), headers={'Cache-Control': 'no-store'})

    @app.get('/api/model-center/ner')
    def versions(request: Request):
        require_admin(request)
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN')
            result = active(db)
            result['history'] = [
                dict(version=i, time=timestamp, restored=source, **json.loads(summary))
                for i, timestamp, source, summary in db.execute(
                    'SELECT id, created, source, summary FROM ner_releases WHERE format=? ORDER BY id DESC LIMIT 20',
                    (FORMAT,))]
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    def save(request, draft):
        require_admin(request)
        actor = request.state.user['id']
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            auth.groups.require_admin(db, actor)
            previous = active(db)
            if draft.revision != previous['revision']:
                raise HTTPException(409, 'Версия изменилась. Обновите модель и повторите проверку.')
            if isinstance(draft, Restore):
                source = draft.version
                row = db.execute('SELECT weights, summary FROM ner_releases WHERE format=? AND id=?',
                                 (FORMAT, source)).fetchone() if source else (None, '{}')
                if not row:
                    raise HTTPException(404, 'Версия не найдена.')
                weights, summary = row
            else:
                source = None
                weights = json.dumps(draft.weights)
                summary = draft.model_dump_json(exclude={'revision', 'weights', 'format'})
            if (json.loads(weights) if weights else None) == previous['weights']:
                raise HTTPException(409, 'Эта модель уже активна.')
            version = db.execute('''INSERT INTO ner_releases(format,created,source,weights,summary)
                                    VALUES(?,?,?,?,?)''', (FORMAT, time.time(), source, weights, summary)).lastrowid
            auth.security_event(db, actor, actor, 'ner_restore' if source is not None else 'ner_publish')
        service.audit.record(agent='model_center', kind='ner_release',
                             output=dict(version=version, restored=source, **json.loads(summary)))
        return {'revision': version}

    @app.post('/api/model-center/ner')
    def publish(request: Request, draft: Release):
        return save(request, draft)

    @app.post('/api/model-center/ner/restore')
    def restore(request: Request, draft: Restore):
        return save(request, draft)


Revision = Annotated[str, Field(strict=True, pattern=r'^[0-9a-f]{32}$')]
MAX_BLOB = 16 * 1024**2
VAULT = '/api/model-center/ner/vault'


class VaultVersion(StrictModel):
    revision: Revision


class VaultWrite(VaultVersion):
    owner: Revision
    previous: Revision | None
    salt: str = Field(min_length=24, max_length=24)
    iv: str = Field(min_length=16, max_length=16)
    ciphertext: str = Field(min_length=44, max_length=4*((MAX_BLOB+2)//3))

    def decode(self):
        try:
            salt, iv, data = (base64.b64decode(value, validate=True)
                              for value in (self.salt, self.iv, self.ciphertext))
            if len(salt) == 16 and len(iv) == 12 and 32 <= len(data) <= MAX_BLOB:
                return salt, iv, data
        except ValueError:
            pass
        raise HTTPException(422, 'Некорректный формат зашифрованного набора.')


def register_vault(app, auth, require_admin, require_admin_role):
    # Personal autosaves never mutate a shared model. Publication and deletion
    # remain separate, explicitly confirmed actions. Never log the envelope.
    def conflict():
        raise HTTPException(409, 'Набор изменён в другой вкладке. Сохраните локальные правки и откройте его заново.')

    @app.get(VAULT)
    def read(request: Request, data: bool = False):
        require_admin_role(request)
        owner = request.state.user['id']
        with closing(auth.connect()) as db:
            row = db.execute('''SELECT revision, updated, salt, iv, CASE WHEN ? THEN ciphertext END
                                FROM ner_vaults WHERE owner=?''', (data, owner)).fetchone()
        result = dict(owner=owner, revision=row[0] if row else None, updated=row[1] if row else None)
        if row and data:
            for field, raw in zip(('salt','iv','ciphertext'), row[2:]):
                result[field] = base64.b64encode(raw).decode('ascii')
        return JSONResponse(result, headers={'Cache-Control': 'no-store'})

    @app.put(VAULT)
    def autosave(request: Request, draft: VaultWrite):
        require_admin_role(request)
        owner = request.state.user['id']
        if draft.owner != owner:
            conflict()
        salt, iv, data = draft.decode()
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            auth.groups.require_admin(db, owner)
            row = db.execute('SELECT revision, salt, iv FROM ner_vaults WHERE owner=?', (owner,)).fetchone()
            if draft.previous != (row[0] if row else None) or draft.previous == draft.revision:
                conflict()
            if row and (row[1] != salt or row[2] == iv):
                conflict()
            now = time.time()
            db.execute('''INSERT INTO ner_vaults(owner,revision,salt,iv,ciphertext,updated)
                          VALUES(?,?,?,?,?,?) ON CONFLICT(owner) DO UPDATE SET
                          revision=excluded.revision,iv=excluded.iv,ciphertext=excluded.ciphertext,
                          updated=excluded.updated''', (owner, draft.revision, salt, iv, data, now))
        return {'revision': draft.revision, 'updated': now}

    @app.post(VAULT+'/remove')
    def remove(request: Request, version: VaultVersion):
        require_admin(request)
        owner = request.state.user['id']
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            auth.groups.require_admin(db, owner)
            if not db.execute('DELETE FROM ner_vaults WHERE owner=? AND revision=?',
                              (owner,version.revision)).rowcount:
                conflict()
            auth.security_event(db, owner, owner, 'ner_vault_removed')
        return {'revision': None, 'updated': None}
