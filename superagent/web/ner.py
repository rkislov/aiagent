"""Platform-wide NER releases. Only fixed-size numeric parameters cross the wire."""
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


def register_ner(app, service, auth, require_admin):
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
