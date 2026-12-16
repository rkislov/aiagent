"""Model ranking operates solely on already authorized metadata."""
import copy
import json
from itertools import permutations

import pytest

from superagent.core.model_routing import PUBLIC_RATES, choose_model


def candidate(ref, **kwargs):
    return {'model': ref, 'quality': 'auto', **kwargs}


LIGHT = candidate('a:gpt-5.4-mini', rate=(0.75, 4.5), reasoning=True, latency_ms=180, samples=8)
STANDARD = candidate('b:gpt-4.1', rate=(2, 8), latency_ms=320, samples=6)
ADVANCED = candidate('c:deepseek-v4-pro', rate=(1.32, 3.96), latency_ms=900, samples=10)
OPTIONS = [LIGHT, STANDARD, ADVANCED]


def pick(*candidates, text='Привет!', input_tokens=75, **kwargs):
    return choose_model(candidates or OPTIONS, text=text, input_tokens=input_tokens, **kwargs)


@pytest.mark.parametrize('text,options,complexity,model,output', [
    ('Привет!', {}, 'simple', LIGHT, 256),
    ('Переведи «доброе утро» на испанский', {}, 'simple', LIGHT, 256),
    ('Составь письмо партнёрам', {}, 'standard', STANDARD, 768),
    ('Создай таблицу', {}, 'standard', STANDARD, 768),
    ('Что здесь?', {'photos': 1}, 'standard', STANDARD, 768),
    ('Продолжи', {'input_tokens': 2500}, 'standard', STANDARD, 768),
    ('Сверь договор и приложения. Выдели риски для покупателя.', {}, 'complex', ADVANCED, 2048),
    ('Сравни отчёты и оцени риски', {}, 'complex', ADVANCED, 2048),
    ('Предложи архитектуру системы', {}, 'complex', ADVANCED, 2048),
    ('Review the contract for liabilities', {}, 'complex', ADVANCED, 2048),
    ('Что изменилось?', {'files': 2}, 'complex', ADVANCED, 2048),
    ('Что изменилось?', {'photos': 1, 'files': 1}, 'complex', ADVANCED, 2048),
    ('Сделай слайды', {'intent': 'presentation'}, 'complex', ADVANCED, 2048),
    ('Продолжи', {'input_tokens': 9000}, 'complex', ADVANCED, 2048),
    ('Данные\n' * 1000, {}, 'complex', ADVANCED, 2048),
])
def test_balanced_complexity(text, options, complexity, model, output):
    receipt = pick(text=text, **options)
    assert receipt['model'] == model['model']
    assert receipt['priority'] == 'balanced'
    assert receipt['candidate_count'] == len(OPTIONS)
    assert receipt['complexity'] == complexity
    assert receipt['output_tokens'] == output
    assert receipt['reason']


def test_override_tiers_and_neutral_unknowns():
    a = candidate('mini:custom', reasoning=True, quality='light')
    b = candidate('pro:tiny-mini', quality='advanced')
    c = candidate('mini:unknown')
    assert pick(a,b,c,priority='quality')['model'] == b['model']
    assert pick(a,b,c)['model'] == a['model']
    assert pick(c)['quality'] == 'standard'
    assert pick(candidate('ollama:qwen3:8b', reasoning=True))['quality'] == 'light'
    assert pick(candidate('ollama:llama3:70b'))['quality'] == 'advanced'


def test_priorities_are_distinct_and_table_is_not_modified():
    fast = candidate('a:fast', rate=(2, 8), latency_ms=70, samples=3)
    cheap = candidate('b:cheap', rate=(1, 3), speed_ms=300)
    strong = candidate('c:strong', quality='advanced', rate=(3, 5), latency_ms=1000, samples=2)
    original = copy.deepcopy([fast,cheap,strong])
    for options in permutations([fast,cheap,strong]):
        assert pick(*options,priority='quality')['model'] == strong['model']
        assert pick(*options,priority='speed')['model'] == fast['model']
        assert pick(*options,priority='cost')['model'] == cheap['model']
    assert [fast,cheap,strong] == original


def test_both_directions_of_token_rates_matter():
    cheap_input = candidate('one:model', rate=(0.2, 4))
    cheap_output = candidate('two:model', rate=(2, 1))
    short = pick(cheap_input,cheap_output,priority='cost',input_tokens=10)
    assert short['model'] == 'two:model'
    assert short['cost_usd'] == pytest.approx((2 * 10 + 256) / 1e6)
    long = pick(cheap_input,cheap_output,priority='cost',input_tokens=10_000)
    assert long['model'] == 'one:model'
    assert long['cost_usd'] == pytest.approx((2000 + 4 * 2048) / 1e6)
    assert PUBLIC_RATES['openai','https://api.openai.com/v1']['gpt-4o-mini'] == (0.15, 0.6)
    assert ('openai','https://alias.test') not in PUBLIC_RATES


def test_balanced_respects_speed_and_price_within_a_tier():
    baseline = candidate('a:base', rate=(2, 2), latency_ms=200, samples=2)
    fast = candidate('b:fast', rate=(2, 2), latency_ms=100, samples=2)
    cheap = candidate('c:cheap', rate=(1, 1), latency_ms=200, samples=2)
    assert pick(baseline,fast)['model'] == fast['model']
    assert pick(baseline,cheap)['model'] == cheap['model']
    assert pick(baseline,fast,cheap)['model'] == pick(cheap,fast,baseline)['model']


@pytest.mark.parametrize('bad',[None, (-1, 1), (float('nan'), 0), (1, float('inf')), (False, 1), (1,), '0'])
def test_unknown_is_not_free_or_instant(bad):
    unknown = candidate('ollama:custom', rate=bad, latency_ms=0, speed_ms=-300)
    assert pick(unknown,STANDARD,priority='cost')['model'] == STANDARD['model']
    assert pick(unknown,STANDARD,priority='speed')['model'] == STANDARD['model']
    receipt=pick(unknown)
    assert receipt['cost_usd'] is receipt['latency_ms'] is receipt['latency_source'] is None
    assert receipt['samples'] == 0
    json.dumps(receipt,allow_nan=False)
    assert pick(unknown,STANDARD,candidate('zero:custom',rate=(0,0)),priority='cost')['cost_usd'] == 0


def test_data_sources_no_text_or_secrets_and_no_empty_pool_fallback():
    secret = 'private material supplied by the user'
    options = dict(speed_ms=360, latency_ms=85, samples=4, secret=secret)
    measured = pick(candidate('t:x',**options), text=secret)
    assert (measured['latency_ms'],measured['samples'],measured['latency_source']) == (85,4,'measured')
    assert secret not in json.dumps(measured)
    options['samples'] = 0
    fallback = pick(candidate('t:x', **options))
    assert (fallback['latency_ms'],fallback['samples'],fallback['latency_source']) == (360,0,'manual')
    with pytest.raises(ValueError):
        choose_model([],text=secret,input_tokens=20)
    with pytest.raises(ValueError):
        pick(priority='unsupported')
