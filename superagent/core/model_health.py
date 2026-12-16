"""Short-lived, content-free provider statistics and automatic routing pauses."""
import hashlib
import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .budgets import BudgetExceeded
from .cancellation import RunCancelled
from .providers.base import ProviderError, failover_reason

WINDOW = 300
PAUSE = 300
DAY = 86400


def _path(config):
    root = getattr(config, '_health_root', None)
    if not root:
        operations = getattr(config, '_budget_operations', None)
        if not operations:
            return None
        root = operations.path.parent.parent
    return Path(root) / 'data/model_health.db'


def _scope(config, ref, endpoint):
    # A tenant's own key must not poison a shared connection with the same name.
    shared = endpoint is config._model_pool.get(ref.partition(':')[0])
    owner = None if shared else getattr(config, '_health_owner', None)
    identity = (str(owner or ''), ref, endpoint.type, endpoint.base_url.rstrip('/'), str(endpoint.verify_tls))
    return hashlib.sha256(json.dumps(identity).encode()).digest()


def binding(config, ref, endpoint):
    """Freeze the connection before dispatch. Never persist addresses or credentials."""
    path = _path(config)
    return (path, _scope(config, ref, endpoint)) if path else None


def _connect(path, mode):
    if path.resolve() != path:
        raise OSError('Invalid statistics path')
    return sqlite3.connect(path.as_uri() + '?mode=' + mode, uri=True, timeout=.2)


def _update_pause(db, scope, now, transient, success):
    # Decisions are serialized by the attempt INSERT in this transaction.
    if not transient:
        # A manual success clears even an active pause. Other non-transient
        # outcomes only break a streak that hasn't yet triggered a pause.
        db.execute('DELETE FROM streaks WHERE scope=? AND (until<=? OR ?)', (scope, now, success))
        return
    row = db.execute('SELECT first, second, until FROM streaks WHERE scope=?', (scope,)).fetchone()
    if row and row[2] > now:
        return  # Failed manual probes don't extend a pause indefinitely.
    recent = [t for t in (row[:2] if row else ()) if t is not None and t >= now - WINDOW]
    if len(recent) == 2:
        values = (None, None, now + PAUSE)
    else:
        values = (recent[0], now, 0) if recent else (now, None, 0)
    db.execute('INSERT OR REPLACE INTO streaks VALUES (?,?,?,?)', (scope, *values))


