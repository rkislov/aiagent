from contextlib import closing
from datetime import datetime, timezone
import json
import os
import sqlite3

from fastapi.testclient import TestClient

from superagent.audit.logger import Audit
from superagent.audit.retention import MIB, rotate
from superagent.gateway.config import Config
from superagent.web.app import create_app


def policy(**values):
    return Config(audit_db_max_bytes=MIB, **values)


def legacy(root, rows=125, width=20000):
    folder = root / 'data'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'audit.db'
    now = datetime.now(timezone.utc).isoformat()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE events (id INTEGER PRIMARY KEY, time TEXT, agent TEXT, skill TEXT, status TEXT, kind TEXT, payload TEXT)')
        db.executemany('INSERT INTO events VALUES(?,?,?,?,?,?,?)',
                       ((i, now, 'agent', None, 'ok', 'model', json.dumps({'input':'x'*width, 'i':i}))
                        for i in range(1, rows + 1)))
    return path


def test_old_database_shrinks_and_preserves_latest_ids(tmp_path):
    db_path = legacy(tmp_path)
    assert db_path.stat().st_size > 2 * MIB
    rotate(tmp_path, policy())
    assert db_path.stat().st_size <= MIB
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert db.execute('PRAGMA auto_vacuum').fetchone()[0] == 1
        ids = [row[0] for row in db.execute('SELECT id FROM events ORDER BY id')]
        assert 1 < len(ids) < 125
        assert ids == list(range(ids[0], 126))
    with closing(Audit(tmp_path, [])) as audit:
        assert audit.query()[0]['i'] == 125
        audit.record(agent='test', kind='skill')
        assert audit.query()[0]['agent'] == 'test'


def test_expiration_and_reusing_open_file(tmp_path):
    with closing(Audit(tmp_path, [])) as audit:
        audit.record(agent='test', kind='skill')
        with closing(sqlite3.connect(audit.db)) as db, db:
            prior = db.execute('SELECT id FROM events').fetchone()[0]
            db.execute("UPDATE events SET time='2000-01-01T00:00:00+00:00'")
        path = tmp_path / 'data/audit.log'
        os.utime(path, (1, 1))
        stale = path.with_suffix('.log.4')
        stale.write_text('old')
        rotate(tmp_path, policy())
        assert not stale.exists() and not path.stat().st_size
        assert audit.query() == []
        audit.record(agent='new', kind='skill')
        assert json.loads(path.read_text())['agent'] == 'new'
        with closing(sqlite3.connect(audit.db)) as db:
            assert db.execute('SELECT id FROM events').fetchone()[0] > prior


def test_byte_rollover_large_context_and_redaction(tmp_path):
    with closing(Audit(tmp_path, ['TOP-SECRET'], max_bytes=1024, backups=2)) as audit:
        for _ in range(16):
            audit.record(agent='agent', kind='model', input=[
                {'role':'assistant', 'content':'Я' * 10000},
                {'role':'user', 'content':[{'type':'text', 'text':'TOP-SECRET запрос'}, {'type':'image', 'data':'media'}]}])
        latest = audit.query()[0]
        assert latest['truncated'] and latest['input'] == [{'role':'user','content':'[REDACTED] запрос'}]
        files = list((tmp_path / 'data').glob('audit.log*'))
        assert len(files) == 3
        for path in files:
            assert path.stat().st_size <= 1024
            assert 'TOP-SECRET' not in path.read_text()
            assert all(json.loads(line)['truncated'] for line in path.read_text().splitlines())


def test_total_budget_includes_inactive_guests_and_excludes_documents(tmp_path):
    user = tmp_path / 'data/users' / ('a' * 32)
    guest = user / 'data/channel-users' / ('b' * 64)
    paths = [legacy(root, 42) for root in (tmp_path, user, guest)]
    for p in paths:
        (p.parent / 'audit.log.1').write_bytes(b'x' * 250000)
    unrelated = legacy(user / 'data/workspace', 10)
    original = unrelated.read_bytes()
    target = tmp_path / 'data/users' / ('c' * 32)
    target.symlink_to(user / 'data/workspace', target_is_directory=True)
    rotate(tmp_path, policy(audit_total_max_bytes=MIB))
    assert unrelated.read_bytes() == original
    assert sum(p.stat().st_size for db in paths for p in db.parent.glob('audit.*')) <= MIB
    for p in paths:
        with closing(sqlite3.connect(p)) as db:
            assert db.execute('select max(id) from events').fetchone()[0] == 42


def test_lifespan_cleans_even_without_login(platform):
    old = legacy(platform.root / 'data/users' / ('f' * 32))
    platform.config.audit_db_max_bytes = MIB
    with TestClient(create_app(platform, authentication=False), base_url='http://localhost'):
        pass
    assert old.stat().st_size <= MIB


def test_expiration_out_of_order_does_not_remove_fresh_rows(tmp_path):
    path = legacy(tmp_path, rows=4)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE events SET time='2000-01-01T00:00:00+00:00' WHERE id=3")
    rotate(tmp_path, policy())
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT id FROM events ORDER BY id').fetchall() == [(1,), (2,), (4,)]


def test_new_databases_stay_bounded_over_repeated_bursts(tmp_path):
    with closing(Audit(tmp_path, [])) as audit:
        for i in range(3):
            for _ in range(55):
                audit.record(agent='test', kind='skill', input='ж'*15000, output=i)
            rotate(tmp_path, policy())
            assert audit.db.stat().st_size <= MIB
            assert audit.query()[0]['output'] == i


def test_page_overhead_counts_towards_quota(tmp_path):
    path = legacy(tmp_path, rows=1250, width=2090)
    rotate(tmp_path, policy())
    assert path.stat().st_size <= MIB
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('select max(id) from events').fetchone()[0] == 1250
