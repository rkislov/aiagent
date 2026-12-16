"""Private run metadata and provider-reported token counts."""
import json
import logging
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from . import budgets, chat_jobs

_current_run = ContextVar('operation_run', default=None)
logger = logging.getLogger(__name__)
COUNTS = ('input_tokens', 'output_tokens', 'total_tokens', 'calls', 'unreported')
PERIODS = {'7d': 7, '30d': 30, '90d': 90, '365d': 365, 'all': None}


def token_count(value):
    return value if type(value) is int and 0 <= value <= 2**31 - 1 else None


def token_usage(data):
    if not isinstance(data, dict):
        return None
    incoming = token_count(data.get('prompt_tokens', data.get('input_tokens')))
    outgoing = token_count(data.get('completion_tokens', data.get('output_tokens')))
    total = token_count(data.get('total_tokens'))
    if total is None:
        if incoming is None or outgoing is None:
            return None
        total = incoming + outgoing
    if incoming is None and outgoing is not None and outgoing <= total:
        incoming = total - outgoing
    if outgoing is None and incoming is not None and incoming <= total:
        outgoing = total - incoming
    return incoming or 0, outgoing or 0, total


def capture_usage(sink, model, usage):
    if sink is None:
        return
    try:
        sink(model, usage)
    except (sqlite3.Error, OSError):
        logger.exception('Could not persist model token usage')


def now():
    return datetime.now(timezone.utc)


def readonly(path):
    if path.is_file() and path.resolve() == path:
        return closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5))
    return None


