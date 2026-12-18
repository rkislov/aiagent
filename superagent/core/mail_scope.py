"""Resolve IMAP scope before asking for access. Never infer consent from text."""
import re
from datetime import date, timedelta


_MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
_DAY = timedelta(days=1)
_LIMIT = 10_000
_TOKEN = re.compile(r' *("(?:[^"\\]|\\["\\])*"|[^\s(){}"\\]+)(?= |$)')
_FLAGS = {'ALL', 'SEEN', 'UNSEEN', 'FLAGGED', 'UNFLAGGED', 'DRAFT', 'UNDRAFT',
          'ANSWERED', 'UNANSWERED', 'DELETED', 'UNDELETED', 'RECENT', 'NEW', 'OLD'}
_TEXT_KEYS = {'FROM', 'TO', 'CC', 'BCC', 'SUBJECT', 'BODY', 'TEXT'}


def _period(query):
    """Prove both bounds are positive search keys, not text in another argument."""
    if not isinstance(query, str) or len(query) > 512 or re.search(r'[\x00-\x1f]', query):
        return None
    query = query.strip(' ')
    if query.startswith('(') and query.endswith(')'):
        query = query[1:-1].strip(' ')
    tokens = []
    pos = 0
    while pos < len(query):
        token = _TOKEN.match(query, pos)
        if not token or token[1].upper() in ('NOT', 'OR'):
            return None
        tokens.append(token[1])
        pos = token.end()
    bounds = {}
    criteria = iter(tokens)
    for token in criteria:
        key = token.upper()
        if key in _FLAGS:
            continue
        value = next(criteria, None)
        if not value:
            return None
        if key in _TEXT_KEYS:
            continue
        if key not in ('SINCE', 'BEFORE') or key in bounds:
            return None
        if value.startswith('"'):
            value = value[1:-1]
        match = re.fullmatch(r'([0-9]{1,2})-([A-Za-z]{3})-([0-9]{4})', value)
        if not match:
            return None
        try:
            bounds[key] = date(int(match[3]), _MONTHS.index(match[2].title()) + 1, int(match[1]))
        except ValueError:
            return None
    if len(bounds) == 2 and bounds['SINCE'] < bounds['BEFORE']:
        return bounds['SINCE'], bounds['BEFORE'] - _DAY
    return None


def period_label(query):
    period = _period(query)
    return f'С {period[0]:%d.%m.%Y} по {period[1]:%d.%m.%Y} включительно' if period else ''


_DATE = r'(?:[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})'
_RANGE = re.compile(rf'\b({_DATE})\s*(?:по|[-–—])\s*({_DATE})\b', re.I)
_TIME = re.compile(
    r'\b(?:сегодня\w*|вчера\w*|позавчера|день|дня|дней|дн|сутки|суток|час(?:а|ов)?|минут\w*|недел\w*|месяц\w*|'
    r'квартал\w*|полугоди\w*|год\w*|лет|январ\w*|феврал\w*|март\w*|апрел\w*|ма[йяе]|ию[нл]\w*|'
    r'август\w*|сентябр\w*|октябр\w*|ноябр\w*|декабр\w*|понедельник\w*|вторник\w*|сред[ауы]|'
    r'четверг\w*|пятниц\w*|суббот\w*|воскресень\w*|today|yesterday|days?|weeks?|months?|years?)\b',
    re.I,
)
_PERIOD = re.compile(r'\b(?:период\w*|интервал\w*|since|before|(?:за|с|по)\s+20[0-9]{2})\b|\b[0-9]{1,2}[./-][0-9]{1,2}\b', re.I)
_REPORT = re.compile(r'\b(?:отч[её]т\w*|сводк\w*|дайджест\w*|разб[ое]\w*|(?:про)?анализ\w*|'
                     r'вс[еюяёх]|all|report|summary)\b', re.I)
_MAIL = r'(?:писем|письм\w*|сообщени\w*|входящ\w*|непрочитан\w*|emails?|messages?)'
_ORDER = r'(?:последн\w*|перв\w*|свеж\w*|нов\w*|last|latest|first)'
_NUMBER = r'(?<!\w)(?<![0-9][./-])([0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})*|[0-9]+)(?!\w|[.,/-][0-9])'
_COUNT = re.compile(
    rf'{_NUMBER}\s+(?:(?P<mail>{_MAIL})|(?:самых\s+)?{_ORDER})\b|'
    rf'\b(?:{_ORDER}|не\s+(?:более|больше)|максимум|лимит|ограничься|только|ровно)\s*[:=]?\s*{_NUMBER}',
    re.I,
)


def _requested_count(task):
    for match in _COUNT.finditer(task):
        # "последние 20 дней" describes the time window, not a message count.
        if not match['mail'] and _TIME.match(task[match.end():].lstrip()):
            continue
        digits = ''.join((match[1] or match[3]).split())
        if len(digits) > 5 or not 1 <= int(digits) <= _LIMIT:
            raise ValueError('Укажите количество писем от 1 до 10 000.')
        return int(digits)
    return None


def normalize_scope(payload, task):
    """Apply explicit user limits first, widening legacy page sizes only for reports."""
    folder, query, limit = payload['folder'], payload['query'], payload['limit']
    if not isinstance(query, str) or len(query) > 512 or any(ch in query for ch in '\r\n\x00'):
        raise ValueError('Некорректный запрос IMAP.')
    if type(limit) is not int or not 0 <= limit <= _LIMIT:
        raise ValueError('Допустимый limit для IMAP от 1 до 10 000 или 0 за указанный период.')
    period = _period(query)
    if limit == 0 and not period:
        raise ValueError('Для чтения всех писем задайте период IMAP через SINCE и BEFORE без NOT или OR.')
    count = _requested_count(task)
    if count is not None:
        limit = count if limit in (0, 10, 20) else min(limit, count)
    elif limit in (10, 20) and period and _REPORT.search(task) and (_PERIOD.search(task) or _TIME.search(task)):
        limit = 0
    return {'folder': folder, 'query': query, 'limit': limit}


def _parse_day(value):
    if '.' in value:
        return date(*reversed([int(part) for part in value.split('.')]))
    return date.fromisoformat(value)


def _imap_day(day):
    # IMAP month names are English, regardless of the process locale.
    return f'{day.day}-{_MONTHS[day.month-1]}-{day.year:04d}'


def inbox_scope(task):
    """Resolve unambiguous shortcuts only. Let the model handle relative dates."""
    span = _RANGE.search(task)
    if not span and (_PERIOD.search(task) or _TIME.search(task)):
        return None
    unread = re.search(r'\b(?:не\s*проч(?:итан|т[её]н)\w*|unseen|unread)\b', task, re.I)
    count = _requested_count(task)
    if not span:
        return {'query': 'UNSEEN' if unread else 'ALL', 'limit': count or 10}
    if len(re.findall(_DATE, task)) != 2:
        return None
    try:
        start, end = map(_parse_day, span.groups())
        if start > end:
            return None
        query = f'SINCE {_imap_day(start)} BEFORE {_imap_day(end + _DAY)}'
    except (ValueError, OverflowError):
        return None
    return {'query': ('UNSEEN ' if unread else '') + query, 'limit': count or 0}
