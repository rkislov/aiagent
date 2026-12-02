"""Persisted release runs for one workspace."""

import hashlib
import json
import sqlite3
import time
from contextlib import closing
from uuid import uuid4

from superagent.integrations.workflows import release_task_lines, release_text


SOURCES = ('jira', 'redmine')
ACTIVE = ('jira', 'redmine', 'publishing')
TASK_LIMIT = 200
STALE_AFTER = 900


class ReleaseConflict(ValueError):
    pass


class ReleaseStore:
    def __init__(self, root):
        self.path = root / 'data/releases.db'
        with closing(self.connect()) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS release_runs(
                id TEXT PRIMARY KEY, revision INTEGER NOT NULL, created REAL NOT NULL, payload TEXT NOT NULL
            )''')

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def create(self, launch):
        now = time.time()
        run = {'id': uuid4().hex, 'revision': 1, 'created': now, 'updated': now, 'step': 'jira',
               'launch': launch, 'title': 'Релиз ' + launch['name'], 'sources': {}}
        with closing(self.connect()) as db, db:
            db.execute('INSERT INTO release_runs VALUES(?,?,?,?)', (run['id'], 1, now, json.dumps(run, ensure_ascii=False)))
        return run

    def get(self, run_id):
        with closing(self.connect()) as db:
            row = db.execute('SELECT payload FROM release_runs WHERE id=?', (run_id,)).fetchone()
        return self._recover(json.loads(row[0])) if row else None

    def recent(self):
        with closing(self.connect()) as db:
            rows = db.execute('SELECT payload FROM release_runs ORDER BY created DESC LIMIT 25').fetchall()
        return [self._recover(json.loads(row[0])) for row in rows]

    def change(self, previous, **changes):
        run = {**previous, **changes, 'revision': previous['revision'] + 1, 'updated': time.time()}
        with closing(self.connect()) as db, db:
            updated = db.execute('UPDATE release_runs SET payload=?, revision=? WHERE id=? AND revision=?',
                                 (json.dumps(run, ensure_ascii=False), run['revision'], run['id'], previous['revision']))
            if updated.rowcount != 1:
                raise ReleaseConflict('Процесс обновился. Откройте актуальный шаг.')
        return run

    def _recover(self, run):
        if run['step'] not in ACTIVE or time.time() - run['updated'] < STALE_AFTER:
            return run
        if run['step'] == 'publishing':
            return self.change(run, step='verify_publication', error='Публикация прервалась. Проверьте страницу в Confluence.')
        return self.change(run, step='failed', failed_step=run['step'], error='Сбор задач прервался. Запустите сбор ещё раз.')


def confluence_signature(config):
    cfg = config.connections.confluence
    keys = [cfg.enabled, cfg.url, cfg.edition, cfg.auth_mode, cfg.username, cfg.key()]
    return hashlib.sha256(json.dumps(keys).encode()).hexdigest()


def collect_release(store, run, hub, audit):
    launch = run['launch']
    sources = {}
    sections = []
    for source in SOURCES:
        try:
            notes = hub.release_notes({'service': source, 'project': launch[source + '_project'],
                                       'release': launch[source + '_version'], 'limit': TASK_LIMIT},
                                      jira_version_id=launch.get('jira_version_id') if source == 'jira' else None)['notes']
            sources[source] = {'count': notes['examined'], 'truncated': notes['truncated']}
            label = 'Jira' if source == 'jira' else 'Redmine'
            sections.extend([f"## {label} · {release_text(launch[source + '_project'])}", '',
                             *release_task_lines(notes['tasks'], level=3)])
            if notes['truncated']:
                sections.extend([f'Выборка неполная. Показаны первые {TASK_LIMIT} задач.', ''])
        except Exception as exc:
            store.change(run, step='failed', failed_step=source, error=audit.redact(str(exc)))
            return
        if source == 'jira':
            run = store.change(run, step='redmine', sources=sources.copy())
    markdown = '\n'.join([f"# {release_text(run['title'])}", '', *sections]).strip()
    store.change(run, step='draft', markdown=markdown, sources=sources)


def publish_release(store, run, platform, can_publish):
    review = run['review']
    hub = platform.runner.builtins
    try:
        if confluence_signature(hub.config) != review['signature']:
            raise ValueError('Подключение Confluence изменилось. Подготовьте новый предпросмотр.')
        plan = hub.prepare_write('confluence_publish_release', review['payload'])
        if plan.preview['server'] != review['server'] or confluence_signature(plan.hub.config) != review['signature']:
            raise ValueError('Подключение Confluence изменилось. Подготовьте новый предпросмотр.')
        if review.get('parent_title') and (plan.parent or {}).get('title') != review['parent_title']:
            raise ValueError('Название родительской страницы изменилось. Подготовьте новый предпросмотр.')
        if not can_publish():
            raise PermissionError('Войдите снова и подтвердите публикацию.')
    except Exception as exc:
        store.change(run, step='draft', review=None, error=platform.audit.redact(str(exc)))
        return

    try:
        published = plan.execute(confirmed=True)
    except Exception as exc:
        message = platform.audit.redact(str(exc))
        store.change(run, step='verify_publication', error=message)
        platform.audit.record(agent='__release__', kind='skill', skill='confluence_publish_release',
                              input={'title': run['title'], 'server': review['server']}, output={'error': message}, status='error')
        return

    store.change(run, step='published', result=published)
    platform.audit.record(agent='__release__', kind='skill', skill='confluence_publish_release',
                          input={'title': run['title'], 'server': review['server']}, output=published)
