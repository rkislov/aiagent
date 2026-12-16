"""Private usage caps and a separately authorised administrator ceiling."""
from typing import Annotated

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from superagent.core.budgets import snapshot
from superagent.gateway.models import StrictModel
from .projects import ID, available_project, database

Amount = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]


class Limits(StrictModel):
    user: Amount = 0
    run: Amount = 0
    project: Amount = 0
    project_id: ID | None = None


class Ceiling(StrictModel):
    ceiling: Amount


def register_budgets(app, service, auth, require_admin):
    def own(project_id, changes=None):
        if project_id:
            with database(service) as db:
                if not available_project(service, db, project_id):
                    raise HTTPException(404, 'Проект недоступен')
        elif changes and 'project' in changes:
            raise HTTPException(400, 'Выберите проект')
        data = snapshot(service.operations, project_id or '', changes)
        return JSONResponse(data, headers={'Cache-Control': 'no-store'})

    @app.get('/api/budgets')
    def get_limits(project_id: ID | None = None):
        return own(project_id)

    @app.put('/api/budgets')
    def set_limits(draft: Limits):
        return own(draft.project_id, draft.model_dump(exclude_unset=True, exclude={'project_id'}))

    def account(request, user_id, changes=None):
        require_admin(request)
        with auth.connect() as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, 'Пользователь не найден')
        data = snapshot(auth.service({'id': user_id}).operations, changes=changes)
        return JSONResponse({'ceiling': data['ceiling'], 'used': data['user']['used']},
                            headers={'Cache-Control': 'no-store'})

    @app.get('/api/users/{user_id}/budget')
    def get_ceiling(request: Request, user_id: ID):
        return account(request, user_id)

    @app.put('/api/users/{user_id}/budget')
    def set_ceiling(request: Request, user_id: ID, draft: Ceiling):
        return account(request, user_id, draft.model_dump())
