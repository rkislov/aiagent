import io

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from superagent.core.cancellation import RunCancelled
from superagent.gateway.config import Config
from superagent.integrations import presentation_design as design
from superagent.integrations.office_files import OfficeFiles


def local_config():
    return Config(providers={'openai': {'base_url': 'http://127.0.0.1:8000/v1', 'api_key_env': None}})


def plan():
    slide = {'layout': 'split', 'title': 'Экспедиция', 'illustration': 'Судно во льдах'}
    return design.validate_plan({
        'name': 'Путешествие.pptx',
        'design': {
            'topic': 'Экспедиция', 'style': 'Фотографии', 'theme': 'light',
            'accent': '#16658A', 'secondary': '#086592',
            'slides': [{**slide, 'layout': 'cover'}, slide, {**slide, 'title': 'Маршрут'}, slide],
        },
    })


def run(tmp_path, config, deck):
    events = design.presentation_events(tmp_path, config, deck, lambda: False)
    phases = []
    while True:
        try:
            phases.append(next(events)['phase'])
        except StopIteration as done:
            result = done.value
            break
    reader = Presentation(OfficeFiles(tmp_path).path(result['file']['id']))
    images = [i for i, slide in enumerate(reader.slides, 1)
              for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(reader.slides) == result['slide_count'] == 4
    return result, phases, images


def png():
    data = io.BytesIO()
    Image.new('RGB', (32, 32)).save(data, 'PNG')
    return data.getvalue()


def test_approval_and_provider_count_only_identical_requests_once(tmp_path, monkeypatch):
    calls = []

    def fake(config, request, **kwargs):
        calls.append(request)
        return png()

    monkeypatch.setattr(design, 'generate_image_bytes', fake)
    deck, config = plan(), local_config()
    preview = deck.preview(config)
    result, phases, images = run(tmp_path, config, deck)
    assert preview['image_count'] == result['generated_images'] == len(calls) == 3
    assert [item['slide'] for item in preview['illustrations']] == [1, '2, 4', 3]
    assert [dict(prompt=item['prompt'], size=item['size']) for item in preview['illustrations']] == calls
    assert phases == ['presentation_illustrating'] * 3 + ['presentation_layout']
    assert images == [1, 2, 3, 4]
    assert result['missing_images'] == []
    # Separate decks have separate approvals and may belong to other users.
    run(tmp_path, config, deck)
    assert len(calls) == 6


@pytest.mark.parametrize(('settings', 'provider'), [
    ({'enabled': False}, {'api_key': 'test'}),
    ({'provider': 'missing'}, {'api_key': 'test'}),
    ({}, {'type': 'anthropic', 'api_key': 'test'}),
    ({'model': 'dall-e-3'}, {'api_key': 'test'}),
    ({}, {}),
    ({}, {'base_url': 'https://api.deepseek.com'}),
])
def test_unavailable_model_keeps_the_deck_without_network(tmp_path, monkeypatch, settings, provider):
    monkeypatch.setattr(design, 'generate_image_bytes', lambda *args, **kw: pytest.fail('unexpected image call'))
    deck = plan()
    config = Config(image_generation=settings, providers={'openai': {**provider, 'api_key_env': None}})
    assert not design.illustrations_available(config)
    preview = deck.preview(config)
    assert preview['image_count'] == 0 and preview['notice']
    result, phases, images = run(tmp_path, config, deck)
    assert phases == ['presentation_layout']
    assert not images and result['generated_images'] == 0
    assert [item['slide'] for item in result['missing_images']] == [1, 2, 3, 4]


def test_shared_provider_respects_administrator_model_list():
    config = local_config()
    shared = config.providers.pop('openai')
    config._model_pool['openai'] = shared
    assert not design.illustrations_available(config)
    shared.models.append(config.image_generation.model)
    assert design.illustrations_available(config)


def test_corrupt_png_does_not_discard_successful_illustrations(tmp_path, monkeypatch):
    replies = iter([png(), b'broken PNG', png()])
    monkeypatch.setattr(design, 'generate_image_bytes', lambda *args, **kw: next(replies))
    result, _, images = run(tmp_path, local_config(), plan())
    assert images == [1, 3] and result['generated_images'] == 2
    assert [item['slide'] for item in result['missing_images']] == [2, 4]


@pytest.mark.parametrize('status', [401, 403, 429])
def test_provider_refusal_skips_further_calls(tmp_path, monkeypatch, status):
    def refusal(*args, **kw):
        raise ValueError(f'HTTP {status}: провайдер отклонил запрос')

    monkeypatch.setattr(design, 'generate_image_bytes', refusal)
    result, phases, images = run(tmp_path, local_config(), plan())
    assert phases == ['presentation_illustrating', 'presentation_layout']
    assert not images and result['generated_images'] == 0
    assert [item['slide'] for item in result['missing_images']] == [1, 2, 3, 4]


def test_cancelled_generation_does_not_publish_partial_deck(tmp_path, monkeypatch):
    def cancel(*args, **kw):
        raise RunCancelled()

    monkeypatch.setattr(design, 'generate_image_bytes', cancel)
    with pytest.raises(RunCancelled):
        run(tmp_path, local_config(), plan())
    assert not list(tmp_path.rglob('*.pptx'))


def test_cancellation_after_phase_does_not_invoke_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(design, 'generate_image_bytes', lambda *args, **kw: pytest.fail('unexpected image call'))
    stopped = False
    events = design.presentation_events(tmp_path, local_config(), plan(), lambda: stopped)
    assert next(events)['phase'] == 'presentation_illustrating'
    stopped = True
    with pytest.raises(RunCancelled):
        next(events)
    assert not list(tmp_path.rglob('*.pptx'))
