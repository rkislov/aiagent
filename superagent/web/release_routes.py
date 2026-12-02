"""Browser endpoints for preparing and approving a release publication."""

from fastapi import BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import Field, StrictBool
from uuid import uuid4
from typing import Literal

from superagent.gateway.models import StrictModel
from superagent.integrations.hub import Hub
from superagent.integrations.release_catalog import confluence_parent_options, release_options, space_details
from superagent.releases import ReleaseConflict, ReleaseStore, SOURCES, TASK_LIMIT, collect_release, confluence_signature, publish_release


class ReleaseLaunch(StrictModel):
    name: str = Field(min_length=1, max_length=200)
    jira_project: str = Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')
    jira_version: str = Field(min_length=1, max_length=255)
    jira_version_id: str | None = Field(default=None, pattern=r'^[1-9][0-9]{0,19}$')
    redmine_project: str = Field(pattern=r'^[A-Za-z0-9_-]{1,100}$')
    redmine_version: str = Field(pattern=r'^[1-9][0-9]{0,19}$')
    redmine_version_name: str = Field(default='', max_length=255)


class ReleaseDraft(StrictModel):
    revision: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=255)
    markdown: str = Field(min_length=1, max_length=100_000)
    space: str = Field(min_length=1, max_length=255)
    parent_id: str = Field(default='', max_length=20)


class ReviewId(StrictModel):
    preview_id: str = Field(pattern=r'^[a-f0-9]{32}$')


class PublishDecision(ReviewId):
    approved: StrictBool


def public_run(run):
    review = run.get('review')
    if not review:
        return run
    fields = ('id', 'server', 'space', 'parent_id', 'parent_title', 'space_details')
    return {**run, 'review': {name: review[name] for name in fields if name in review}}


def register_release_routes(app, get_platform, auth):
    @app.exception_handler(ReleaseConflict)
    async def release_conflict(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=409)

    def get_run(store, run_id):
        run = store.get(run_id)
        if run is None:
            raise HTTPException(404, 'Подготовка релиза не найдена')
        return run

    def assert_review(run, preview_id):
        if (run.get('review') or {}).get('id') != preview_id:
            raise ReleaseConflict('Предпросмотр обновился. Проверьте текущий черновик.')

    @app.get('/api/releases')
    def list_releases():
        platform = get_platform()
        connections = platform.config.connections
        return JSONResponse({
            'runs': [{key: run[key] for key in ('id', 'step', 'title', 'created')}
                     for run in ReleaseStore(platform.root).recent()],
            'connections': {name: bool(cfg.enabled and cfg.key()) for name, cfg in
                            ((name, getattr(connections, name)) for name in (*SOURCES, 'confluence'))},
            'confluence_edition': connections.confluence.edition, 'task_limit': TASK_LIMIT,
        }, headers={'Cache-Control': 'private, no-store'})

    @app.post('/api/releases', status_code=202)
    def start_release(draft: ReleaseLaunch, background_tasks: BackgroundTasks):
        platform = get_platform()
        config = platform.config.model_copy(deep=True)
        for source, label in [('jira', 'Jira'), ('redmine', 'Redmine')]:
            cfg = getattr(config.connections, source)
            if not cfg.enabled or not cfg.key():
                raise ValueError(f'Настройте личное подключение {label}')
        launch = draft.model_dump()
        launch['name'] = launch['name'].strip()
        launch['jira_version'] = launch['jira_version'].strip()
        if not launch['name'] or not launch['jira_version']:
            raise ValueError('Укажите название релиза и версию Jira')
        store = ReleaseStore(platform.root)
        run = store.create(launch)
        background_tasks.add_task(collect_release, store, run, Hub(config), platform.audit)
        return run

    @app.get('/api/releases/options/{source}')
    def list_options(source: Literal['jira', 'redmine', 'confluence'], project: str = Query('', max_length=100),
                     cursor: str = Query('', max_length=4000), q: str = Query('', max_length=120)):
        platform = get_platform()
        hub = Hub(platform.config.model_copy(deep=True))
        return JSONResponse(release_options(hub, source, project, cursor, query=q), headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/releases/options/confluence/pages')
    def list_parent_pages(space: str = Query(min_length=1, max_length=255), cursor: str = Query('', max_length=4000),
                          q: str = Query('', max_length=120)):
        hub = Hub(get_platform().config.model_copy(deep=True))
        return JSONResponse(confluence_parent_options(hub, space, cursor, title=q), headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/releases/{run_id}')
    def release_run(run_id: str):
        return JSONResponse(public_run(get_run(ReleaseStore(get_platform().root), run_id)),
                            headers={'Cache-Control': 'private, no-store'})

    @app.post('/api/releases/{run_id}/preview')
    def prepare_preview(run_id: str, draft: ReleaseDraft):
        platform = get_platform()
        store = ReleaseStore(platform.root)
        run = get_run(store, run_id)
        if run['step'] != 'draft' or run['revision'] != draft.revision:
            raise ReleaseConflict('Черновик обновился. Проверьте актуальную версию.')
        hub = platform.runner.builtins
        edition = hub.config.connections.confluence.edition
        space = draft.space.strip()
        parent_id = draft.parent_id.strip()
        payload = {'page_id': '', 'title': draft.title.strip(), 'markdown': draft.markdown,
                   'space_id': space if edition == 'cloud' else '', 'space_key': space if edition == 'server' else '',
                   'parent_id': parent_id}
        plan = hub.prepare_write('confluence_publish_release', payload)
        destination = {'space': space, 'parent_id': parent_id, 'parent_title': (plan.parent or {}).get('title', ''),
                       'space_details': space_details(plan.hub, space)}
        review = {**destination, 'id': uuid4().hex, 'server': plan.preview['server'], 'payload': payload,
                  'signature': confluence_signature(plan.hub.config)}
        return public_run(store.change(run, step='review', title=payload['title'], markdown=draft.markdown,
                                       destination=destination, review=review, error=None))

    @app.post('/api/releases/{run_id}/edit')
    def edit_preview(run_id: str, draft: ReviewId):
        store = ReleaseStore(get_platform().root)
        run = get_run(store, run_id)
        if run['step'] != 'review':
            raise ReleaseConflict('Этот предпросмотр уже закрыт.')
        assert_review(run, draft.preview_id)
        return public_run(store.change(run, step='draft', review=None))

    @app.post('/api/releases/{run_id}/publish', status_code=202)
    def confirm_publish(run_id: str, draft: PublishDecision, request: Request, background_tasks: BackgroundTasks):
        if not draft.approved:
            raise HTTPException(400, 'Подтвердите публикацию явно')
        platform = get_platform()
        store = ReleaseStore(platform.root)
        run = get_run(store, run_id)
        assert_review(run, draft.preview_id)
        if run['step'] in ('publishing', 'published'):
            return public_run(run)
        if run['step'] != 'review':
            raise ReleaseConflict('Этот запуск нельзя опубликовать повторно. Проверьте результат в Confluence.')

        cookie = request.cookies.get('session')
        uid = request.state.user['id'] if auth else None

        def can_publish():
            return not auth or (auth.user(cookie) or {}).get('id') == uid

        run = store.change(run, step='publishing')
        background_tasks.add_task(publish_release, store, run, platform, can_publish)
        return public_run(run)