def record(target, elapsed_ms, counts, rates, error=None):
    """Record one admitted provider attempt, including a failed handoff source."""
    if not target or isinstance(error, (RunCancelled, BudgetExceeded)):
        return
    path, scope = target
    now = int(time.time())
    reason = failover_reason(error) if error is not None else None
    label = reason
    if error is not None and not reason:
        # Exception messages, request IDs and response bodies may echo the user's data.
        status = error.status if isinstance(error, ProviderError) else None
        label = 'Ошибка ответа модели'
        if type(status) is int and 400 <= status < 600:
            label += f' (HTTP {status})'
    incoming, outgoing, total = counts or (None, None, None)
    cost = None
    if counts is not None:
        # token_usage uses (0, 0, total) when only the total was supplied.
        if incoming + outgoing != total:
            incoming = outgoing = None
        elif rates is not None:
            cost = (incoming * rates[0] + outgoing * rates[1]) / 1_000_000
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(_connect(path, 'rwc')) as db, db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS attempts (
                    scope BLOB NOT NULL, recorded INTEGER NOT NULL, latency_ms INTEGER NOT NULL,
                    error TEXT, transient INTEGER NOT NULL, incoming INTEGER, outgoing INTEGER,
                    total INTEGER, cost_usd REAL);
                CREATE INDEX IF NOT EXISTS attempts_scope ON attempts(scope, recorded);
                CREATE INDEX IF NOT EXISTS attempts_age ON attempts(recorded);
                CREATE TABLE IF NOT EXISTS streaks (
                    scope BLOB PRIMARY KEY, first INTEGER, second INTEGER, until INTEGER NOT NULL);
            ''')
            db.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?,?)',
                       (scope, now, max(1, round(elapsed_ms)), label, int(bool(reason)),
                        incoming, outgoing, total, cost))
            _update_pause(db, scope, now, bool(reason), error is None)
            db.execute('DELETE FROM attempts WHERE recorded<?', (now // DAY * DAY - 6 * DAY,))
            db.execute('DELETE FROM streaks WHERE until<=? AND COALESCE(second,first,0)<?',
                       (now, now - WINDOW))
    except (OSError, sqlite3.Error):
        # Metrics are best effort. A busy disk must not lose a successful reply.
        return


def reset_pause(config, ref, endpoint):
    """Clear the current streak without modifying the historical error chart."""
    path = _path(config)
    if path and path.is_file():
        with closing(_connect(path, 'rw')) as db, db:
            db.execute('DELETE FROM streaks WHERE scope=?', (_scope(config, ref, endpoint),))


def _pauses(db, scopes, now):
    return {scopes[key]: until for key, until in db.execute(
        'SELECT scope, until FROM streaks WHERE until>?', (now,)) if key in scopes}


def paused_models(config, endpoints):
    """Fast path for routing, independent of the volume of historical attempts."""
    path = _path(config)
    if not path or not path.is_file():
        return set()
    scopes = {_scope(config, ref, endpoint): ref for ref, endpoint in endpoints.items()}
    try:
        with closing(_connect(path, 'ro')) as db:
            return set(_pauses(db, scopes, int(time.time())))
    except (OSError, sqlite3.Error):
        return set()


def _iso(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat() if at is not None else None


@dataclass
class _Metrics:
    # Keep only integer durations for the exact percentile, never full attempts.
    durations: list[int] = field(default_factory=list)
    errors: int = 0
    transient_errors: int = 0
    usage_samples: int = 0
    cost_samples: int = 0
    incoming: int = 0
    outgoing: int = 0
    total: int = 0
    cost: float = 0
    last_error: str | None = None
    last_error_at: int | None = None
    last_attempt_at: int | None = None

    def add(self, recorded, latency, error, transient, incoming, outgoing, total, cost):
        self.durations.append(latency)
        self.last_attempt_at = recorded
        if error is not None:
            self.errors += 1
            self.transient_errors += transient
            self.last_error, self.last_error_at = error, recorded
        if total is not None:
            self.usage_samples += 1
            self.incoming += incoming or 0
            self.outgoing += outgoing or 0
            self.total += total
        if cost is not None:
            self.cost_samples += 1
            self.cost += cost

    def summary(self):
        n = len(self.durations)
        split = self.usage_samples and self.incoming + self.outgoing == self.total
        self.durations.sort()
        return dict(attempts=n, successes=n - self.errors, errors=self.errors,
                    transient_errors=self.transient_errors,
                    avg_ms=round(sum(self.durations) / n) if n else None,
                    p95_ms=self.durations[(95 * n - 1) // 100] if n else None,
                    usage_samples=self.usage_samples, cost_samples=self.cost_samples,
                    input_tokens=self.incoming if split else None,
                    output_tokens=self.outgoing if split else None,
                    total_tokens=self.total if self.usage_samples else None,
                    cost_usd=self.cost if self.cost_samples else None)


def snapshot(config, endpoints):
    """Seven UTC calendar days. Include empty days and never infer zero spend."""
    now = int(time.time())
    start = now // DAY * DAY - 6 * DAY
    path = _path(config)
    scopes = {_scope(config, ref, endpoint): ref for ref, endpoint in endpoints.items()}
    groups = {}
    pauses = {}
    if path and path.is_file() and scopes:
        try:
            with closing(_connect(path, 'ro')) as db:
                db.execute('BEGIN')
                pauses = _pauses(db, scopes, now)
                keys = list(scopes)
                for pos in range(0, len(keys), 500):
                    chunk = keys[pos:pos+500]
                    sql = f'''SELECT scope,recorded,latency_ms,error,transient,incoming,outgoing,total,cost_usd
                              FROM attempts WHERE recorded BETWEEN ? AND ?
                              AND scope IN ({','.join('?' for _ in chunk)}) ORDER BY scope,recorded,rowid'''
                    for key, *row in db.execute(sql, (start, now, *chunk)):
                        if key not in groups:
                            groups[key] = _Metrics(), [_Metrics() for _ in range(7)]
                        total, days = groups[key]
                        total.add(*row)
                        days[(row[0] - start) // DAY].add(*row)
        except (OSError, sqlite3.Error):
            # Never present a partially read history as a complete one.
            groups.clear()
    result = {}
    empty = _Metrics(), [_Metrics()] * 7
    for key, ref in scopes.items():
        total, days = groups.get(key, empty)
        result[ref] = dict(**total.summary(), paused_until=_iso(pauses.get(ref)),
                           last_error=total.last_error, last_error_at=_iso(total.last_error_at),
                           last_attempt_at=_iso(total.last_attempt_at),
                           history=[dict(day=_iso(start + i * DAY)[:10], **day.summary())
                                    for i, day in enumerate(days)])
    return result
