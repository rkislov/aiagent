"""Personal token and USD limits and separately authorised administrator ceilings."""
from decimal import Decimal
from typing import Annotated

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AfterValidator, Field

from superagent.core.budgets import snapshot
from superagent.gateway.models import StrictModel
from .projects import ID, available_project, database

Amount = Annotated[int, Field(strict=True, ge=0, le=1_000_000_000)]


def _precision(value):
    micros = Decimal(str(value)) * 1_000_000
    if micros != int(micros):
        raise ValueError('Укажите сумму в USD с точностью до шести знаков после точки.')
    return value


USD = Annotated[float, Field(strict=True, ge=0, le=1_000_000, allow_inf_nan=False), AfterValidator(_precision)]


class Limits(StrictModel):
    user: Amount = 0
    usd: USD = 0
    run: Amount = 0
    project: Amount = 0
    project_id: ID | None = None


class Ceiling(StrictModel):
    ceiling: Amount = 0
    ceiling_usd: USD = 0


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
        summary = {'ceiling': data['ceiling'], 'used': data['user']['used']}
        usd = data['usd']
        if usd['ceiling'] or usd['used'] or (changes and 'ceiling_usd' in changes):
            summary.update(ceiling_usd=usd['ceiling'], used_usd=usd['used'])
        return JSONResponse(summary, headers={'Cache-Control': 'no-store'})

    @app.get('/api/users/{user_id}/budget')
    def get_ceiling(request: Request, user_id: ID):
        return account(request, user_id)

    @app.put('/api/users/{user_id}/budget')
    def set_ceiling(request: Request, user_id: ID, draft: Ceiling):
        if not draft.model_fields_set:
            raise HTTPException(422, 'Укажите лимит токенов или сумму в USD.')
        return account(request, user_id, draft.model_dump(exclude_unset=True))
