"""Rank a pre-authorized list of models without contacting a provider.

The caller, not the scorer, enforces privacy, availability, capabilities and
hard budget limits. The output sizes are planning assumptions for one turn.
"""
import math
import re


# Standard uncached text input / output in USD per million, not a provider bill.
# https://developers.openai.com/api/docs/models/ and https://platform.claude.com/docs/en/about-claude/pricing
# For https://api-docs.deepseek.com/quick_start/pricing use the peak rate as a conservative reference.
PUBLIC_RATES = {
    ('openai', 'https://api.openai.com/v1'): {
        'chat-latest': (5, 30),
        'gpt-4o-mini': (0.15, 0.60), 'gpt-4o': (2.50, 10), 'gpt-4.1': (2, 8),
        'gpt-4.1-mini': (0.40, 1.60), 'gpt-5-mini': (0.25, 2),
        'gpt-5.4': (2.50, 15), 'gpt-5.4-mini': (0.75, 4.50),
    },
    ('openai', 'https://api.deepseek.com'): {'deepseek-flash': (0.30, 1.20), 'deepseek-v4-pro': (1.32, 3.96)},
    ('anthropic', 'https://api.anthropic.com'): {'claude-sonnet-4-5': (3, 15)},
}


def model_rates(endpoint, model):
    rule = endpoint.routing.get(model)
    if rule and rule.input_usd is not None:
        return rule.input_usd, rule.output_usd
    return PUBLIC_RATES.get((endpoint.type, endpoint.base_url.rstrip('/')), {}).get(model)


_LEVELS = ('light', 'standard', 'advanced')
_OUTPUT = {'simple': 256, 'standard': 768, 'complex': 2048}
_ANALYSIS = re.compile(
    r'\b(?:проанализир|анализ|сопостав|сравн|сверь|проверь|оцени|подготовь|составь|разбер|'
    r'compar|analy[sz]|audit|review|verify|assess)'
)
_SUBJECT = re.compile(
    r'\b(?:договор|контракт|соглашен|приложен|отчет|услови|юридич|правов|риск|суд|исков|'
    r'финанс|баланс|стратег|код\b|версии|документ|contract|agreement|legal|annex|risk|code|report|financial)'
)
_COMPLEX = re.compile(
    r'\b(?:архитектур|рефактор|отлад|докажи|доказательств|возражени|судебн|экспертиз|противоречи|'
    r'оптимизир|пошагов|подробн\w* анализ|комплексн|обоснуй|architecture|refactor|debug|'
    r'benchmark|step.by.step|trade.offs|inconsistenc|prove\b)'
)
_STANDARD = re.compile(
    r'\b(?:напиши|подготов|состав|созда|разработ|сделай|спланир|объясни|итоги|'
    r'таблиц|диаграмм|презентаци|план\w*|письм|функци|write|explain|design|create|plan|draft|implement)'
)


def assess_task(text, tokens, files=0, photos=0, intent=''):
    """Return the matching rule together with the tier, without quoting the task."""
    task = text.strip().casefold().replace('ё', 'е')
    if files + photos >= 2:
        return 'complex', 'В запросе несколько вложений.'
    if tokens >= 8000 or len(task) >= 6000:
        return 'complex', 'Большой объём текста или контекста.'
    if intent in ('contract_team', 'legal_practice', 'presentation', 'deep_research'):
        return 'complex', 'Выбран сценарий с несколькими этапами работы.'
    if _COMPLEX.search(task):
        return 'complex', 'В запросе есть признаки пошагового разбора или сложной проверки.'
    analysis = _ANALYSIS.search(task)
    if analysis and _SUBJECT.search(task):
        return 'complex', 'Запрос похож на анализ или проверку материалов.'
    if files or photos:
        return 'standard', 'К запросу приложен файл.'
    if tokens >= 2000 or len(task) > 180:
        return 'standard', 'Учтён объём запроса и контекста.'
    if intent:
        return 'standard', 'Запрошен специальный формат результата.'
    if analysis or _STANDARD.search(task):
        return 'standard', 'Запрос похож на подготовку материала, объяснение или анализ.'
    return 'simple', 'Короткий запрос без признаков сложной задачи.'


def task_complexity(text, tokens, files=0, photos=0, intent=''):
    return assess_task(text, tokens, files, photos, intent)[0]


def _quality(candidate):
    """Naming conventions are hints, never evidence of trust, tariffs or permissions."""
    tier = candidate.get('quality')
    if tier in _LEVELS:
        return tier
    model = candidate['model'].partition(':')[2].lower()
    parts = set(re.split('[^a-z0-9]+', model))
    if parts.intersection({'mini', 'nano', 'light', 'lite', 'small', 'flash', 'haiku'}):
        return 'light'
    size = re.search(r'(?:^|[^a-z0-9])(\d{1,4}(?:\.\d+)?)b\b', model)
    if size and float(size[1]) <= 9:
        return 'light'
    if (candidate.get('reasoning') or parts.intersection(
            {'o1', 'o3', 'pro', 'opus', 'sonnet', 'r1', 'reasoner', 'thinking', 'advanced', 'large'}) or
            model.startswith(('gpt-5', 'chat-latest')) or (size and float(size[1]) >= 30)):
        return 'advanced'
    return 'standard'


