"""Administrative catalogue and privacy rules. No prompts, keys, or endpoints in the overview."""
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from typing import Annotated, Literal

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from superagent.core import model_health, model_policy as policy
from superagent.core.budgets import BudgetExceeded
from superagent.core.model_routing import model_rates
from superagent.core.providers import factory
from superagent.core.providers.base import failover_reason
from superagent.core.providers.capabilities import provider_reasoning
from superagent.core.providers.pool import effective_providers
from superagent.gateway.models import StrictModel
from . import routing
from .projects import ID, database, shared_projects, unpack

Ref = Annotated[str, Field(min_length=3, max_length=512)]


class Target(StrictModel):
    scope: Literal['all', 'user', 'group', 'project']
    target: str = Field(pattern=r'^(all|[0-9a-f]{32})$')


class Grant(Target):
    mode: Literal['normal', 'masked', 'local']
    models: list[Ref] | None = Field(min_length=1, max_length=1024)


class UserModels(StrictModel):
    models: list[Ref] | None = Field(min_length=1, max_length=1024)
    revision: str = Field(pattern=r'^[0-9a-f]{64}$')


class Probe(StrictModel):
    model: Ref


def _projects(service):
    with database(service) as db:
        return [{'id': row['id'], 'name': unpack(row)['title']}
                for row in db.execute('SELECT * FROM projects ORDER BY rowid DESC')]


def _options(service):
    return {row[0]: row for row in routing._options(service.config, True, management=True)
            if not routing._stock_model(row[0], row[1]) or
            routing.read_timings(service.root, service.config, [row[0]])}


def _bindings(models, fingerprints):
    if models is None:
        return None
    if set(models) - fingerprints.keys():
        raise HTTPException(400, 'Список моделей изменился. Обновите страницу.')
    return json.dumps({ref: fingerprints[ref] for ref in models})


def _user_models(db, uid, config, options, fingerprints):
    """Preview shared chat grants with the same intersection as live dispatch."""
    user = db.execute('SELECT admin FROM users WHERE id=?', (uid,)).fetchone()
    if not user:
        raise HTTPException(404, 'Пользователь не найден.')
    rules = policy.applicable_rules(db, uid)
    mode, raw = next(((mode, raw) for scope, mode, raw in rules if scope == 'user'), ('normal', None))
    saved = json.loads(raw) if raw is not None else None
    current = policy.intersect(rules, bool(user[0]))
    # Preview a selection containing the whole catalogue. The target's own
    # connections can shadow a shared name and must not inherit its authority.
    inherited = [rule for rule in rules if rule[0] != 'user']
    selectable = policy.intersect([*inherited, ('user', mode, json.dumps(fingerprints))], bool(user[0]))
    providers = effective_providers(config)

    def permitted(access):
        return [ref for ref in options if (endpoint := providers.get(ref.partition(':')[0]))
                and access.permits(config, ref, endpoint)]

    rows = [dict(model=ref, provider=ref.partition(':')[0], enabled=rule.enabled, trusted=trusted,
                 local=policy.local_model(endpoint, ref.partition(':')[2]))
            for ref, endpoint, rule, trusted, *_ in options.values()]
    effective = None if current.bindings is None and current.mode == 'normal' else permitted(current)
    data = dict(mode=mode, models=list(saved) if saved is not None else None, options=rows,
                unavailable=[ref for ref, value in (saved or {}).items() if fingerprints.get(ref) != value],
                effective=dict(mode=current.mode, models=effective), eligible=permitted(selectable))
    # Detect a new endpoint under the same name as well as a concurrent policy edit.
    version = json.dumps([uid, raw, data, fingerprints], sort_keys=True)
    data['revision'] = hashlib.sha256(version.encode()).hexdigest()
    return data


def _endpoint(service, ref):
    row = _options(service).get(ref)
    if not row:
        raise HTTPException(404, 'Модель недоступна. Обновите список.')
    return row[1]