class Operations:
    def __init__(self, root):
        self.budget_owner = None
        self.path = root / 'data/operations.db'
        if self.path.is_symlink() or self.path.resolve() != self.path:
            raise ValueError('Недопустимый путь к статистике')
        with closing(self.connect()) as db, db:
            db.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS token_usage (
                    day TEXT NOT NULL, model TEXT NOT NULL, run_id TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
                    total_tokens INTEGER NOT NULL, calls INTEGER NOT NULL, unreported INTEGER NOT NULL,
                    PRIMARY KEY (day, model, run_id)
                );
                CREATE INDEX IF NOT EXISTS token_usage_run ON token_usage(run_id);
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, started TEXT NOT NULL, updated TEXT NOT NULL, pid INTEGER NOT NULL,
                    agent TEXT NOT NULL, model TEXT NOT NULL, source TEXT NOT NULL, session_id TEXT NOT NULL,
                    conversation INTEGER NOT NULL, status TEXT NOT NULL, phase TEXT NOT NULL,
                    detail TEXT NOT NULL, team TEXT NOT NULL, files TEXT NOT NULL, message_id INTEGER,
                    title TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_inputs (
                    run_id TEXT PRIMARY KEY, files TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_versions (
                    run_id TEXT PRIMARY KEY, revisions TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS runs_started ON runs(started DESC);
            """)
            budgets.initialize(db)
            chat_jobs.initialize(db)
        self.path.chmod(0o600)

    def connect(self):
        return sqlite3.connect(self.path, timeout=4)

    def record_inputs(self, files):
        current = _current_run.get()
        if files and current and current[0] == self.path:
            self.write('INSERT OR IGNORE INTO run_inputs VALUES (?,?)', (current[1], json.dumps(files)))

    def record_usage(self, model, usage):
        current = _current_run.get()
        run_id = current[1] if current and current[0] == self.path else ''
        day = now().date().isoformat()
        with closing(self.connect()) as db, db:
            db.execute("""
                INSERT INTO token_usage VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(day, model, run_id) DO UPDATE SET
                    input_tokens = input_tokens + excluded.input_tokens,
                    output_tokens = output_tokens + excluded.output_tokens,
                    total_tokens = total_tokens + excluded.total_tokens,
                    calls = calls + 1,
                    unreported = unreported + excluded.unreported
            """, (day, model, run_id, *(usage or (0, 0, 0)), int(usage is None)))
            budgets.settle_current(self, db, day, usage)

    def write(self, query, values):
        try:
            with closing(self.connect()) as db, db:
                db.execute(query, values)
        except (sqlite3.Error, OSError):
            logger.exception('Could not persist run progress')

    def observe(self, run, *, agent, model, session_id, conversation, source, redact, cancelled, title='', run_id=None, versions=None, project_id=""):
        job = getattr(cancelled, 'chat_job', None) if source == 'chat' else None
        if job:
            run_id = job.id
            job.versions = versions or {}
        run_id = run_id or uuid4().hex
        started = now().isoformat()
        empty = ('running', 'starting', '', '[]', '[]', None)
        self.write("""INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT(id) DO UPDATE SET pid=excluded.pid,updated=excluded.updated,
                      title=excluded.title, agent=excluded.agent, model=excluded.model,
                      status='running',phase='starting',detail=''""",
                   (run_id, started, started, os.getpid(), agent, model, source, session_id, conversation, *empty, title))
        if versions:
            self.write('INSERT OR REPLACE INTO run_versions VALUES (?,?)', (run_id, json.dumps(versions)))
        status, phase, detail, team, _, message_id = empty
        files, failed_tools = {}, {}
        if job and job.restored:
            with closing(self.connect()) as db:
                row = db.execute('SELECT files,team FROM runs WHERE id=?', (run_id,)).fetchone()
                if row:
                    files = {f['id']: f for f in json.loads(row[0])}
                    team = row[1]
        last = empty

        def update():
            nonlocal last
            snapshot = (status, phase, detail, team, json.dumps(list(files.values()), ensure_ascii=False), message_id)
            if snapshot != last:
                self.write("""UPDATE runs SET status=?, phase=?, detail=?, team=?, files=?, message_id=?, updated=?
                              WHERE id=?""", (*snapshot, now().isoformat(), run_id))
                last = snapshot

        if project_id:
            with closing(self.connect()) as db, db:
                db.execute('INSERT OR IGNORE INTO budget_projects VALUES(?,?)', (run_id, project_id))
        token = _current_run.set((self.path, run_id, project_id))
        try:
            with closing(run):
                for event in run:
                    kind = event['type']
                    if kind == 'phase':
                        status, phase, detail = 'running', event['phase'], event.get('detail', '')
                        # The automatic choice is made after loading this chat's history.
                        # Record the same revision as a manually selected one-turn guide.
                        if event.get('word_guide_title'):
                            from .word_guides import WORD_GUIDES, STARTERS
                            key = WORD_GUIDES.get(event.get('word_layout'))
                            if key:
                                frozen = dict(versions or {})
                                frozen['guides'] = {**frozen.get('guides', {}), key: STARTERS[key].version}
                                self.write('INSERT OR REPLACE INTO run_versions VALUES (?,?)', (run_id, json.dumps(frozen)))
                    elif kind == 'model_switch':
                        model = event['routing']['model']
                        self.write('UPDATE runs SET model=?,updated=? WHERE id=?', (model, now().isoformat(), run_id))
                        status, phase, detail = 'running', 'thinking', event['routing']['switches'][-1]['reason']
                    elif kind == 'confirmation':
                        status, phase = 'waiting', 'confirmation'
                        detail = event.get('tool_title') or event['skill']
                    elif kind == 'skill_start':
                        status, phase, detail = 'running', 'tool', event['skill']
                    elif kind == 'skill_result':
                        status, phase, detail = 'running', 'analysis', ''
                        output = event.get('output')
                        name = event.get('tool_title') or event['skill']
                        if event.get('status') in ('error', 'denied'):
                            error = output.get('error') if isinstance(output, dict) else None
                            failed_tools[event['skill']] = name + ' · ' + redact(str(error or 'Действие не выполнено'))[:250]
                        if event.get('status') == 'ok' and isinstance(output, dict):
                            failed_tools.pop(event['skill'], None)
                            entries = output.get('files')
                            for file in [output.get('file'), *(entries if isinstance(entries, list) else [])]:
                                if isinstance(file, dict) and re.fullmatch(r'[a-f0-9]{32}', str(file.get('id', ''))):
                                    files[file['id']] = {'id': file['id'], 'name': str(file.get('name') or '')[:180],
                                                         'extension': str(file.get('extension') or '')[:12]}
                    elif kind == 'team_progress':
                        team = json.dumps(event['members'], ensure_ascii=False)
                        if status == 'waiting' and all(m.get('stage') != 'approval' for m in event['members']):
                            status, phase, detail = 'running', 'analysis', ''
                    elif kind == 'done':
                        status, phase, detail = 'done', 'complete', ''
                        if event.get('partial_detail'):
                            status, detail = 'partial', event['partial_detail']
                        elif failed_tools or any(member['stage'] in ('partial', 'error') for member in json.loads(team)):
                            status = 'partial'
                            detail = next(iter(failed_tools.values()), 'Часть этапов завершилась с ошибкой')
                        if event.get('word_report'):
                            message_id = event.get('message_id')
                    elif kind == 'error':
                        status, phase, detail = 'error', 'complete', redact(event['error'])[:500]
                    else:
                        yield event
                        continue
                    update()
                    yield event
        except GeneratorExit:
            raise
        except Exception as exc:
            status, phase, detail = 'error', 'complete', redact(str(exc))[:500]
            raise
        finally:
            _current_run.reset(token)
            if status in ('running', 'waiting') or (status == 'error' and cancelled is not None and cancelled.is_set()):
                status, phase, detail = 'cancelled', 'complete', ''
            update()


def workspace_sources(auth, actor):
    sources = []
    for user in auth.list_users(actor['id']):
        account = user['username']
        tenant = auth.root / 'data/users' / user['id']
        sources.append((account, account, tenant / 'data/operations.db', user['id'] == actor['id']))
        for path in (tenant / 'data/channel-users').glob('*'):
            if re.fullmatch(r'[a-f0-9]{64}', path.name):
                sources.append((account, account + ' · бот ' + path.name[:8], path / 'data/operations.db', False))
    return sources


def add_counts(target, values):
    for key, value in zip(COUNTS, values):
        target[key] += value


def zero_counts():
    return dict.fromkeys(COUNTS, 0)


def usage_summary(sources, period, account='', model=''):
    today = now().date()
    days = PERIODS[period]
    start = today - timedelta(days=days - 1) if days is not None else None
    granularity = 10 if days is not None and days <= 90 else 7
    series = defaultdict(zero_counts)
    if start:
        for index in range(days):
            series[(start + timedelta(days=index)).isoformat()[:granularity]]
    totals = zero_counts()
    models, people = defaultdict(zero_counts), defaultdict(zero_counts)
    filters = set()
    for owner, name, path, _ in sources:
        if account and owner != account:
            continue
        connection = readonly(path)
        if connection is None:
            continue
        with connection as db:
            rows = db.execute(f"""SELECT substr(day, 1, ?), model, {', '.join('sum('+key+')' for key in COUNTS)}
                                  FROM token_usage WHERE day >= ? GROUP BY 1, 2""",
                              (granularity, start.isoformat() if start else ''))
            for day, used_model, *values in rows:
                filters.add(used_model)
                if model and model != used_model:
                    continue
                add_counts(totals, values)
                add_counts(series[day], values)
                add_counts(models[used_model], values)
                add_counts(people[name], values)

    def ranked(breakdown):
        return [{'name': name, **values} for name, values in sorted(
            breakdown.items(), key=lambda entry: (-entry[1]['total_tokens'], entry[0]))]

    return {'totals': totals, 'series': [{'date': day, **series[day]} for day in sorted(series)],
            'models': ranked(models), 'users': ranked(people), 'model_options': sorted(filters),
            'accounts': sorted({owner for owner, _, _, _ in sources if owner})}


def run_history(sources, account='', limit=100):
    from superagent.integrations.folder_review_queue import run_placeholder, visible_jobs

    runs = []
    for owner, name, path, own in sources:
        if account and owner != account:
            continue
        connection = readonly(path)
        if connection is None:
            continue
        with connection as db:
            db.row_factory = sqlite3.Row
            recent = db.execute(f"""
                WITH recent AS (
                    SELECT * FROM runs ORDER BY status IN ('running', 'waiting') DESC, started DESC LIMIT ?
                )
                SELECT recent.*, {', '.join('coalesce(sum(u.'+key+'), 0) AS '+key for key in COUNTS)}
                FROM recent LEFT JOIN token_usage u ON u.run_id = recent.id
                GROUP BY recent.id ORDER BY recent.started DESC
            """, (limit,))
            workspace_runs = []
            for data in recent:
                row = dict(data)
                child_pid = row.pop('pid')
                if row['status'] in ('running', 'waiting'):
                    try:
                        os.kill(child_pid, 0)
                    except ProcessLookupError:
                        row.update(status='interrupted', phase='complete', detail='Процесс завершился во время работы')
                    except PermissionError:
                        pass
                row.update(team=json.loads(row['team']), files=json.loads(row['files']))
                if row['status'] in ('cancelled', 'error', 'interrupted'):
                    for member in row['team']:
                        if member['stage'] not in ('done', 'error', 'partial', 'cancelled'):
                            member['stage'] = 'cancelled' if row['status'] == 'cancelled' else 'error'
                workspace_runs.append(row)
            if workspace_runs and db.execute("SELECT 1 FROM sqlite_master WHERE name='run_versions'").fetchone():
                keys = [row['id'] for row in workspace_runs]
                values = db.execute(f"SELECT run_id,revisions FROM run_versions WHERE run_id IN ({','.join('?' for _ in keys)})", keys)
                recorded_versions = {key: json.loads(value) for key, value in values}
                for row in workspace_runs:
                    if row['id'] in recorded_versions:
                        versions = recorded_versions[row['id']]
                        row['versions'] = versions if own else {'agent': versions.get('agent')}
            office = readonly(path.parent / 'office/files.db')
            if office is not None:
                with office as office_db:
                    office_db.row_factory = sqlite3.Row
                    jobs = visible_jobs(office_db, limit)
                if jobs:
                    queued_runs = {job['id']: run_placeholder(job) for job in jobs}
                    ids = list(queued_runs)
                    recorded = {i for (i,) in db.execute(
                        f"SELECT id FROM runs WHERE id IN ({','.join('?' for _ in ids)})", ids)}
                    for row in workspace_runs:
                        if not row['files'] and row['id'] in queued_runs:
                            row['files'] = queued_runs[row['id']]['files']
                    workspace_runs.extend({**row, **zero_counts()} for id_, row in queued_runs.items() if id_ not in recorded)
        for row in workspace_runs:
            row.update(account=name, own=own)
            if not own:
                row.update(session_id=None, message_id=None, detail='', title='', files=[], team=[
                    {**member, 'detail': None} for member in row['team']
                ])
            runs.append(row)
    return {'runs': sorted(runs, key=lambda row: (row['status'] in ('queued', 'running', 'waiting'), row['started']),
                           reverse=True)[:limit],
            'accounts': sorted({owner for owner, _, _, _ in sources if owner})}