def _cost(rate, incoming, outgoing):
    if (not isinstance(rate, (tuple, list)) or len(rate) != 2 or
            not all(type(v) in (float, int) and 0 <= v < math.inf for v in rate)):
        return None
    value = (incoming * rate[0] + outgoing * rate[1]) / 1_000_000
    return value if math.isfinite(value) else None


def _option(candidate, incoming, outgoing):
    observed, manual = candidate.get('latency_ms'), candidate.get('speed_ms')
    samples = candidate.get('samples')
    if type(observed) is int and observed > 0 and type(samples) is int and samples > 0:
        delay, source = observed, 'measured'
    elif type(manual) is int and manual > 0:
        delay, source, samples = manual, 'manual', 0
    else:
        delay, source, samples = None, None, 0
    return dict(model=candidate['model'], quality=_quality(candidate),
                cost_usd=_cost(candidate.get('rate'), incoming, outgoing),
                latency_ms=delay, latency_source=source, samples=samples)


def _penalty(value, best):
    # Missing data never suggests a free or instantaneous response. If no model
    # has a value, this dimension has no effect on the selection.
    if value == best:
        return 0
    return 1 if value is None else 1 - best / value


def choose_model(candidates, *, text, input_tokens, priority='balanced', files=0, photos=0, intent=''):
    """Select one eligible model. The receipt contains no query or endpoint data."""
    if priority not in ('balanced', 'quality', 'cost', 'speed'):
        raise ValueError('Неизвестный приоритет выбора модели.')
    complexity, task_reason = assess_task(text, input_tokens, files, photos, intent)
    target = {'simple': 0, 'standard': 1, 'complex': 2}[complexity]
    output = _OUTPUT[complexity]
    options = [_option(candidate, input_tokens, output) for candidate in candidates]
    if not options:
        raise ValueError('Нет доступных моделей для этого запроса.')
    costs = {m['cost_usd'] for m in options if m['cost_usd'] is not None}
    delays = {m['latency_ms'] for m in options if m['latency_ms'] is not None}
    lowest, fastest = min(costs, default=None), min(delays, default=None)

    def rank(m):
        level = _LEVELS.index(m['quality'])
        cost, delay = m['cost_usd'], m['latency_ms']
        # Missing the target tier outweighs both normalized penalties (each
        # at most one). A higher tier can win if faster or less expensive.
        fit = (target - level) * 3 if level < target else (level - target) * 0.6
        balance = fit + _penalty(cost, lowest) + _penalty(delay, fastest)
        primary = {'balanced': 0, 'quality': -level,
                   'cost': cost if cost is not None else math.inf,
                   'speed': delay if delay is not None else math.inf}[priority]
        return primary, balance, (cost is None) + (delay is None), m['model']

    chosen = min(options, key=rank)
    if len(options) == 1:
        reason = 'Только одна модель подходит по условиям запроса.'
    elif priority == 'cost':
        reason = ('Минимальная оценка среди известных тарифов.' if lowest is not None
                  else 'Тарифы неизвестны. Использован баланс по доступным данным.')
    elif priority == 'speed':
        reason = ('Наименьшее время ответа по доступным данным.' if fastest is not None
                  else 'Нет данных о скорости. Использован баланс по доступным данным.')
    elif priority == 'quality':
        reason = 'Выбран самый высокий доступный уровень модели.'
    elif _LEVELS.index(chosen['quality']) < target:
        reason = 'Модель нужного уровня недоступна. Выбран ближайший уровень.'
    else:
        # Mention a comparative advantage only if there really was a comparison.
        cheapest = len(costs) > 1 and chosen['cost_usd'] == lowest
        quickest = len(delays) > 1 and chosen['latency_ms'] == fastest
        if cheapest or quickest:
            advantage = ('цены и времени' if cheapest and quickest else 'цены' if cheapest else 'времени')
            reason = f'Подходит по сложности. Минимальная оценка {advantage} по доступным данным.'
        elif _LEVELS.index(chosen['quality']) == target:
            reason = 'Уровень модели соответствует сложности задачи.'
        else:
            reason = 'Выбрана модель с запасом по сложности задачи.'
    return dict(**chosen, complexity=complexity, task_reason=task_reason, priority=priority, reason=reason,
                input_tokens=input_tokens, output_tokens=output, candidate_count=len(options))
