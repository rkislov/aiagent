"""Per-workspace, best-effort model latency observations for automatic selection."""
import hashlib
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from statistics import median

from .providers.pool import resolve_provider


_AGE = 30 * 24 * 3600
_HISTORY = 4096
_WINDOW = 31


def timing_key(config, model, provider=None):
    """Pin the endpoint at dispatch. Never persist URLs, credentials or model names."""
    name, _, identifier = model.partition(':')
    endpoint = resolve_provider(config, name)
    if not endpoint or endpoint.type == 'demo' or identifier not in endpoint.models:
        return None
    address = endpoint.base_url.rstrip('/')
    if provider is not None and (
        getattr(provider, 'model_ref', model) != model
        or getattr(provider, 'base_url', address) != address
        or getattr(provider, 'verify_tls', endpoint.verify_tls) != endpoint.verify_tls
    ):
        return None
    scope = (model, endpoint.type, address, str(endpoint.verify_tls))
    return hashlib.sha256('\0'.join(scope).encode()).digest()


def _connect(root, mode):
    path = Path(root) / 'data/operations.db'
    if not path.is_file() or path.resolve() != path:
        raise OSError('Missing workspace database')
    return sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=.05)


def record_timing(root, key, elapsed_ms):
    if key is None:
        return
    now = int(time.time())
    try:
        with closing(_connect(root, 'rw')) as db, db:
            db.execute('''CREATE TABLE IF NOT EXISTS model_timings(
                scope BLOB NOT NULL, recorded INTEGER NOT NULL, latency_ms INTEGER NOT NULL)''')
            db.execute('CREATE INDEX IF NOT EXISTS timings_scope ON model_timings(scope)')
            row = db.execute('INSERT INTO model_timings VALUES(?,?,?)',
                             (key, now, max(1, round(elapsed_ms))))
            db.execute('DELETE FROM model_timings WHERE rowid<=? OR recorded<?',
                       (row.lastrowid - _HISTORY, now - _AGE))
    except (OSError, sqlite3.Error):
        # A busy or read-only statistics database must not lose a successful reply.
        return


def read_timings(root, config, models):
    """Return recent medians for this user's known endpoints. Missing means unknown."""
    result = {}
    cutoff = int(time.time()) - _AGE
    try:
        with closing(_connect(root, 'ro')) as db:
            for model in models:
                key = timing_key(config, model)
                if key is None:
                    continue
                rows = db.execute('''SELECT latency_ms FROM model_timings
                    WHERE scope=? AND recorded>=? ORDER BY rowid DESC LIMIT ?''', (key, cutoff, _WINDOW))
                values = [ms for ms, in rows if isinstance(ms, int) and ms > 0]
                if values:
                    result[model] = dict(latency_ms=round(median(values)), samples=len(values))
    except (OSError, sqlite3.Error):
        # Also covers workspaces that have not completed a model call yet.
        return {}
    return result
