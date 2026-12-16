from contextlib import closing
from typing import Literal

from fastapi import HTTPException, Request, Response
from pydantic import Field

from superagent.gateway.models import StrictModel
from .projects import ID, database, lookup
from .prompts import destinations


class Grant(StrictModel):
    version: str = Field(min_length=1, max_length=64)
    revision: ID | None = None
    group_ids: list[ID] = Field(max_length=100)


def register_team(app, service, auth, lock):
    @app.get('/api/team/{kind}')
    def catalog(kind: Literal['projects','guides'], request: Request, response: Response):
        response.headers['Cache-Control'] = 'no-store'
        if not auth:
            return dict(groups=[],owned={},shared=[])
        with closing(auth.connect()) as db:
            groups = destinations(db, request.state.user['id'])
        team = service.registry.team
        return dict(groups=groups, owned=team.owned(kind,{g['id'] for g in groups}),
                    shared=list(team.visible(kind).values()) if kind=='guides' else [])

    @app.put('/api/team/{kind}/{key}')
    def publish(kind: Literal['projects','guides'], key: str, draft: Grant):
        if not auth:
            raise HTTPException(403, 'Войдите в учётную запись')
        team = service.registry.team
        if kind == 'projects':
            with database(service) as db:
                db.execute('BEGIN IMMEDIATE')
                row = lookup(db, key, draft.version)
                return team.publish(kind,key,dict(title=row['title'],instructions=row['instructions']),draft)
        with lock:
            try:
                history = service.registry.versions('guides',key)
            except LookupError:
                raise HTTPException(404,'Личная инструкция не найдена') from None
            if str(history['current']) != draft.version:
                raise HTTPException(409,'Навык изменился. Откройте его заново.')
            return team.publish(kind,key,history['definition'],draft)
