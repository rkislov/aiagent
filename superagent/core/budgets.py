"""Per-workspace token and USD limits. No request or response content is stored."""
import json
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from decimal import Decimal, ROUND_CEILING
from uuid import uuid4

from .providers.base import ProviderError

_active = ContextVar('budget_reservation', default=None)
LABELS = {'user': 'на месяц', 'project': 'проекта за месяц', 'run': 'команды за запуск'}
NANOS = 1_000_000_000  # Integer nanodollars in SQLite, USD at the application boundary.
MAX_DAILY = (2**63 - 1) // 31  # Avoid overflowing SQLite SUM for extreme custom rates.
LEASE = 1800


class BudgetExceeded(ProviderError):
    pass


def estimate_tokens(value):
    """Approximation for mixed Russian/English JSON. Do not count base64 as text."""
    def measure(obj):
        if isinstance(obj, dict):
            if obj.get('type') == 'image_url':
                return 3 * 1024
            return 2 + sum(len(k.encode()) + 4 + measure(v) for k, v in obj.items())
        if isinstance(obj, (tuple, list)):
            return 2 + sum(1 + measure(item) for item in obj)
        return len(json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    return (measure(value) + 2) // 3


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS budget_limits (scope TEXT PRIMARY KEY, amount INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS budget_projects (run_id TEXT PRIMARY KEY, project TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS budget_by_project ON budget_projects(project,run_id);
        CREATE TABLE IF NOT EXISTS budget_reservations (
            id TEXT PRIMARY KEY, run_id TEXT NOT NULL, project TEXT NOT NULL,
            amount INTEGER NOT NULL, expires REAL NOT NULL, nanos INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS budget_spend (
            day TEXT PRIMARY KEY, amount INTEGER NOT NULL, estimated INTEGER NOT NULL,
            unpriced INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS budget_adjustments (
            day TEXT NOT NULL, run_id TEXT NOT NULL, estimated INTEGER NOT NULL,
            channel_tokens INTEGER NOT NULL, PRIMARY KEY(day,run_id)
        );
        CREATE INDEX IF NOT EXISTS adjustments_run ON budget_adjustments(run_id);
    """)
    # The check and upgrade must be serialized if two workers open an older workspace.
    db.execute('BEGIN IMMEDIATE')
    if not any(row[1] == 'nanos' for row in db.execute('PRAGMA table_info(budget_reservations)')):
        db.execute('ALTER TABLE budget_reservations ADD COLUMN nanos INTEGER NOT NULL DEFAULT 0')


def _price(rates, incoming, outgoing):
    """Rates are per million tokens. Round once, upwards, at nanodollar precision."""
    amount = (rates[0] * incoming + rates[1] * outgoing) * 1000
    return min(MAX_DAILY, int(amount.to_integral_value(rounding=ROUND_CEILING)))


def _spend(db, day, amount, *, estimated=False, unpriced=False):
    db.execute("""
        INSERT INTO budget_spend VALUES(?,?,?,?)
        ON CONFLICT(day) DO UPDATE SET
            amount=min(?,amount+excluded.amount), estimated=min(?,estimated+excluded.estimated),
            unpriced=unpriced+excluded.unpriced
    """, (day, amount, amount if estimated else 0, int(unpriced), MAX_DAILY, MAX_DAILY))


def _dollars(db, month, limits, active_only):
    limit, ceiling = limits.get('usd', 0), limits.get('ceiling_usd', 0)
    cap = min(limit or ceiling, ceiling) if ceiling else limit
    if active_only and not cap:
        return None
    used, estimated, unpriced = db.execute("""
        SELECT COALESCE(SUM(amount),0), COALESCE(SUM(estimated),0), COALESCE(SUM(unpriced),0)
        FROM budget_spend WHERE day BETWEEN ? AND ?
    """, (month + '-01', month + '-31')).fetchone()
    reserved = 0
    clock = time.time()
    for amount, expires, opened in db.execute(
            "SELECT nanos, expires, strftime('%Y-%m', expires-?, 'unixepoch') FROM budget_reservations", (LEASE,)):
        if expires > clock:
            reserved += amount
        elif opened == month:
            used += amount
            estimated += amount
    return dict(limit=limit, ceiling=ceiling, used=used, reserved=reserved, estimated=estimated,
                unpriced=unpriced, remaining=max(0, cap-used-reserved) if cap else None)


def _snapshot(db, day, project='', run_id='', *, active_only=False):
    month = day[:7]
    limits = dict(db.execute('SELECT scope,amount FROM budget_limits WHERE scope IN (?,?,?,?,?,?)',
                             ('user', 'ceiling', 'run', project, 'usd', 'ceiling_usd')))
    ceiling = limits.get('ceiling', 0)

    def usage(scope):
        limit = limits.get(project if scope == 'project' else scope, 0)
        cap = min(limit or ceiling, ceiling) if scope == 'user' and ceiling else limit
        if active_only and not cap:
            return None
        if scope == 'run' and not run_id:
            return dict(limit=limit, used=0, reserved=0, estimated=0, remaining=limit or None)
        # Month in UTC, including usage before budgets were enabled. A single
        # run may straddle midnight, so its cap is independent of the month.
        if scope == 'run':
            where, args = 'run_id=?', (run_id,)
            pending, ids = 'run_id=?', (run_id,)
        elif scope == 'project':
            where = 'day BETWEEN ? AND ? AND run_id IN (SELECT run_id FROM budget_projects WHERE project=?)'
            args = (month + '-01', month + '-31', project)
            pending, ids = 'project=?', (project,)
        else:
            where, args = 'day BETWEEN ? AND ?', (month + '-01', month + '-31')
            pending, ids = '1', ()
        actual = db.execute('SELECT SUM(total_tokens) FROM token_usage WHERE ' + where, args).fetchone()[0] or 0
        estimated, channel = db.execute(
            'SELECT SUM(estimated),SUM(channel_tokens) FROM budget_adjustments WHERE ' + where, args).fetchone()
        used = actual + (estimated or 0) + (channel or 0)
        reserved = db.execute('SELECT SUM(amount) FROM budget_reservations WHERE expires>? AND ' + pending,
                              (time.time(), *ids)).fetchone()[0] or 0
        return dict(limit=limit, used=used, reserved=reserved, estimated=estimated or 0,
                    remaining=max(0, cap-used-reserved) if cap else None)

    return dict(month=month, user=usage('user'), project=usage('project') if project else None,
                run=usage('run'), ceiling=ceiling, usd=_dollars(db, month, limits, active_only))


def snapshot(operations, project='', changes=None):
    from .operations import now
    with closing(operations.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE' if changes else 'BEGIN')
        for scope, amount in (changes or {}).items():
            key = project if scope == 'project' else scope
            if scope in ('usd', 'ceiling_usd'):
                amount = int(Decimal(str(amount)) * NANOS)
            if amount:
                db.execute('INSERT OR REPLACE INTO budget_limits VALUES(?,?)', (key, amount))
            else:
                db.execute('DELETE FROM budget_limits WHERE scope=?', (key,))
        result = _snapshot(db, now().date().isoformat(), project)
        result['usd'] = {key: value / NANOS if value is not None and key != 'unpriced' else value
                         for key, value in result['usd'].items()}
        return result


@dataclass
class Reservation:
    operations: object
    id: str
    run_id: str
    incoming: int
    max_output: int | None
    output: int = 0
    settled: bool = False
    rejected: bool = False
    rates: tuple | None = None
    reserved_cost: int = 0

    def charge(self, db, day, counts):
        if not self.rates:
            _spend(db, day, 0, unpriced=True)
        elif not counts or not any(counts):
            # A timeout, cancellation or missing usage report is not evidence that
            # the request was free. Keep the reservation when a USD cap was active.
            amount = max(self.reserved_cost, _price(self.rates, self.incoming, self.output))
            _spend(db, day, amount, estimated=True)
        else:
            incoming, outgoing, total = counts
            if incoming + outgoing != total:
                # Gateways may only report a total. Use the more expensive direction.
                rate = max(self.rates)
                _spend(db, day, _price((rate, rate), max(total, incoming + outgoing), 0), estimated=True)
            else:
                _spend(db, day, _price(self.rates, incoming, outgoing))

    def settle(self, db, day, counts, *, channel=False):
        removed = db.execute('DELETE FROM budget_reservations WHERE id=?', (self.id,)).rowcount
        if removed and not self.rejected:
            self.charge(db, day, counts)
        if not self.rejected and (counts is None or channel):
            db.execute("""
                INSERT INTO budget_adjustments VALUES(?,?,?,?)
                ON CONFLICT(day,run_id) DO UPDATE SET
                    estimated=estimated+excluded.estimated, channel_tokens=channel_tokens+excluded.channel_tokens
            """, (day, self.run_id, self.incoming + self.output if counts is None else 0,
                  counts[2] if counts and channel else 0))
        self.settled = True


def settle_current(operations, db, day, counts):
    ticket = _active.get()
    if not ticket or ticket.settled:
        return
    if ticket.operations.path == operations.path:
        ticket.settle(db, day, counts)
    elif operations.budget_owner and operations.budget_owner.path == ticket.operations.path:
        # Keep guest transcripts and usage graphs isolated. Only charge the
        # shared connection's owner the count, never guest names or content.
        with closing(ticket.operations.connect()) as owner, owner:
            ticket.settle(owner, day, counts, channel=True)


def _scope(operations):
    from .operations import _current_run
    current = _current_run.get()
    run_id, project = current[1:] if current and current[0] == operations.path else ('', '')
    return operations.budget_owner or operations, run_id, project


def exhausted_reason(operations):
    """Stop before tools with side effects, including an inbox shortcut before a model turn."""
    from .operations import now
    if not operations:
        return None
    owner, run_id, project = _scope(operations)
    with closing(owner.connect()) as db, db:
        db.execute('BEGIN')
        state = _snapshot(db, now().date().isoformat(), project, run_id, active_only=True)
    for name in LABELS:
        if state[name] and state[name]['remaining'] == 0:
            return f'В бюджете {LABELS[name]} нет свободных токенов. Проверьте лимиты и резерв.'
    if state['usd'] and state['usd']['remaining'] == 0:
        return 'Месячный бюджет в USD исчерпан. Проверьте лимиты и резерв.'
    return None


@contextmanager
def model_call(operations, payload, *, response=True, image=False, output_limit=None, rates=None):
    """Reserve before starting I/O. Copied contexts share the same run ID."""
    from .operations import now
    if operations is None:
        yield None
        return
    operations, run_id, project = _scope(operations)
    incoming = estimate_tokens(payload)
    rates = tuple(Decimal(str(rate)) for rate in rates) if rates is not None else None
    with closing(operations.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        day = now().date().isoformat()
        # A previous process may have crashed after dispatch. Never turn its
        # outstanding spend into new room for requests under a financial cap.
        expired = db.execute("""DELETE FROM budget_reservations WHERE expires<=?
                                RETURNING nanos, date(expires-?, 'unixepoch')""", (time.time(), LEASE))
        for stale, opened in expired:
            if stale:
                _spend(db, opened, stale, estimated=True)
        budget = _snapshot(db, day, project, run_id, active_only=True)
        available = [(budget[k]['remaining'], k) for k in LABELS if budget[k] and budget[k]['remaining'] is not None]
        output = 1024 if image else 512 if response else 0
        maximum = None
        if available:
            left, scope = min(available)
            if left < incoming + (1 if response else output):
                raise BudgetExceeded(f'Недостаточно токенов в бюджете {LABELS[scope]}. '
                                     f'Доступно {left}, для запроса нужно примерно {incoming + output}. '
                                     'Сократите запрос или проверьте лимиты.')
            if response:
                maximum = output = min(4096, left - incoming)
        if response and output_limit is not None:
            maximum = output = min(output_limit, maximum or output_limit)
        if budget['usd']:
            if not rates:
                raise BudgetExceeded('Для модели не задан тариф. При месячном лимите в USD укажите цены '
                                     'за входные и выходные токены или выберите другую модель.')
            left = budget['usd']['remaining']
            if not left or _price(rates, incoming, 1 if response else output) > left:
                raise BudgetExceeded('Недостаточно средств в месячном бюджете USD. Проверьте лимиты и резерв.')
            if response:
                maximum = output = min(4096, maximum or 4096)
                if _price(rates, incoming, output) > left:
                    unspent = Decimal(left) - rates[0] * incoming * 1000
                    maximum = output = int(unspent / (rates[1] * 1000))
        cost = _price(rates, incoming, output) if rates else 0
        ticket = Reservation(operations, uuid4().hex, run_id, incoming, maximum, output if image else 0,
                             rates=rates, reserved_cost=cost if budget['usd'] else 0)
        db.execute('INSERT INTO budget_reservations VALUES(?,?,?,?,?,?)',
                   (ticket.id, run_id, project, incoming + output, time.time() + LEASE, cost))
    token = _active.set(ticket)
    try:
        yield ticket
    finally:
        _active.reset(token)
        if not ticket.settled:
            with closing(operations.connect()) as db, db:
                ticket.settle(db, now().date().isoformat(), None)