def _redactor(config):
    choices = config.privacy_models()
    if not choices:
        return None
    name, p = choices[0]
    return {'model': f'{name}:{p.privacy_model}', 'local': policy.local_model(p, p.privacy_model),
            'browser': p.browser_ollama(), 'conflict': len({policy.fingerprint(f'{n}:{ep.privacy_model}', ep)
                                                            for n,ep in choices}) > 1}


def register_center(app, service, auth, require_admin, tests_lock):
    @app.get('/api/model-center')
    def overview(request: Request):
        require_admin(request)
        uid = request.state.user['id']
        config = service.config
        options = _options(service)
        metrics = model_health.snapshot(config, {ref: row[1] for ref, row in options.items()})
        models = []
        for ref, endpoint, rule, trusted, vision, reasoning in options.values():
            name, _, model = ref.partition(':')
            price_in, price_out = model_rates(endpoint, model) or (None, None)
            models.append(dict(model=ref, provider=name, enabled=rule.enabled, trusted=trusted,
                               vision=vision, reasoning=reasoning, local=policy.local_model(endpoint, model),
                               input_usd=price_in, output_usd=price_out, **metrics[ref]))
        users = [dict(id=user['id'], username=user['username']) for user in auth.list_users(uid)]
        groups = auth.groups.list(uid)
        projects = _projects(service)
        with closing(auth.connect()) as db:
            policies = [dict(scope=scope, target=target, mode=mode,
                             models=list(json.loads(raw)) if raw is not None else None)
                        for scope,target,mode,raw in db.execute(
                            'SELECT scope,target,mode,bindings FROM model_policies ORDER BY scope,target')
                        if scope != 'project' or any(p['id'] == target for p in projects)]
        return JSONResponse(dict(models=models, users=users, groups=groups, projects=projects,
                                 policies=policies, redactor=_redactor(config)),
                            headers={'Cache-Control': 'no-store'})

    def save(request, draft):
        require_admin(request)
        deleting = not isinstance(draft, Grant)
        scope, target = draft.scope, draft.target
        if scope == 'project' and not any(p['id'] == target for p in _projects(service)):
            raise HTTPException(404, 'Проект недоступен.')
        bindings = None
        if not deleting and draft.models is not None:
            options = _options(service)
            bindings = _bindings(draft.models, {ref: policy.fingerprint(ref, row[1])
                                                for ref, row in options.items()})
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            auth.groups.require_admin(db, request.state.user['id'])
            if ((scope == 'all' and target != 'all') or
                    (scope == 'user' and not db.execute('SELECT 1 FROM users WHERE id=?',(target,)).fetchone()) or
                    (scope == 'group' and not db.execute('SELECT 1 FROM user_groups WHERE id=?',(target,)).fetchone())):
                raise HTTPException(404, 'Получатель правила не найден.')
            if deleting:
                db.execute('DELETE FROM model_policies WHERE scope=? AND target=?', (scope, target))
            else:
                db.execute('INSERT OR REPLACE INTO model_policies VALUES(?,?,?,?)',
                           (scope, target, draft.mode, bindings))
        service.audit.record(agent='model_center', kind='policy_delete' if deleting else 'policy_change',
                             output=draft.model_dump())
        return {'ok': True}

    @app.put('/api/model-center/policy')
    def put_policy(request: Request, draft: Grant):
        return save(request, draft)

    @app.delete('/api/model-center/policy')
    def delete_policy(request: Request, draft: Target):
        return save(request, draft)

    def user_models(request, user_id, draft=None):
        require_admin(request)
        with closing(auth.connect()) as db:
            if not db.execute('SELECT 1 FROM users WHERE id=?', (user_id,)).fetchone():
                raise HTTPException(404, 'Пользователь не найден.')
        # Initialise the target's configuration before entering a write transaction.
        config = auth.service({'id': user_id}).config
        options = _options(service)
        fingerprints = {ref: policy.fingerprint(ref, row[1]) for ref, row in options.items()}
        with closing(auth.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE' if draft else 'BEGIN')
            auth.groups.require_admin(db, request.state.user['id'])
            data = _user_models(db, user_id, config, options, fingerprints)
            if draft is None:
                return JSONResponse(data, headers={'Cache-Control': 'no-store'})
            if data['revision'] != draft.revision:
                raise HTTPException(409, 'Настройки доступа или модели изменились. Обновите список.')
            bindings = _bindings(draft.models, fingerprints)
            remove = bindings is None and data['mode'] == 'normal'
            if remove:
                db.execute("DELETE FROM model_policies WHERE scope='user' AND target=?", (user_id,))
            else:
                # This editor can never relax an existing local or masked requirement.
                db.execute("""INSERT INTO model_policies VALUES('user',?, 'normal',?)
                              ON CONFLICT(scope,target) DO UPDATE SET bindings=excluded.bindings""",
                           (user_id, bindings))
        service.audit.record(agent='model_center', kind='policy_delete' if remove else 'policy_change',
                             output=dict(scope='user', target=user_id, mode=data['mode'], models=draft.models))
        return {'ok': True}

    @app.get('/api/users/{user_id}/models')
    def get_user_models(request: Request, user_id: ID):
        return user_models(request, user_id)

    @app.put('/api/users/{user_id}/models')
    def set_user_models(request: Request, user_id: ID, draft: UserModels):
        return user_models(request, user_id, draft)

    @app.post('/api/model-center/reset')
    def reset(request: Request, draft: Probe):
        require_admin(request)
        endpoint = _endpoint(service, draft.model)
        try:
            model_health.reset_pause(service.config, draft.model, endpoint)
        except (sqlite3.Error, OSError):
            raise HTTPException(503, 'Не удалось снять паузу. Попробуйте позже.') from None
        service.audit.record(agent='model_center',kind='model_reset',output={'model':draft.model})
        return {'ok':True}

    @app.post('/api/model-center/test')
    def test_model(request: Request, draft: Probe):
        require_admin(request)
        endpoint = _endpoint(service, draft.model)
        if not tests_lock.acquire(blocking=False):
            raise HTTPException(429, 'Идёт проверка других подключений. Повторите позже.')
        started = time.monotonic()
        result = {'ok':False}
        try:
            name, _, model = draft.model.partition(':')
            with policy.model_scope(mode=policy.current(service.config).mode):
                client = factory.configured_provider(name, endpoint, model, service.config)
                client.timeout = min(30, service.config.model_timeout)
                client.output_limit = 64
                effort = provider_reasoning(endpoint, model, 'auto', complexity='simple')
                if effort is not None:
                    client.reasoning = effort
                answer = client.chat([{'role':'user','content':'Reply OK'}], [])
            if not answer.get('content'):
                raise ValueError('empty')
            result['ok'] = True
        except (BudgetExceeded, policy.PolicyDenied) as exc:
            result['error'] = str(exc)
        except Exception as exc:
            result['error'] = failover_reason(exc) or 'Проверьте доступ и настройки подключения.'
        finally:
            tests_lock.release()
        result['ms'] = round((time.monotonic() - started)*1000)
        service.audit.record(agent='model_center', kind='model_test', output={'model':draft.model},
                             duration_ms=result['ms'],status='ok' if result['ok'] else 'error')
        return result


def workspace_policy(service, auth, providers):
    """Expose just this account's effective rules, not memberships or other people's policies."""
    def describe(rule):
        refs = None
        if rule.bindings is not None or rule.mode != 'normal':
            refs = [f'{name}:{m}' for name, endpoint in providers.items() for m in endpoint.models
                    if rule.permits(service.config, f'{name}:{m}', endpoint)]
        return {'mode':rule.mode, 'models':refs}
    data = describe(policy.current(service.config))
    data['projects'] = {}
    if auth:
        with closing(auth.connect()) as db:
            targets = {row[0] for row in db.execute("SELECT target FROM model_policies WHERE scope='project'")}
            if targets:
                targets.update(row[0] for row in db.execute(
                    "SELECT id FROM model_project_sources WHERE source IN "
                    "(SELECT target FROM model_policies WHERE scope='project')"))
        if targets:
            visible = {project['id'] for project in _projects(service)} | set(shared_projects(service))
            for key in visible & targets:
                data['projects'][key] = describe(policy.current(service.config, key))
    return data
