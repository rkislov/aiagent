"""Rotate only aiagent audit stores. The server policy covers inactive tenants too."""
from __future__ import annotations

import logging
import re
import shutil
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

log = logging.getLogger(__name__)
# A handler may be renaming the generations while maintenance is running.
file_lock = threading.RLock()
MIB = 1024 * 1024


def _directories(root):
    data = root.resolve() / 'data'
    if data.resolve() != data:
        return
    for workspace in [data, *data.glob('users/*/data')]:
        if workspace != data and not re.fullmatch('[a-f0-9]{32}', workspace.parent.name):
            continue
        if workspace.resolve() != workspace:
            continue
        yield workspace
        for guest in workspace.glob('channel-users/*/data'):
            if re.fullmatch('[a-f0-9]{64}', guest.parent.name) and guest.resolve() == guest:
                yield guest


def _regular(path):
    return not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1


def _trim_files(directories, config, cutoff):
    files = []
    with file_lock:
        for directory in directories:
            for path in directory.glob('audit.log*'):
                match = re.fullmatch(r'audit\.log(?:\.([1-9][0-9]{0,2}))?', path.name)
                if not match or not _regular(path):
                    continue
                stat = path.stat()
                if not stat.st_size:
                    continue
                generation = int(match[1] or 0)
                expired = generation > config.audit_backups or stat.st_mtime < cutoff.timestamp()
                files.append((not expired, not generation, stat.st_mtime, path, stat.st_size))
        total = sum(row[-1] for row in files)
        # Keep at least half the shared budget available for queryable history.
        for fresh, active, _, path, size in sorted(files):
            if fresh and total <= config.audit_total_max_bytes // 2:
                break
            if active:
                # The open handler appends to this inode. Never unlink the live file.
                with path.open('r+b') as stream:
                    stream.truncate(0)
            else:
                path.unlink()
            total -= size
        return total


def _trim_db(path, limit, cutoff):
    with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=2)) as db:
        def pragma(key):
            return db.execute('PRAGMA ' + key).fetchone()[0]

        page = pragma('page_size')
        db.execute('CREATE INDEX IF NOT EXISTS events_by_time ON events(time)')
        pages = pragma('page_count')
        last = db.execute('SELECT max(id) FROM events').fetchone()[0]

        def used():
            return (pragma('page_count') - pragma('freelist_count')) * page

        def purge(condition, value):
            changed = False
            if not db.execute(f'SELECT 1 FROM events WHERE {condition} LIMIT 1', (value,)).fetchone():
                return False
            while True:
                with db:
                    result = db.execute('DELETE FROM events WHERE id IN '
                                        f'(SELECT id FROM events WHERE {condition} LIMIT 32)', (value,))
                if not result.rowcount:
                    break
                changed = True
                db.execute('PRAGMA wal_checkpoint(PASSIVE)')
            return changed

        # Expire by timestamp independently of insertion order (concurrent writers).
        removed = purge('time < ?', cutoff)
        if last and used() > limit:
            # Leave room for page overhead and incoming events. Never read payloads into Python.
            budget = limit * 3 // 4
            rows = db.execute('SELECT id, length(CAST(payload AS BLOB)) FROM events '
                              'WHERE id<=? ORDER BY id DESC', (last,))
            with closing(rows):
                for event_id, length in rows:
                    budget -= length + 256
                    if budget < 0:
                        break
            if budget < 0:
                removed |= purge('id <= ?', event_id)
            # Uneven page packing can leave SQLite above the estimate. Measure the live
            # pages after each pass and never chase rows inserted during this run.
            while used() > limit:
                count = db.execute('SELECT count(*) FROM events WHERE id<=?', (last,)).fetchone()[0]
                if not count:
                    break
                boundary = db.execute('SELECT id FROM events WHERE id<=? ORDER BY id LIMIT 1 OFFSET ?',
                                      (last, count // 8)).fetchone()
                if not boundary or not purge('id <= ?', boundary[0]):
                    break
                removed = True
        if removed or pages * page > limit or pragma('freelist_count') * page > MIB:
            db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
            # Upgrade older databases once. New stores release tail pages on every commit.
            if pragma('freelist_count') and not pragma('auto_vacuum'):
                if shutil.disk_usage(path.parent).free < 2 * pages * page + 128 * MIB:
                    log.warning('Audit compaction deferred due to limited disk space')
                    return
                db.execute('PRAGMA auto_vacuum=FULL')
                db.execute('VACUUM')
                db.execute('PRAGMA wal_checkpoint(TRUNCATE)')


def rotate(root: Path, config):
    cutoff = datetime.now(timezone.utc) - timedelta(days=config.audit_retention_days)
    directories = list(_directories(root))
    remaining = config.audit_total_max_bytes - _trim_files(directories, config, cutoff)
    stores = []
    for directory in directories:
        path = directory / 'audit.db'
        if not _regular(path) or any(Path(str(path) + suffix).is_symlink() for suffix in ('-wal', '-shm', '-journal')):
            continue
        stores.append((path.stat().st_size, path))
    # Small and empty workspaces leave unused space to the larger ones.
    for count, (size, path) in enumerate(sorted(stores)):
        limit = min(config.audit_db_max_bytes, max(16384, remaining // (len(stores) - count)))
        remaining -= min(size, limit)
        try:
            _trim_db(path, limit, cutoff.isoformat())
        except (OSError, sqlite3.Error):
            log.exception('Could not rotate one audit database')


class AuditMaintenance(threading.Thread):
    def __init__(self, owner):
        super().__init__(name='audit-retention', daemon=True)
        self.owner = owner
        self.stop_event = threading.Event()

    def run(self):
        while not self.stop_event.is_set():
            try:
                rotate(self.owner.root, self.owner.config)
            except Exception:
                log.exception('Could not complete audit rotation')
            self.stop_event.wait(60)

    def close(self):
        self.stop_event.set()
        self.join(timeout=5)
