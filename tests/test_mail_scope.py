import pytest

from superagent.core.mail_scope import inbox_scope, normalize_scope, period_label


PERIOD = 'SINCE 1-Oct-2026 BEFORE 22-Dec-2026'
TASK = 'Сделай отчёт по почте с 01.10.2026 по 21.12.2026'


def scope(query=PERIOD, limit=0):
    return {'folder': 'Входящие', 'query': query, 'limit': limit}


@pytest.mark.parametrize('query', [
    PERIOD, f'ALL {PERIOD}', f'UNSEEN {PERIOD}', f'{PERIOD} SEEN',
    'before 22-dec-2026 FROM "Alice Smith" since 01-oct-2026 UNSEEN',
    '(FROM alice@example.org SINCE 1-Oct-2026 BEFORE 22-Dec-2026)',
    'SINCE 1-Oct-2026 FROM "A \\"quoted\\" sender" BEFORE 22-Dec-2026',
    'BEFORE 22-Dec-2026 SINCE 1-Oct-2026 FROM "NOT OR SINCE 7-Sep-2026"',
])
def test_positive_date_keys_can_appear_in_any_order(query):
    assert normalize_scope(scope(query), TASK) == scope(query)
    assert period_label(query) == 'С 01.10.2026 по 21.12.2026 включительно'


@pytest.mark.parametrize('query', [
    '', 'ALL', 'UNSEEN', 'SINCE 1-Oct-2026', 'BEFORE 22-Dec-2026',
    f'OR ALL {PERIOD}', f'{PERIOD} NOT SEEN', f'NOT ({PERIOD})',
    f'FROM "{PERIOD}"', f'FROM {PERIOD}', 'FROM "SINCE 1-Oct-2026" BEFORE 22-Dec-2026',
    'SINCE 1-Oct-2026 SUBJECT "BEFORE 22-Dec-2026"', f'FROM "open {PERIOD}',
    f'{PERIOD} FROM', f'{PERIOD} SINCE 2-Oct-2026', f'{PERIOD} OR',
    'SENTSINCE 1-Oct-2026 SENTBEFORE 22-Dec-2026',
    'SINCE 29-Feb-2025 BEFORE 1-Mar-2025', 'SINCE 1-Foo-2026 BEFORE 2-Dec-2026',
    'SINCE 1-Oct-2026 BEFORE 1-Oct-2026', 'BEFORE 1-Oct-2026 SINCE 2-Oct-2026',
])
def test_zero_limit_requires_a_proven_closed_interval(query):
    assert period_label(query) == ''
    with pytest.raises(ValueError, match='SINCE'):
        normalize_scope(scope(query), TASK)
    assert normalize_scope(scope(query, 20), TASK)['limit'] == 20


@pytest.mark.parametrize('limit', [True, False, None, 1.0, '20', -1, 10001])
def test_invalid_limit_is_never_coerced(limit):
    with pytest.raises(ValueError, match='limit'):
        normalize_scope(scope(limit=limit), TASK)


@pytest.mark.parametrize('query', ['A'*513, PERIOD+'\n', 'ALL\rFETCH', 'ALL\x00'])
def test_invalid_query_rejected_even_when_limited(query):
    with pytest.raises(ValueError, match='IMAP'):
        normalize_scope(scope(query, 20), TASK)


@pytest.mark.parametrize('task', [
    TASK, 'Разбери все письма за квартал', 'Сводка за последние 20 дней',
    'Анализ входящих за этот месяц', 'Собери отчёт за 10 последних дней',
])
def test_legacy_page_sizes_expand_only_for_bounded_reports(task):
    for limit in (10, 20):
        source = scope(limit=limit)
        assert normalize_scope(source, task) == scope()
        assert source == scope(limit=limit)
        assert normalize_scope(scope('ALL', limit), task) == scope('ALL', limit)
        assert normalize_scope(source, 'Проверь почту') == source
    for limit in (1, 19, 21, 10000):
        assert normalize_scope(scope(limit=limit), task) == scope(limit=limit)


@pytest.mark.parametrize('request_text,count', [
    ('20 последних', 20), ('последние 20', 20), ('20 писем', 20), ('20 самых свежих писем', 20),
    ('10 непрочитанных писем', 10), ('только 12 сообщений', 12), ('не более 7', 7),
    ('лимит: 30', 30), ('50 входящих', 50), ('10 000 писем', 10000),
])
def test_explicit_quantity_precedes_legacy_or_all_mode(request_text, count):
    task = f'{TASK}, {request_text}'
    for limit in (0, 10, 20):
        assert normalize_scope(scope(limit=limit), task) == scope(limit=count)
    assert inbox_scope(task)['limit'] == count
    assert normalize_scope(scope(limit=1), task)['limit'] == 1


def test_inbox_shortcut_uses_inclusive_dates_and_preserves_filters():
    assert inbox_scope('Разбери входящие письма. Выдели срочные вопросы, задачи и сроки.') == {'query':'ALL', 'limit':10}
    assert inbox_scope('Последние 25 непрочитанных') == {'query':'UNSEEN', 'limit':25}
    assert inbox_scope(TASK) == {'query':PERIOD, 'limit':0}
    assert inbox_scope(TASK+' с разбивкой по месяцам') == {'query':PERIOD, 'limit':0}
    assert inbox_scope('Непрочитанные с 1.10.2026 по 21.12.2026') == {'query':'UNSEEN '+PERIOD, 'limit':0}
    assert inbox_scope('С 2024-02-29 по 2024-02-29') == {'query':'SINCE 29-Feb-2024 BEFORE 1-Mar-2024', 'limit':0}
    assert inbox_scope('Письма за 01.12.2026 — 31.12.2026') == {'query':'SINCE 1-Dec-2026 BEFORE 1-Jan-2027', 'limit':0}


@pytest.mark.parametrize('task', [
    'Отчёт за текущий квартал', 'За последние 10 дней', 'Вчерашняя почта',
    'Письма с 1 октября по 20 декабря', 'Сводка с 10.01.2026', 'Почта за 2026 год',
    'С 29.02.2025 по 01.03.2025', 'С 20.10.2026 по 01.10.2026', TASK+' и за 23.12.2026',
])
def test_ambiguous_dates_require_model_resolution(task):
    assert inbox_scope(task) is None


@pytest.mark.parametrize('task', ['0 писем', 'Последние 10 001 письмо', '9'*6000 + ' писем'])
def test_invalid_count_never_silently_triggers_a_full_scan(task):
    with pytest.raises(ValueError, match='количество'):
        inbox_scope(task)
    with pytest.raises(ValueError, match='количество'):
        normalize_scope(scope(limit=20), TASK+', '+task)
