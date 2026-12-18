import base64
import io
import json

from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from superagent.web.app import create_app


def test_presentation_creates_editable_pptx_after_one_approval(platform, monkeypatch):
    calls = []
    color = io.BytesIO()
    Image.new('RGB', (40, 60), '#8A4FDD').save(color, format='PNG')

    def fake(config, provider, path, payload, **kw):
        calls.append(payload)
        return {'data': [{'b64_json': base64.b64encode(color.getvalue()).decode()}]}

    monkeypatch.setattr('superagent.integrations.model_media.model_post', fake)
    monkeypatch.setattr(platform.config.providers['openai'], 'api_key_env', None)
    monkeypatch.setattr(platform.config.providers['openai'], 'base_url', 'http://127.0.0.1:8000/v1')
    payload = {'name': 'Полярная экспедиция.pptx', 'design': {
        'topic': 'Полярная экспедиция', 'style': 'Фотореализм, полярные сумерки', 'theme': 'dark',
        'accent': '#F1B443', 'secondary': '#505BD5',
        'slides': [
            {'layout': 'cover', 'title': 'Полярная экспедиция', 'illustration': 'Судно в ледяном море'},
            {'layout': 'split', 'title': 'Маршрут', 'points': ['Старт', 'Станция'], 'illustration': 'Вид на ледокол с дрона',
             'notes': 'Заметка докладчика'},
            {'layout': 'columns', 'title': 'Порядок работ', 'points': ['Подготовка', 'Наблюдения', 'Отчёт']},
            {'layout': 'statement', 'title': 'Результаты'},
        ],
    }}

    class Model:
        def chat(self, messages, tools):
            assert any(item['function']['name'] == 'presentation_create' for item in tools)
            if any(message['role'] == 'tool' for message in messages):
                return {'role': 'assistant', 'content': 'Готово'}
            return {'role': 'assistant', 'tool_calls': [{'id': 'deck', 'type': 'function', 'function': {
                'name': 'presentation_create', 'arguments': json.dumps(payload)}}]}

    def run(approved):
        return list(platform.runner.run_conversation('Сделай иллюстрированную презентацию', 'demo:office',
                                                     confirm=lambda _: approved, provider=Model()))

    assert next(event for event in run(False) if event['type'] == 'skill_result')['status'] == 'denied'
    assert not calls
    events = run(True)
    approvals = [event for event in events if event['type'] == 'confirmation']
    assert len(approvals) == 1 and approvals[0]['preview']['image_count'] == 2
    result = next(event for event in events if event['type'] == 'skill_result')['output']
    assert result['generated_images'] == len(calls) == 2 and result['missing_images'] == []
    assert 'Полярная экспедиция' in calls[0]['prompt'] and 'Судно в ледяном море' in calls[0]['prompt']
    client = TestClient(create_app(platform, authentication=False), base_url='http://localhost')
    download = client.get(result['file']['url'])
    assert download.status_code == 200
    deck = Presentation(io.BytesIO(download.content))
    assert len(deck.slides) == 4
    assert any(shape.has_text_frame and shape.text == 'Маршрут' for shape in deck.slides[1].shapes)
    assert deck.slides[1].notes_slide.notes_text_frame.text == 'Заметка докладчика'
    assert sum(shape.shape_type == MSO_SHAPE_TYPE.PICTURE for slide in deck.slides for shape in slide.shapes) == 2
